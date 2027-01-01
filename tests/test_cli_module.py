"""`ampio-mqtt module restart`, driven on the admin client and a fake broker."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
from collections.abc import Callable

import aiomqtt
import pytest
from conftest import (
    ADMIN_DATA_DEVICES_TOPIC,
    ADMIN_DEVICES_TOPIC,
    ADMIN_INFO_TOPIC,
    ADMIN_PARAMS_DEVICES_TOPIC,
    ADMIN_STATES_TOPIC,
    FakeBroker,
    Message,
    details,
    devices,
    info,
    make_admin_client,
    params_of,
    snapshot,
)

from ampio_mqtt import AmpioAdminClient, AmpioConnectionError
from ampio_mqtt.cli import _module, build_parser
from ampio_mqtt.cli._common import Connection, UsageError

_CONN = Connection("192.0.2.10", 1883, None, "pw")
_PROOF_TOPIC = "device_api/from/B11D/info"

_MODULES = (
    # A row outside the CAN group, listed first, with the factory mac of id 7.
    {"id": 9, "mac": 0x200, "mac_global": 0xB11D, "macGroup": 1},
    {
        "id": 7,
        "mac": 0xB1D,
        "mac_global": 0xB11D,
        "typ_urzadzenia": 4,
        "nazwa_urzadzenia": "Hall relays",
    },
    {"id": 1, "mac": 1, "mac_global": 0xA1A1, "typ_urzadzenia": 10},
)


def _object(object_id: int, typ: str, name: str, mac: int = 0xB1D) -> dict:
    return {
        "id": object_id,
        "typ_komponentu": typ,
        "opis_menu": name,
        "leafId": f"0_{mac:x}_257_0_{object_id}",
    }


_OBJECTS = (
    _object(14, "roleta_procenty", "Hall blind"),
    _object(13, "flaga", "Guests"),
    _object(11, "przekaznik", "Hall light"),
    _object(12, "przekaznik", "Hall fan"),
    _object(15, "ledww", "Hall strip"),
    _object(16, "przekaznik", "Attic light", mac=0xB2D),
)
_STATES = {11: "255", 12: "0", 13: "1", 14: "40", 15: "25600", 16: "255"}

_LIST = """\
Module 0xB11D "Hall relays" (M-REL-8s)
On now:
  Hall light (object 11)
  Guests (object 13)
Covers:
  Hall blind (object 14)
Measured on a relay module with protocol 23: after a restart, its outputs and \
on/off flags are off, and the positions of its covers are lost.
It then starts its rules again, so a rule can act by itself, for example switch \
something on.
Covers, dimmed outputs and analog flags that are hidden, have no object in the \
app or have a type unknown to this library are not listed.
"""
_NOT_RESTARTED = (
    "The module was not restarted. To restart it, run the command again with "
    "--confirm.\n"
)
_PREVIEW = _LIST + _NOT_RESTARTED
_UNREAD = (
    "Some objects of the installation cannot be read, and they can be on this "
    "module. They are not listed by name.\n"
)


class _Broker(FakeBroker):
    """A broker that answers discovery, and acts on the restart message."""

    def __init__(
        self,
        modules: tuple[dict, ...] = _MODULES,
        objects: tuple[dict, ...] = _OBJECTS,
        states: dict[int, str] = _STATES,
    ) -> None:
        super().__init__()
        replies = {
            ADMIN_DEVICES_TOPIC: devices(*modules),
            ADMIN_PARAMS_DEVICES_TOPIC: params_of(*objects),
            ADMIN_DATA_DEVICES_TOPIC: details(*objects),
            ADMIN_STATES_TOPIC: snapshot(
                *(
                    {"id": i, "stan_json": json.dumps({"state": state})}
                    for i, state in states.items()
                )
            ),
            ADMIN_INFO_TOPIC: info(),
        }
        self.scripted_messages = [
            Message(topic, payload.encode()) for topic, payload in replies.items()
        ]
        self.on_restart = lambda: self.deliver(_PROOF_TOPIC, '{"uptime": 0}')
        self.on_request = lambda: None

    async def publish(self, topic: str, payload: bytes = b"", qos: int = 0) -> None:
        await super().publish(topic, payload, qos)
        if topic == "hw/out":
            self.on_restart()
        else:
            self.on_request()

    @property
    def restarts(self) -> list[bytes]:
        return [payload for topic, payload in self.published if topic == "hw/out"]


def _args(*more: str, module: str = "B11D") -> argparse.Namespace:
    return build_parser().parse_args(["module", "restart", "--module", module, *more])


def _run(broker: FakeBroker, *more: str, module: str = "B11D") -> int:
    return _module.run_restart(
        _args(*more, module=module),
        _CONN,
        client_factory=lambda _conn: make_admin_client(broker),
        timeout=0.1,
    )


def _interrupt() -> None:
    signal.raise_signal(signal.SIGINT)


def _lose_connection() -> None:
    raise aiomqtt.MqttError("connection lost")


def test_the_preview_lists_what_is_on_and_sends_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker()
    assert _run(broker) == 0
    assert capsys.readouterr() == (_PREVIEW, "")
    assert broker.restarts == []


def test_the_preview_says_when_the_type_is_not_measured(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(
        modules=({"id": 7, "mac": 0xB1D, "mac_global": 0xB11D, "typ_urzadzenia": 99},),
    )
    assert _run(broker) == 0
    out = capsys.readouterr().out
    assert out.startswith('Module 0xB11D "module" (type 99)\n')
    assert (
        "positions of its covers are lost.\n"
        "It then starts its rules again, so a rule can act by itself, for example "
        "switch something on.\n"
        "Nobody measured the effects on this type of module.\n" in out
    )


def test_an_empty_list_reads_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    broker = _Broker(
        modules=(
            {
                "id": 7,
                "mac": 0xB1D,
                "mac_global": 0xB11D,
                "typ_urzadzenia": 4,
                "nazwa_urzadzenia": None,
            },
        ),
        objects=(),
        states={},
    )
    assert _run(broker) == 0
    assert capsys.readouterr().out.startswith(
        "Module 0xB11D (M-REL-8s)\nOn now: nothing\nCovers: none\n"
    )


def test_an_object_without_a_name_shows_its_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(objects=(_object(11, "przekaznik", ""),))
    assert _run(broker) == 0
    assert "On now:\n  object 11\nCovers: none\n" in capsys.readouterr().out


def test_a_light_with_power_and_an_analog_flag_that_is_not_0_are_on(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(
        objects=(
            _object(21, "ledww", "Desk strip"),
            _object(22, "flaga_liniowa", "Level"),
            _object(23, "flaga_liniowa", "Idle level"),
        ),
        states={21: "25800", 22: "7", 23: "0"},
    )
    assert _run(broker) == 0
    assert (
        "On now:\n  Desk strip (object 21)\n  Level (object 22)\nCovers: none\n"
        in capsys.readouterr().out
    )


def test_a_name_with_a_line_break_stays_on_its_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(
        modules=(
            {
                "id": 7,
                "mac": 0xB1D,
                "mac_global": 0xB11D,
                "typ_urzadzenia": 4,
                "nazwa_urzadzenia": "Hall\nrelays",
            },
        ),
        objects=(_object(11, "przekaznik", "Hall\nCovers: none"),),
    )
    assert _run(broker) == 0
    assert capsys.readouterr().out.startswith(
        'Module 0xB11D "Hall\\nrelays" (M-REL-8s)\n'
        "On now:\n"
        '  "Hall\\nCovers: none" (object 11)\n'
        "Covers: none\n"
    )


def test_the_preview_lists_channels_without_an_object_by_number(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(objects=tuple(obj | {"funkcja": obj["id"]} for obj in _OBJECTS))
    channels = {"o/11": "1", "o/3": "1", "o/4": "0", "f/13": "1", "f/12": "1"}
    channels |= {"f/2": "1", "a/1": "100"}  # a cover position
    for channel, state in channels.items():
        broker.retained[f"ampio/from/B1D/state/{channel}"] = state.encode()
    broker.retained["ampio/from/B2D/state/o/5"] = b"1"
    # The M-SERV answers a request, so its replies come after the replay.
    replies, broker.scripted_messages = broker.scripted_messages, []

    def answer() -> None:
        while replies:
            message = replies.pop(0)
            broker.deliver(message.topic, message.payload)

    broker.on_request = answer
    assert _run(broker) == 0
    out = capsys.readouterr().out
    assert (
        "  Hall light (object 11)\n"
        "  Guests (object 13)\n"
        "  output 3 (channel only)\n"
        "  flag 2 (channel only)\n"
        "  flag 12 (channel only)\n"
        "Covers:\n"
    ) in out
    assert "An entry with (channel only) is " in out


def test_a_channel_alone_is_not_shown_as_nothing(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(states={})
    broker.retained["ampio/from/B1D/state/o/3"] = b"1"
    assert _run(broker) == 0
    assert "\nOn now:\n  output 3 (channel only)\n" in capsys.readouterr().out


def test_an_object_without_a_state_is_listed_as_not_known(
    capsys: pytest.CaptureFixture[str],
) -> None:
    states = {i: s for i, s in _STATES.items() if i not in (11, 14, 15)}
    broker = _Broker(states=states)
    assert _run(broker) == 0
    assert (
        "On now:\n"
        "  Guests (object 13)\n"
        "State not known:\n"
        "  Hall light (object 11)\n"
        "  Hall strip (object 15)\n"
        "Covers:\n"
        "  Hall blind (object 14)\n" in capsys.readouterr().out
    )


def test_confirm_sends_one_frame_and_waits_for_the_proof(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker()
    assert _run(broker, "--confirm") == 0
    assert capsys.readouterr() == (_LIST + "Module 0xB11D restarted.\n", "")
    assert broker.restarts == [b"02850f0000000000b11df0"]


def test_the_list_is_printed_before_the_message_goes_out(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker()
    printed: list[str] = []
    prove = broker.on_restart

    def on_restart() -> None:
        printed.append(capsys.readouterr().out)
        prove()

    broker.on_restart = on_restart
    assert _run(broker, "--confirm") == 0
    assert printed == [_LIST]


@pytest.mark.parametrize(
    ("action", "error"),
    [
        (lambda: None, "did not show a restart within 0.1 s"),
        (_lose_connection, "connection lost"),
        (_interrupt, "interrupted"),
    ],
    ids=["no proof", "lost connection", "ctrl-c"],
)
def test_a_failure_after_the_message_is_exit_6(
    capsys: pytest.CaptureFixture[str], action: object, error: str
) -> None:
    broker = _Broker()
    broker.on_restart = action  # type: ignore[assignment]
    assert _run(broker, "--confirm") == 6
    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith("module restart: ")
    assert "check the module, because it can have restarted: " in line
    assert error in line
    assert "restarted." not in captured.out
    assert len(broker.restarts) == 1


def test_no_proof_says_that_the_message_was_sent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker()
    broker.on_restart = lambda: None
    assert _run(broker, "--confirm") == 6
    assert "was sent" in capsys.readouterr().err


def test_ctrl_c_before_the_message_interrupts() -> None:
    broker = _Broker()
    broker.on_request = _interrupt
    with pytest.raises(KeyboardInterrupt):
        _run(broker, "--confirm")
    assert broker.restarts == []


def test_ctrl_c_that_is_due_after_the_list_sends_no_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write = _module.to_stdout

    def write_and_interrupt(text: str) -> None:
        write(text)
        _interrupt()

    monkeypatch.setattr(_module, "to_stdout", write_and_interrupt)
    broker = _Broker()
    with pytest.raises(KeyboardInterrupt):
        _run(broker, "--confirm")
    assert broker.restarts == []


@pytest.mark.parametrize("failure", ["fails", "is interrupted"])
def test_the_proof_holds_when_the_disconnect_does_not_complete(
    capsys: pytest.CaptureFixture[str], failure: str
) -> None:
    class Unclean(AmpioAdminClient):
        async def disconnect(self) -> None:
            await super().disconnect()
            if failure == "fails":
                raise AmpioConnectionError("disconnect failed")
            _interrupt()
            await asyncio.sleep(0)

    broker = _Broker()
    code = _module.run_restart(
        _args("--confirm"),
        _CONN,
        client_factory=lambda _conn: Unclean("h", mqtt_client_factory=broker.factory),
        timeout=0.1,
    )
    assert code == 0
    assert capsys.readouterr() == (_LIST + "Module 0xB11D restarted.\n", "")


def _after_the_list(
    monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]
) -> None:
    """Run ``action`` between the list and the restart message."""
    write = _module.to_stdout

    def write_then_act(text: str) -> None:
        write(text)
        action()

    monkeypatch.setattr(_module, "to_stdout", write_then_act)


@pytest.mark.parametrize(
    "rows",
    [
        ({"id": 7, "mac": 0xB2D, "mac_global": 0xC0DE, "typ_urzadzenia": 4},),
        ({"id": 7, "mac": 0xB2D, "mac_global": 0xB11D, "typ_urzadzenia": 4},),
        ({"id": 7, "mac": 0xB1D, "mac_global": 0xB11D, "macGroup": 1},),
        (),
    ],
    ids=["another module", "another mac", "another group", "gone"],
)
def test_a_module_list_that_changes_after_the_list_sends_no_message(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    rows: tuple[dict, ...],
) -> None:
    broker = _Broker()
    update = devices(_MODULES[0], _MODULES[2], *rows)
    _after_the_list(monkeypatch, lambda: broker.deliver(ADMIN_DEVICES_TOPIC, update))
    assert _run(broker, "--confirm") == 5
    assert capsys.readouterr() == (
        _LIST,
        (
            "module restart: the module list changed, so no restart message was "
            "sent. Run the command again.\n"
        ),
    )
    assert broker.restarts == []


def test_a_connection_lost_after_the_list_is_exit_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = _Broker()
    _after_the_list(
        monkeypatch, lambda: broker.drop(aiomqtt.MqttError("connection lost"))
    )
    assert _run(broker, "--confirm") == 1
    assert capsys.readouterr() == (
        _LIST,
        (
            "module restart: the connection was lost before the restart message "
            "was sent\n"
        ),
    )
    assert broker.restarts == []


def test_a_refused_connection_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    broker = _Broker()
    broker.enter_errors = [aiomqtt.MqttCodeError(135, "Not authorized")]
    assert _run(broker, "--confirm") == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("module restart: ")
    assert broker.restarts == []


def test_an_incomplete_discovery_is_exit_1(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class Impatient(AmpioAdminClient):
        async def connect(
            self, *, timeout: float = 1.0, discovery_timeout: float = 0.05
        ) -> bool:
            return await super().connect(
                timeout=timeout, discovery_timeout=discovery_timeout
            )

    broker = _Broker()
    broker.scripted_messages = []
    code = _module.run_restart(
        _args("--confirm"),
        _CONN,
        client_factory=lambda _conn: Impatient("h", mqtt_client_factory=broker.factory),
    )
    assert code == 1
    assert capsys.readouterr() == (
        "",
        (
            "module restart: discovery did not complete, so the list of objects "
            "is incomplete\n"
        ),
    )
    assert broker.restarts == []


@pytest.mark.parametrize("leaf", ["", "nonsense"], ids=["leafless", "unrecognized"])
def test_the_preview_says_that_some_objects_cannot_be_read(
    capsys: pytest.CaptureFixture[str], leaf: str
) -> None:
    refused = {**_object(20, "przekaznik", "Loose"), "leafId": leaf}
    broker = _Broker(objects=(*_OBJECTS, refused), states={**_STATES, 20: "255"})
    assert _run(broker) == 0
    assert capsys.readouterr().out == _LIST + _UNREAD + _NOT_RESTARTED


@pytest.mark.parametrize(
    "others",
    [(), ({"id": 9, "mac": 0x200, "mac_global": 0xB11D, "macGroup": 1},)],
    ids=["no row", "a row outside the CAN group"],
)
def test_a_module_that_a_shared_override_mac_can_hide_is_refused(
    capsys: pytest.CaptureFixture[str], others: tuple[dict, ...]
) -> None:
    broker = _Broker(
        modules=(
            {"id": 7, "mac": 0xB1D, "mac_global": 0xB11D},
            {"id": 8, "mac": 0xB1D, "mac_global": 0xC0DE},
            *others,
        )
    )
    assert _run(broker, "--confirm") == 5
    assert capsys.readouterr() == (
        "",
        (
            "module restart: module 0xB11D: some modules share an override mac, "
            "and this module can be one of them. The installer fixes this in "
            "Designer.\n"
        ),
    )
    assert broker.restarts == []


def test_a_shared_override_mac_elsewhere_does_not_stop_the_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = _Broker(
        modules=(
            *_MODULES,
            {"id": 30, "mac": 0x300, "mac_global": 0xD1},
            {"id": 31, "mac": 0x300, "mac_global": 0xD2},
        )
    )
    assert _run(broker) == 0
    assert capsys.readouterr().out == _PREVIEW


@pytest.mark.parametrize("confirm", [(), ("--confirm",)], ids=["preview", "confirm"])
def test_the_mserv_is_refused_with_and_without_confirm(
    capsys: pytest.CaptureFixture[str], confirm: tuple[str, ...]
) -> None:
    broker = _Broker()
    assert _run(broker, *confirm, module="A1A1") == 5
    assert capsys.readouterr() == (
        "",
        "module restart: module 0xA1A1: the M-SERV cannot be restarted this way\n",
    )
    assert broker.restarts == []


def test_an_unknown_module_is_a_usage_error() -> None:
    broker = _Broker()
    with pytest.raises(UsageError, match="--module: no module has the mac 0xC0DE"):
        _run(broker, "--confirm", module="C0DE")
    assert broker.restarts == []


@pytest.mark.parametrize("text", ["B11D", "b11d", "0xB11D"])
def test_module_takes_hex_with_and_without_prefix(text: str) -> None:
    assert _args(module=text).module == 0xB11D


@pytest.mark.parametrize("text", ["xyz", "-1", "b_1", " B11D", "0x"])
def test_module_refuses_a_value_that_is_not_hex(
    capsys: pytest.CaptureFixture[str], text: str
) -> None:
    with pytest.raises(SystemExit) as stopped:
        build_parser().parse_args(["module", "restart", f"--module={text}"])
    assert stopped.value.code == 2
    assert f"not a hex mac: {text!r}" in capsys.readouterr().err


def test_an_object_on_a_mac_without_a_row_is_not_a_shared_mac() -> None:
    orphan = _object(20, "przekaznik", "Orphan", mac=0x999)
    broker = _Broker(objects=(*_OBJECTS, orphan))
    with pytest.raises(UsageError, match="no module has the mac 0xC0DE"):
        _run(broker, module="C0DE")
