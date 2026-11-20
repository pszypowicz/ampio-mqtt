"""Tests for the ampio-mqtt command line."""

from __future__ import annotations

import argparse
import asyncio
import io
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import aiomqtt
import pytest
from conftest import FakeBroker, Message

from ampio_mqtt import __version__
from ampio_mqtt.cli import _probe, build_parser, main
from ampio_mqtt.cli._common import Connection, UsageError, connection

_ENV = {
    "AMPIO_HOST": "env-host",
    "AMPIO_PORT": "1884",
    "AMPIO_USERNAME": "env-user",
    "AMPIO_PASSWORD": "env-pass",  # betterleaks:allow
}


def _probe_args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(["probe", *argv])


# --- the root command ------------------------------------------------------


def test_the_wheel_declares_the_console_script() -> None:
    (script,) = entry_points(group="console_scripts", name="ampio-mqtt")
    assert script.value == "ampio_mqtt.cli:main"


def test_version_prints_the_library_version(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"ampio-mqtt {__version__}"


def test_a_command_is_required() -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


# --- connection settings ---------------------------------------------------


def test_connection_reads_the_environment() -> None:
    conn = connection(_probe_args(), io.StringIO(), _ENV)
    assert conn == Connection("env-host", 1884, "env-user", "env-pass")


def test_flags_win_over_the_environment() -> None:
    args = _probe_args(
        "--host", "flag-host", "--port", "1999", "--username", "flag-user"
    )
    assert connection(args, io.StringIO(), _ENV) == Connection(
        "flag-host", 1999, "flag-user", "env-pass"
    )


def test_the_port_defaults_to_1883() -> None:
    assert connection(_probe_args("--host", "h"), io.StringIO(), {}).port == 1883


def test_no_password_anywhere_reads_none() -> None:
    assert connection(_probe_args("--host", "h"), io.StringIO(), {}).password is None


def test_password_stdin_reads_the_first_line() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    conn = connection(args, io.StringIO("s3cret\nnext\n"), {"AMPIO_PASSWORD": "env"})
    assert conn.password == "s3cret"


def test_a_missing_host_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args(), io.StringIO(), {})


def test_a_non_numeric_port_in_the_environment_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(_probe_args("--host", "h"), io.StringIO(), {"AMPIO_PORT": "x"})


def test_password_stdin_without_a_line_is_a_usage_error() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    with pytest.raises(UsageError, match="password"):
        connection(args, io.StringIO(""), {})


def test_an_empty_host_flag_wins_over_the_environment() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args("--host", ""), io.StringIO(), _ENV)


def test_an_empty_username_flag_wins_over_the_environment() -> None:
    args = _probe_args("--username", "")
    assert connection(args, io.StringIO(), _ENV).username == ""


def test_a_port_flag_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--port"):
        connection(_probe_args("--host", "h", "--port", "0"), io.StringIO(), {})


def test_an_environment_port_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(_probe_args("--host", "h"), io.StringIO(), {"AMPIO_PORT": "70000"})


# --- probe -----------------------------------------------------------------

_CONN = Connection(host="h", port=1883, username="u", password="p")


def test_probe_client_ids_differ_per_run() -> None:
    """Two captures at once must not share a client id: the broker kicks one."""
    first, second = _probe.client_id(), _probe.client_id()
    assert first != second
    assert first.startswith("ampio_mqtt_probe_")
    assert len(first) == len("ampio_mqtt_probe_") + 8


def test_probe_defaults() -> None:
    a = _probe_args()
    assert (a.topic, a.qos, a.request, a.request_payload) == ("#", 1, None, "")
    assert (a.duration, a.max, a.outfile, a.max_payload) == (15.0, 0, None, 200)


async def test_probe_subscribes_before_it_publishes_the_request() -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message("device_api/from/list", b"[]")]
    a = _probe_args(
        "--topic",
        "device_api/from/list",
        "--request",
        "device_api/to/list",
        "--request-payload",
        "0",
        "--max",
        "1",
    )
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert broker.log == [
        ("subscribe", "device_api/from/list"),
        ("publish", "device_api/to/list"),
    ]
    assert broker.published == [("device_api/to/list", b"0")]
    assert broker.subscribed_qos == [1]


async def test_probe_max_zero_means_no_limit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message(f"t/{n}", b"x") for n in range(3)]
    a = _probe_args("--topic", "t/#", "--duration", "0.05")
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert "Total messages received: 3 (0 retained)" in capsys.readouterr().out


async def test_probe_max_payload_zero_prints_the_whole_payload(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    payload = "x" * 300
    broker.scripted_messages = [Message("t/1", payload.encode())]
    a = _probe_args("--topic", "t/#", "--max", "1", "--max-payload", "0")
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert f"t/1  =  {payload}" in capsys.readouterr().out


async def test_probe_cuts_the_printed_payload_at_max_payload(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message("t/1", b"y" * 300)]
    a = _probe_args("--topic", "t/#", "--max", "1")
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    out = capsys.readouterr().out
    assert f"t/1  =  {'y' * 200}\n" in out


async def test_probe_stops_at_max_before_the_duration_ends(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message(f"t/{n}", b"x") for n in range(3)]
    a = _probe_args("--topic", "t/#", "--duration", "30", "--max", "2")
    async with asyncio.timeout(1.0):
        assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert "Total messages received: 2 (0 retained)" in capsys.readouterr().out


async def test_probe_marks_retained_replays_and_writes_the_outfile(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    broker = FakeBroker()
    broker.retained = {"ampio/from/CAFE/state/f/3": b"1"}
    broker.scripted_messages = [Message("ampio/from/CAFE/state/f/4", b"0")]
    outfile = tmp_path / "sweep.tsv"
    a = _probe_args(
        "--topic",
        "ampio/from/+/state/f/+",
        "--qos",
        "0",
        "--max",
        "2",
        "--outfile",
        str(outfile),
    )
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert broker.subscribed_qos == [0]
    printed = capsys.readouterr().out
    assert " R ampio/from/CAFE/state/f/3  =  1" in printed
    assert "   ampio/from/CAFE/state/f/4  =  0" in printed
    assert "Total messages received: 2 (1 retained)" in printed
    assert sorted(outfile.read_text().splitlines()) == [
        " \tampio/from/CAFE/state/f/4\t0",
        "R\tampio/from/CAFE/state/f/3\t1",
    ]


async def test_probe_refuses_an_unwritable_outfile_before_connecting(
    tmp_path: Path,
) -> None:
    broker = FakeBroker()
    a = _probe_args("--outfile", str(tmp_path / "missing-dir" / "sweep.tsv"))
    with pytest.raises(UsageError, match="--outfile"):
        await _probe.run(a, _CONN, client_factory=broker.factory)
    assert broker.log == []


async def test_probe_reports_a_broker_error_on_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    broker.enter_errors = [aiomqtt.MqttError("boom")]
    a = _probe_args("--topic", "t/#")
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 1
    assert "MQTT error: boom" in capsys.readouterr().err


def test_main_turns_a_usage_error_into_exit_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["probe"])
    assert exc.value.code == 2
    assert "missing --host" in capsys.readouterr().err


def test_probe_main_builds_its_client_from_the_resolved_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message("t/1", b"x")]
    seen: dict[str, Any] = {}

    def client(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return broker.factory()

    monkeypatch.setattr(_probe.aiomqtt, "Client", client)
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AMPIO_HOST", "env-host")
    monkeypatch.setenv("AMPIO_PASSWORD", "env-pass")
    assert main(["probe", "--topic", "t/#", "--max", "1"]) == 0
    assert (seen["hostname"], seen["port"]) == ("env-host", 1883)
    assert (seen["username"], seen["password"]) == (None, "env-pass")
    assert seen["identifier"].startswith("ampio_mqtt_probe_")


@pytest.mark.parametrize(
    ("argv", "flag"),
    [
        (("--topic", ""), "--topic"),
        (("--topic", "a/#/b"), "--topic"),
        (("--request", "a/#"), "--request"),
    ],
)
async def test_probe_refuses_an_invalid_topic_before_connecting(
    argv: tuple[str, ...], flag: str
) -> None:
    broker = FakeBroker()
    with pytest.raises(UsageError, match=flag):
        await _probe.run(_probe_args(*argv), _CONN, client_factory=broker.factory)
    assert broker.log == []


async def test_probe_prints_and_writes_one_escaped_line_per_message(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message("t/1", b"a\nb\tc\\d")]
    outfile = tmp_path / "out.tsv"
    a = _probe_args("--topic", "t/#", "--max", "1", "--outfile", str(outfile))
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    assert "t/1  =  a\\nb\\tc\\\\d\n" in capsys.readouterr().out
    assert outfile.read_text().splitlines() == [" \tt/1\ta\\nb\\tc\\\\d"]


async def test_probe_shows_a_non_utf8_byte_apart_from_a_real_backslash(
    capsys: pytest.CaptureFixture[str],
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message("t/1", b"ok\xff"), Message("t/2", b"\\xff")]
    a = _probe_args("--topic", "t/#", "--max", "2")
    assert await _probe.run(a, _CONN, client_factory=broker.factory) == 0
    out = capsys.readouterr().out
    assert "t/1  =  ok\\xff\n" in out
    assert "t/2  =  \\\\xff\n" in out


@pytest.mark.parametrize("text", ["plain ascii 123", "zażółć"])
def test_payload_text_keeps_valid_text_unchanged(text: str) -> None:
    assert _probe._payload_text(text.encode()) == text


def test_main_exits_130_on_an_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(_args: argparse.Namespace) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(_probe, "main", interrupted)
    monkeypatch.setenv("AMPIO_HOST", "h")
    assert main(["probe"]) == 130
