"""The write session: what it reads, what it writes in which order, and what it
reports when a run stops."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import Any

import aiomqtt
import pytest
from conftest import (
    ADMIN_USER,
    FakeBroker,
    details,
    devices,
    info,
    make_admin_client,
    params_table,
    rows,
)
from logic_write_kit import (
    BLIND,
    BUTTON_4,
    CATALOGUE,
    DATA_ROWS,
    FLAG_NAME,
    FLAG_STATES,
    INPUT_NAME,
    LIGHTS,
    OUTPUT_3,
    PANEL,
    RELAY,
    RELAY_CONDITIONS,
    RELAY_DESCRIPTIONS,
    RELAY_LINKS,
    RELAY_RULES,
    SEND_EVENT,
    channel_name,
    container,
    data_row,
    link_entry,
    snapshot,
)
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode
from test_plan import (
    ADD_NIGHT,
    ADD_TOGGLE,
    BLIND_ROW,
    DELETE_0,
    DELETE_2,
    EDIT_1,
    LIGHTS_ROW,
    add,
    b64,
    delete,
    edit,
    heard,
    integration,
    linked,
    new_flag,
    on,
    plan,
    pressed,
    ref,
    relay,
    send,
    stored_key,
    toggle,
    with_device,
)

from ampio_mqtt import (
    AmpioAuthError,
    AmpioConnectionError,
    AmpioNotConfigured,
    AmpioProtocolError,
    AmpioTimeoutError,
    LogicWriter,
    WriteResult,
    _logic_writer,
    _protocol,
)
from ampio_mqtt._protocol import (
    DEVICE_API_LIST_PAYLOAD,
    DEVICE_API_LIST_REQUEST,
    DEVICE_API_LIST_TOPIC,
)
from ampio_mqtt.logic import (
    Backup,
    LogicSnapshot,
    Plan,
    PlanError,
    dump_backup,
    make_restore_plan,
)
from ampio_mqtt.logic._codec import ConditionRecord
from ampio_mqtt.models import HIDDEN_FLAG

pytestmark = pytest.mark.virtual_clock

_CONTROL = f"ampio/control/{ADMIN_USER}"
_REPLIES = f"ampio/fromDB/{ADMIN_USER}"
_SAVE = f"{_CONTROL}/config/save/data"
_SAVED = f"{_REPLIES}/config/statusSave/9"

_LINKS, _RULES, _NAMES = "linked_conditions_wr", "conditions_wr", "descriptions_wr"
_FIELDS = {
    _LINKS: "linkedConditions",
    _RULES: "conditions",
    _NAMES: "descriptions",
}
_PROGRESS, _DONE = '{"p":0,"s":2}\n', '{"p":100,"s":0}\n'

# What a session publishes to read everything, in order.
_READS = [
    (f"{_CONTROL}/config", "data"),
    (f"{_CONTROL}/config", "flag_conditions"),
    (f"{_CONTROL}/config", "scenes"),
    (f"{_CONTROL}/data", "params_devices"),
    (f"{_CONTROL}/data", "devices"),
    (DEVICE_API_LIST_REQUEST, "0"),
]
_LIST = _READS[-1]


def ask(mac: int) -> tuple[str, str]:
    """What a session publishes to read one module."""
    return f"device_api/to/{mac:x}/get_data", ""


_ASK = ask(RELAY)


def reads(*macs: int, sent: Sequence[int] = ()) -> list[tuple[str, str]]:
    """What a session publishes to read everything, with the modules ``macs`` read
    themselves, and after them the modules ``sent``, whose rules the list shows as
    somebody sent them."""
    return [*map(ask, macs), _LIST, *map(ask, sent), *_READS]


# --- a server that takes writes -------------------------------------------------


def grouped(names: bytes) -> bytes:
    """A description list as a module gives it back: the entries of each class
    together, in the order in which the classes first come."""
    classes: dict[bytes, list[bytes]] = {}
    while names:
        length = int.from_bytes(names[:2], "little")
        classes.setdefault(names[2:4], []).append(names[:length])
        names = names[length:]
    return b"".join(entry for entries in classes.values() for entry in entries)


class LogicBroker(FakeBroker):
    """The M-SERV of one installation and its modules. It serves the tables, passes
    each write on and answers it.

    The device list is a copy that the server holds. It takes the bytes of a write
    as they were sent, whatever the module does with them. A read of a module gives
    what this module holds, and puts that into the copy.

    A switch names a write by its operation, the save of the name rows ``save``,
    a table by its keyword, the device list ``list``, and the read of a module
    ``get_data``.
    """

    def __init__(self, taken: LogicSnapshot | None = None) -> None:
        super().__init__()
        taken = snapshot() if taken is None else taken
        self.devices: list[Any] = taken.device_list["devices"]  # the copy
        # What each module holds, by factory mac.
        self.modules: dict[int, dict[str, Any]] = {
            row["macProd"]: copy.deepcopy(row) for row in self.devices
        }
        self.data: list[dict[str, Any]] = taken.data["List"]
        self.objects: list[dict[str, Any]] = [
            {
                "id": obj.id,
                "typ_komponentu": obj.kind,
                "leafId": obj.leaf.removeprefix("leaf_"),
                "opis_menu": obj.name,
            }
            for obj in taken.objects
        ]
        self.params: list[dict[str, Any]] = [{"id": obj["id"]} for obj in self.objects]
        self.integrations = taken.flag_conditions
        self.scenes = taken.scenes
        self.silent: set[str] = set()  # the requests that get no answer
        self.mute: set[int] = set()  # the modules that do not answer a read
        # The seconds after which an open Designer page answers what a module says.
        self.designer: float | None = None
        # The writes that a module does not store. The copy still shows them.
        self.refusing: set[str] = set()
        self.stale = False  # whether a read of a module leaves the copy as it was
        self.answers: dict[str, list[str]] = {}  # the statuses of a write
        self.on: dict[str, Callable[[], None]] = {}  # what happens at a request
        self.twice = False  # whether every answer comes twice
        self.ack_delay = 0.0  # the time from an answer to the acknowledgement
        self.acked: dict[str, Callable[[], None]] = {}  # and what happens after it

    async def publish(self, topic: str, payload: bytes = b"", qos: int = 0) -> None:
        await super().publish(topic, payload, qos)
        text = payload.decode()
        name = self._name(topic, text)
        if name in self.on:
            self.on[name]()
        for _ in range(2 if self.twice else 1):
            self._answer(name, topic, text)
        if self.ack_delay:
            await asyncio.sleep(self.ack_delay)
        if name in self.acked:
            self.acked[name]()

    def _name(self, topic: str, text: str) -> str:
        if topic == DEVICE_API_LIST_REQUEST:
            assert text == DEVICE_API_LIST_PAYLOAD.decode()
            return "list"
        if topic == _SAVE:
            return "save"
        if topic.startswith("device_api/to/"):
            return topic.rsplit("/", 1)[1]
        # The one keyword that both surfaces have.
        return "modules" if (topic, text) == (f"{_CONTROL}/config", "devices") else text

    def _answer(self, name: str, topic: str, text: str) -> None:
        if name in _FIELDS:
            mac = int(topic.split("/")[2], 16)
            assert topic == f"device_api/to/{mac:x}/{name}"
            self.device(mac)[_FIELDS[name]] = text
            if name not in self.refusing:
                self.store(mac, name, base64.b64decode(text, validate=True))
            if name not in self.silent:
                for status in self.answers.get(name, [_PROGRESS, _DONE]):
                    self.status(name, status, mac=mac)
            return
        if name == "get_data":
            mac = int(topic.split("/")[2], 16)
            assert (topic, text) == ask(mac)
            if name not in self.silent and mac not in self.mute:
                self.read(mac)
            return
        if name == "save" and name not in self.refusing:
            self._save(json.loads(text)["List"])
        if name not in self.silent:
            self.deliver(*self._reply(name, topic))

    def store(self, mac: int, operation: str, raw: bytes) -> None:
        """Let a module take a write."""
        if operation == _RULES:
            # A module stores its rules without the byte that ends them.
            assert raw[-1:] == b"\xff"
            raw = raw[:-1]
        if operation == _NAMES:
            raw = grouped(raw)
        self.modules[mac][_FIELDS[operation]] = b64(raw)

    def read(self, mac: int) -> None:
        """Read a module and answer with what it holds."""
        for row in self.devices:
            if row["macProd"] == mac and not self.stale:
                row.update(self.modules[mac])
        self.deliver(f"device_api/from/{mac:X}/info", json.dumps(self.modules[mac]))
        if self.designer == 0:
            self.page(mac)
        elif self.designer is not None:
            asyncio.get_running_loop().call_later(self.designer, self.page, mac)

    def page(self, mac: int) -> None:
        """Save the row of a module, as an open Designer page does."""
        self.deliver(f"{_CONTROL}/config/save/device/{mac}/0", "{}")

    def change(self, mac: int, **fields: object) -> None:
        """Give fields of a module other values, as another client does."""
        self.modules[mac].update(fields)
        self.device(mac).update(fields)

    def _save(self, saved: list[dict[str, Any]]) -> None:
        for row in saved:
            assert list(row) == ["id", "type", "value", "key", "modifiedOrNew"]
            assert (row["type"], row["modifiedOrNew"]) == (None, 1)
            held = next((h for h in self.data if h.get("id") == row["id"]), None)
            if held is None:
                self.data.append({"id": row["id"], "type": 0} | row)
            else:
                assert held["key"] == row["key"]
                held["value"] = row["value"]

    def _reply(self, name: str, topic: str) -> tuple[str, str]:
        surface = topic.rsplit("/", 1)[1]
        text = {
            "list": lambda: json.dumps({"devices": self.devices}),
            "save": lambda: "0",
            "data": lambda: rows(*self.data),
            "flag_conditions": lambda: json.dumps(self.integrations),
            "scenes": lambda: json.dumps(self.scenes),
            "params_devices": lambda: params_table(*self.params),
            "devices": lambda: details(*self.objects),
            "modules": lambda: devices({"id": 1, "mac": RELAY}),
            "": lambda: rows() if surface == "states" else info(serverVersion="4.1.2"),
        }[name]()
        if name == "list":
            return DEVICE_API_LIST_TOPIC, text
        if name == "save":
            return _SAVED, text
        if name == "":
            return f"{_REPLIES}/data/{surface}", text
        keyword = "devices" if name == "modules" else name
        return f"{_REPLIES}/{surface}/{keyword}", text

    def device(self, mac: int) -> dict[str, Any]:
        """The entry of a module in the device list."""
        (row,) = (row for row in self.devices if row["macProd"] == mac)
        return row

    def status(
        self,
        operation: str,
        payload: str = _DONE,
        *,
        mac: int = RELAY,
        retain: bool = False,
    ) -> None:
        topic = f"device_api/from/{mac:X}/status/{operation}/0"
        self.deliver(topic, payload, retain=retain)

    @property
    def requests(self) -> list[tuple[str, str]]:
        """Everything that was published, as text."""
        return [(topic, payload.decode()) for topic, payload in self.published]

    @property
    def written(self) -> list[tuple[int, str, bytes]]:
        """The fields that were written, each as mac, operation and bytes."""
        return [
            (int(topic.split("/")[2], 16), topic.split("/")[3], base64.b64decode(text))
            for topic, text in self.requests
            if self._name(topic, text) in _FIELDS
        ]

    @property
    def operations(self) -> list[str]:
        """What was written, in order: an operation of a module, or ``save``."""
        names = (self._name(*request) for request in self.requests)
        return [name for name in names if name in _FIELDS or name == "save"]


# The time that a run gives an open Designer page to answer.
_PAGE_TIME = _logic_writer._PAGE_TIME


@pytest.fixture(autouse=True)
def _short_page_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_logic_writer, "_PAGE_TIME", 0.0)


def writer(broker: FakeBroker, timeout: float = 1.0) -> LogicWriter:
    return LogicWriter("h", None, timeout=timeout, mqtt_client_factory=broker.factory)


def ignore(backup: Backup) -> None:
    """Save no backup."""


def refuse(backup: Backup) -> None:
    pytest.fail("the run came as far as the backup")


async def write(
    broker: LogicBroker,
    made: Plan,
    *,
    timeout: float = 1.0,
    save_backup: Callable[[Backup], None] = ignore,
) -> WriteResult:
    """Apply ``made`` in a session of its own."""
    async with writer(broker, timeout) as session:
        return await session.apply(
            made, CATALOGUE, confirm=made.id, save_backup=save_backup
        )


async def settle() -> None:
    """Let the session read every message that has arrived."""
    for _ in range(5):
        await asyncio.sleep(0)


# A rule on a new flag, with a link that the table of the relay lacks.
FULL = plan(
    add(
        on(BUTTON_4),
        toggle(OUTPUT_3),
        "Night toggle",
        link={"op": "and", "members": [{"flag": "night"}]},
    ),
    flags=[new_flag()],
)
# The names of a module that has some after those of its flags.
_DAY = channel_name(FLAG_NAME, 0, "Day")
NAMES = _DAY + channel_name(INPUT_NAME, 0, "Door") + RELAY_DESCRIPTIONS
TWO_MODULES = plan(EDIT_1, add(on(BUTTON_4), send(9, BLIND)))
RENAME = plan(edit(ref(0), description="Porch"))
GONE = aiomqtt.MqttError("gone")


# --- the session ----------------------------------------------------------------


async def test_the_session_publishes_only_the_reads_and_the_writes() -> None:
    broker = LogicBroker()
    assert await write(broker, FULL) == WriteResult({RELAY: "written"}, True, None)
    subscribed = [
        f"{_REPLIES}/config/data",
        f"{_REPLIES}/config/flag_conditions",
        f"{_REPLIES}/config/scenes",
        f"{_REPLIES}/data/params_devices",
        f"{_REPLIES}/data/devices",
        DEVICE_API_LIST_TOPIC,
        "device_api/from/+/info",
        "device_api/from/+/status/#",
        _SAVED,
        "ampio/control/admin/config/save/device/#",
    ]
    published = [
        *(topic for topic, _ in reads(RELAY)),
        "device_api/to/c0de/get_data",
        f"device_api/to/c0de/{_NAMES}",
        "device_api/to/c0de/get_data",
        f"device_api/to/c0de/{_LINKS}",
        "device_api/to/c0de/get_data",
        f"device_api/to/c0de/{_RULES}",
        "device_api/to/c0de/get_data",
        f"{_CONTROL}/config",
        _SAVE,
    ]
    assert broker.log == [
        *(("subscribe", topic) for topic in subscribed),
        *(("publish", topic) for topic in published),
    ]
    assert broker.requests[: len(reads(RELAY))] == reads(RELAY)
    assert broker.requests[-2] == (f"{_CONTROL}/config", "data")


@pytest.mark.parametrize(
    "topic", [_SAVED, "device_api/from/+/info", f"{_REPLIES}/data/devices"]
)
async def test_a_refused_filter_ends_the_session_before_a_publish(topic: str) -> None:
    broker = LogicBroker()
    broker.suback_codes[topic] = 135
    with pytest.raises(AmpioConnectionError, match="refused the subscription"):
        async with writer(broker):
            pytest.fail("the session opened")
    assert broker.published == []


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (
            aiomqtt.MqttCodeError(ReasonCode(PacketTypes.CONNACK, identifier=134)),
            AmpioAuthError,
        ),
        (aiomqtt.MqttError("no route"), AmpioConnectionError),
    ],
)
async def test_a_broker_that_does_not_let_the_session_in_raises(
    error: Exception, raised: type[Exception]
) -> None:
    broker = LogicBroker()
    broker.enter_errors.append(error)
    with pytest.raises(raised):
        async with writer(broker):
            pytest.fail("the session opened")


async def test_a_connection_that_breaks_on_the_way_out_hides_no_result() -> None:
    class Breaking(LogicBroker):
        async def __aexit__(self, *exc: object) -> bool:
            raise GONE

    result = await write(Breaking(), RENAME)
    assert result == WriteResult({RELAY: "unchanged"}, True, None)


async def test_the_session_does_not_reconnect() -> None:
    broker = LogicBroker()
    async with writer(broker) as session:
        broker.drop(GONE)
        await settle()
        for _ in range(2):
            with pytest.raises(AmpioConnectionError, match="lost"):
                await session.snapshot()
    assert broker.published == []


# --- the reads ------------------------------------------------------------------


async def test_the_session_reads_the_snapshot_that_the_admin_client_captures() -> None:
    broker = LogicBroker()
    leaf = broker.objects[0]["leafId"]
    broker.objects += [
        {"id": 7, "typ_komponentu": "led", "leafId": leaf, "opis_menu": None},
        {"id": 8, "typ_komponentu": "led", "leafId": leaf, "opis_menu": "Hidden"},
        {"id": 9, "typ_komponentu": "led", "leafId": "", "opis_menu": "Leafless"},
        {"id": 10, "typ_komponentu": "led", "leafId": "1_x", "opis_menu": "Unread"},
        {"id": 11, "typ_komponentu": "detekcja", "leafId": None, "opis_menu": ""},
        {"id": 12, "typ_komponentu": "led", "leafId": leaf, "opis_menu": "No params"},
    ]
    broker.params += [{"id": 7}, {"id": 8, "params": HIDDEN_FLAG}, {"id": 9}]
    client = make_admin_client(broker)
    with contextlib.suppress(AmpioNotConfigured):
        await client.connect(timeout=1.0, discovery_timeout=1.0)
    captured = await client.capture_logic(timeout=1.0)
    await client.disconnect()
    async with writer(broker) as session:
        read = await session.snapshot()
    assert [obj.id for obj in read.objects] == [7, 12, 64, 65]
    # The session asks for no server info, which no plan rests on.
    assert (captured.server_version, read.server_version) == ("4.1.2", None)
    assert read == replace(
        captured, captured_at=read.captured_at, server_version=read.server_version
    )


async def test_a_snapshot_reads_the_modules_that_it_must_refresh_before_the_rest() -> (
    None
):
    broker = LogicBroker()
    theirs = b64(container(pressed(5, 0)))
    for mac in (RELAY, BLIND):
        broker.modules[mac]["conditions"] = theirs
    async with writer(broker) as session:
        read = await session.snapshot(refresh=[BLIND])
    assert broker.requests == reads(BLIND)
    shown = {r["macProd"]: r["conditions"] for r in read.device_list["devices"]}
    assert (shown[BLIND], shown[RELAY]) == (theirs, b64(RELAY_CONDITIONS))


def _sent(broker: LogicBroker, mac: int, *rules: ConditionRecord) -> None:
    """Let the list show rules that were sent to a module and never read back."""
    broker.device(mac)["conditions"] = b64(container(*rules) + b"\xff")


async def test_a_module_whose_rules_were_never_read_back_is_read_too() -> None:
    broker = LogicBroker()
    holds = b64(container(pressed(5, 0)))
    broker.modules[BLIND]["conditions"] = holds
    _sent(broker, BLIND)
    _sent(broker, RELAY, *RELAY_RULES)
    async with writer(broker) as session:
        read = await session.snapshot(refresh=[RELAY])
        assert read.device_list["devices"][BLIND_ROW]["conditions"] == holds
        # The list is right now, so the next read needs no other module.
        await session.snapshot(refresh=[RELAY])
    assert broker.requests == [*reads(RELAY, sent=[BLIND]), *reads(RELAY)]


async def test_a_module_is_read_once_also_when_it_keeps_the_terminator() -> None:
    broker = LogicBroker()
    for mac in (RELAY, BLIND):
        broker.modules[mac]["conditions"] = b64(container(pressed(5, 0)) + b"\xff")
        broker.device(mac).update(broker.modules[mac])
    async with writer(broker) as session:
        await session.snapshot(refresh=[RELAY])
    assert broker.requests == reads(RELAY, sent=[BLIND])


@pytest.mark.parametrize(
    "fields",
    [
        {"conditions": b64(b"\xff\x01")},
        {"conditions": b64(b"\xff"), "protocol": 25},
        {"conditions": None},
        {"conditions": b64(b"\xff"), "macProd": None},
    ],
    ids=["other bytes behind it", "protocol 25", "no rules", "no mac"],
)
async def test_an_entry_without_a_terminator_that_can_be_told_is_not_asked(
    fields: dict[str, Any],
) -> None:
    broker = LogicBroker()
    broker.device(BLIND).update(fields)
    async with writer(broker) as session:
        await session.snapshot(refresh=[RELAY])
    assert broker.requests == reads(RELAY)


async def test_a_snapshot_without_a_refresh_asks_no_module() -> None:
    broker = LogicBroker()
    _sent(broker, BLIND, pressed(5, 0))
    async with writer(broker) as session:
        read = await session.snapshot()
    assert broker.requests == _READS
    assert read.device_list == {"devices": broker.devices}


@pytest.mark.parametrize("confirmed", [False, True])
async def test_a_path_to_the_alarm_that_only_a_module_shows_stops_a_plan(
    confirmed: bool,
) -> None:
    """The blinds refused the save that took the path away."""
    made = plan(add(on(BUTTON_4), send(9)))
    broker = LogicBroker()
    forwards = heard(9, b"\x4d", SEND_EVENT)
    broker.modules[BLIND]["conditions"] = b64(container(forwards))
    _sent(broker, BLIND)
    async with writer(broker) as session:
        with pytest.raises(PlanError, match=r"0xB11D#0 -> 0xA1A1#0\."):
            if confirmed:
                await session.apply(
                    made, CATALOGUE, confirm=made.id, save_backup=refuse
                )
            else:
                await session.check(made, CATALOGUE)
    assert broker.written == []


async def test_an_integration_that_comes_while_a_module_is_read_is_checked() -> None:
    made = plan(add(on(BUTTON_4), send(9)))
    broker = LogicBroker()
    _sent(broker, BLIND)
    unlocks = integration(3, 9, akcja="tedee_unlock")

    def add_integration() -> None:
        if broker.requests[-1] == ask(BLIND):
            broker.integrations = {"List": [unlocks]}

    broker.on["get_data"] = add_integration
    with pytest.raises(PlanError, match=r"operation 0: .* -> integration:3"):
        await write(broker, made, save_backup=refuse)
    assert broker.written == []


@pytest.mark.parametrize(
    ("answers", "fault"),
    [
        (True, "module 0xB11D cannot be read"),
        (False, "the read of module 0xB11D got no answer within 0.05 s"),
    ],
)
async def test_a_module_that_was_never_read_back_must_answer(
    answers: bool, fault: str
) -> None:
    broker = LogicBroker()
    _sent(broker, BLIND)
    if answers:
        broker.modules[BLIND]["descriptions"] = None
    else:
        broker.mute.add(BLIND)
    raised = AmpioProtocolError if answers else AmpioTimeoutError
    async with writer(broker, timeout=0.05) as session:
        with pytest.raises(raised) as refused:
            await session.apply(FULL, CATALOGUE, confirm=FULL.id, save_backup=refuse)
    assert str(refused.value) == (
        f"{fault}. The module is asked because its last save was never read back, and "
        "the check for paths to the alarm needs its rules"
    )
    assert broker.requests == [_ASK, _LIST, ask(BLIND)]


@pytest.mark.parametrize(
    ("field", "what"),
    [
        ("conditions", "rules"),
        ("linkedConditions", "links"),
        (
            "descriptions",
            r"channel names \(the descriptions field is not whole frames\)",
        ),
    ],
)
async def test_a_list_that_does_not_show_what_a_module_answered_is_refused(
    field: str, what: str
) -> None:
    broker = LogicBroker()
    broker.stale = True
    broker.modules[BLIND][field] = b64(container(pressed(5, 0)))
    async with writer(broker) as session:
        await session.snapshot(refresh=[RELAY])
        with pytest.raises(AmpioProtocolError, match=f"other {what} for module 0xB11D"):
            await session.snapshot(refresh=[RELAY, BLIND])


async def test_a_list_that_lacks_a_module_that_answered_is_refused() -> None:
    broker = LogicBroker()
    broker.devices.remove(broker.device(BLIND))
    async with writer(broker) as session:
        with pytest.raises(AmpioProtocolError, match="no data for module 0xB11D"):
            await session.snapshot(refresh=[BLIND])


async def test_a_plan_on_the_capture_of_the_admin_client_passes_the_check() -> None:
    broker = LogicBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=1.0, discovery_timeout=1.0)
    captured = await client.capture_logic(timeout=1.0)
    await client.disconnect()
    made = plan(ADD_TOGGLE, on_=replace(captured, bundle=snapshot().bundle))
    broker.published.clear()
    async with writer(broker) as session:
        await session.check(made, CATALOGUE)
    assert broker.requests == reads(RELAY)


@pytest.mark.parametrize(
    ("name", "reply", "topic"),
    [
        ("data", "no JSON", f"{_REPLIES}/config/data"),
        ("scenes", '{"List": 1}', f"{_REPLIES}/config/scenes"),
        ("devices", '{"List": [{"id": 1}]}', f"{_REPLIES}/data/devices"),
        ("list", '{"devices": 1}', DEVICE_API_LIST_TOPIC),
    ],
)
async def test_a_reply_that_cannot_be_read_ends_the_read(
    name: str, reply: str, topic: str
) -> None:
    broker = LogicBroker()
    broker.silent.add(name)
    broker.on[name] = lambda: broker.deliver(topic, reply)
    async with writer(broker) as session:
        with pytest.raises(AmpioProtocolError):
            await session.snapshot()


async def test_a_reply_before_its_request_or_after_its_timeout_is_dropped() -> None:
    broker = LogicBroker()
    topic, wrong = f"{_REPLIES}/config/data", rows(data_row(9, "0|early"))
    async with writer(broker, timeout=0.1) as session:
        broker.deliver(topic, wrong)
        await settle()
        assert (await session.snapshot()).data == {"List": broker.data}
        broker.silent.add("data")
        with pytest.raises(AmpioTimeoutError):
            await session.snapshot()
        broker.deliver(topic, wrong)
        await settle()
        broker.silent.clear()
        assert (await session.snapshot()).data == {"List": broker.data}


async def test_a_retained_reply_is_not_an_answer() -> None:
    broker = LogicBroker()
    broker.retained[f"{_REPLIES}/config/data"] = rows().encode()
    async with writer(broker) as session:
        assert (await session.snapshot()).data == {"List": broker.data}


# --- the check ------------------------------------------------------------------


async def test_an_installation_as_planned_passes_the_check() -> None:
    broker = LogicBroker()
    async with writer(broker) as session:
        for made in (FULL, TWO_MODULES, RENAME):
            await session.check(made, CATALOGUE)
    assert broker.written == []


@pytest.mark.parametrize("mac", [RELAY, BLIND])
async def test_the_check_names_the_module_that_changed(mac: int) -> None:
    broker = LogicBroker()
    broker.change(mac, conditions=b64(container(RELAY_RULES[1])))
    other = BLIND if mac == RELAY else RELAY
    async with writer(broker) as session:
        with pytest.raises(PlanError) as refused:
            await session.check(TWO_MODULES, CATALOGUE)
    assert f"0x{mac:X}" in str(refused.value)
    assert f"0x{other:X}" not in str(refused.value).split("made")[0]
    assert "Run the analysis again" in str(refused.value)


@pytest.mark.parametrize("field", ["linkedConditions", "descriptions"])
async def test_the_check_names_a_module_for_each_of_its_fields(field: str) -> None:
    broker = LogicBroker()
    more = {
        "linkedConditions": RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 6),
        "descriptions": b"",
    }
    broker.change(RELAY, **{field: b64(more[field])})
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="0xC0DE changed since"):
            await session.check(FULL, CATALOGUE)


async def test_the_check_refuses_what_only_the_modules_show() -> None:
    """The list still shows what the plan was made on."""
    broker = LogicBroker()
    theirs = b64(container(pressed(5, 0)))
    for mac in (RELAY, BLIND):
        broker.modules[mac]["conditions"] = theirs
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="0xC0DE and 0xB11D changed since the plan"):
            await session.check(TWO_MODULES, CATALOGUE)
    assert broker.requests == reads(RELAY, BLIND)
    # The device list is right now, so a new plan fits.
    assert broker.device(RELAY)["conditions"] == theirs


async def test_the_check_passes_a_module_that_only_the_list_shows_changed() -> None:
    broker = LogicBroker()
    for mac in (RELAY, BLIND):
        broker.device(mac)["conditions"] = b64(container(pressed(5, 0)))
    async with writer(broker) as session:
        await session.check(TWO_MODULES, CATALOGUE)


@pytest.mark.parametrize("answers", [True, False])
async def test_the_check_needs_an_answer_of_each_module(answers: bool) -> None:
    broker = LogicBroker()
    if answers:
        broker.modules[BLIND]["descriptions"] = None
    else:
        broker.mute.add(BLIND)
    raised = AmpioProtocolError if answers else AmpioTimeoutError
    async with writer(broker, timeout=0.05) as session:
        with pytest.raises(raised, match="module 0xB11D"):
            await session.check(TWO_MODULES, CATALOGUE)
    assert broker.requests == [ask(RELAY), ask(BLIND)]


async def test_the_check_names_each_module_that_changed() -> None:
    broker = LogicBroker()
    for mac in (RELAY, BLIND):
        broker.change(mac, conditions=b64(container(pressed(5, 0))))
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="0xC0DE and 0xB11D changed since"):
            await session.check(TWO_MODULES, CATALOGUE)


def _rename_object(broker: LogicBroker) -> None:
    broker.objects[0]["opis_menu"] = "Another name"


def _add_rule_elsewhere(broker: LogicBroker) -> None:
    broker.change(BLIND, conditions=b64(container(pressed(5, 0))))


def _take_memory(broker: LogicBroker) -> None:
    # Too little for the plan, so it is refused.
    broker.change(RELAY, conditionsMemSize=len(RELAY_CONDITIONS))


@pytest.mark.parametrize(
    ("change_it", "reason"),
    [
        (_rename_object, "a new plan.$"),
        (_add_rule_elsewhere, "a new plan.$"),
        (_take_memory, "refused now: module 0xC0DE: the rules and links need"),
    ],
)
async def test_the_check_says_that_something_else_changed(
    change_it: Callable[[LogicBroker], None], reason: str
) -> None:
    broker = LogicBroker()
    change_it(broker)
    async with writer(broker) as session:
        with pytest.raises(
            PlanError, match=r"^something else that the plan"
        ) as refused:
            await session.check(FULL, CATALOGUE)
    assert refused.match(reason)


# --- what a run refuses ---------------------------------------------------------


async def test_a_run_needs_the_id_of_its_plan() -> None:
    broker = LogicBroker()
    async with writer(broker) as session:
        for confirm in ("", TWO_MODULES.id, FULL.id.upper() + " "):
            with pytest.raises(PlanError, match=FULL.id):
                await session.apply(
                    FULL, CATALOGUE, confirm=confirm, save_backup=refuse
                )
    assert broker.published == []


async def test_a_run_refuses_a_module_of_another_kind() -> None:
    made = plan(add(on(BUTTON_4), send(9, PANEL)))
    broker = LogicBroker()
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="0xBEEF is of type 11"):
            await session.apply(made, CATALOGUE, confirm=made.id, save_backup=refuse)
    assert broker.published == []


async def test_a_run_refuses_an_installation_that_changed() -> None:
    broker = LogicBroker()
    broker.change(RELAY, conditions=b64(container(*RELAY_RULES[:2])))
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="0xC0DE changed since"):
            await session.apply(FULL, CATALOGUE, confirm=FULL.id, save_backup=refuse)
    assert broker.requests == reads(RELAY)


async def test_a_changed_plan_with_its_own_id_is_refused() -> None:
    """The bytes to write come from the change, whatever the plan says."""
    (module,) = FULL.modules
    after = replace(module.after, conditions=container(pressed(5, 0)))
    made = replace(FULL, modules=(replace(module, after=after),))
    broker = LogicBroker()
    with pytest.raises(PlanError, match="something else"):
        await write(broker, made)
    assert broker.written == []


async def test_the_backup_is_saved_before_the_first_write() -> None:
    broker = LogicBroker()
    saved: list[tuple[Backup, list[tuple[str, str]]]] = []
    await write(
        broker, FULL, save_backup=lambda b: saved.append((b, list(broker.requests)))
    )
    ((backup, requests),) = saved
    assert requests == reads(RELAY)
    assert backup.taken_at.tzinfo is not None
    ((facts, blobs),) = backup.modules
    assert facts.factory_mac == RELAY
    assert blobs.conditions == RELAY_CONDITIONS


async def test_a_rule_that_is_saved_during_the_backup_stops_the_run() -> None:
    broker = LogicBroker()
    theirs = b64(container(*RELAY_RULES, pressed(5, 0)))

    def save(backup: Backup) -> None:
        broker.change(RELAY, conditions=theirs)

    with pytest.raises(PlanError, match="module 0xC0DE changed since the plan"):
        await write(broker, FULL, save_backup=save)
    assert broker.requests == [*reads(RELAY), _ASK]
    assert broker.modules[RELAY]["conditions"] == theirs


@pytest.mark.parametrize("answers", [True, False])
async def test_a_module_that_cannot_be_read_after_the_backup_stops_the_run(
    answers: bool,
) -> None:
    broker = LogicBroker()

    def spoil(backup: Backup) -> None:
        if answers:
            del broker.modules[BLIND]["linkedConditions"]
        else:
            broker.mute.add(BLIND)

    raised = AmpioProtocolError if answers else AmpioTimeoutError
    with pytest.raises(raised, match="module 0xB11D"):
        await write(broker, TWO_MODULES, timeout=0.05, save_backup=spoil)
    assert broker.requests == [*reads(RELAY, BLIND), ask(RELAY), ask(BLIND)]


async def test_nothing_is_written_without_a_backup() -> None:
    broker = LogicBroker()

    def full_disk(backup: Backup) -> None:
        raise OSError("no space left")

    with pytest.raises(OSError, match="no space"):
        await write(broker, FULL, save_backup=full_disk)
    assert broker.requests == reads(RELAY)


# --- an open Designer page ------------------------------------------------------

_OPEN = "Designer is open. Close every Designer page and run the command again."


async def test_an_open_designer_page_stops_whatever_reads_for_a_write() -> None:
    broker = LogicBroker()
    broker.designer = 0
    reading: list[Callable[[LogicWriter], Awaitable[object]]] = [
        lambda session: session.snapshot(refresh=[RELAY]),
        lambda session: session.check(FULL, CATALOGUE),
        lambda session: session.apply(
            FULL, CATALOGUE, confirm=FULL.id, save_backup=refuse
        ),
    ]
    for read in reading:
        async with writer(broker) as session:
            with pytest.raises(PlanError) as refused:
                await read(session)
        assert str(refused.value) == _OPEN
    assert broker.operations == []


async def test_a_page_that_answers_for_one_of_two_modules_is_open() -> None:
    broker = LogicBroker()
    broker.on["scenes"] = lambda: broker.page(BLIND)
    async with writer(broker) as session:
        with pytest.raises(PlanError, match="Designer is open"):
            await session.check(TWO_MODULES, CATALOGUE)


@pytest.mark.parametrize(
    ("topic", "retain"),
    [
        (f"{_CONTROL}/config/save/device/{BLIND}/0", False),
        (f"{_CONTROL}/config/save/device/{RELAY}/0", True),
        (f"{_CONTROL}/config/save/device/C0DE/0", False),
        (f"{_CONTROL}/config/save/device", False),
        (f"{_CONTROL}/config/save/devices/{RELAY}/0", False),
    ],
)
async def test_a_save_of_something_else_is_no_answer_of_a_page(
    topic: str, retain: bool
) -> None:
    broker = LogicBroker()
    broker.on["scenes"] = lambda: broker.deliver(topic, "{}", retain=retain)
    async with writer(broker) as session:
        await session.check(FULL, CATALOGUE)
        assert not session.designer_open


async def test_a_save_before_the_module_answers_is_no_answer_of_a_page() -> None:
    broker = LogicBroker()
    broker.on["get_data"] = lambda: broker.page(RELAY)
    async with writer(broker) as session:
        broker.page(RELAY)
        await settle()
        await session.snapshot(refresh=[RELAY])
        assert not session.designer_open


async def test_a_page_that_opens_during_the_backup_stops_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_logic_writer, "_PAGE_TIME", _PAGE_TIME)
    broker = LogicBroker()

    def open_page(backup: Backup) -> None:
        broker.designer = 0.1

    with pytest.raises(PlanError) as refused:
        await write(broker, FULL, save_backup=open_page)
    assert str(refused.value) == _OPEN
    assert broker.requests == [*reads(RELAY), _ASK]


async def test_a_page_that_opens_after_the_first_write_does_not_stop_the_run() -> None:
    broker = LogicBroker()

    def open_page() -> None:
        broker.designer = 0

    broker.on[_NAMES] = open_page
    async with writer(broker) as session:
        result = await session.apply(
            FULL, CATALOGUE, confirm=FULL.id, save_backup=ignore
        )
        assert result == WriteResult({RELAY: "written"}, True, None)
        # The read of what the run left goes on too.
        await session.snapshot()
        assert session.designer_open


async def test_a_lost_connection_while_a_run_waits_for_a_page_writes_nothing() -> None:
    broker = LogicBroker()
    with pytest.raises(AmpioConnectionError, match="lost"):
        await write(
            broker,
            FULL,
            save_backup=lambda backup: _end_after_read_back(broker, GONE),
        )
    assert broker.operations == []


# --- what a run writes ----------------------------------------------------------


async def test_a_new_flag_goes_first_then_the_links_the_rules_and_the_names() -> None:
    broker = LogicBroker()
    result = await write(broker, FULL)
    assert result == WriteResult({RELAY: "written"}, True, None)
    assert broker.operations == [_NAMES, _LINKS, _RULES, "save"]
    (module,) = FULL.modules
    assert broker.written == [
        (RELAY, _NAMES, module.after.descriptions),
        (RELAY, _LINKS, module.after.links),
        (RELAY, _RULES, module.after.conditions + b"\xff"),
    ]
    assert broker.published_qos == [1] * len(broker.published)


@pytest.mark.parametrize("more", [(), (add(on(BUTTON_4), send(9, BLIND)),)])
async def test_a_module_gives_its_names_back_in_an_order_of_its_own(
    more: Sequence[dict[str, Any]],
) -> None:
    """Before #368, a module with names after those of its flags stopped the run."""
    taken = snapshot(relay_descriptions=NAMES)
    dusk = add(on({"flag": "dusk"}), toggle(OUTPUT_3))
    flags = [new_flag(), new_flag("Dusk", flag_id="dusk")]
    made = plan(ADD_NIGHT, dusk, *more, on_=taken, flags=flags)
    broker = LogicBroker(snapshot(relay_descriptions=NAMES))
    result = await write(broker, made)
    new = channel_name(FLAG_NAME, 1, "Night") + channel_name(FLAG_NAME, 2, "Dusk")
    assert broker.written[0] == (RELAY, _NAMES, NAMES + new)
    held = base64.b64decode(broker.modules[RELAY]["descriptions"])
    assert held == _DAY + new + NAMES.removeprefix(_DAY)
    assert result.failure is None
    assert set(result.modules.values()) == {"written"}


async def test_the_written_module_is_asked_itself_and_the_list_shows_the_other() -> (
    None
):
    broker = LogicBroker()
    result = await write(broker, TWO_MODULES)
    assert result == WriteResult({RELAY: "written", BLIND: "written"}, True, None)
    assert [topic for topic, _ in broker.requests[len(reads(RELAY, BLIND)) :]] == [
        "device_api/to/c0de/get_data",
        "device_api/to/b11d/get_data",
        f"device_api/to/c0de/{_RULES}",
        "device_api/to/c0de/get_data",
        DEVICE_API_LIST_REQUEST,
        f"device_api/to/b11d/{_RULES}",
        "device_api/to/b11d/get_data",
        DEVICE_API_LIST_REQUEST,
        f"{_CONTROL}/config",
        _SAVE,
    ]


async def test_a_name_row_is_saved_as_designer_saves_it() -> None:
    broker = LogicBroker()
    await write(broker, FULL)
    (name,) = FULL.names
    row = {"id": 4, "type": None, "value": name.after, "key": name.key}
    text = json.dumps({"List": [row | {"modifiedOrNew": 1}]}, separators=(",", ":"))
    assert broker.requests[-1] == (_SAVE, text)


async def test_a_field_that_does_not_change_is_not_written() -> None:
    broker = LogicBroker()
    assert (await write(broker, plan(DELETE_0))).failure is None
    assert broker.operations == [_RULES]


@pytest.mark.parametrize("then", [b"\xff", b""])
@pytest.mark.parametrize("now", [b"\xff", b""])
async def test_a_terminator_in_the_device_list_is_not_a_change(
    then: bytes, now: bytes
) -> None:
    """The list shows it from a write until the server reads the module again."""
    broker = LogicBroker()
    for mac in (RELAY, PANEL):
        rules = base64.b64decode(broker.device(mac)["conditions"])
        broker.device(mac)["conditions"] = b64(rules + now)
    taken = snapshot(relay_conditions=RELAY_CONDITIONS + then)
    rename = edit(ref(0), description="Porch")
    result = await write(broker, plan(rename, on_=taken))
    assert result == WriteResult({RELAY: "unchanged"}, True, None)
    assert broker.operations == ["save"]
    broker = LogicBroker()
    broker.device(RELAY)["conditions"] = b64(RELAY_CONDITIONS + now)
    result = await write(broker, plan(DELETE_0, on_=taken))
    assert result == WriteResult({RELAY: "written"}, True, None)


async def test_a_module_without_rules_gets_its_first_one() -> None:
    broker = LogicBroker(snapshot(relay_conditions=b""))
    made = plan(ADD_TOGGLE, on_=snapshot(relay_conditions=b""))
    assert (await write(broker, made)).modules == {RELAY: "written"}
    ((_, _, raw),) = broker.written
    assert raw == made.modules[0].after.conditions + b"\xff"


async def test_the_last_rule_leaves_the_terminator_alone() -> None:
    broker = LogicBroker()
    made = plan(DELETE_0, delete(ref(1)), DELETE_2)
    assert (await write(broker, made)).modules == {RELAY: "written"}
    assert broker.written == [(RELAY, _RULES, b"\xff")]


async def test_every_flag_is_named_before_a_rule_changes() -> None:
    broker = LogicBroker()
    made = plan(
        add(on({"flag": "here"}), toggle(OUTPUT_3)),
        add(on({"flag": "there"}), send(9, BLIND)),
        flags=[new_flag("Here", RELAY, "here"), new_flag("There", BLIND, "there")],
    )
    result = await write(broker, made)
    assert result.modules == {RELAY: "written", BLIND: "written"}
    assert [(mac, operation) for mac, operation, _ in broker.written] == [
        (RELAY, _NAMES),
        (BLIND, _NAMES),
        (RELAY, _RULES),
        (BLIND, _RULES),
    ]


async def test_a_restore_puts_the_modules_back() -> None:
    broker = LogicBroker()
    backups: list[Backup] = []
    made = plan(
        edit(ref(0), description="Porch"),
        DELETE_2,
        add(on({"flag": "night"}), toggle(OUTPUT_3)),
        add(on(BUTTON_4), send(9, BLIND)),
        flags=[new_flag()],
    )
    await write(broker, made, save_backup=backups.append)
    broker.published.clear()
    async with writer(broker) as session:
        live = replace(await session.snapshot(), bundle=made.bundle)
        back = make_restore_plan(
            live, CATALOGUE, dump_backup(backups[0]), now_ms=made.now_ms + 1
        )
        result = await session.apply(
            back, CATALOGUE, confirm=back.id, save_backup=ignore
        )
    assert result == WriteResult({RELAY: "written", BLIND: "written"}, True, None)
    assert broker.operations == [_NAMES, _RULES, _RULES, "save"]
    assert broker.modules[RELAY]["conditions"] == b64(RELAY_CONDITIONS)
    assert broker.modules[BLIND]["conditions"] == ""
    assert broker.data[0]["value"] == DATA_ROWS[0]["value"]


async def test_a_restore_saves_a_name_that_designer_moved_in_a_new_row() -> None:
    broker = LogicBroker()
    backups: list[Backup] = []
    made = plan(DELETE_0)
    await write(broker, made, save_backup=backups.append)
    old = dict(broker.data[1])
    broker.data[1]["key"] = "0|moved"
    async with writer(broker) as session:
        live = replace(await session.snapshot(), bundle=made.bundle)
        back = make_restore_plan(
            live, CATALOGUE, dump_backup(backups[0]), now_ms=made.now_ms
        )
        result = await session.apply(
            back, CATALOGUE, confirm=back.id, save_backup=ignore
        )
    assert result == WriteResult({RELAY: "written"}, True, None)
    assert (broker.data[1]["id"], broker.data[1]["key"]) == (2, "0|moved")
    added = broker.data[-1]
    assert (added["id"], added["key"], added["value"]) == (4, old["key"], old["value"])


async def test_a_module_of_a_restore_that_does_not_change_is_left_alone() -> None:
    broker = LogicBroker()
    backups: list[Backup] = []
    await write(broker, TWO_MODULES, save_backup=backups.append)
    # Somebody took the rule off the blinds since.
    broker.change(BLIND, conditions="")
    broker.published.clear()
    async with writer(broker) as session:
        live = replace(await session.snapshot(), bundle=TWO_MODULES.bundle)
        back = make_restore_plan(
            live, CATALOGUE, dump_backup(backups[0]), now_ms=TWO_MODULES.now_ms + 1
        )
        result = await session.apply(
            back, CATALOGUE, confirm=back.id, save_backup=ignore
        )
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert [mac for mac, _, _ in broker.written] == [RELAY]


# --- the statuses ---------------------------------------------------------------


async def test_a_status_before_the_publish_returns_counts() -> None:
    broker = LogicBroker()
    broker.ack_delay = 0.005
    assert (await write(broker, FULL)).failure is None


async def test_a_status_without_progress_before_it_counts() -> None:
    broker = LogicBroker()
    broker.answers = {_LINKS: [_DONE], _RULES: ['{"p": 100, "s": 2}']}
    assert (await write(broker, FULL)).failure is None


async def test_the_part_of_the_status_topic_after_the_operation_is_ignored() -> None:
    broker = LogicBroker()
    broker.silent.add(_RULES)
    for topic in (f"{_RULES}", f"{_RULES}/1/2"):
        broker.on[_RULES] = lambda topic=topic: broker.deliver(  # type: ignore[misc]
            f"device_api/from/C0DE/status/{topic}", _DONE
        )
        broker.change(RELAY, conditions=b64(RELAY_CONDITIONS))
        assert (await write(broker, plan(DELETE_0))).failure is None


async def test_every_answer_can_come_twice() -> None:
    once, twice = LogicBroker(), LogicBroker()
    twice.twice = True
    assert await write(once, FULL) == await write(twice, FULL)
    assert once.log == twice.log


_ERROR = '{"p":100,"s":-1}'
_DEEP = "[" * 100_000  # JSON that nests too deep to read


@pytest.mark.parametrize(
    "foreign",
    [
        {"mac": RELAY, "operation": _RULES, "retain": True},
        {"mac": BLIND, "operation": _RULES},
        {"mac": RELAY, "operation": _LINKS},
        {"mac": RELAY, "operation": "params_wr"},
    ],
)
async def test_a_status_of_something_else_does_not_count(foreign: Any) -> None:
    failed = LogicBroker()
    failed.on[_RULES] = lambda: failed.status(payload=_ERROR, **foreign)
    assert (await write(failed, plan(DELETE_0))).failure is None
    passed = LogicBroker()
    passed.silent.add(_RULES)
    passed.on[_RULES] = lambda: passed.status(payload=_DONE, **foreign)
    result = await write(passed, plan(DELETE_0), timeout=0.1)
    assert result.failure is not None
    assert "no answer" in result.failure


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "done",
        "[]",
        "100",
        "{}",
        '{"p": 100}',
        '{"s": 0}',
        '{"p": 100, "s": null}',
        '{"p": true, "s": 0}',
        '{"p": "100", "s": "0"}',
        _DEEP,
    ],
)
async def test_a_status_that_cannot_be_read_is_ignored(payload: str) -> None:
    broker = LogicBroker()
    broker.answers[_RULES] = [payload, _DONE]
    assert (await write(broker, plan(DELETE_0))).failure is None
    broker = LogicBroker()
    broker.answers[_RULES] = [payload]
    result = await write(broker, plan(DELETE_0), timeout=0.1)
    assert result.failure is not None
    assert result.modules == {RELAY: "written"}


async def test_a_status_before_its_write_does_not_count() -> None:
    broker = LogicBroker()
    broker.silent.add(_RULES)
    broker.on["get_data"] = lambda: broker.status(_RULES)
    result = await write(broker, plan(DELETE_0), timeout=0.1)
    assert result.failure is not None
    assert "no answer" in result.failure


async def test_a_status_after_its_timeout_does_not_count() -> None:
    broker = LogicBroker()
    broker.silent.add(_RULES)

    def answer_late() -> None:
        broker.on["get_data"] = lambda: broker.status(_RULES)

    broker.on[_RULES] = answer_late
    result = await write(broker, plan(DELETE_0), timeout=0.1)
    assert result.modules == {RELAY: "written"}
    assert result.failure is not None
    assert "no answer" in result.failure


async def test_each_progress_message_restarts_the_wait() -> None:
    broker = LogicBroker()
    broker.silent.add(_RULES)
    loop = asyncio.get_running_loop()

    def slow() -> None:
        for step, payload in enumerate([_PROGRESS] * 4 + [_DONE]):
            loop.call_later(0.1 * step, broker.status, _RULES, payload)

    broker.on[_RULES] = slow
    assert (await write(broker, plan(DELETE_0), timeout=0.3)).failure is None


async def test_a_stall_of_the_machine_does_not_end_a_wait() -> None:
    broker = LogicBroker()
    broker.on[_RULES] = lambda: time.sleep(0.02)
    assert (await write(broker, plan(DELETE_0), timeout=0.01)).failure is None


# --- the read of a module -------------------------------------------------------


def _after_the_rules(broker: LogicBroker, then: Callable[[], None]) -> None:
    """Let ``then`` answer the reads of a module once the rules are written."""

    def replace_answers() -> None:
        broker.silent.add("get_data")
        broker.on["get_data"] = then

    broker.on[_RULES] = replace_answers


@pytest.mark.parametrize("sender", ["C0DE", "c0de", "0000C0DE"])
async def test_the_answer_of_a_module_has_its_mac_as_a_number(sender: str) -> None:
    broker = LogicBroker()

    def answer() -> None:
        text = json.dumps(broker.modules[RELAY])
        broker.deliver(f"device_api/from/{sender}/info", text)

    _after_the_rules(broker, answer)
    assert (await write(broker, FULL)).failure is None


@pytest.mark.parametrize(
    ("topic", "retain"),
    [
        ("device_api/from/C0DE/info", True),
        ("device_api/from/B11D/info", False),
        ("device_api/from/C0DE/version", False),
        ("device_api/from/C0DE/info/0", False),
        ("device_api/from/relay/info", False),
    ],
)
async def test_an_answer_of_something_else_is_not_that_of_the_module(
    topic: str, retain: bool
) -> None:
    broker = LogicBroker()

    def answer() -> None:
        broker.deliver(topic, json.dumps(broker.modules[RELAY]), retain=retain)

    _after_the_rules(broker, answer)
    result = await write(broker, FULL, timeout=0.05)
    assert result.modules == {RELAY: "unknown"}
    assert result.failure == "the read of module 0xC0DE got no answer within 0.05 s"


_ENTRY = snapshot().device_list["devices"][0]
_UNREADABLE = {
    "empty": "",
    "no JSON": "conditions",
    "a list": "[]",
    "a number": "7",
    "no fields": "{}",
    "too deep": _DEEP,
    "too many digits": '{"macProd": ' + "1" * 5000 + "}",
    "no base64": json.dumps({**_ENTRY, "conditions": "rules"}),
    **{
        f"no {field}": json.dumps({k: v for k, v in _ENTRY.items() if k != field})
        for field in _FIELDS.values()
    },
    **{
        f"null {field}": json.dumps({**_ENTRY, field: None})
        for field in _FIELDS.values()
    },
}


@pytest.mark.parametrize("payload", _UNREADABLE.values(), ids=_UNREADABLE)
async def test_an_answer_that_cannot_be_read_leaves_the_module_unknown(
    payload: str,
) -> None:
    broker = LogicBroker()
    _after_the_rules(
        broker, lambda: broker.deliver("device_api/from/C0DE/info", payload)
    )
    result = await write(broker, FULL)
    assert result.modules == {RELAY: "unknown"}
    assert result.failure is not None
    assert result.failure.endswith("module 0xC0DE cannot be read")
    assert broker.requests[-2:] == [_ASK, _ASK]


# --- a run that stops -----------------------------------------------------------


def _error_not_stored(broker: LogicBroker) -> None:
    broker.refusing.add(_RULES)
    broker.answers[_RULES] = [_PROGRESS, '{"p":100,"s":-3}']


def _early_error(broker: LogicBroker) -> None:
    broker.refusing.add(_RULES)
    broker.answers[_RULES] = ['{"p":0,"s":-3}', _DONE]


def _error_on_links(broker: LogicBroker) -> None:
    broker.refusing.add(_LINKS)
    broker.answers[_LINKS] = [_ERROR]


def _error_on_flag(broker: LogicBroker) -> None:
    broker.refusing.add(_NAMES)
    broker.answers[_NAMES] = [_ERROR]


def _silent_not_stored(broker: LogicBroker) -> None:
    broker.refusing.add(_RULES)
    broker.silent.add(_RULES)


def _silent_but_stored(broker: LogicBroker) -> None:
    broker.silent.add(_RULES)


def _only_progress(broker: LogicBroker) -> None:
    broker.answers[_RULES] = [_PROGRESS]


def _good_status_not_stored(broker: LogicBroker) -> None:
    broker.refusing.add(_RULES)


def _good_status_not_stored_then_mute(broker: LogicBroker) -> None:
    broker.refusing.add(_RULES)
    broker.on[_RULES] = lambda: broker.acked.update(
        {"get_data": lambda: broker.mute.add(RELAY)}
    )


def _good_status_flag_not_stored(broker: LogicBroker) -> None:
    broker.refusing.add(_NAMES)


def _good_status_links_not_stored(broker: LogicBroker) -> None:
    broker.refusing.add(_LINKS)


def _lost_after_links(broker: LogicBroker) -> None:
    broker.silent.add(_RULES)
    broker.on[_RULES] = lambda: broker.drop(GONE)


def _lost_in_read_back_of_links(broker: LogicBroker) -> None:
    def lose() -> None:
        broker.silent.add("get_data")
        broker.on["get_data"] = lambda: broker.drop(GONE)

    broker.on[_LINKS] = lose


def _no_answer_after_links(broker: LogicBroker) -> None:
    broker.on[_LINKS] = lambda: broker.mute.add(RELAY)


def _bad_answer_after_rules(broker: LogicBroker) -> None:
    broker.on[_RULES] = lambda: broker.modules[RELAY].update(linkedConditions=7)


_NO_FLAG = r"holds other channel names \(flag slot 1: missing\)"
_ALL = [_NAMES, _LINKS, _RULES]
_TWO = [_NAMES, _LINKS]
_NO_ANSWER = r"got no answer within 0.1 s"
_LOST = "the connection is lost"
# What the reason ends with when the module can still take the write.
_CAN_FINISH = r"\. Module 0xC0DE can still finish its last write, .*"


@pytest.mark.parametrize(
    ("break_it", "state", "failure", "written", "asked"),
    [
        (_error_not_stored, "different", "error -3", _ALL, 1),
        (_early_error, "different", "error -3", _ALL, 1),
        (_error_on_links, "different", "error -1", _TWO, 1),
        (_error_on_flag, "unchanged", "error -1", [_NAMES], 1),
        (_silent_not_stored, "unknown", _NO_ANSWER + _CAN_FINISH, _ALL, 1),
        (_silent_but_stored, "written", _NO_ANSWER, _ALL, 1),
        (_only_progress, "written", _NO_ANSWER, _ALL, 1),
        (_good_status_not_stored, "different", "holds other rules", _ALL, 2),
        (_good_status_not_stored_then_mute, "unknown", "holds other rules", _ALL, 2),
        (_good_status_flag_not_stored, "unchanged", _NO_FLAG, [_NAMES], 2),
        (_good_status_links_not_stored, "different", "holds other links", _TWO, 2),
        (_lost_after_links, "unknown", _LOST + _CAN_FINISH, _ALL, 0),
        (_lost_in_read_back_of_links, "unknown", _LOST, _TWO, 1),
        (_no_answer_after_links, "unknown", _NO_ANSWER, _TWO, 2),
        (_bad_answer_after_rules, "unknown", "cannot be read", _ALL, 2),
    ],
)
async def test_a_failure_stops_the_run(
    break_it: Callable[[LogicBroker], None],
    state: str,
    failure: str,
    written: Sequence[str],
    asked: int,
) -> None:
    broker = LogicBroker()
    break_it(broker)
    result = await write(broker, FULL, timeout=0.1)
    assert result.modules == {RELAY: state}
    assert result.names_saved is False
    assert result.failure is not None
    assert re.search(f"{failure}$", result.failure)
    assert broker.operations == written
    # After the last write come its read-back, if it got a good status, and the
    # one read of a run that stops, if there is a connection. The device list has
    # no other module of the plan to show.
    last = max(i for i, (topic, _) in enumerate(broker.requests) if "_wr" in topic)
    assert broker.requests[last + 1 :] == [_ASK] * asked


async def test_rules_that_only_the_device_list_shows_are_not_written() -> None:
    """The module says that the write went well, and it holds its old rules."""
    broker = LogicBroker()
    broker.refusing.add(_RULES)
    shown: list[str] = []
    broker.on["get_data"] = lambda: shown.append(broker.device(RELAY)["conditions"])
    made = plan(DELETE_0)
    result = await write(broker, made)
    assert result.modules == {RELAY: "unchanged"}
    assert result.failure is not None
    assert "holds other rules" in result.failure
    # The list showed the new rules when the module was asked after the write.
    assert shown[2] == b64(made.modules[0].after.conditions + b"\xff")


@pytest.mark.parametrize("answers", [True, False])
async def test_a_stop_asks_every_module(answers: bool) -> None:
    broker = LogicBroker()

    def fail() -> None:
        broker.refusing.add(_RULES)
        broker.answers[_RULES] = [_ERROR]
        if not answers:
            broker.mute.add(BLIND)

    _on_second_rules(broker, fail)
    result = await write(broker, TWO_MODULES, timeout=0.05)
    state = "unchanged" if answers else "unknown"
    assert result.modules == {RELAY: "written", BLIND: state}
    assert broker.requests[-3:] == [
        (f"device_api/to/b11d/{_RULES}", broker.requests[-3][1]),
        _ASK,
        ask(BLIND),
    ]


async def test_what_only_the_device_list_shows_after_a_stop_is_no_state() -> None:
    """Another client saves other rules to the first module, which refuses them."""
    broker = LogicBroker()

    def fail() -> None:
        broker.device(RELAY)["conditions"] = b64(container(pressed(5, 0)))
        broker.refusing.add(_RULES)
        broker.answers[_RULES] = [_ERROR]

    _on_second_rules(broker, fail)
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}


async def test_a_module_that_was_read_back_stays_written_without_an_answer() -> None:
    broker = LogicBroker()

    def fail() -> None:
        broker.mute.add(RELAY)
        broker.answers[_RULES] = [_ERROR]

    _on_second_rules(broker, fail)
    result = await write(broker, TWO_MODULES, timeout=0.05)
    assert result.modules == {RELAY: "written", BLIND: "written"}


async def test_a_module_that_is_read_back_stays_written_without_a_device_list() -> None:
    broker = LogicBroker()
    broker.on[_RULES] = lambda: broker.silent.add("list")
    result = await write(broker, TWO_MODULES, timeout=0.05)
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert result.failure is not None
    assert result.failure.startswith("the request for the device list got no answer")
    assert broker.requests[-4:] == [_ASK, _LIST, _ASK, ask(BLIND)]


async def test_a_module_that_leaves_the_device_list_stops_the_run() -> None:
    broker = LogicBroker()
    broker.on[_RULES] = lambda: broker.devices.remove(broker.device(BLIND))
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert result.failure == (
        "after the write of the rules of module 0xC0DE, the device list shows no data "
        "for module 0xB11D"
    )


async def test_a_module_that_only_the_device_list_shows_changed_is_asked_itself() -> (
    None
):
    broker = LogicBroker()
    theirs = b64(container(pressed(5, 0)))
    broker.on[_RULES] = lambda: broker.device(BLIND).update(conditions=theirs)
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert result.failure == (
        "after the write of the rules of module 0xC0DE, the device list shows other "
        "rules for module 0xB11D"
    )
    assert broker.requests[-3:] == [_LIST, _ASK, ask(BLIND)]


@pytest.mark.parametrize("written", [False, True])
async def test_a_module_that_changed_during_the_run_and_is_silent_is_unknown(
    written: bool,
) -> None:
    """Another client saves rules to a module. Only the device list shows it."""
    broker = LogicBroker()
    first, second = (BLIND, RELAY) if written else (RELAY, BLIND)

    def save() -> None:
        broker.change(second, conditions=b64(container(pressed(5, 0))))
        broker.mute.add(second)

    if written:
        _on_second_rules(broker, lambda: broker.on.update({"list": save}))
    else:
        broker.on[_RULES] = save
    result = await write(broker, TWO_MODULES, timeout=0.05)
    assert result.failure is not None
    assert result.failure.endswith(f"other rules for module 0x{second:X}")
    assert result.modules == {first: "written", second: "unknown"}


async def test_each_module_that_the_list_shows_changed_and_is_silent_is_unknown() -> (
    None
):
    made = plan(
        EDIT_1,
        add(on(BUTTON_4), send(9, BLIND)),
        add(on(BUTTON_4), send(9, LIGHTS)),
        on_=with_device(LIGHTS_ROW, typ=4, pcb=9),
    )
    broker = LogicBroker(with_device(LIGHTS_ROW, typ=4, pcb=9))

    def save() -> None:
        for mac in (BLIND, LIGHTS):
            broker.change(mac, conditions=b64(container(pressed(5, 0))))
            broker.mute.add(mac)

    broker.on[_RULES] = save
    result = await write(broker, made, timeout=0.05)
    assert result.modules == {RELAY: "written", BLIND: "unknown", LIGHTS: "unknown"}


@pytest.mark.parametrize("cancel", [True, False])
async def test_a_module_that_is_still_storing_a_write_is_unknown(cancel: bool) -> None:
    broker = LogicBroker()
    broker.refusing.add(_RULES)
    broker.silent.add(_RULES)

    def start() -> None:
        broker.status(_RULES, _PROGRESS)
        if cancel:
            task.cancel()

    broker.on[_RULES] = start
    made = plan(DELETE_0)
    task = asyncio.create_task(write(broker, made, timeout=0.1))
    result = await task
    assert broker.requests[-1] == _ASK
    # The module takes the rules only now.
    assert broker.modules[RELAY]["conditions"] == b64(RELAY_CONDITIONS)
    broker.store(*broker.written[-1])
    assert broker.modules[RELAY]["conditions"] == b64(made.modules[0].after.conditions)
    assert result.modules == {RELAY: "unknown"}
    assert result.failure is not None
    assert re.search(_CAN_FINISH, result.failure)


async def test_a_publish_that_fails_stops_the_run() -> None:
    broker = LogicBroker()
    broker.on[_LINKS] = lambda: broker.publish_errors.extend([None, GONE])
    result = await write(broker, FULL)
    # The error does not tell whether the message went out.
    assert result.modules == {RELAY: "unknown"}
    assert result.failure is not None
    assert re.match("the write of the rules of module 0xC0DE: gone", result.failure)
    assert broker.requests[-1] == _ASK


async def test_an_unexpected_error_in_a_write_stops_the_run(
    caplog: pytest.LogCaptureFixture,
) -> None:
    broker = LogicBroker()

    def fail() -> None:
        raise ValueError("boom")

    broker.on[_RULES] = fail
    result = await write(broker, FULL)
    assert result.modules == {RELAY: "unknown"}
    assert result.names_saved is False
    assert result.failure is not None
    assert "unexpected ValueError" in result.failure
    assert broker.requests[-1] == _ASK
    assert "ValueError: boom" in caplog.text


async def test_rules_that_end_in_the_terminator_byte_are_compared_whole() -> None:
    """The last byte of this rule is 0xFF, and it is a part of the rule."""
    last = pressed(4, 3)
    last = replace(last, action_data=bytes([2, 0xFF]))
    taken = relay(RELAY_RULES[0], last)
    made = plan(DELETE_0, on_=taken)
    assert made.modules[0].after.conditions[-1] == 0xFF
    broker = LogicBroker(relay(RELAY_RULES[0], last))
    assert (await write(broker, made)).modules == {RELAY: "written"}
    broker = LogicBroker(relay(RELAY_RULES[0], last))
    cut = b64(made.modules[0].after.conditions[:-1])
    broker.refusing.add(_RULES)
    broker.on[_RULES] = lambda: broker.change(RELAY, conditions=cut)
    result = await write(broker, made)
    assert result.modules == {RELAY: "different"}
    assert result.failure is not None


async def test_a_terminator_in_the_read_back_is_ignored() -> None:
    broker = LogicBroker()
    (module,) = plan(DELETE_0).modules
    stored = b64(module.after.conditions + b"\xff")
    broker.refusing.add(_RULES)
    broker.on[_RULES] = lambda: broker.change(RELAY, conditions=stored)
    result = await write(broker, plan(DELETE_0))
    assert result == WriteResult({RELAY: "written"}, True, None)


def _on_second_rules(broker: LogicBroker, then: Callable[[], None]) -> None:
    """Run ``then`` when the rules of the second module are written."""

    def first() -> None:
        broker.on[_RULES] = then

    broker.on[_RULES] = first


async def test_a_stop_at_the_second_module_reports_both() -> None:
    broker = LogicBroker()

    def fail() -> None:
        broker.refusing.add(_RULES)
        broker.answers[_RULES] = [_ERROR]

    _on_second_rules(broker, fail)
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert result.failure is not None
    assert "0xB11D" in result.failure
    assert "save" not in broker.operations


async def test_a_lost_session_leaves_only_the_open_write_unknown() -> None:
    broker = LogicBroker()

    def lose() -> None:
        broker.silent.add(_RULES)
        broker.drop(GONE)

    _on_second_rules(broker, lose)
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "unknown"}
    broker = LogicBroker()
    broker.on[_RULES] = lose
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "unknown", BLIND: "unchanged"}


def _end_after_read_back(broker: LogicBroker, error: Exception) -> None:
    """End the connection right after the relay answers the next read."""

    def reply() -> None:
        broker.read(RELAY)
        broker.drop(error)

    broker.silent.add("get_data")
    broker.on["get_data"] = reply


@pytest.mark.parametrize("error", [GONE, ValueError("boom")])
async def test_nothing_is_written_once_the_connection_ends(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    broker = LogicBroker()
    broker.on[_LINKS] = lambda: _end_after_read_back(broker, error)
    result = await write(broker, FULL, timeout=0.1)
    assert broker.operations == [_NAMES, _LINKS]
    assert result.failure is not None
    assert result.failure.endswith("the rules of module 0xC0DE: the connection is lost")
    assert ("ValueError: boom" in caplog.text) == (error is not GONE)


async def test_a_module_that_the_run_did_not_reach_is_unchanged() -> None:
    broker = LogicBroker()
    broker.on[_RULES] = lambda: _end_after_read_back(broker, GONE)
    result = await write(broker, TWO_MODULES)
    assert [mac for mac, _, _ in broker.written] == [RELAY]
    assert result.modules == {RELAY: "written", BLIND: "unchanged"}
    assert result.failure is not None


async def test_a_module_that_somebody_changed_since_is_not_written() -> None:
    broker = LogicBroker()
    theirs = b64(container(pressed(5, 0)))
    broker.on[_RULES] = lambda: broker.change(BLIND, conditions=theirs)
    result = await write(broker, TWO_MODULES)
    assert result.modules == {RELAY: "written", BLIND: "different"}
    assert result.failure is not None
    assert "0xB11D" in result.failure
    assert [mac for mac, _, _ in broker.written] == [RELAY]


# --- a run that is canceled -----------------------------------------------------


async def canceled(
    broker: LogicBroker, made: Plan, at: str, *, timeout: float = 1.0
) -> WriteResult:
    """The result of a run that is canceled at the request ``at``."""
    then = broker.on.get(at, lambda: None)

    def cancel() -> None:
        then()
        task.cancel()

    broker.on[at] = cancel
    task = asyncio.create_task(write(broker, made, timeout=timeout))
    result = await task
    assert task.cancelling() == 0
    return result


async def test_a_run_that_is_canceled_in_a_write_reports_the_modules() -> None:
    broker = LogicBroker()
    result = await canceled(broker, FULL, _LINKS)
    # The links are there, but their status was not read any more.
    assert result.modules == {RELAY: "unknown"}
    assert result.names_saved is False
    assert result.failure is not None
    assert "canceled" in result.failure
    assert broker.operations == [_NAMES, _LINKS]
    assert broker.requests[-1] == _ASK


async def test_a_canceled_run_without_a_session_leaves_the_module_unknown() -> None:
    broker = LogicBroker()
    broker.silent.add(_RULES)
    broker.on[_RULES] = lambda: broker.drop(GONE)
    result = await canceled(broker, FULL, _RULES)
    assert result.modules == {RELAY: "unknown"}
    assert result.failure is not None
    assert broker.requests[-1][0].endswith(_RULES)


async def test_a_cancellation_while_a_read_back_is_decoded_stops_the_next_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = LogicBroker()
    decode = _protocol.decode_envelope

    def cancel_once(payload: str, surface: str) -> dict[str, Any]:
        if broker.operations == [_NAMES, _LINKS]:
            monkeypatch.undo()
            task.cancel()
        return decode(payload, surface)

    monkeypatch.setattr(_protocol, "decode_envelope", cancel_once)
    task = asyncio.create_task(write(broker, FULL))
    result = await task
    assert broker.operations == [_NAMES, _LINKS]
    assert broker.requests[-1] == _ASK
    assert result == WriteResult({RELAY: "different"}, False, "the run was canceled")


@pytest.mark.parametrize(
    ("write_before", "read", "operations", "result"),
    [
        (
            _LINKS,
            "get_data",
            [_NAMES, _LINKS],
            WriteResult({RELAY: "different"}, False, "the run was canceled"),
        ),
        (
            _RULES,
            "data",
            [_NAMES, _LINKS, _RULES],
            WriteResult({RELAY: "written"}, False, None, "the run was canceled"),
        ),
    ],
)
async def test_a_cancellation_stops_the_next_write_when_nothing_waits(
    write_before: str, read: str, operations: list[str], result: WriteResult
) -> None:
    """The reply is there before the publish of the read returns, so the run goes on
    to the next write without a wait."""
    broker = LogicBroker()
    broker.ack_delay = 0.001

    def cancel() -> None:
        broker.acked.clear()
        task.cancel()

    broker.on[write_before] = lambda: broker.acked.update({read: cancel})
    task = asyncio.create_task(write(broker, FULL))
    assert await task == result
    assert broker.operations == operations


async def test_a_second_cancellation_ends_the_last_read() -> None:
    broker = LogicBroker()

    def cancel_again() -> None:
        asyncio.get_running_loop().call_soon(task.cancel)

    def stop_answering() -> None:
        broker.silent |= {_RULES, "get_data"}
        broker.on["get_data"] = cancel_again
        task.cancel()

    broker.on[_RULES] = stop_answering
    task = asyncio.create_task(write(broker, FULL, timeout=30.0))
    result = await task
    assert asyncio.get_running_loop().time() < 30.0
    assert result.modules == {RELAY: "unknown"}


async def test_a_run_that_is_canceled_before_it_writes_is_canceled() -> None:
    broker = LogicBroker()

    def cancel() -> None:
        task.cancel()

    broker.on["scenes"] = cancel
    task = asyncio.create_task(write(broker, FULL))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert broker.written == []


async def test_a_cancellation_during_the_backup_writes_nothing() -> None:
    broker = LogicBroker()

    def cancel(backup: Backup) -> None:
        task.cancel()

    task = asyncio.create_task(write(broker, FULL, save_backup=cancel))
    with pytest.raises(asyncio.CancelledError):
        await task
    assert broker.written == []


async def test_a_cancellation_during_the_read_after_the_backup_is_a_cancellation() -> (
    None
):
    broker = LogicBroker()
    broker.ack_delay = 0.001

    def cancel() -> None:
        task.cancel()

    task = asyncio.create_task(
        write(
            broker,
            FULL,
            save_backup=lambda backup: broker.acked.update({"get_data": cancel}),
        )
    )
    with pytest.raises(asyncio.CancelledError):
        await task
    assert broker.requests == [*reads(RELAY), _ASK]


async def test_a_run_that_is_canceled_in_the_name_save_wrote_its_modules() -> None:
    broker = LogicBroker()
    broker.silent.add("save")
    result = await canceled(broker, FULL, "save")
    canceled_save = WriteResult({RELAY: "written"}, False, None, "the run was canceled")
    assert result == canceled_save


# --- the names ------------------------------------------------------------------


def _saved_rows(broker: LogicBroker) -> list[tuple[int, str]]:
    topic, text = broker.requests[-1]
    assert topic == _SAVE
    return [(row["id"], row["key"]) for row in json.loads(text)["List"]]


async def test_the_ids_of_the_name_rows_are_read_again_before_the_save() -> None:
    made = plan(
        edit(ref(0), description="Porch"),
        ADD_TOGGLE,
        add(on(BUTTON_4), toggle(OUTPUT_3), "Named", link=linked(OUTPUT_3)),
    )
    old = stored_key(RELAY_RULES[0])
    new = [name.key for name in made.names if name.id is None]
    assert len(new) == 2

    def move() -> None:
        broker.data[0]["id"] = 30
        broker.data.append(data_row(41, "conditionGroup_9", description="Attic"))

    broker = LogicBroker()
    broker.on[_RULES] = move
    assert (await write(broker, made)).names_saved
    assert sorted(_saved_rows(broker)) == sorted(
        [(30, old), (42, new[0]), (43, new[1])]
    )


async def test_a_new_name_row_that_exists_by_now_is_that_row() -> None:
    (name,) = FULL.names
    broker = LogicBroker()
    theirs = data_row(77, name.key, description="Theirs")
    broker.on[_RULES] = lambda: broker.data.append(theirs)
    assert (await write(broker, FULL)).names_saved
    assert _saved_rows(broker) == [(77, name.key)]


async def test_the_first_row_of_an_empty_table_gets_the_id_1() -> None:
    broker = LogicBroker(snapshot(data=()))
    assert (await write(broker, plan(ADD_TOGGLE, on_=snapshot(data=())))).names_saved
    assert [row_id for row_id, _ in _saved_rows(broker)] == [1]


async def test_a_name_alone_writes_no_module() -> None:
    broker = LogicBroker()
    assert await write(broker, RENAME) == WriteResult({RELAY: "unchanged"}, True, None)
    assert broker.operations == ["save"]
    assert _saved_rows(broker) == [(1, stored_key(RELAY_RULES[0]))]


def _save_error(broker: LogicBroker) -> None:
    broker.silent.add("save")
    broker.on["save"] = lambda: broker.deliver(_SAVED, "1")


def _save_garbage(broker: LogicBroker) -> None:
    broker.silent.add("save")
    broker.on["save"] = lambda: broker.deliver(_SAVED, b"\xff{")


def _save_silent(broker: LogicBroker) -> None:
    broker.silent.add("save")


def _save_retained(broker: LogicBroker) -> None:
    broker.silent.add("save")
    broker.on["save"] = lambda: broker.deliver(_SAVED, "0", retain=True)


def _save_lost(broker: LogicBroker) -> None:
    broker.silent.add("save")
    broker.on["save"] = lambda: broker.drop(GONE)


def _table_reply(broker: LogicBroker, reply: str) -> None:
    def break_table() -> None:
        broker.silent.add("data")
        broker.on["data"] = lambda: broker.deliver(f"{_REPLIES}/config/data", reply)

    broker.on[_RULES] = break_table


def _table_garbage(broker: LogicBroker) -> None:
    _table_reply(broker, "{}")


def _table_deep(broker: LogicBroker) -> None:
    _table_reply(broker, _DEEP)


_NO_SAVE = "the save of the rule names got no answer within 0.1 s"
_REFUSED_SAVE = "the server refused the save"


@pytest.mark.parametrize(
    ("break_it", "reason"),
    [
        (_save_error, _REFUSED_SAVE),
        (_save_garbage, _REFUSED_SAVE),
        (_save_silent, _NO_SAVE),
        (_save_retained, _NO_SAVE),
        (_save_lost, "the save of the rule names: the connection is lost"),
        (_table_garbage, "carries no `List` array"),
        (_table_deep, "is not JSON"),
    ],
)
async def test_a_failed_name_save_is_no_failure_of_the_run(
    break_it: Callable[[LogicBroker], None],
    reason: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, "ampio_mqtt")
    broker = LogicBroker()
    break_it(broker)
    result = await write(broker, FULL, timeout=0.1)
    assert (result.modules, result.names_saved) == ({RELAY: "written"}, False)
    assert result.failure is None
    assert result.names_failure is not None
    assert reason in result.names_failure
    # The result carries the reason, so the log has none.
    assert caplog.records == []


async def test_an_unexpected_error_in_the_name_save_keeps_the_result(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, "ampio_mqtt")
    broker = LogicBroker()
    # More digits than Python reads as one number.
    odd = data_row(9, "conditionGroup_" + "1" * 5000)
    broker.on[_RULES] = lambda: broker.data.append(odd)
    result = await write(broker, FULL)
    reason = "unexpected ValueError, see the log"
    assert result == WriteResult({RELAY: "written"}, False, None, reason)
    assert "Traceback" in caplog.text


async def test_a_row_without_a_readable_id_does_not_stop_the_name_save() -> None:
    broker = LogicBroker()
    rest = [{"key": "a"}, {"id": None}, {"id": "50"}, {"id": True}, {}]
    broker.on[_RULES] = lambda: broker.data.extend(rest)
    assert (await write(broker, FULL)).names_saved
    assert [row_id for row_id, _ in _saved_rows(broker)] == [4]


async def test_a_stopped_run_without_names_has_none_to_save() -> None:
    broker = LogicBroker()
    broker.answers[_RULES] = [_ERROR]
    result = await write(broker, plan(DELETE_0))
    assert (result.modules, result.names_saved) == ({RELAY: "written"}, True)
    assert result.names_failure is None
    assert result.failure is not None
