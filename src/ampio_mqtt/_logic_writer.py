"""The session that writes a logic plan to the modules.

The one part of the library that changes the rules of a module. It uses a
connection of its own, because a write needs a quiet one: the clients refresh and
reconnect by themselves.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
import uuid
from collections.abc import (
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, Self, cast

import aiomqtt

# The package object itself, read for its version at call time.
import ampio_mqtt

from . import _connection, _protocol
from ._protocol import ENDPOINT_BY_NAME, request_topic, response_topic
from ._store import AdminStore
from .errors import (
    AmpioAuthError,
    AmpioConnectionError,
    AmpioError,
    AmpioProtocolError,
    AmpioTimeoutError,
)
from .logic import (
    Backup,
    Catalogue,
    LogicSnapshot,
    Plan,
    PlanError,
    SnapshotObject,
    make_backup,
    rebuild,
)
from .logic._catalogue import is_kind
from .logic._checks import listed
from .logic._codec import without_terminator
from .logic._data import read_data
from .logic._flags import name_differences
from .logic._graph_conditions import written_mac
from .logic._graph_modules import base64_bytes, undecoded_rules
from .logic._plan_file import Blobs, ModuleWrite, NameRow, base64_text
from .models import AccessTier

if TYPE_CHECKING:
    from paho.mqtt.reasoncodes import ReasonCode

_LOGGER = logging.getLogger(__name__)

_USER = AccessTier.ADMIN.value
_TABLES = tuple(
    ENDPOINT_BY_NAME[name]
    for name in (
        "config_data",
        "flag_conditions",
        "config_scenes",
        "params_devices",
        "data_devices",
    )
)
_TOPICS = (
    *(response_topic(table, _USER) for table in _TABLES),
    _protocol.DEVICE_API_LIST_TOPIC,
    _protocol.MODULE_DATA_WILDCARD,
    _protocol.WRITE_STATUS_WILDCARD,
    _protocol.data_saved_topic(_USER),
    _protocol.DEVICE_SAVE_WILDCARD,
)
# The names of the fields of `Blobs` in the entry of a module, in their order.
_ENTRY_FIELDS = ("conditions", "linkedConditions", "descriptions")
# Each field of `Blobs` with the operation that writes it, and what a message
# calls it.
_FIELDS = {
    "descriptions": (_protocol.WRITE_DESCRIPTIONS, "channel names"),
    "links": (_protocol.WRITE_LINKS, "links"),
    "conditions": (_protocol.WRITE_CONDITIONS, "rules"),
}
_TERMINATOR = b"\xff"
# The seconds before the first write in which a Designer page can answer the last
# read. A page on the local network needs some milliseconds, and the rest is for a
# page that connects through the cloud.
_PAGE_TIME = 0.5

# What a module holds after a run. ``unchanged`` is what it held before, also when
# the plan changes nothing on it, and ``written`` is what the plan asks for.
# ``different`` is neither. ``unknown`` is a module that gave no answer that can be
# read after its last write, or that did not say how this write ended. The second
# one can still finish the write, so what it holds can change after the run.
type ModuleState = Literal["unchanged", "written", "different", "unknown"]


class DesignerOpenError(PlanError):
    """Raised before a write while a Designer page is open."""


@dataclass(frozen=True, slots=True)
class WriteResult:
    """What a run left behind."""

    modules: Mapping[int, ModuleState]  # by factory mac
    names_saved: bool  # False when the save of the plan's names is not confirmed
    failure: str | None  # why the run stopped; None when every module is written
    names_failure: str | None = None  # why the save of the names is not confirmed


@dataclass(slots=True)
class _Module:
    """One module of a run."""

    write: ModuleWrite
    expected: Blobs  # what it must hold after the writes so far
    held: Blobs | None  # as last read; None from a write until the next read
    unanswered: bool = False  # whether its last write has no final status

    @property
    def mac(self) -> str:
        return written_mac(self.write.facts.factory_mac)

    @property
    def state(self) -> ModuleState:
        before, after = self.write.before, self.write.after
        if after != before and _holds(self.held, after):
            return "written"
        if self.held is None or self.unanswered:
            return "unknown"
        return "unchanged" if _holds(self.held, before) else "different"


# The modules of a run by factory mac, in the order of the plan.
type _Run = dict[int, _Module]


class LogicWriter:
    """Writes a logic plan on one connection that never refreshes or reconnects.

    Use it as an async context manager. It logs in as the reserved ``admin``
    login, and entering it raises :class:`AmpioAuthError` for a refused password
    and :class:`AmpioConnectionError` for a broker that cannot be reached or that
    refuses a subscription. ``timeout`` bounds the wait for each reply, in
    seconds, and each progress message of a module starts it anew.

    One writer serves one session. Make a new one to connect again.

    One call runs at a time. The server names no request in its replies, so a
    second client that writes at the same moment cannot be told apart. An open
    Designer page shows itself, because it answers what a module replies to a read.
    Its next save can put old rules back, so no run starts while one is open.
    """

    def __init__(
        self,
        host: str,
        password: str | None,
        *,
        port: int = 1883,
        timeout: float = 15.0,
        mqtt_client_factory: _connection.MqttClientFactory | None = None,
    ) -> None:
        self._client_factory = mqtt_client_factory or (
            lambda: _connection._mqtt_client(
                host, port, _USER, password, f"ampio_mqtt_logic_{uuid.uuid4().hex}"
            )
        )
        self._timeout = timeout
        self._session = contextlib.AsyncExitStack()
        self._client: aiomqtt.Client
        # What reads the replies to the open request, and where they go. A message
        # that arrives without an open request is dropped.
        self._open: tuple[Callable[[str, str], Any], asyncio.Queue[Any]] | None = None
        self._lost = False  # whether the connection ended
        self._answered: set[int] = set()  # the modules that answered a read
        self._designer_open = False

    async def __aenter__(self) -> Self:
        async with contextlib.AsyncExitStack() as session:
            try:
                self._client = await session.enter_async_context(self._client_factory())
                # aiomqtt annotates the plain ints of older callbacks too.
                codes = cast(
                    "list[ReasonCode]",
                    await self._client.subscribe(
                        [(t, _connection.SUBSCRIBE_QOS) for t in _TOPICS]
                    ),
                )
            except aiomqtt.MqttError as err:
                if _connection._is_auth_error(err):
                    raise AmpioAuthError(str(err)) from err
                raise AmpioConnectionError(str(err)) from err
            refused = [t for t, c in zip(_TOPICS, codes, strict=True) if c.is_failure]
            if refused:
                raise AmpioConnectionError(
                    f"the broker refused the subscription to {listed(refused)}"
                )
            session.push_async_callback(_end, asyncio.create_task(self._read()))
            self._session = session.pop_all()
        return self

    async def __aexit__(self, *exc: object) -> None:
        # A connection that breaks on its way down must not hide a result.
        with contextlib.suppress(aiomqtt.MqttError):
            await self._session.aclose()

    @property
    def designer_open(self) -> bool:
        """Whether a Designer page answered a read of a module in this session."""
        return self._designer_open

    async def snapshot(self, *, refresh: Iterable[int] = ()) -> LogicSnapshot:
        """The logic of the installation, as
        :meth:`AmpioAdminClient.capture_logic` captures it, but without the version
        of the server.

        The device list in it is a copy that the server holds. The server first
        reads each module with a factory mac in ``refresh``, so that the copy shows
        what these modules hold now. With ``refresh``, it then reads each other module
        whose rules the copy shows as somebody sent them, and an open Designer page
        raises :class:`PlanError`. The tables and the copy are read after that.

        Raises :class:`AmpioTimeoutError` when a reply does not arrive,
        :class:`AmpioConnectionError` when the connection is lost,
        :class:`AmpioProtocolError` for a reply that cannot be read and for a list
        that does not show what a module answered, and
        :class:`SnapshotError` for a reply that a snapshot cannot hold.
        """
        # Each read of a module takes about a second. The tables come after them, so
        # that they hold what somebody saved in that time. A Designer page has the time
        # of the other reads to answer.
        held = {mac: await self._held(mac) for mac in refresh}
        if held:
            device_list = await self._device_list()
            for mac in _sent(device_list["devices"]):
                if mac not in held:
                    held[mac] = await self._held_elsewhere(mac)
        replies = {table.name: await self._table(table.name) for table in _TABLES}
        store = AdminStore()
        for name in ("params_devices", "data_devices"):
            store.apply_endpoint(ENDPOINT_BY_NAME[name], replies[name])
        device_list = await self._device_list()
        if held:
            self._refuse_designer()
        for mac, blobs in held.items():
            wrong = _wrong_in(device_list, mac, blobs)
            if wrong is not None:
                raise AmpioProtocolError(f"after the read of the modules, {wrong}")
        return LogicSnapshot(
            captured_at=datetime.now(UTC).replace(microsecond=0),
            library=ampio_mqtt.__version__,
            server_version=None,
            bundle=None,
            device_list=device_list,
            data=replies["config_data"],
            flag_conditions=replies["flag_conditions"],
            scenes=replies["config_scenes"],
            objects=tuple(
                SnapshotObject(obj.id, obj.name, obj.typ_komponentu, obj.leaf_key)
                for obj in sorted(store.objects.values(), key=lambda obj: obj.id)
            ),
        )

    async def check(self, plan: Plan, catalogue: Catalogue) -> None:
        """Read the installation as :meth:`snapshot` does, with the modules of
        ``plan`` read anew, and raise :class:`PlanError` when the plan no longer
        fits it. The message names the modules of the plan that changed, or says
        that something else did. Raises as :meth:`snapshot` does too."""
        await self._rebuilt(plan, catalogue)

    async def apply(
        self,
        plan: Plan,
        catalogue: Catalogue,
        *,
        confirm: str,
        save_backup: Callable[[Backup], None],
    ) -> WriteResult:
        """Write ``plan`` to the installation, and report what each module holds.

        Raises :class:`PlanError` when ``confirm`` is not the id of the plan, when
        the plan is not writable, and as :meth:`check` does. ``save_backup`` gets
        the backup and must store it. When it raises, nothing is written. The
        modules of the plan are read again after it. One that holds something else
        by then raises :class:`PlanError` too, and so does a Designer page that
        opened since. A module that does not answer raises as :meth:`snapshot` does.

        From the first write on, the call returns a result, also when it is
        canceled or when a Designer page opens. A field counts as written when the
        module reports success and then says itself that it holds what the plan has.
        At the first failure the run stops, reads the modules once more and gives
        the reason as ``failure``. That read asks each module itself. Nothing is
        tried again or put back. ``failure`` also tells when a module can still
        finish its last write, because a restore before that would miss the write.

        The names of the rules follow the modules, with the row ids of a read just
        before the save. When that is not confirmed, ``names_saved`` is False,
        ``names_failure`` gives the reason, and the run counts as done, because the
        rules run without a name.
        """
        if confirm != plan.id:
            raise PlanError(f"the id of the plan is {plan.id}, not {confirm!r}")
        if plan.writable is not None:
            raise PlanError(plan.writable)
        live, taken = await self._rebuilt(plan, catalogue)
        save_backup(make_backup(live, taken, taken_at=datetime.now(UTC)))
        run = {
            write.facts.factory_mac: _Module(write, write.before, None)
            for write in live.modules
        }
        # The plan and the backup took time, and a change since then is in neither.
        for mac, module in run.items():
            module.held = await self._held(mac)
        changed = [m.mac for m in run.values() if m.held != m.expected]
        if changed:
            raise _drift(changed)
        await asyncio.sleep(_PAGE_TIME)
        # The last place where a cancellation, a lost connection or a Designer page
        # raises.
        await self._before_write("the run")
        self._refuse_designer()
        names_failure = None
        failure = await _failure(self._write_modules(run))
        if failure is not None:
            await _failure(self._read_after_stop(run))
            for module in run.values():
                if module.unanswered and module.state == "unknown":
                    failure += (
                        f". Module {module.mac} can still finish its last write, so "
                        "read it again before a restore"
                    )
        elif live.names:
            names_failure = await _failure(self._save_names(live.names))
        states: dict[int, ModuleState] = {mac: run[mac].state for mac in run}
        names_saved = not live.names or (failure is None and names_failure is None)
        return WriteResult(states, names_saved, failure, names_failure)

    # --- the plan ---

    async def _rebuilt(
        self, plan: Plan, catalogue: Catalogue
    ) -> tuple[Plan, LogicSnapshot]:
        """``plan`` made again on the installation as it is now, and that
        installation. Raises :class:`PlanError` when it is not the same plan."""
        macs = [write.facts.factory_mac for write in plan.modules]
        live = await self.snapshot(refresh=macs)
        refusal = ""
        try:
            again = rebuild(plan, live, catalogue)
            if again.id == plan.id:
                return again, live
        except AmpioError as err:
            refusal = f" A new plan would be refused now: {err}."
        raise _drift(_changed(live.device_list["devices"], plan.modules), refusal)

    # --- the modules ---

    async def _write_modules(self, run: _Run) -> None:
        """Write every field that changes, and keep ``run`` up to date. Raises
        :class:`AmpioError` at the first failure.

        The flags of all modules get their names before a rule changes. The links
        go before the rules, because rules that name a missing entry are broken,
        and an entry that no rule names is harmless.
        """
        for mac in run:
            await self._write_field(run, mac, "descriptions")
        for mac in run:
            await self._write_field(run, mac, "links")
            await self._write_field(run, mac, "conditions")

    async def _write_field(self, run: _Run, mac: int, field: str) -> None:
        """Write one field of a module if it changes, and read it back.

        The module says itself what it holds. The device list must still show that
        the other modules of the run hold what they must, so that a later write does
        not undo what somebody else did in the meantime.
        """
        module = run[mac]
        raw: bytes = getattr(module.write.after, field)
        if raw == getattr(module.expected, field):
            return
        operation, what = _FIELDS[field]
        name = f"the write of the {what} of module {module.mac}"

        def answer(topic: str, payload: str) -> _protocol.WriteStatus | None:
            status = _protocol.parse_write_status(topic, payload)
            if status is None or (status.mac, status.operation) != (mac, operation):
                return None
            return status

        await self._before_write(name)
        module.expected = replace(module.expected, **{field: raw})
        module.held, module.unanswered = None, True
        status = await self._request(
            _protocol.module_write_topic(mac, operation),
            base64_text(raw + _TERMINATOR if field == "conditions" else raw),
            answer,
            name,
            final=lambda status: status.final,
        )
        module.unanswered = False
        if status.status < 0:
            raise AmpioError(f"{name} ended with error {status.status}")
        module.held = await self._ask(mac)
        if module.held is None:
            raise AmpioError(f"after {name}, module {module.mac} cannot be read")
        found = _differences(module.held, module.expected)
        if found:
            raise AmpioError(
                f"after {name}, module {module.mac} holds other {listed(found)}"
            )
        others = {key: other.expected for key, other in run.items() if key != mac}
        device_list = await self._device_list() if others else {}
        reasons = []
        for other, expected in others.items():
            wrong = _wrong_in(device_list, other, expected)
            if wrong is not None:
                run[other].held = None  # it can hold what the list shows
                reasons.append(wrong)
        if reasons:
            raise AmpioError(f"after {name}, {reasons[0]}")

    async def _read_after_stop(self, run: _Run) -> None:
        """The one read of a run that stops. It asks every module what it holds. One
        that does not answer is unknown, unless its last answer was what it must
        hold."""
        for mac, module in run.items():
            if not _holds(module.held, module.expected):
                module.held = None
            with contextlib.suppress(AmpioError):
                module.held = await self._ask(mac)

    async def _held(self, mac: int) -> Blobs:
        """What a module itself says that it holds. Raises
        :class:`AmpioProtocolError` for an answer that cannot be read."""
        held = await self._ask(mac)
        if held is None:
            raise AmpioProtocolError(f"module {written_mac(mac)} cannot be read")
        return held

    async def _held_elsewhere(self, mac: int) -> Blobs:
        """:meth:`_held` for a module that the caller did not name. The error says
        why this module is asked."""
        try:
            return await self._held(mac)
        except (AmpioTimeoutError, AmpioProtocolError) as err:
            raise type(err)(
                f"{err}. The module is asked because its last save was never read back, "
                "and the check for paths to the alarm needs its rules"
            ) from err

    async def _ask(self, mac: int) -> Blobs | None:
        """What a module itself says that it holds, or None for an answer that
        cannot be read. The device list shows the same after it."""

        def answer(topic: str, payload: str) -> str | None:
            if _protocol.module_data_mac(topic) != mac:
                return None
            self._answered.add(mac)
            return payload

        payload = await self._request(
            _protocol.module_data_topic(mac),
            "",
            answer,
            f"the read of module {written_mac(mac)}",
        )
        try:
            return _blobs(_protocol.decode_envelope(payload, "module"))
        except AmpioProtocolError:
            return None

    # --- the names ---

    async def _save_names(self, names: Iterable[NameRow]) -> None:
        """Save the name rows. Raises :class:`AmpioError` when that fails."""
        table = await self._table("config_data")
        stored = read_data(table).descriptions
        ids = [row["id"] for row in table["List"] if is_kind(row.get("id"), int)]
        new_id = max(ids, default=0)
        rows: list[tuple[int, str, str]] = []
        for name in names:
            found = stored.get(name.key)
            if found is None:
                new_id += 1
            row_id = new_id if found is None else found.id
            rows.append((row_id, name.key, name.after))
        what = "the save of the rule names"
        await self._before_write(what)
        answer = await self._request(
            _protocol.data_save_topic(_USER),
            _protocol.data_save_payload(rows),
            _on(_protocol.data_saved_topic(_USER)),
            what,
        )
        if answer.strip() != _protocol.DATA_SAVED:
            raise AmpioError("the server refused the save")

    # --- the requests ---

    async def _table(self, name: str) -> dict[str, Any]:
        """One table of the server, as its endpoint serves it."""
        endpoint = ENDPOINT_BY_NAME[name]
        payload = await self._request(
            request_topic(endpoint, _USER),
            endpoint.req_payload,
            _on(response_topic(endpoint, _USER)),
            f"the request for the table {endpoint.req_payload}",
        )
        table = _protocol.decode_envelope(payload, name)
        if endpoint.parses is not None:
            endpoint.parses(table)
        return table

    async def _device_list(self) -> dict[str, Any]:
        """The device list, with the fields of every module."""
        payload = await self._request(
            _protocol.DEVICE_API_LIST_REQUEST,
            _protocol.DEVICE_API_LIST_PAYLOAD.decode(),
            _on(_protocol.DEVICE_API_LIST_TOPIC),
            "the request for the device list",
        )
        found = _protocol.parse_device_list(payload)
        if found is None:
            raise AmpioProtocolError("the device list cannot be read")
        return found.envelope

    async def _before_write(self, what: str) -> None:
        """Let a cancellation that is due take effect, and raise
        :class:`AmpioConnectionError` when the connection is lost.

        A cancellation arrives only where the task waits, and a run whose replies
        are already there does not wait. Called directly before each write, this
        keeps the write from going out after the cancellation.
        """
        await asyncio.sleep(0)
        self._refuse_lost(what)

    def _refuse_lost(self, what: str) -> None:
        if self._lost:
            raise AmpioConnectionError(f"{what}: the connection is lost")

    def _refuse_designer(self) -> None:
        if self._designer_open:
            raise DesignerOpenError(
                "Designer is open. Close every Designer page and run the command again."
            )

    async def _request[T](
        self,
        topic: str,
        payload: str,
        read: Callable[[str, str], T | None],
        what: str,
        *,
        final: Callable[[T], bool] = lambda _: True,
    ) -> T:
        """Publish one request, and return the first of its replies that is
        ``final``.

        ``read`` gives the reply that a message carries, or None for any other
        message. A reply that is not final restarts the wait. Raises
        :class:`AmpioTimeoutError` or :class:`AmpioConnectionError`, with ``what``
        in the message.
        """
        self._refuse_lost(what)
        replies: asyncio.Queue[T] = asyncio.Queue()
        self._open = (read, replies)
        clock = asyncio.get_running_loop().time
        try:
            async with asyncio.timeout(self._timeout) as limit:
                await self._client.publish(
                    topic, payload.encode(), qos=_connection._PUBLISH_QOS
                )
                while not final(reply := await replies.get()):
                    limit.reschedule(clock() + self._timeout)
                return reply
        except TimeoutError as err:
            raise AmpioTimeoutError(
                f"{what} got no answer within {self._timeout:g} s"
            ) from err
        except asyncio.QueueShutDown as err:
            raise AmpioConnectionError(f"{what}: the connection is lost") from err
        except aiomqtt.MqttError as err:
            raise AmpioConnectionError(f"{what}: {err}") from err
        finally:
            self._open = None

    async def _read(self) -> None:
        """Give each live message to the open request, and note the answer of a
        Designer page, until the connection ends."""
        try:
            async for message in self._client.messages:
                # A retained message is older than any request.
                if message.retain:
                    continue
                topic = str(message.topic)
                if _protocol.saved_device_mac(topic) in self._answered:
                    self._designer_open = True
                if self._open is None:
                    continue
                read, replies = self._open
                reply = read(topic, message.payload.decode("utf-8", "replace"))
                if reply is not None:
                    replies.put_nowait(reply)
        except aiomqtt.MqttError as err:
            _LOGGER.debug("The connection of the write session ended: %s", err)
        except Exception:
            _LOGGER.exception("The write session cannot read its messages any more")
        finally:
            self._lost = True
            if self._open is not None:
                self._open[1].shutdown()


async def _end(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.wait([task])


async def _failure(work: Awaitable[None]) -> str | None:
    """Why ``work`` failed or was canceled, or None when it ended well. The
    cancellation ends here, because the caller still gets a result."""
    try:
        await work
    except AmpioError as err:
        return str(err)
    except asyncio.CancelledError:
        cast("asyncio.Task[Any]", asyncio.current_task()).uncancel()
        return "the run was canceled"
    except Exception as err:
        _LOGGER.exception("An unexpected error in the write of a plan")
        return f"unexpected {type(err).__name__}, see the log"
    return None


def _on(topic: str) -> Callable[[str, str], str | None]:
    """What reads the payload of each message on ``topic``."""
    return lambda found, payload: payload if found == topic else None


def _stored(devices: Sequence[Any], mac: int) -> Blobs | None:
    """What the module with the factory mac ``mac`` holds in a device list, or None
    when its entry is missing or cannot be read."""
    for row in devices:
        if isinstance(row, dict) and row.get("macProd") == mac:
            return _blobs(row)
    return None


def _sent(devices: Sequence[Any]) -> list[int]:
    """The factory macs of the modules whose rules a device list shows with their
    terminator, as a client sent them. The server did not read these modules since."""
    return [
        row["macProd"]
        for row in devices
        if isinstance(row, dict)
        and is_kind(row.get("macProd"), int)
        and undecoded_rules(row) is None
        and (rules := base64.b64decode(row["conditions"])) != without_terminator(rules)
    ]


def _wrong_in(device_list: Mapping[str, Any], mac: int, expected: Blobs) -> str | None:
    """What a device list shows for a module instead of ``expected``, or None when
    it shows that."""
    shown = _stored(device_list["devices"], mac)
    what = "no data"
    if shown is not None:
        found = _differences(shown, expected)
        if not found:
            return None
        what = f"other {listed(found)}"
    return f"the device list shows {what} for module {written_mac(mac)}"


def _holds(held: Blobs | None, expected: Blobs) -> bool:
    """Whether a module that gave ``held`` holds ``expected``."""
    return held is not None and not _differences(held, expected)


def _differences(held: Blobs, expected: Blobs) -> list[str]:
    """What a message calls each field of ``held`` that is not as in ``expected``.
    For the channel names it also says which channels differ. Empty when a module
    that holds the one holds the other."""
    found = [
        _FIELDS[field][1]
        for field in ("conditions", "links")
        if getattr(held, field) != getattr(expected, field)
    ]
    names = name_differences(held.descriptions, expected.descriptions)
    if names:
        found.append(f"{_FIELDS['descriptions'][1]} ({', '.join(names)})")
    return found


def _blobs(entry: Mapping[str, Any]) -> Blobs | None:
    """The fields of a module's entry, without the terminator of the rules, or None
    when one is missing or cannot be read."""
    conditions, links, descriptions = (
        base64_bytes(entry.get(name)) for name in _ENTRY_FIELDS
    )
    if conditions is None or links is None or descriptions is None:
        return None
    return Blobs(without_terminator(conditions), links, descriptions)


def _changed(devices: Sequence[Any], writes: Iterable[ModuleWrite]) -> list[str]:
    """The macs of the modules that do not hold what a plan was made on."""
    return [
        written_mac(write.facts.factory_mac)
        for write in writes
        if _stored(devices, write.facts.factory_mac) != write.before
    ]


def _drift(changed: Sequence[str], refusal: str = "") -> PlanError:
    """The refusal of a plan that no longer fits, because the modules ``changed``
    or, without any, something else did."""
    what = "something else that the plan depends on"
    if changed:
        noun = "module" if len(changed) == 1 else "modules"
        what = f"the rules, links or channel names of {noun} {listed(changed)}"
    return PlanError(
        f"{what} changed since the plan was made. Run the analysis again and make a "
        f"new plan.{refusal}"
    )
