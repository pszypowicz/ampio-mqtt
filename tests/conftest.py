"""Shared test kit: the fake broker, client helpers, payload builders, and
the static check of an action layout.

The suite talks to the library through two sanctioned doors only:

- the ``mqtt_client_factory`` transport seam, fed a :class:`FakeBroker`
  instance (no aiomqtt patching, no class-level state), and
- :func:`feed`, the single blessed reach into the private dispatch entry,
  kept synchronous so message-driven tests stay fast and sleep-free.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import selectors
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Self, cast

import aiomqtt
import pytest
from paho.mqtt.client import topic_matches_sub
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from ampio_mqtt import AmpioAdminClient, AmpioClient
from ampio_mqtt.logic import Catalogue
from ampio_mqtt.logic._actions import Action
from ampio_mqtt.logic._actions._decode import REGISTRY
from ampio_mqtt.logic._actions._layout import Mask, Registry
from ampio_mqtt.logic._legacy import module_members
from ampio_mqtt.logic._triggers import trigger_members

USER = "u"
ADMIN_USER = "admin"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--mqtt",
        action="store_true",
        help="Run integration tests against a local Mosquitto process",
    )


class _JumpingSelector(selectors.DefaultSelector):
    """Moves ``now`` forward where a selector waits for a timeout."""

    now = 0.0

    def select(
        self, timeout: float | None = None
    ) -> list[tuple[selectors.SelectorKey, int]]:
        if timeout is None:
            return super().select()
        ready = super().select(0)
        if not ready:
            self.now += timeout
        return ready


class VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock moves only when nothing else is left to run.

    A timeout ends a wait when no answer is on its way, however slow the machine
    is. Work in another thread or behind a socket does not hold the clock.
    """

    def __init__(self) -> None:
        self._virtual = _JumpingSelector()
        super().__init__(self._virtual)

    def time(self) -> float:
        return self._virtual.now


def pytest_asyncio_loop_factories(
    item: pytest.Item,
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    virtual = item.get_closest_marker("virtual_clock") is not None
    return {"loop": VirtualClockLoop if virtual else asyncio.new_event_loop}


ADMIN_DEVICES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/config/devices"
ADMIN_STATES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/data/states"
ADMIN_INFO_TOPIC = f"ampio/fromDB/{ADMIN_USER}/data/info"
ADMIN_MD5_DEVICES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/md5/devices"
ADMIN_MD5_PARAMS_DEVICES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/md5/params_devices"
ADMIN_DATA_DEVICES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/data/devices"
ADMIN_PARAMS_DEVICES_TOPIC = f"ampio/fromDB/{ADMIN_USER}/data/params_devices"

DEVICES_TOPIC = f"ampio/fromDB/{USER}/config/devices"
STATES_TOPIC = f"ampio/fromDB/{USER}/data/states"
INFO_TOPIC = f"ampio/fromDB/{USER}/data/info"
DATA_DEVICES_TOPIC = f"ampio/fromDB/{USER}/data/devices"
PARAMS_DEVICES_TOPIC = f"ampio/fromDB/{USER}/data/params_devices"
API_TOPIC = f"ampio/control/{USER}/api"


class Message:
    """Minimal stand-in for `aiomqtt.Message`."""

    def __init__(self, topic: str, payload: bytes, retain: bool = False) -> None:
        self.topic = topic
        self.payload = payload
        self.retain = retain


class _Drop(Message):
    """The queue entry that ends the live stream with ``error``."""

    def __init__(self, error: BaseException) -> None:
        super().__init__("", b"")
        self.error = error


class FakeBroker:
    """Instance-based `aiomqtt.Client` stand-in for the transport seam.

    Pass ``broker.factory`` as ``mqtt_client_factory``; the same instance
    serves every reconnect. Scripted connect outcomes (`enter_errors`) and
    publish outcomes (`publish_errors`) are consumed left to right;
    `scripted_messages` replay into the stream on every connect, and the
    `retained` table replays into it on every subscribe, the way mosquitto
    does: filter by filter, through a capped QoS 1 queue.
    """

    def __init__(self) -> None:
        self.enter_errors: list[BaseException | None] = []
        self.enter_delay: float = 0.0
        # Seconds the broker takes to end a session.
        self.exit_delay: float = 0.0
        # Sessions that ended without a cancel cutting the close short.
        self.clean_exits: int = 0
        # Raised from the message stream once queued messages are consumed,
        # simulating the broker dropping an established connection.
        self.stream_error: BaseException | None = None
        self.publish_errors: list[BaseException | None] = []
        # Seconds each publish stalls before its PUBACK, simulating a
        # broker slow to acknowledge.
        self.publish_delay: float = 0.0
        self.scripted_messages: list[Message] = []
        self.published: list[tuple[str, bytes]] = []
        self.published_qos: list[int] = []
        self.subscribed: list[str] = []
        self.subscribed_qos: list[int] = []
        # Every subscribe and publish in wire order, as ("subscribe", filter)
        # and ("publish", topic), for tests that assert the order between
        # the two.
        self.log: list[tuple[str, str]] = []
        # Per-topic SUBACK reason codes; topics absent here are granted (0).
        self.suback_codes: dict[str, int] = {}
        # The broker's retained store, topic to payload.
        self.retained: dict[str, bytes] = {}
        # mosquitto's `max_queued_messages`: how much QoS 1 replay one
        # SUBSCRIBE packet can queue for the client. The surplus is dropped
        # and counted. A QoS 0 filter's replay never takes a queue slot.
        self.max_queued_messages: int = 1000
        self.dropped: int = 0
        self._queue: asyncio.Queue[Message] = asyncio.Queue()

    def factory(self) -> aiomqtt.Client:
        """The `mqtt_client_factory` handing this instance to each connect."""
        return cast(aiomqtt.Client, self)

    async def __aenter__(self) -> Self:
        if self.enter_delay:
            await asyncio.sleep(self.enter_delay)
        error = self.enter_errors.pop(0) if self.enter_errors else None
        if error is not None:
            raise error
        self._queue = asyncio.Queue()
        for msg in self.scripted_messages:
            self._queue.put_nowait(msg)
        return self

    async def __aexit__(self, *exc: object) -> bool:
        if self.exit_delay:
            await asyncio.sleep(self.exit_delay)
        self.clean_exits += 1
        return False

    async def subscribe(
        self, topic: str | list[tuple[str, int]], qos: int = 0
    ) -> list[ReasonCode]:
        entries = topic if isinstance(topic, list) else [(topic, qos)]
        budget = self.max_queued_messages
        for t, q in entries:
            self.subscribed.append(t)
            self.subscribed_qos.append(q)
            self.log.append(("subscribe", t))
            for retained_topic, payload in self.retained.items():
                if not topic_matches_sub(t, retained_topic):
                    continue
                if q > 0:
                    if budget == 0:
                        self.dropped += 1
                        continue
                    budget -= 1
                self._queue.put_nowait(Message(retained_topic, payload, retain=True))
        # aiomqtt's VERSION2 callbacks deliver ReasonCodes, never plain
        # ints - the fake hands over the same shape, with the int knob in
        # `suback_codes` mapped onto real verdicts.
        return [
            ReasonCode(PacketTypes.SUBACK, identifier=self.suback_codes.get(t, q))
            for t, q in entries
        ]

    async def publish(self, topic: str, payload: bytes = b"", qos: int = 0) -> None:
        if self.publish_delay:
            await asyncio.sleep(self.publish_delay)
        error = self.publish_errors.pop(0) if self.publish_errors else None
        if error is not None:
            raise error
        self.published.append((topic, payload))
        self.published_qos.append(qos)
        self.log.append(("publish", topic))

    def deliver(
        self, topic: str, payload: bytes | str, *, retain: bool = False
    ) -> None:
        """Push one message into the live stream, as the broker would.

        The scripted list replays at connect only, so a reply that has to
        follow its request goes in through here.
        """
        raw = payload.encode() if isinstance(payload, str) else payload
        self._queue.put_nowait(Message(topic, raw, retain=retain))

    def drop(self, error: BaseException) -> None:
        """End the live stream with ``error`` once the queued messages are read.

        ``stream_error`` drops every session as it comes up. This drops the
        current one alone, at a point the test chooses.
        """
        self._queue.put_nowait(_Drop(error))

    @property
    def messages(self) -> Self:
        return self

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> Message:
        if self.stream_error is not None and self._queue.empty():
            raise self.stream_error
        # The real aiomqtt stream never ends normally - it raises MqttError
        # on a drop - so the fake blocks forever on an empty queue too;
        # cancellation is the only exit. An idle escape hatch here would
        # let a hung test silently reconnect instead of failing visibly.
        message = await self._queue.get()
        if isinstance(message, _Drop):
            raise message.error
        return message


def feed(
    client: AmpioClient, topic: str, payload: bytes | str, *, retain: bool = False
) -> None:
    """Inject one message into the client's dispatch synchronously.

    ``retain`` marks a broker replay from its retained store, the way the
    broker flags one on the wire.
    """
    raw = payload if isinstance(payload, str) else payload.decode("utf-8", "replace")
    client._handle_message(topic, raw, retained=retain)


def make_client(broker: FakeBroker, **kwargs: object) -> AmpioClient:
    """A client wired to `broker`; username defaults to the restricted USER."""
    kwargs.setdefault("username", USER)
    return AmpioClient("h", mqtt_client_factory=broker.factory, **kwargs)  # type: ignore[arg-type]


def make_admin_client(broker: FakeBroker, **kwargs: object) -> AmpioAdminClient:
    """An admin client wired to `broker`; the class carries the login."""
    return AmpioAdminClient("h", mqtt_client_factory=broker.factory, **kwargs)  # type: ignore[arg-type]


def deliver_later(
    client: AmpioClient, *messages: tuple[str, str]
) -> asyncio.Task[None]:
    """Feed messages after one event-loop turn, so an in-flight fetch has
    published its requests first. Await the returned task before asserting."""

    async def _deliver() -> None:
        await asyncio.sleep(0)
        for topic, payload in messages:
            feed(client, topic, payload)

    return asyncio.create_task(_deliver())


@pytest.fixture
async def connected() -> AsyncIterator[tuple[AmpioClient, FakeBroker]]:
    """A started client on a FakeBroker, publishes cleared of discovery.

    For command/fetch tests: assertions read ``broker.published`` and see
    only what the test itself caused.
    """
    broker = FakeBroker()
    client = AmpioClient("host", username=USER, mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    broker.published.clear()
    broker.published_qos.clear()
    yield client, broker
    await client.disconnect()


def rows(*items: dict) -> str:
    """A bare ``{"List": [...]}`` payload, the envelope every table shares."""
    return json.dumps({"List": list(items)})


# Each surface serves a fixed column set, and the parse refuses a row that
# drops one (docs/protocol.md). The builders below fill that set, so a test
# overrides only what it is about, and a test that deletes a column is
# making a point about the missing column.
_CATALOGUE_ROW = {
    # Empty: a test that cares about the kind names its own component type,
    # and one that does not gets the generic value sensor an unknown type
    # classifies as.
    "typ_komponentu": "",
    "interpretacja": 0,
    "funkcja": 1,
    "leafId": "0_cafe_257_0_0",
    "opis_menu": "",
    "type": None,
    "format": "",
    "params": 0,
    "czas": 0,
    "url": "",
}
_MODULE_ROW = {
    "mac": 0xCAFE,
    "mac_global": 0xBEEF,
    "nazwa_urzadzenia": "module",
    "typ_urzadzenia": 44,
    "wersja_softu": 908,
    "wersja_pcb": 1,
    "macGroup": 0,
    "parent": "",
}
_PARAMS_ROW = {"params": 0, "czas": 0, "url": ""}
_SNAPSHOT_ROW = {"stan_json": json.dumps({"state": "0"})}


def details(*items: dict) -> str:
    """An object-catalogue payload for `data/devices`. Extra keys are ignored
    by the parse, so a row may carry `params`, `czas` and `url` for
    `params_of()`."""
    return json.dumps({"List": [{**_CATALOGUE_ROW, **i} for i in items]})


def devices(*items: dict) -> str:
    """A `devices` module-list payload."""
    return rows(*({**_MODULE_ROW, **i} for i in items))


def params_table(*items: dict) -> str:
    """A `data/params_devices` payload."""
    return rows(*({**_PARAMS_ROW, **i} for i in items))


def params_of(*items: dict) -> str:
    """The `data/params_devices` rows the given catalogue rows imply.

    A test names `params`, `czas` or `url` directly on a catalogue row for
    readability. The wire carries the three on the params table on both
    tiers, so this builds that table from the rows.
    """
    return params_table(
        *(
            {
                "id": item["id"],
                "params": item.get("params", 0),
                "czas": item.get("czas", 0),
                "url": item.get("url", ""),
            }
            for item in items
        )
    )


def catalogue(client: AmpioClient, *items: dict) -> None:
    """Feed a client one catalogue reply on its own tier, in wire order.

    The params table lands first so every row merges with its config
    columns in hand, and the door admits the rows on the second feed.
    """
    user = client._username
    feed(client, f"ampio/fromDB/{user}/data/params_devices", params_of(*items))
    feed(client, f"ampio/fromDB/{user}/data/devices", details(*items))


def snapshot(*items: dict) -> str:
    """A `data/states` snapshot payload."""
    return rows(*({**_SNAPSHOT_ROW, **i} for i in items))


def info(**fields: object) -> str:
    """A server-info payload.

    Every reply names the asking account. This defaults to the administrator
    pseudo-id; a standard-account test passes its own.
    """
    return json.dumps({"Results": {"mac": 1, "userId": -1, **fields}})


def decodable(catalogue: Catalogue) -> Catalogue:
    """``catalogue`` with every member the decoders check, at invented values."""
    enums = {name: dict(members) for name, members in catalogue.enums.items()}
    members = (*module_members(), *trigger_members(), *REGISTRY.catalogue_members())
    for number, (enum, member) in enumerate(members, start=5000):
        enums[enum].setdefault(member, number)
    return dataclasses.replace(catalogue, enums=enums)


def check_layout(action: Action, registry: Registry) -> None:
    """The static rules that a decoded action's layout keeps. The param and
    array names that its views show are unique, as are its field names."""
    layout, context = action.layout, action.context
    assert layout is not None and context is not None
    widths = [segment.width for segment in layout.segments]
    rests = [i for i, w in enumerate(widths) if w is None]
    assert len(rests) <= 1, layout.key
    if rests:
        assert all(isinstance(w, int) for w in widths[rests[0] + 1 :]), layout.key
    named = [s.name for s in layout.segments if s.name is not None]
    assert len(named) == len(set(named)), layout.key
    for index, width in enumerate(widths):
        if isinstance(width, str):
            assert width in {s.name for s in layout.segments[:index]}, layout.key
    for source in (layout.function, layout.sub_function):
        if isinstance(source, str):
            assert source in named, layout.key
    for index, segment in enumerate(layout.segments):
        if isinstance(segment, Mask) and segment.io_field is not None:
            earlier = {s.name for s in layout.segments[:index]}
            assert segment.io_field in earlier, layout.key
    assert layout.type in {*registry.selectors, *registry.semantic}, layout.key
    fields = action.fields
    pairs = zip(layout.segments, action.values, strict=True)
    views = [segment.view(value, context, fields) for segment, value in pairs]
    shown = [name for view in views for name in (*view.params, *view.arrays)]
    assert len(shown) == len(set(shown)), layout.key
