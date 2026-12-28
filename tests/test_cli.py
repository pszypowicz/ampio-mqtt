"""Tests for the ampio-mqtt command line."""

from __future__ import annotations

import argparse
import asyncio
import base64
import dataclasses
import functools
import hashlib
import io
import json
import math
import os
import signal
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, NoReturn, cast

import aiomqtt
import pytest
from conftest import FakeBroker, Message, decodable

from ampio_mqtt import (
    AmpioAdminClient,
    AmpioAuthError,
    AmpioError,
    AmpioTimeoutError,
    __version__,
)
from ampio_mqtt.cli import _common, _files, _logic, _probe, build_parser, main
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle
from ampio_mqtt.cli._common import (
    EXIT_CATALOGUE,
    EXIT_CODES,
    EXIT_INCOMPLETE,
    EXIT_INPUT,
    EXIT_REFUSED,
    Connection,
    UsageError,
    add_connection_arguments,
    connection,
)
from ampio_mqtt.logic import (
    EXTRACTOR,
    BundleRef,
    Catalogue,
    LogicSnapshot,
    SnapshotObject,
    cached_bundle,
    cached_catalogue,
    check,
    decode,
    default_cache_dir,
    dump_catalogue,
    dump_findings,
    dump_graph,
    dump_snapshot,
    extract_catalogue,
    load_catalogue,
    load_graph,
    load_snapshot,
    store_bundle,
    store_catalogue,
)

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


def test_a_command_without_an_account_setting_reads_no_username() -> None:
    parser = argparse.ArgumentParser()
    add_connection_arguments(parser, username=False)
    assert "--username" not in {s for a in parser._actions for s in a.option_strings}
    args = parser.parse_args(["--host", "h"])
    env = {**_ENV, "AMPIO_USERNAME": "user"}
    conn = connection(args, io.StringIO(), env, username=False)
    assert conn.username is None


def test_a_command_with_an_account_setting_reads_it() -> None:
    parser = argparse.ArgumentParser()
    add_connection_arguments(parser, username=True)
    args = parser.parse_args(["--host", "h"])
    env = {**_ENV, "AMPIO_USERNAME": "user"}
    conn = connection(args, io.StringIO(), env, username=True)
    assert conn.username == "user"


def test_the_exit_codes_cover_the_catalogue_and_input_failures() -> None:
    assert (EXIT_CATALOGUE, EXIT_INPUT) == (3, 4)
    assert (EXIT_REFUSED, EXIT_INCOMPLETE) == (5, 6)
    assert EXIT_CODES == (0, 1, 2, 3, 4, 5, 6, 130)


def test_connection_reads_the_environment() -> None:
    conn = connection(_probe_args(), io.StringIO(), _ENV, username=True)
    assert conn == Connection("env-host", 1884, "env-user", "env-pass")


def test_flags_win_over_the_environment() -> None:
    args = _probe_args(
        "--host", "flag-host", "--port", "1999", "--username", "flag-user"
    )
    assert connection(args, io.StringIO(), _ENV, username=True) == Connection(
        "flag-host", 1999, "flag-user", "env-pass"
    )


def test_the_port_defaults_to_1883() -> None:
    assert (
        connection(_probe_args("--host", "h"), io.StringIO(), {}, username=True).port
        == 1883
    )


def test_no_password_anywhere_reads_none() -> None:
    assert (
        connection(
            _probe_args("--host", "h"), io.StringIO(), {}, username=True
        ).password
        is None
    )


def test_password_stdin_reads_the_first_line() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    conn = connection(
        args, io.StringIO("s3cret\nnext\n"), {"AMPIO_PASSWORD": "env"}, username=True
    )
    assert conn.password == "s3cret"


def test_a_missing_host_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args(), io.StringIO(), {}, username=True)


def test_a_non_numeric_port_in_the_environment_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(
            _probe_args("--host", "h"),
            io.StringIO(),
            {"AMPIO_PORT": "x"},
            username=True,
        )


def test_password_stdin_without_a_line_is_a_usage_error() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    with pytest.raises(UsageError, match="password"):
        connection(args, io.StringIO(""), {}, username=True)


def test_an_empty_host_flag_wins_over_the_environment() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args("--host", ""), io.StringIO(), _ENV, username=True)


def test_an_empty_username_flag_wins_over_the_environment() -> None:
    args = _probe_args("--username", "")
    assert connection(args, io.StringIO(), _ENV, username=True).username == ""


def test_a_port_flag_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--port"):
        connection(
            _probe_args("--host", "h", "--port", "0"), io.StringIO(), {}, username=True
        )


def test_an_environment_port_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(
            _probe_args("--host", "h"),
            io.StringIO(),
            {"AMPIO_PORT": "70000"},
            username=True,
        )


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


def test_probe_exits_0_when_the_reader_closes_stdout_early(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [Message(f"t/{n}", b"x") for n in range(3)]
    a = _probe_args("--topic", "t/#")
    read, write = os.pipe()
    os.close(read)
    with open(write, "wb") as pipe:
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(pipe, encoding="utf-8"))
        code = asyncio.run(_probe.run(a, _CONN, client_factory=broker.factory))
        assert code == 0
        assert os.path.samestat(os.fstat(write), os.stat(os.devnull))
        monkeypatch.undo()
    assert capsys.readouterr().err == ""


_PROBE_CHILD = """\
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from conftest import FakeBroker, Message
from ampio_mqtt.cli import _probe, build_parser
from ampio_mqtt.cli._common import Connection


class GatedBroker(FakeBroker):
    # The stream waits for one byte on stdin, so the parent closes its end of
    # stdout before the first message arrives.
    async def __anext__(self):
        await asyncio.to_thread(sys.stdin.buffer.read, 1)
        return await super().__anext__()


broker = GatedBroker()
broker.scripted_messages = [Message(f"t/{n}", b"x") for n in range(3)]
args = build_parser().parse_args(
    ["probe", "--topic", "t/#", "--request", "r", "--outfile", sys.argv[2]]
)
conn = Connection(host="h", port=1, username=None, password=None)
sys.exit(asyncio.run(_probe.run(args, conn, client_factory=broker.factory)))
"""


def test_probe_stops_quietly_when_a_reader_closes_stdout(tmp_path: Path) -> None:
    outfile = tmp_path / "capture.tsv"
    child = subprocess.Popen(
        [sys.executable, "-c", _PROBE_CHILD, str(Path(__file__).parent), str(outfile)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert child.stdin is not None
    assert child.stdout is not None
    assert child.stderr is not None
    # A child that hangs is killed, so a regression fails within seconds.
    watchdog = threading.Timer(10, child.kill)
    watchdog.start()
    with child:
        # Both lines written before the first message are read, then the
        # reader goes away and the stream is released.
        assert child.stdout.readline().startswith(b"Subscribed to")
        assert child.stdout.readline().startswith(b"Published")
        child.stdout.close()
        child.stdin.write(b"x")
        child.stdin.close()
        stderr = child.stderr.read()
        code = child.wait()
    watchdog.cancel()
    assert (code, stderr) == (0, b"")
    assert outfile.read_text(encoding="utf-8") == " \tt/0\tx\n"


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


def _no_connection() -> aiomqtt.Client:
    pytest.fail("the probe connected before it refused the usage error")


async def test_probe_refuses_an_unwritable_outfile_before_connecting(
    tmp_path: Path,
) -> None:
    a = _probe_args("--outfile", str(tmp_path / "missing-dir" / "sweep.tsv"))
    with pytest.raises(UsageError, match="--outfile"):
        await _probe.run(a, _CONN, client_factory=_no_connection)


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
    with pytest.raises(UsageError, match=flag):
        await _probe.run(_probe_args(*argv), _CONN, client_factory=_no_connection)


def _forbid_client(monkeypatch: pytest.MonkeyPatch) -> None:
    def client(**_kwargs: Any) -> None:
        pytest.fail("the command connected before it refused the usage error")

    monkeypatch.setattr(aiomqtt, "Client", client)
    monkeypatch.setenv("AMPIO_HOST", "h")


def test_main_refuses_an_invalid_topic_without_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _forbid_client(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        main(["probe", "--topic", "a/#/b"])
    assert exc.value.code == 2


def test_main_refuses_an_unwritable_outfile_without_connecting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _forbid_client(monkeypatch)
    with pytest.raises(SystemExit) as exc:
        main(["probe", "--outfile", str(tmp_path / "missing-dir" / "sweep.tsv")])
    assert exc.value.code == 2


# --- flag syntax and values ------------------------------------------------


def test_a_flag_abbreviation_is_refused() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["probe", "--dur", "3"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "argv",
    [
        ("--max", "-1"),
        ("--max-payload", "-5"),
        ("--duration", "0"),
        ("--duration", "-1"),
        ("--duration", "nan"),
        ("--duration", "x"),
        ("--max", "x"),
    ],
)
def test_a_numeric_flag_without_a_use_is_refused(argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["probe", *argv])
    assert exc.value.code == 2


def test_duration_accepts_inf() -> None:
    assert _probe_args("--duration", "inf").duration == math.inf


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


@pytest.mark.parametrize("text", ["plain ascii 123", "za\u017c\u00f3\u0142\u0107"])
def test_payload_text_keeps_valid_text_unchanged(text: str) -> None:
    assert _probe._payload_text(text.encode()) == text


@pytest.mark.parametrize(
    ("char", "shown"),
    [
        ("\x1b", "\\x1b"),
        ("\x00", "\\x00"),
        ("\x0b", "\\x0b"),
        ("\x7f", "\\x7f"),
        ("\x85", "\\xc2\\x85"),
        ("\u2028", "\\xe2\\x80\\xa8"),
        ("\u2029", "\\xe2\\x80\\xa9"),
    ],
)
def test_payload_text_escapes_a_control_character(char: str, shown: str) -> None:
    assert _probe._payload_text(char.encode()) == shown


def test_payload_text_with_every_line_break_stays_on_one_line() -> None:
    text = "".join(
        chr(code) for code in (*range(0x20), *range(0x7F, 0xA0), 0x2028, 0x2029)
    )
    assert len(_probe._payload_text(text.encode()).splitlines()) == 1


def _unescape(text: str) -> bytes:
    short = {"\\": b"\\", "n": b"\n", "r": b"\r", "t": b"\t"}
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char != "\\":
            out += char.encode()
            index += 1
        elif text[index + 1] == "x":
            out.append(int(text[index + 2 : index + 4], 16))
            index += 4
        else:
            out += short[text[index + 1]]
            index += 2
    return bytes(out)


def test_payload_text_gives_back_the_exact_payload() -> None:
    payload = b'a\\b"c\\"\nd\x1be\xc2\x85f\xe2\x80\xa8g\xc3\xa9h\xffi'
    assert _unescape(_probe._payload_text(payload)) == payload


def test_main_exits_130_on_an_interrupt(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(_args: argparse.Namespace) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(_probe, "main", interrupted)
    assert main(["probe"]) == 130


# --- logic -----------------------------------------------------------------

_MINI_PATH = Path(__file__).parent / "data" / "mini_bundle.js"
_MINI = _MINI_PATH.read_bytes()
_MINI_SHA256 = hashlib.sha256(_MINI).hexdigest()
_FETCHED = FetchedBundle(asset="index-Ab12_c.js", data=_MINI, sha256=_MINI_SHA256)
_REF = BundleRef(asset=_FETCHED.asset, sha256=_FETCHED.sha256)
_ADMIN_CONN = Connection(host="h", port=1883, username=None, password="p")
_CAPTURED = LogicSnapshot(
    captured_at=datetime(2026, 11, 19, 10, 0, 0, tzinfo=UTC),
    library="0.81.0",
    server_version="4.1.2",
    bundle=None,
    device_list={"devices": [{"macProd": 1, "macUser": 1, "conditions": "AA=="}]},
    data={"List": [{"id": 1, "key": "k", "type": 0, "value": "v"}]},
    flag_conditions={"List": []},
    scenes={"List": []},
    objects=(
        SnapshotObject(
            id=64, name="\u0141azienka", kind="przekaznik", leaf="leaf_0_1_257_2_0"
        ),
    ),
)


def _logic_args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(["logic", *argv])


def _catalogue_args(*argv: str) -> argparse.Namespace:
    return _logic_args("catalogue", *argv)


def _snapshot_args(*argv: str) -> argparse.Namespace:
    return _logic_args("snapshot", *argv)


def _logic_parser() -> argparse.ArgumentParser:
    (commands,) = [
        a for a in build_parser()._actions if isinstance(a, argparse._SubParsersAction)
    ]
    parser: argparse.ArgumentParser = commands.choices["logic"]
    return parser


def _forbidden(*_args: object) -> NoReturn:
    pytest.fail("the command reached a step it must not reach")


def _fetching(
    result: FetchedBundle | BundleFetchError, hosts: list[str]
) -> Callable[[str], FetchedBundle]:
    def fetch(host: str) -> FetchedBundle:
        hosts.append(host)
        if isinstance(result, BundleFetchError):
            raise result
        return result

    return fetch


def _names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


_CHANGED = _MINI.replace(b'name:"IO_TYPE_NAME"', b"")
_CHANGED_SHA256 = hashlib.sha256(_CHANGED).hexdigest()


@pytest.fixture
def cache_env(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    """An environment whose default cache lies outside the test's ``tmp_path``."""
    return {"XDG_CACHE_HOME": str(tmp_path_factory.mktemp("xdg"))}


@pytest.fixture
def read_only_cache(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """A cache directory that reads as empty and refuses every write."""
    cache = tmp_path_factory.mktemp("read-only-cache")
    cache.chmod(0o500)
    yield cache
    cache.chmod(0o700)


@pytest.fixture
def blocked_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A file in place of the cache directory."""
    blocker = tmp_path_factory.mktemp("blocked") / "cache"
    blocker.write_text("", encoding="utf-8")
    return blocker


def test_logic_needs_a_subcommand() -> None:
    with pytest.raises(SystemExit) as exc:
        main(["logic"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("catalogue",),
        ("snapshot",),
        ("decode", "--snapshot", "s.json"),
        ("check", "--graph", "g.json"),
        ("analyze", "--out-dir", "d"),
        ("leaves", "--snapshot", "s.json"),
        ("plan", "--snapshot", "s.json", "--change", "c.json", "--out", "p.json"),
    ],
)
def test_every_logic_parser_shows_examples(path: tuple[str, ...]) -> None:
    parser = _logic_args(*path).command_parser if path else _logic_parser()
    assert "examples:" in parser.format_help()


@pytest.mark.parametrize(
    "path",
    [
        ("snapshot",),
        ("decode", "--snapshot", "s.json"),
        ("check", "--graph", "g.json"),
        ("leaves", "--snapshot", "s.json"),
        ("plan", "--snapshot", "s.json", "--change", "c.json", "--out", "p.json"),
    ],
    ids=["snapshot", "decode", "check", "leaves", "plan"],
)
def test_each_out_file_is_readable_by_its_owner_only(path: tuple[str, ...]) -> None:
    parser = _logic_args(*path).command_parser
    (out,) = (a for a in parser._actions if "--out" in a.option_strings)
    assert out.help is not None
    assert "readable by its owner only" in out.help


@pytest.mark.parametrize(
    "argv", [("snapshot",), ("analyze", "--out-dir", "d")], ids=["snapshot", "analyze"]
)
def test_the_admin_commands_take_no_username(argv: tuple[str, ...]) -> None:
    parser = _logic_args(*argv).command_parser
    assert "--username" not in {s for a in parser._actions for s in a.option_strings}
    with pytest.raises(SystemExit) as exc:
        main(["logic", *argv, "--username", "x"])
    assert exc.value.code == 2


def test_logic_catalogue_defaults() -> None:
    a = _catalogue_args()
    assert (a.host, a.bundle, a.refresh, a.out, a.cache_dir) == (
        None,
        None,
        False,
        None,
        None,
    )


def test_logic_snapshot_defaults() -> None:
    a = _snapshot_args()
    assert (a.host, a.port, a.password_stdin, a.out, a.cache_dir) == (
        None,
        None,
        False,
        None,
        None,
    )


# --- logic catalogue -------------------------------------------------------


def test_logic_catalogue_reads_a_bundle_file_and_caches_the_catalogue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    out = tmp_path / "c.json"
    args = _catalogue_args(
        "--bundle", str(_MINI_PATH), "--cache-dir", str(cache), "--out", str(out)
    )
    expected = extract_catalogue(_MINI)
    assert _logic.run_catalogue(args, {}, fetch=_forbidden) == 0
    assert load_catalogue(out.read_text(encoding="utf-8")) == expected
    assert (cache / f"{_MINI_SHA256}.json").is_file()
    assert cached_bundle(cache, _MINI_SHA256) == _MINI

    out.unlink()
    monkeypatch.setattr(_logic, "extract_catalogue", _forbidden)
    assert _logic.run_catalogue(args, {}, fetch=_forbidden) == 0
    assert load_catalogue(out.read_text(encoding="utf-8")) == expected

    extracted: list[bytes] = []

    def counting(bundle: bytes) -> Catalogue:
        extracted.append(bundle)
        return extract_catalogue(bundle)

    monkeypatch.setattr(_logic, "extract_catalogue", counting)
    refresh = _catalogue_args(
        "--bundle",
        str(_MINI_PATH),
        "--cache-dir",
        str(cache),
        "--out",
        str(out),
        "--refresh",
    )
    assert _logic.run_catalogue(refresh, {}, fetch=_forbidden) == 0
    assert extracted == [_MINI]
    assert load_catalogue(out.read_text(encoding="utf-8")) == expected


@pytest.mark.parametrize(
    ("argv", "host"), [((), "env-host"), (("--host", "flag-host"), "flag-host")]
)
def test_logic_catalogue_downloads_the_bundle_without_a_bundle_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    argv: tuple[str, ...],
    host: str,
) -> None:
    hosts: list[str] = []
    args = _catalogue_args(*argv, "--cache-dir", str(tmp_path))
    fetch = _fetching(_FETCHED, hosts)
    assert _logic.run_catalogue(args, {"AMPIO_HOST": "env-host"}, fetch=fetch) == 0
    assert hosts == [host]
    assert load_catalogue(capsys.readouterr().out) == extract_catalogue(_MINI)
    assert cached_bundle(tmp_path, _MINI_SHA256) == _MINI


def test_logic_catalogue_caches_under_the_default_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _catalogue_args("--bundle", str(_MINI_PATH))
    assert _logic.run_catalogue(args, {"XDG_CACHE_HOME": str(tmp_path)}) == 0
    entry = tmp_path / "ampio-mqtt" / "catalogue" / f"{_MINI_SHA256}.json"
    assert entry.is_file()
    assert cached_bundle(entry.parent, _MINI_SHA256) == _MINI
    assert load_catalogue(capsys.readouterr().out).bundle_sha256 == _MINI_SHA256


def test_logic_catalogue_exits_0_when_the_reader_closes_stdout_early(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read, write = os.pipe()
    os.close(read)
    with open(write, "wb") as pipe:
        monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(pipe, encoding="utf-8"))
        args = _catalogue_args(
            "--bundle", str(_MINI_PATH), "--cache-dir", str(tmp_path)
        )
        assert _logic.run_catalogue(args, {}, fetch=_forbidden) == 0
        assert os.path.samestat(os.fstat(write), os.stat(os.devnull))
        monkeypatch.undo()
    assert capsys.readouterr().err == ""


def test_a_reader_that_closes_early_leaves_no_traceback(tmp_path: Path) -> None:
    read, write = os.pipe()
    os.close(read)
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; from ampio_mqtt.cli import main; sys.exit(main())",
                "logic",
                "catalogue",
                "--bundle",
                str(_MINI_PATH),
                "--cache-dir",
                str(tmp_path),
            ],
            stdout=write,
            stderr=subprocess.PIPE,
            check=False,
        )
    finally:
        os.close(write)
    assert (result.returncode, result.stderr) == (0, b"")


def test_importing_the_cli_does_not_build_the_download_opener() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import ampio_mqtt.cli, ampio_mqtt.cli._bundle as b; "
                "assert b._opener.cache_info().currsize == 0"
            ),
        ],
        capture_output=True,
        check=False,
    )
    assert (result.returncode, result.stderr) == (0, b"")


def test_logic_catalogue_without_a_bundle_or_a_host_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AMPIO_HOST", raising=False)
    with pytest.raises(SystemExit) as exc:
        main(["logic", "catalogue"])
    assert exc.value.code == 2
    assert "missing --bundle" in capsys.readouterr().err


def test_logic_catalogue_exits_4_for_an_unreadable_bundle_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.js"
    args = _catalogue_args("--bundle", str(missing), "--cache-dir", str(tmp_path))
    assert _logic.run_catalogue(args, {}, fetch=_forbidden) == EXIT_INPUT
    err = capsys.readouterr().err
    assert err.startswith("logic catalogue: cannot read --bundle ")
    assert err.count("\n") == 1


def test_logic_catalogue_exits_4_for_a_corrupt_cache_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = tmp_path / f"{_MINI_SHA256}.json"
    entry.write_text("not json", encoding="utf-8")
    argv = ("--bundle", str(_MINI_PATH), "--cache-dir", str(tmp_path))
    assert _logic.run_catalogue(_catalogue_args(*argv), {}) == EXIT_INPUT
    err = capsys.readouterr().err
    assert err.startswith("logic catalogue: ")
    assert "--refresh" in err
    assert err.count("\n") == 1

    assert _logic.run_catalogue(_catalogue_args(*argv, "--refresh"), {}) == 0
    assert cached_catalogue(tmp_path, _MINI_SHA256) == extract_catalogue(_MINI)


def test_logic_catalogue_exits_3_for_a_bundle_that_changed_shape(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = tmp_path / "input" / "changed.js"
    changed.parent.mkdir()
    changed.write_bytes(_CHANGED)
    work = tmp_path / "work"
    work.mkdir()
    out = work / "c.json"
    out.write_text("old\n", encoding="utf-8")
    cache = tmp_path / "cache"
    args = _catalogue_args(
        "--bundle", str(changed), "--cache-dir", str(cache), "--out", str(out)
    )
    assert _logic.run_catalogue(args, {}) == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic catalogue: ")
    assert err.count("\n") == 1
    assert _names(work) == ["c.json"]
    assert out.read_text(encoding="utf-8") == "old\n"
    assert _names(cache) == [f"{_CHANGED_SHA256}.js"]


def test_logic_catalogue_exits_1_when_the_download_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    error = BundleFetchError("cannot read http://h/: refused")
    args = _catalogue_args("--host", "h", "--cache-dir", str(tmp_path))
    assert _logic.run_catalogue(args, {}, fetch=_fetching(error, [])) == 1
    assert (
        capsys.readouterr().err == "logic catalogue: cannot read http://h/: refused\n"
    )


def test_logic_catalogue_warns_and_succeeds_when_the_cache_cannot_be_written(
    read_only_cache: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _catalogue_args(
        "--bundle", str(_MINI_PATH), "--cache-dir", str(read_only_cache)
    )
    assert _logic.run_catalogue(args, {}) == 0
    captured = capsys.readouterr()
    assert load_catalogue(captured.out) == extract_catalogue(_MINI)
    bundle, catalogue = captured.err.splitlines()
    assert bundle.startswith("logic catalogue: cannot cache the bundle: ")
    assert catalogue.startswith("logic catalogue: cannot cache the catalogue: ")
    assert _names(read_only_cache) == []


@pytest.mark.parametrize(
    ("refresh", "code", "last"),
    [
        ((), EXIT_INPUT, "logic catalogue: cannot use the cache entry "),
        (("--refresh",), 0, "logic catalogue: cannot cache the catalogue: "),
    ],
    ids=["cached", "refresh"],
)
def test_logic_catalogue_with_a_file_in_place_of_the_cache_dir(
    blocked_cache: Path,
    capsys: pytest.CaptureFixture[str],
    refresh: tuple[str, ...],
    code: int,
    last: str,
) -> None:
    args = _catalogue_args(
        "--bundle", str(_MINI_PATH), "--cache-dir", str(blocked_cache), *refresh
    )
    assert _logic.run_catalogue(args, {}) == code
    captured = capsys.readouterr()
    bundle, error = captured.err.splitlines()
    assert bundle.startswith("logic catalogue: cannot cache the bundle: ")
    assert error.startswith(last)
    if code == 0:
        assert load_catalogue(captured.out) == extract_catalogue(_MINI)
    else:
        assert captured.out == ""


def test_logic_catalogue_refuses_an_unopenable_out_before_any_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_logic, "extract_catalogue", _forbidden)
    out = tmp_path / "missing-dir" / "c.json"
    args = _catalogue_args(
        "--host", "h", "--cache-dir", str(tmp_path), "--out", str(out)
    )
    with pytest.raises(UsageError, match="--out"):
        _logic.run_catalogue(args, {}, fetch=_forbidden)


def test_logic_catalogue_refuses_an_out_it_cannot_replace(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    out = work / "c.json"

    def fetch(_host: str) -> FetchedBundle:
        out.mkdir()
        return _FETCHED

    args = _catalogue_args(
        "--host", "h", "--cache-dir", str(tmp_path / "cache"), "--out", str(out)
    )
    with pytest.raises(UsageError, match="cannot write --out"):
        _logic.run_catalogue(args, {}, fetch=fetch)
    assert _names(work) == ["c.json"]
    assert out.is_dir()


_NO_FILE: list[Callable[[Path], str]] = [lambda _tmp: "", lambda tmp: str(tmp)]


@pytest.mark.parametrize("out", _NO_FILE, ids=["empty", "directory"])
def test_logic_catalogue_refuses_an_out_that_names_no_file_before_any_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, out: Callable[[Path], str]
) -> None:
    monkeypatch.setattr(_logic, "extract_catalogue", _forbidden)
    args = _catalogue_args(
        "--host", "h", "--cache-dir", str(tmp_path / "cache"), "--out", out(tmp_path)
    )
    with pytest.raises(UsageError, match="--out must name a file"):
        _logic.run_catalogue(args, {}, fetch=_forbidden)
    assert _names(tmp_path) == []


def test_an_interrupted_logic_catalogue_leaves_the_out_file_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_bundle: bytes) -> Catalogue:
        raise KeyboardInterrupt

    monkeypatch.setattr(_logic, "extract_catalogue", interrupted)
    work = tmp_path / "work"
    work.mkdir()
    out = work / "c.json"
    out.write_text("old\n", encoding="utf-8")
    argv = ["--bundle", str(_MINI_PATH), "--cache-dir", str(tmp_path / "cache")]
    assert main(["logic", "catalogue", *argv, "--out", str(out)]) == 130
    assert _names(work) == ["c.json"]
    assert out.read_text(encoding="utf-8") == "old\n"


# --- logic snapshot --------------------------------------------------------


class _FakeAdmin:
    """An admin client stand-in that records each call it receives."""

    def __init__(
        self,
        *,
        complete: bool = True,
        connect_error: AmpioError | None = None,
        capture_error: AmpioError | None = None,
        captured: LogicSnapshot = _CAPTURED,
    ) -> None:
        self.complete = complete
        self.connect_error = connect_error
        self.capture_error = capture_error
        self.captured = captured
        self.calls: list[str] = []
        self.connections: list[Connection] = []

    def factory(self, conn: Connection) -> AmpioAdminClient:
        self.connections.append(conn)
        return cast(AmpioAdminClient, self)

    async def connect(self) -> bool:
        self.calls.append("connect")
        if self.connect_error is not None:
            raise self.connect_error
        return self.complete

    async def capture_logic(self) -> LogicSnapshot:
        self.calls.append("capture_logic")
        if self.capture_error is not None:
            raise self.capture_error
        return self.captured

    async def disconnect(self) -> None:
        self.calls.append("disconnect")


def test_logic_snapshot_writes_an_owner_only_file_with_the_bundle_reference(
    tmp_path: Path, cache_env: dict[str, str]
) -> None:
    out = tmp_path / "snapshot.json"
    fake = _FakeAdmin()
    seen: list[list[str]] = []

    def fetch(host: str) -> FetchedBundle:
        assert host == "h"
        seen.append(_names(tmp_path))
        return _FETCHED

    args = _snapshot_args("--out", str(out))
    assert (
        _logic.run_snapshot(
            args, _ADMIN_CONN, cache_env, fetch=fetch, client_factory=fake.factory
        )
        == 0
    )
    ((temp,),) = seen
    assert temp.startswith(".snapshot.json.")
    assert temp.endswith(".tmp")
    assert fake.connections == [_ADMIN_CONN]
    assert fake.calls == ["connect", "capture_logic", "disconnect"]
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    loaded = load_snapshot(out.read_text(encoding="utf-8"))
    assert loaded.bundle == _REF
    assert loaded == dataclasses.replace(_CAPTURED, bundle=_REF)
    assert _names(tmp_path) == ["snapshot.json"]


def test_logic_snapshot_caches_the_bundle_under_the_default_directory(
    cache_env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = _logic.run_snapshot(
        _snapshot_args(),
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=_FakeAdmin().factory,
    )
    assert code == 0
    cache = default_cache_dir(cache_env)
    assert _names(cache) == [f"{_MINI_SHA256}.js"]
    assert cached_bundle(cache, _MINI_SHA256) == _MINI
    assert capsys.readouterr().err == ""


def test_logic_snapshot_caches_the_bundle_in_cache_dir(
    tmp_path: Path, cache_env: dict[str, str]
) -> None:
    cache = tmp_path / "cache"
    args = _snapshot_args("--cache-dir", str(cache), "--out", str(tmp_path / "s.json"))
    code = _logic.run_snapshot(
        args,
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=_FakeAdmin().factory,
    )
    assert code == 0
    assert _names(cache) == [f"{_MINI_SHA256}.js"]
    assert cached_bundle(cache, _MINI_SHA256) == _MINI
    assert not default_cache_dir(cache_env).exists()


@pytest.mark.parametrize("cache", ["read_only_cache", "blocked_cache"])
def test_logic_snapshot_warns_and_succeeds_when_the_cache_cannot_be_written(
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
    cache_env: dict[str, str],
    cache: str,
) -> None:
    directory: Path = request.getfixturevalue(cache)
    fake = _FakeAdmin()
    code = _logic.run_snapshot(
        _snapshot_args("--cache-dir", str(directory)),
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=fake.factory,
    )
    assert code == 0
    captured = capsys.readouterr()
    assert load_snapshot(captured.out).bundle == _REF
    assert captured.err.startswith("logic snapshot: cannot cache the bundle: ")
    assert captured.err.count("\n") == 1
    assert fake.calls == ["connect", "capture_logic", "disconnect"]


def test_logic_snapshot_replaces_a_readable_file_with_an_owner_only_one(
    tmp_path: Path, cache_env: dict[str, str]
) -> None:
    out = tmp_path / "snapshot.json"
    out.write_text("old\n", encoding="utf-8")
    out.chmod(0o644)
    args = _snapshot_args("--out", str(out))
    fetch = _fetching(_FETCHED, [])
    code = _logic.run_snapshot(
        args, _ADMIN_CONN, cache_env, fetch=fetch, client_factory=_FakeAdmin().factory
    )
    assert code == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert load_snapshot(out.read_text(encoding="utf-8")).bundle == _REF
    assert _names(tmp_path) == ["snapshot.json"]


def test_logic_snapshot_exits_1_when_discovery_does_not_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cache_env: dict[str, str]
) -> None:
    out = tmp_path / "snapshot.json"
    out.write_text("old\n", encoding="utf-8")
    fake = _FakeAdmin(complete=False)
    args = _snapshot_args("--out", str(out))
    fetch = _fetching(_FETCHED, [])
    code = _logic.run_snapshot(
        args, _ADMIN_CONN, cache_env, fetch=fetch, client_factory=fake.factory
    )
    assert code == 1
    assert capsys.readouterr().err == (
        "logic snapshot: discovery did not complete, "
        "so the list of objects is incomplete\n"
    )
    assert fake.calls == ["connect", "disconnect"]
    assert out.read_text(encoding="utf-8") == "old\n"
    assert _names(tmp_path) == ["snapshot.json"]


@pytest.mark.parametrize(
    ("failing", "calls"),
    [
        (
            lambda: _FakeAdmin(connect_error=AmpioAuthError("the broker refused it")),
            ["connect", "disconnect"],
        ),
        (
            lambda: _FakeAdmin(
                capture_error=AmpioTimeoutError("the broker refused it")
            ),
            ["connect", "capture_logic", "disconnect"],
        ),
    ],
)
def test_logic_snapshot_exits_1_when_the_broker_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    cache_env: dict[str, str],
    failing: Callable[[], _FakeAdmin],
    calls: list[str],
) -> None:
    fake = failing()
    out = tmp_path / "snapshot.json"
    out.write_text("old\n", encoding="utf-8")
    args = _snapshot_args("--out", str(out))
    fetch = _fetching(_FETCHED, [])
    code = _logic.run_snapshot(
        args, _ADMIN_CONN, cache_env, fetch=fetch, client_factory=fake.factory
    )
    assert code == 1
    assert capsys.readouterr().err == "logic snapshot: the broker refused it\n"
    assert fake.calls == calls
    assert out.read_text(encoding="utf-8") == "old\n"
    assert _names(tmp_path) == ["snapshot.json"]
    assert cached_bundle(default_cache_dir(cache_env), _MINI_SHA256) == _MINI


def test_logic_snapshot_exits_1_when_a_reply_cannot_be_written_as_utf8(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cache_env: dict[str, str]
) -> None:
    class Unwritable(_FakeAdmin):
        async def capture_logic(self) -> LogicSnapshot:
            self.calls.append("capture_logic")
            return dataclasses.replace(
                _CAPTURED, flag_conditions={"List": [{"name": "\ud800"}]}
            )

    fake = Unwritable()
    out = tmp_path / "snapshot.json"
    out.write_text("old\n", encoding="utf-8")
    args = _snapshot_args("--out", str(out))
    code = _logic.run_snapshot(
        args,
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=fake.factory,
    )
    assert code == 1
    captured = capsys.readouterr()
    assert captured.err == (
        "logic snapshot: the snapshot reply 'flag_conditions' holds a lone surrogate\n"
    )
    assert captured.out == ""
    assert fake.calls == ["connect", "capture_logic", "disconnect"]
    assert out.read_text(encoding="utf-8") == "old\n"
    assert _names(tmp_path) == ["snapshot.json"]


def test_logic_snapshot_exits_1_when_the_download_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], cache_env: dict[str, str]
) -> None:
    fake = _FakeAdmin()
    error = BundleFetchError("cannot read http://h/: refused")
    args = _snapshot_args("--out", str(tmp_path / "snapshot.json"))
    code = _logic.run_snapshot(
        args,
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(error, []),
        client_factory=fake.factory,
    )
    assert code == 1
    assert capsys.readouterr().err == "logic snapshot: cannot read http://h/: refused\n"
    assert fake.connections == []
    assert _names(tmp_path) == []


def test_logic_snapshot_writes_the_json_without_out(
    capsys: pytest.CaptureFixture[str], cache_env: dict[str, str]
) -> None:
    code = _logic.run_snapshot(
        _snapshot_args(),
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=_FakeAdmin().factory,
    )
    assert code == 0
    assert load_snapshot(capsys.readouterr().out).bundle == _REF


def test_logic_snapshot_refuses_an_unopenable_out_before_connecting(
    tmp_path: Path, cache_env: dict[str, str]
) -> None:
    args = _snapshot_args("--out", str(tmp_path / "missing-dir" / "snapshot.json"))
    with pytest.raises(UsageError, match="--out"):
        _logic.run_snapshot(
            args, _ADMIN_CONN, cache_env, fetch=_forbidden, client_factory=_forbidden
        )


def test_logic_snapshot_main_resolves_the_connection_without_an_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[Connection, Mapping[str, str]]] = []

    def run(
        _args: argparse.Namespace, conn: Connection, environ: Mapping[str, str]
    ) -> int:
        seen.append((conn, environ))
        return 0

    monkeypatch.setattr(_logic, "run_snapshot", run)
    for name, value in _ENV.items():
        monkeypatch.setenv(name, value)
    assert main(["logic", "snapshot", "--host", "flag-host"]) == 0
    assert seen == [(Connection("flag-host", 1884, None, "env-pass"), os.environ)]


def test_the_command_client_is_the_admin_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[tuple[str, str | None, int]] = []
    client = object()

    def admin(host: str, password: str | None, *, port: int) -> object:
        built.append((host, password, port))
        return client

    monkeypatch.setattr(_common, "AmpioAdminClient", admin)
    assert _common.admin_client(Connection("h", 1884, None, "pw")) is client
    assert built == [("h", "pw", 1884)]


@pytest.mark.parametrize("out", _NO_FILE, ids=["empty", "directory"])
def test_logic_snapshot_refuses_an_out_that_names_no_file_before_connecting(
    tmp_path: Path, cache_env: dict[str, str], out: Callable[[Path], str]
) -> None:
    args = _snapshot_args("--out", out(tmp_path))
    with pytest.raises(UsageError, match="--out must name a file"):
        _logic.run_snapshot(
            args, _ADMIN_CONN, cache_env, fetch=_forbidden, client_factory=_forbidden
        )
    assert _names(tmp_path) == []


def test_an_interrupted_snapshot_download_exits_130_before_any_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_host: str) -> FetchedBundle:
        signal.raise_signal(signal.SIGINT)
        pytest.fail("the interrupt did not stop the download")

    fake = _FakeAdmin()
    monkeypatch.setattr(
        _logic,
        "run_snapshot",
        functools.partial(
            _logic.run_snapshot, fetch=interrupted, client_factory=fake.factory
        ),
    )
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "snapshot.json"
    out.write_text("old\n", encoding="utf-8")
    assert main(["logic", "snapshot", "--host", "h", "--out", str(out)]) == 130
    assert fake.connections == []
    assert _names(tmp_path) == ["snapshot.json"]
    assert out.read_text(encoding="utf-8") == "old\n"


def test_logic_snapshot_writes_utf8_bytes_to_stdout_under_an_ascii_locale(
    monkeypatch: pytest.MonkeyPatch, cache_env: dict[str, str]
) -> None:
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii"))
    code = _logic.run_snapshot(
        _snapshot_args(),
        _ADMIN_CONN,
        cache_env,
        fetch=_fetching(_FETCHED, []),
        client_factory=_FakeAdmin().factory,
    )
    assert code == 0
    assert "\u0141azienka".encode() in raw.getvalue()
    assert load_snapshot(raw.getvalue().decode("utf-8")).objects == _CAPTURED.objects


# --- catalogue selection ---------------------------------------------------

_DECODE = "logic decode"


def _other_extractor() -> bytes:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    document["extractor"] = EXTRACTOR + 1
    return json.dumps(document).encode("utf-8")


@pytest.mark.parametrize("bundle", [_REF, None], ids=["matching", "no-bundle"])
def test_a_supplied_catalogue_is_selected(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    bundle: BundleRef | None,
) -> None:
    expected = extract_catalogue(_MINI)
    path = tmp_path / "catalogue.json"
    path.write_text(dump_catalogue(expected), encoding="utf-8")
    cache = tmp_path / "cache"
    monkeypatch.setattr(_files, "extract_catalogue", _forbidden)
    assert _files.select_catalogue(_DECODE, bundle, str(path), cache) == expected
    assert not cache.exists()
    assert capsys.readouterr().err == ""


def test_a_supplied_catalogue_of_another_bundle_exits_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "catalogue.json"
    path.write_text(dump_catalogue(extract_catalogue(_MINI)), encoding="utf-8")
    other = BundleRef(asset="index-Other.js", sha256="0" * 64)
    selected = _files.select_catalogue(_DECODE, other, str(path), tmp_path / "cache")
    assert selected == EXIT_INPUT
    assert capsys.readouterr().err == (
        "logic decode: the catalogue was read from another bundle\n"
    )


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (
            lambda: b"not json",
            "cannot use --catalogue {path!r}: the catalogue is not JSON",
        ),
        (
            _other_extractor,
            (
                f"cannot use --catalogue {{path!r}}: the catalogue was read by "
                f"extractor {EXTRACTOR + 1}, and this library reads extractor "
                f"{EXTRACTOR}"
            ),
        ),
        (lambda: b"\xff{}", "--catalogue {path!r} is not UTF-8 text"),
        (None, "cannot read --catalogue {path!r}: No such file or directory"),
    ],
    ids=["not-json", "other-extractor", "not-utf8", "missing"],
)
def test_a_supplied_catalogue_that_cannot_be_used_exits_4(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: Callable[[], bytes] | None,
    message: str,
) -> None:
    path = tmp_path / "catalogue.json"
    if content is not None:
        path.write_bytes(content())
    selected = _files.select_catalogue(_DECODE, _REF, str(path), tmp_path / "cache")
    assert selected == EXIT_INPUT
    assert capsys.readouterr().err == (
        f"logic decode: {message.format(path=str(path))}\n"
    )


def test_no_supplied_catalogue_and_no_bundle_exits_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_catalogue(tmp_path, extract_catalogue(_MINI))
    assert _files.select_catalogue(_DECODE, None, None, tmp_path) == EXIT_INPUT
    assert capsys.readouterr().err == (
        "logic decode: the snapshot names no bundle, so pass --catalogue\n"
    )


def test_the_cached_catalogue_is_selected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = extract_catalogue(_MINI)
    store_catalogue(tmp_path, expected)
    monkeypatch.setattr(_files, "cached_bundle", _forbidden)
    monkeypatch.setattr(_files, "extract_catalogue", _forbidden)
    assert _files.select_catalogue(_DECODE, _REF, None, tmp_path) == expected
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("stale", [False, True], ids=["no-entry", "other-extractor"])
def test_a_cached_bundle_is_extracted_and_its_catalogue_cached(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], stale: bool
) -> None:
    expected = extract_catalogue(_MINI)
    store_bundle(tmp_path, _MINI)
    if stale:
        (tmp_path / f"{_MINI_SHA256}.json").write_bytes(_other_extractor())
    assert _files.select_catalogue(_DECODE, _REF, None, tmp_path) == expected
    assert cached_catalogue(tmp_path, _MINI_SHA256) == expected
    assert capsys.readouterr().err == ""


def test_an_extracted_catalogue_the_cache_refuses_is_still_selected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cache = tmp_path / "cache"
    store_bundle(cache, _MINI)
    cache.chmod(0o500)
    try:
        selected = _files.select_catalogue(_DECODE, _REF, None, cache)
    finally:
        cache.chmod(0o700)
    assert selected == extract_catalogue(_MINI)
    err = capsys.readouterr().err
    assert err.startswith("logic decode: cannot cache the catalogue: ")
    assert err.count("\n") == 1
    assert _names(cache) == [f"{_MINI_SHA256}.js"]


def test_a_cached_bundle_that_changed_shape_exits_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_bundle(tmp_path, _CHANGED)
    changed = BundleRef(asset="index-Changed.js", sha256=_CHANGED_SHA256)
    assert _files.select_catalogue(_DECODE, changed, None, tmp_path) == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic decode: ")
    assert err.count("\n") == 1
    assert _names(tmp_path) == [f"{_CHANGED_SHA256}.js"]


@pytest.mark.parametrize(
    "bundle", [None, _MINI + b"\n"], ids=["nothing-cached", "other-bytes"]
)
def test_no_cached_catalogue_or_bundle_exits_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bundle: bytes | None
) -> None:
    cache = tmp_path / "cache"
    if bundle is not None:
        cache.mkdir()
        (cache / f"{_MINI_SHA256}.js").write_bytes(bundle)
    assert _files.select_catalogue(_DECODE, _REF, None, cache) == EXIT_INPUT
    assert capsys.readouterr().err == (
        "logic decode: no catalogue matches the snapshot's bundle\n"
    )


@pytest.mark.parametrize("suffix", [".json", ".js"], ids=["catalogue", "bundle"])
def test_a_cache_entry_that_cannot_be_read_exits_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], suffix: str
) -> None:
    entry = tmp_path / f"{_MINI_SHA256}{suffix}"
    entry.mkdir()
    assert _files.select_catalogue(_DECODE, _REF, None, tmp_path) == EXIT_INPUT
    err = capsys.readouterr().err
    assert err.startswith(
        f"logic decode: cannot use the cache entry for this bundle in {tmp_path}: "
    )
    assert err.endswith(f". Remove {entry} and run the command again\n")
    assert err.count("\n") == 1


def test_a_corrupt_cached_catalogue_names_its_file_to_remove(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = tmp_path / f"{_MINI_SHA256}.json"
    entry.write_text("not json", encoding="utf-8")
    assert _files.select_catalogue(_DECODE, _REF, None, tmp_path) == EXIT_INPUT
    assert capsys.readouterr().err == (
        f"logic decode: cannot use the cache entry for this bundle in {tmp_path}: "
        f"the catalogue is not JSON. Remove {entry} and run the command again\n"
    )


# --- logic decode ----------------------------------------------------------


_LACKING = extract_catalogue(_MINI)  # lacks members the decoders check
_DECODABLE = decodable(_LACKING)
_DESCRIPTION = {"created": 1765000000000, "description": "Hall"}
_LOGIC = dataclasses.replace(
    _CAPTURED,
    bundle=_REF,
    # Two modules with one user mac give an error finding.
    device_list={
        "devices": [
            {"macProd": 1, "macUser": 7, "conditions": "AA=="},
            {"macProd": 2, "macUser": 7, "conditions": "AA=="},
        ]
    },
    # A description row that matches no condition, with a key and a time to mask.
    data={
        "List": [
            {
                "id": 2,
                "key": "0|0x7|AA",
                "type": 0,
                "value": base64.b64encode(json.dumps(_DESCRIPTION).encode()).decode(),
            }
        ]
    },
)


def _decode_args(*argv: str) -> argparse.Namespace:
    return _logic_args("decode", *argv)


def _check_args(*argv: str) -> argparse.Namespace:
    return _logic_args("check", *argv)


def _snapshot_file(directory: Path, snapshot: LogicSnapshot = _LOGIC) -> Path:
    path = directory / "snapshot.json"
    path.write_text(dump_snapshot(snapshot), encoding="utf-8")
    return path


def _catalogue_file(directory: Path, catalogue: Catalogue = _DECODABLE) -> Path:
    path = directory / "catalogue.json"
    path.write_text(dump_catalogue(catalogue), encoding="utf-8")
    return path


def _graph_text(snapshot: LogicSnapshot = _LOGIC, *, reveal: bool = False) -> str:
    return dump_graph(decode(snapshot, _DECODABLE, library=__version__, reveal=reveal))


@pytest.fixture
def old_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An existing ``--out`` file, alone in its directory."""
    out = tmp_path_factory.mktemp("work") / "out.json"
    out.write_text("old\n", encoding="utf-8")
    return out


def _unchanged(out: Path) -> bool:
    """Whether ``out`` still holds its old text and no temporary file is left."""
    return _names(out.parent) == [out.name] and out.read_text(encoding="utf-8") == (
        "old\n"
    )


def test_logic_decode_defaults() -> None:
    a = _decode_args("--snapshot", "s.json")
    assert (a.snapshot, a.catalogue, a.reveal, a.out, a.cache_dir) == (
        "s.json",
        None,
        False,
        None,
        None,
    )


def test_logic_check_defaults() -> None:
    a = _check_args("--graph", "g.json")
    assert (a.graph, a.out) == ("g.json", None)


@pytest.mark.parametrize(
    ("command", "flag"), [("decode", "--snapshot"), ("check", "--graph")]
)
def test_logic_decode_and_check_need_their_input_file(
    capsys: pytest.CaptureFixture[str], command: str, flag: str
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["logic", command])
    assert exc.value.code == 2
    assert flag in capsys.readouterr().err


def test_logic_decode_writes_the_graph_with_the_cached_catalogue(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store_catalogue(tmp_path, _DECODABLE)
    monkeypatch.setattr(_files, "extract_catalogue", _forbidden)
    snapshot = _snapshot_file(tmp_path)
    args = _decode_args("--snapshot", str(snapshot), "--cache-dir", str(tmp_path))
    assert _logic.run_decode(args, {}) == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == (_graph_text(), "")
    assert load_graph(captured.out).document["library"] == __version__


def test_logic_decode_reads_the_default_cache(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    environ = {"XDG_CACHE_HOME": str(tmp_path)}
    store_catalogue(default_cache_dir(environ), _DECODABLE)
    args = _decode_args("--snapshot", str(_snapshot_file(tmp_path)))
    assert _logic.run_decode(args, environ) == 0
    assert capsys.readouterr().out == _graph_text()


@pytest.mark.parametrize("reveal", [False, True], ids=["masked", "revealed"])
def test_logic_decode_masks_by_default_and_reveal_writes_verbatim(
    tmp_path: Path, reveal: bool
) -> None:
    store_catalogue(tmp_path, _DECODABLE)
    out = tmp_path / "graph.json"
    argv = ["--snapshot", str(_snapshot_file(tmp_path)), "--cache-dir", str(tmp_path)]
    if reveal:
        argv.append("--reveal")
    assert _logic.run_decode(_decode_args(*argv, "--out", str(out)), {}) == 0
    text = out.read_text(encoding="utf-8")
    assert text == _graph_text(reveal=reveal)
    document = load_graph(text).document
    (orphan,) = document["orphan_descriptions"]
    found = (
        document["revealed"],
        document["snapshot"]["captured_at"],
        orphan["key"],
        orphan["created"],
    )
    if reveal:
        assert found == (
            True,
            "2026-11-19T10:00:00Z",
            "0|0x7|AA",
            "2025-12-06T05:46:40.000Z",
        )
    else:
        assert found == (False, "*** (20 chars)", "***", "*** (24 chars)")


def test_logic_decode_replaces_the_out_file_whole_with_an_owner_only_one(
    tmp_path: Path,
) -> None:
    store_catalogue(tmp_path, _DECODABLE)
    work = tmp_path / "work"
    work.mkdir()
    out = work / "graph.json"
    out.write_text("old\n" * 100_000, encoding="utf-8")
    out.chmod(0o644)
    args = _decode_args(
        "--snapshot",
        str(_snapshot_file(tmp_path)),
        "--cache-dir",
        str(tmp_path),
        "--out",
        str(out),
    )
    assert _logic.run_decode(args, {}) == 0
    assert out.read_text(encoding="utf-8") == _graph_text()
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert _names(work) == ["graph.json"]


def test_logic_decode_writes_utf8_bytes_to_stdout_under_an_ascii_locale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_catalogue(tmp_path, _DECODABLE)
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii"))
    snapshot = _snapshot_file(tmp_path)
    args = _decode_args("--snapshot", str(snapshot), "--cache-dir", str(tmp_path))
    assert _logic.run_decode(args, {}) == 0
    assert "\u0141azienka".encode() in raw.getvalue()
    assert raw.getvalue() == _graph_text().encode("utf-8")


@pytest.mark.parametrize("bundle", [_REF, None], ids=["matching", "no-bundle"])
def test_logic_decode_takes_a_supplied_catalogue(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    bundle: BundleRef | None,
) -> None:
    monkeypatch.setattr(_files, "extract_catalogue", _forbidden)
    snapshot = dataclasses.replace(_LOGIC, bundle=bundle)
    cache = tmp_path / "cache"
    args = _decode_args(
        "--snapshot",
        str(_snapshot_file(tmp_path, snapshot)),
        "--catalogue",
        str(_catalogue_file(tmp_path)),
        "--cache-dir",
        str(cache),
    )
    assert _logic.run_decode(args, {}) == 0
    assert capsys.readouterr().out == _graph_text(snapshot)
    assert not cache.exists()


def test_logic_decode_exits_3_for_a_cached_bundle_that_changed_shape(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_out: Path
) -> None:
    cache = tmp_path / "cache"
    store_bundle(cache, _CHANGED)
    changed = BundleRef(asset="index-Changed.js", sha256=_CHANGED_SHA256)
    snapshot = _snapshot_file(tmp_path, dataclasses.replace(_LOGIC, bundle=changed))
    args = _decode_args(
        "--snapshot", str(snapshot), "--cache-dir", str(cache), "--out", str(old_out)
    )
    assert _logic.run_decode(args, {}) == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic decode: ")
    assert err.count("\n") == 1
    assert _unchanged(old_out)


@pytest.mark.parametrize("source", ["cached-bundle", "cached-catalogue", "supplied"])
def test_logic_decode_exits_3_for_a_catalogue_that_lacks_a_member(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_out: Path, source: str
) -> None:
    cache = tmp_path / "cache"
    argv = ["--snapshot", str(_snapshot_file(tmp_path)), "--cache-dir", str(cache)]
    if source == "cached-bundle":
        store_bundle(cache, _MINI)
    elif source == "cached-catalogue":
        store_catalogue(cache, _LACKING)
    else:
        argv += ["--catalogue", str(_catalogue_file(tmp_path, _LACKING))]
    args = _decode_args(*argv, "--out", str(old_out))
    assert _logic.run_decode(args, {}) == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic decode: the catalogue lacks the members ")
    assert err.count("\n") == 1
    assert _unchanged(old_out)
    if source == "cached-bundle":
        assert cached_catalogue(cache, _MINI_SHA256) == _LACKING


@pytest.mark.parametrize(
    ("bundle", "catalogue", "message"),
    [
        (
            _REF,
            lambda: b"not json",
            "cannot use --catalogue {catalogue!r}: the catalogue is not JSON",
        ),
        (
            _REF,
            _other_extractor,
            (
                f"cannot use --catalogue {{catalogue!r}}: the catalogue was read by "
                f"extractor {EXTRACTOR + 1}, and this library reads extractor "
                f"{EXTRACTOR}"
            ),
        ),
        (
            _REF,
            lambda: dump_catalogue(
                dataclasses.replace(_DECODABLE, bundle_sha256="0" * 64)
            ).encode("utf-8"),
            "the catalogue was read from another bundle",
        ),
        (None, None, "the snapshot names no bundle, so pass --catalogue"),
        (_REF, None, "no catalogue matches the snapshot's bundle"),
    ],
    ids=["malformed", "other-extractor", "another-bundle", "no-bundle", "not-cached"],
)
def test_logic_decode_exits_4_for_each_catalogue_refusal(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old_out: Path,
    bundle: BundleRef | None,
    catalogue: Callable[[], bytes] | None,
    message: str,
) -> None:
    snapshot = _snapshot_file(tmp_path, dataclasses.replace(_LOGIC, bundle=bundle))
    argv = ["--snapshot", str(snapshot), "--cache-dir", str(tmp_path / "cache")]
    path = tmp_path / "catalogue.json"
    if catalogue is not None:
        path.write_bytes(catalogue())
        argv += ["--catalogue", str(path)]
    args = _decode_args(*argv, "--out", str(old_out))
    assert _logic.run_decode(args, {}) == EXIT_INPUT
    assert capsys.readouterr().err == (
        f"logic decode: {message.format(catalogue=str(path))}\n"
    )
    assert _unchanged(old_out)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "cannot read --snapshot {path!r}: No such file or directory"),
        (lambda: b"\xff{}", "--snapshot {path!r} is not UTF-8 text"),
        (
            lambda: b"not json",
            "cannot use --snapshot {path!r}: the snapshot is not JSON",
        ),
        (
            lambda: dump_catalogue(_DECODABLE).encode("utf-8"),
            (
                "cannot use --snapshot {path!r}: unknown snapshot format None, "
                "expected 'ampio-logic-snapshot/1'"
            ),
        ),
    ],
    ids=["missing", "not-utf8", "not-json", "not-a-snapshot"],
)
def test_logic_decode_exits_4_for_a_snapshot_it_cannot_use(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    old_out: Path,
    content: Callable[[], bytes] | None,
    message: str,
) -> None:
    monkeypatch.setattr(_logic, "select_catalogue", _forbidden)
    path = tmp_path / "snapshot.json"
    if content is not None:
        path.write_bytes(content())
    args = _decode_args(
        "--snapshot",
        str(path),
        "--cache-dir",
        str(tmp_path / "cache"),
        "--out",
        str(old_out),
    )
    assert _logic.run_decode(args, {}) == EXIT_INPUT
    assert capsys.readouterr().err == (
        f"logic decode: {message.format(path=str(path))}\n"
    )
    assert _unchanged(old_out)


@pytest.mark.parametrize(
    ("command", "flag"), [("decode", "--snapshot"), ("check", "--graph")]
)
def test_logic_decode_and_check_refuse_an_unopenable_out_before_reading_input(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    flag: str,
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    missing = tmp_path / "missing.json"
    out = tmp_path / "missing-dir" / "out.json"
    with pytest.raises(SystemExit) as exc:
        main(["logic", command, flag, str(missing), "--out", str(out)])
    assert exc.value.code == 2
    last = capsys.readouterr().err.splitlines()[-1]
    assert last.startswith(f"ampio-mqtt logic {command}: error: cannot open --out ")
    assert _names(tmp_path) == []


def test_logic_decode_main_passes_the_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Mapping[str, str]] = []

    def run(_args: argparse.Namespace, environ: Mapping[str, str]) -> int:
        seen.append(environ)
        return 0

    monkeypatch.setattr(_logic, "run_decode", run)
    assert main(["logic", "decode", "--snapshot", "s.json"]) == 0
    (environ,) = seen
    assert environ is os.environ


# --- logic check -----------------------------------------------------------


def _graph_file(directory: Path, text: str | bytes | None = None) -> Path:
    path = directory / "graph.json"
    found = _graph_text() if text is None else text
    path.write_bytes(found.encode("utf-8") if isinstance(found, str) else found)
    return path


def _findings_text(graph_text: str, *, revealed: bool) -> str:
    findings = check(load_graph(graph_text))
    return dump_findings(findings, library=__version__, revealed=revealed)


@pytest.mark.parametrize("reveal", [False, True], ids=["masked", "revealed"])
def test_logic_check_writes_the_findings_and_exits_0(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], reveal: bool
) -> None:
    text = _graph_text(reveal=reveal)
    args = _check_args("--graph", str(_graph_file(tmp_path, text)))
    assert _logic.run_check(args) == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == (
        _findings_text(text, revealed=reveal),
        "",
    )
    document = json.loads(captured.out)
    assert (document["library"], document["graph"]) == (
        __version__,
        {"revealed": reveal},
    )
    assert "error" in {finding["severity"] for finding in document["findings"]}


def test_logic_check_replaces_the_out_file_whole_with_an_owner_only_one(
    tmp_path: Path,
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    out = work / "findings.json"
    out.write_text("old\n" * 100_000, encoding="utf-8")
    out.chmod(0o644)
    args = _check_args("--graph", str(_graph_file(tmp_path)), "--out", str(out))
    assert _logic.run_check(args) == 0
    assert out.read_text(encoding="utf-8") == _findings_text(
        _graph_text(), revealed=False
    )
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert _names(work) == ["findings.json"]


def test_logic_check_runs_from_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["logic", "check", "--graph", str(_graph_file(tmp_path))]) == 0
    assert capsys.readouterr().out == _findings_text(_graph_text(), revealed=False)


def _graph_without(name: str) -> bytes:
    document = json.loads(_graph_text())
    del document[name]
    return json.dumps(document).encode("utf-8")


def _graph_with(name: str, value: object) -> bytes:
    document = json.loads(_graph_text())
    document[name] = value
    return json.dumps(document).encode("utf-8")


def _graph_with_a_lone_surrogate() -> bytes:
    """A graph whose first module mac, a finding subject, holds a lone
    surrogate as a JSON escape."""
    document = json.loads(_graph_text())
    document["modules"][0]["mac"] = "0x1\ud800"
    return json.dumps(document).encode("utf-8")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (None, "cannot read --graph {path!r}: No such file or directory"),
        (lambda: b"\xff{}", "--graph {path!r} is not UTF-8 text"),
        (lambda: b"not json", "cannot use --graph {path!r}: the graph is not JSON"),
        (
            lambda: dump_snapshot(_LOGIC).encode("utf-8"),
            (
                "cannot use --graph {path!r}: unknown graph schema None, "
                "expected 'ampio-logic-graph/1'"
            ),
        ),
        (
            lambda: _graph_with("modules", "x"),
            "cannot use --graph {path!r}: the graph's modules is not a list",
        ),
        (
            lambda: _graph_without("revealed"),
            "cannot use --graph {path!r}: the graph's revealed is not a bool",
        ),
        (
            lambda: _graph_with("revealed", 1),
            "cannot use --graph {path!r}: the graph's revealed is not a bool",
        ),
        (
            _graph_with_a_lone_surrogate,
            "cannot use --graph {path!r}: the graph holds a lone surrogate",
        ),
    ],
    ids=[
        "missing",
        "not-utf8",
        "not-json",
        "not-a-graph",
        "unusable-field",
        "no-revealed",
        "revealed-not-a-bool",
        "lone-surrogate",
    ],
)
def test_logic_check_exits_4_for_a_graph_it_cannot_use(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    old_out: Path,
    content: Callable[[], bytes] | None,
    message: str,
) -> None:
    path = tmp_path / "graph.json"
    if content is not None:
        path.write_bytes(content())
    args = _check_args("--graph", str(path), "--out", str(old_out))
    assert _logic.run_check(args) == EXIT_INPUT
    assert capsys.readouterr().err == (
        f"logic check: {message.format(path=str(path))}\n"
    )
    assert _unchanged(old_out)


# --- logic analyze ---------------------------------------------------------

_ANALYZE = "logic analyze"
# The order in which the command writes its files.
_WRITTEN = ("snapshot.json", "graph.json", "findings.json")
_FILES = sorted(_WRITTEN)
# The capture as the client returns it, before the command adds the bundle.
_LIVE = dataclasses.replace(_LOGIC, bundle=None)


def _analyze_args(*argv: str) -> argparse.Namespace:
    return _logic_args("analyze", *argv)


def _analyze(
    out_dir: Path,
    cache: Path,
    *argv: str,
    fake: _FakeAdmin | None = None,
    fetch: Callable[[str], FetchedBundle] | None = None,
) -> int:
    """Run ``logic analyze`` into ``out_dir``, with ``cache`` as its cache."""
    args = _analyze_args("--out-dir", str(out_dir), "--cache-dir", str(cache), *argv)
    return _logic.run_analyze(
        args,
        _ADMIN_CONN,
        {},
        fetch=_fetching(_FETCHED, []) if fetch is None else fetch,
        client_factory=(_FakeAdmin(captured=_LIVE) if fake is None else fake).factory,
    )


def _written(out_dir: Path) -> tuple[str, ...]:
    return tuple((out_dir / name).read_text(encoding="utf-8") for name in _WRITTEN)


def _expected(*, reveal: bool = False) -> tuple[str, ...]:
    """What ``logic snapshot``, ``logic decode`` and ``logic check`` write for
    the capture, one command after the other."""
    snapshot = dump_snapshot(_LOGIC)
    graph = _graph_text(load_snapshot(snapshot), reveal=reveal)
    return snapshot, graph, _findings_text(graph, revealed=reveal)


@pytest.fixture
def old_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An ``--out-dir`` that holds the three files of an earlier run."""
    directory = tmp_path_factory.mktemp("analysis")
    for name in _FILES:
        (directory / name).write_text("old\n", encoding="utf-8")
    return directory


def _kept(directory: Path) -> bool:
    """Whether ``directory`` holds only its old files, with their old text."""
    return _names(directory) == _FILES and all(
        (directory / name).read_text(encoding="utf-8") == "old\n" for name in _FILES
    )


def test_logic_analyze_defaults() -> None:
    a = _analyze_args("--out-dir", "d")
    assert (a.host, a.port, a.password_stdin, a.out_dir, a.reveal, a.cache_dir) == (
        None,
        None,
        False,
        "d",
        False,
        None,
    )


def test_logic_analyze_needs_out_dir(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["logic", "analyze", "--host", "h"])
    assert exc.value.code == 2
    assert "--out-dir" in capsys.readouterr().err


@pytest.mark.parametrize("reveal", [False, True], ids=["masked", "revealed"])
def test_logic_analyze_writes_what_the_three_commands_write(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    reveal: bool,
) -> None:
    cache = tmp_path / "cache"
    store_catalogue(cache, _DECODABLE)
    monkeypatch.setattr(_files, "extract_catalogue", _forbidden)
    out_dir = tmp_path / "analysis"
    fake = _FakeAdmin(captured=_LIVE)
    argv = ("--reveal",) if reveal else ()
    assert _analyze(out_dir, cache, *argv, fake=fake) == 0
    assert capsys.readouterr() == ("", "")
    assert fake.connections == [_ADMIN_CONN]
    assert fake.calls == ["connect", "capture_logic", "disconnect"]
    assert cached_bundle(cache, _MINI_SHA256) == _MINI
    assert _written(out_dir) == _expected(reveal=reveal)
    assert _names(out_dir) == _FILES
    for name in _FILES:
        assert stat.S_IMODE((out_dir / name).stat().st_mode) == 0o600
    findings = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    assert findings["graph"] == {"revealed": reveal}
    # An error finding does not fail the run.
    assert "error" in {finding["severity"] for finding in findings["findings"]}


def test_logic_analyze_runs_its_steps_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    out_dir = tmp_path / "new" / "analysis"
    log: list[str] = []

    def note(step: str) -> None:
        names = _names(out_dir)
        temporary = [name for name in names if name.endswith(".tmp")]
        log.append(f"{step}: {len(names) - len(temporary)} files")
        assert sorted(name.split(".")[1] for name in temporary) == [
            "findings",
            "graph",
            "snapshot",
        ]

    def fetch(host: str) -> FetchedBundle:
        assert host == "h"
        note("fetch")
        return _FETCHED

    class Capturing(_FakeAdmin):
        async def capture_logic(self) -> LogicSnapshot:
            note("capture")
            assert cached_bundle(cache, _MINI_SHA256) == _MINI
            return await super().capture_logic()

    def extract(data: bytes) -> Catalogue:
        note("extract")
        assert data == _MINI
        return _DECODABLE

    def decoding(
        snapshot: LogicSnapshot, catalogue: Catalogue, *, library: str, reveal: bool
    ) -> object:
        note("decode")
        assert snapshot.bundle == _REF
        return decode(snapshot, catalogue, library=library, reveal=reveal)

    def checking(graph: Any) -> object:
        note("check")
        return check(graph)

    monkeypatch.setattr(_files, "extract_catalogue", extract)
    monkeypatch.setattr(_logic, "decode", decoding)
    monkeypatch.setattr(_logic, "check", checking)
    fake = Capturing(captured=_LIVE)
    assert _analyze(out_dir, cache, fake=fake, fetch=fetch) == 0
    assert log == [
        "fetch: 0 files",
        "capture: 0 files",
        "extract: 0 files",
        "decode: 0 files",
        "check: 0 files",
    ]
    assert cached_catalogue(cache, _MINI_SHA256) == _DECODABLE
    assert _names(out_dir) == _FILES
    assert _written(out_dir) == _expected()


def test_logic_analyze_replaces_earlier_files_whole_with_owner_only_ones(
    tmp_path: Path,
) -> None:
    cache = tmp_path / "cache"
    store_catalogue(cache, _DECODABLE)
    out_dir = tmp_path / "analysis"
    out_dir.mkdir()
    for name in _FILES:
        (out_dir / name).write_text("old\n" * 100_000, encoding="utf-8")
        (out_dir / name).chmod(0o644)
    (out_dir / "notes.txt").write_text("kept\n", encoding="utf-8")
    assert _analyze(out_dir, cache) == 0
    assert _written(out_dir) == _expected()
    for name in _FILES:
        assert stat.S_IMODE((out_dir / name).stat().st_mode) == 0o600
    assert _names(out_dir) == sorted([*_FILES, "notes.txt"])
    assert (out_dir / "notes.txt").read_text(encoding="utf-8") == "kept\n"


@pytest.mark.parametrize(
    ("fetched", "fake", "calls", "message"),
    [
        (
            BundleFetchError("cannot read http://h/: refused"),
            lambda: _FakeAdmin(),
            [],
            "cannot read http://h/: refused",
        ),
        (
            _FETCHED,
            lambda: _FakeAdmin(connect_error=AmpioAuthError("the broker refused it")),
            ["connect", "disconnect"],
            "the broker refused it",
        ),
        (
            _FETCHED,
            lambda: _FakeAdmin(capture_error=AmpioTimeoutError("no reply came")),
            ["connect", "capture_logic", "disconnect"],
            "no reply came",
        ),
        (
            _FETCHED,
            lambda: _FakeAdmin(complete=False),
            ["connect", "disconnect"],
            "discovery did not complete, so the list of objects is incomplete",
        ),
    ],
    ids=["download", "connection", "reply", "discovery"],
)
def test_logic_analyze_exits_1_and_writes_no_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    old_dir: Path,
    fetched: FetchedBundle | BundleFetchError,
    fake: Callable[[], _FakeAdmin],
    calls: list[str],
    message: str,
) -> None:
    monkeypatch.setattr(_logic, "select_catalogue", _forbidden)
    admin = fake()
    code = _analyze(old_dir, tmp_path, fake=admin, fetch=_fetching(fetched, []))
    assert code == 1
    assert capsys.readouterr().err == f"logic analyze: {message}\n"
    assert admin.calls == calls
    assert _kept(old_dir)


def test_logic_analyze_exits_3_when_the_bundle_changed_shape(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_dir: Path
) -> None:
    changed = FetchedBundle(
        asset="index-Changed.js", data=_CHANGED, sha256=_CHANGED_SHA256
    )
    fake = _FakeAdmin(captured=_LIVE)
    code = _analyze(old_dir, tmp_path, fake=fake, fetch=_fetching(changed, []))
    assert code == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic analyze: ")
    assert err.count("\n") == 1
    assert fake.calls == ["connect", "capture_logic", "disconnect"]
    assert _names(tmp_path) == [f"{_CHANGED_SHA256}.js"]
    assert _kept(old_dir)


def test_logic_analyze_exits_3_for_a_catalogue_that_lacks_a_member(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_dir: Path
) -> None:
    assert _analyze(old_dir, tmp_path) == EXIT_CATALOGUE
    err = capsys.readouterr().err
    assert err.startswith("logic analyze: the catalogue lacks the members ")
    assert err.count("\n") == 1
    assert cached_catalogue(tmp_path, _MINI_SHA256) == _LACKING
    assert _kept(old_dir)


def test_logic_analyze_exits_4_for_a_cache_entry_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old_dir: Path
) -> None:
    entry = tmp_path / f"{_MINI_SHA256}.json"
    entry.mkdir()
    assert _analyze(old_dir, tmp_path) == EXIT_INPUT
    err = capsys.readouterr().err
    assert err.startswith(
        f"logic analyze: cannot use the cache entry for this bundle in {tmp_path}: "
    )
    assert err.endswith(f". Remove {entry} and run the command again\n")
    assert err.count("\n") == 1
    assert _kept(old_dir)


def test_logic_analyze_extracts_the_bundle_it_holds_when_the_cache_refuses_it(
    read_only_cache: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extracted: list[bytes] = []

    def extract(data: bytes) -> Catalogue:
        extracted.append(data)
        return _DECODABLE

    monkeypatch.setattr(_files, "cached_bundle", _forbidden)
    monkeypatch.setattr(_files, "extract_catalogue", extract)
    out_dir = tmp_path / "analysis"
    assert _analyze(out_dir, read_only_cache) == 0
    assert extracted == [_MINI]
    assert _written(out_dir) == _expected()
    warnings = capsys.readouterr().err.splitlines()
    assert [line.split(": ", 2)[:2] for line in warnings] == [
        ["logic analyze", "cannot cache the bundle"],
        ["logic analyze", "cannot cache the catalogue"],
    ]
    assert _names(read_only_cache) == []


def _a_file(tmp: Path) -> tuple[str, str]:
    path = tmp / "analysis"
    path.write_text("old\n", encoding="utf-8")
    return str(path), f"cannot create --out-dir {str(path)!r}: File exists"


def _under_a_file(tmp: Path) -> tuple[str, str]:
    (tmp / "file").write_text("old\n", encoding="utf-8")
    path = str(tmp / "file" / "analysis")
    return path, f"cannot create --out-dir {path!r}: Not a directory"


def _read_only(tmp: Path) -> tuple[str, str]:
    path = tmp / "analysis"
    path.mkdir(mode=0o500)
    return str(path), (
        f"cannot open snapshot.json in --out-dir {str(path)!r}: Permission denied"
    )


def _empty(_tmp: Path) -> tuple[str, str]:
    return "", "--out-dir must name a directory, got ''"


def _tree(root: Path) -> dict[str, str | None]:
    """Every path under ``root`` by its relative name, with the text of a file."""
    return {
        str(path.relative_to(root)): (
            path.read_text(encoding="utf-8") if path.is_file() else None
        )
        for path in root.rglob("*")
    }


@pytest.mark.parametrize(
    "setup",
    [_a_file, _under_a_file, _read_only, _empty],
    ids=["a-file", "under-a-file", "read-only", "empty"],
)
def test_logic_analyze_refuses_an_unusable_out_dir_before_any_work(
    tmp_path: Path, setup: Callable[[Path], tuple[str, str]]
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    out_dir, message = setup(work)
    before = _tree(work)
    args = _analyze_args("--out-dir", out_dir, "--cache-dir", str(tmp_path / "cache"))
    try:
        with pytest.raises(UsageError) as exc:
            _logic.run_analyze(
                args, _ADMIN_CONN, {}, fetch=_forbidden, client_factory=_forbidden
            )
        after = _tree(work)
    finally:
        for path in work.rglob("*"):
            if path.is_dir():
                path.chmod(0o700)
    assert str(exc.value) == message
    assert after == before
    assert not (tmp_path / "cache").exists()


def test_logic_analyze_exits_2_for_an_out_dir_that_is_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _logic,
        "run_analyze",
        functools.partial(
            _logic.run_analyze, fetch=_forbidden, client_factory=_forbidden
        ),
    )
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    out_dir = tmp_path / "analysis"
    out_dir.write_text("old\n", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["logic", "analyze", "--host", "h", "--out-dir", str(out_dir)])
    assert exc.value.code == 2
    err = capsys.readouterr().err.splitlines()
    assert err[-1] == (
        f"ampio-mqtt logic analyze: error: cannot create --out-dir "
        f"{str(out_dir)!r}: File exists"
    )
    assert [line for line in err if "error:" in line] == err[-1:]
    assert _names(tmp_path) == ["analysis"]
    assert out_dir.read_text(encoding="utf-8") == "old\n"


def test_logic_analyze_exits_2_when_it_cannot_replace_a_file(
    tmp_path: Path, old_dir: Path
) -> None:
    store_catalogue(tmp_path, _DECODABLE)
    (old_dir / "graph.json").unlink()
    (old_dir / "graph.json").mkdir()
    with pytest.raises(UsageError) as exc:
        _analyze(old_dir, tmp_path)
    assert str(exc.value).startswith(
        f"cannot write graph.json in --out-dir {str(old_dir)!r}: "
    )
    assert _names(old_dir) == _FILES
    assert (old_dir / "graph.json").is_dir()
    # The files move in order, so the snapshot moved and the findings did not.
    assert (old_dir / "snapshot.json").read_text(encoding="utf-8") == _expected()[0]
    assert (old_dir / "findings.json").read_text(encoding="utf-8") == "old\n"


def test_logic_analyze_main_resolves_the_connection_without_an_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[tuple[Connection, Mapping[str, str]]] = []

    def run(
        _args: argparse.Namespace, conn: Connection, environ: Mapping[str, str]
    ) -> int:
        seen.append((conn, environ))
        return 0

    monkeypatch.setattr(_logic, "run_analyze", run)
    for name, value in _ENV.items():
        monkeypatch.setenv(name, value)
    assert main(["logic", "analyze", "--host", "flag-host", "--out-dir", "d"]) == 0
    assert seen == [(Connection("flag-host", 1884, None, "env-pass"), os.environ)]


def test_an_interrupted_analyze_download_exits_130_and_writes_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, old_dir: Path
) -> None:
    def interrupted(_host: str) -> FetchedBundle:
        signal.raise_signal(signal.SIGINT)
        pytest.fail("the interrupt did not stop the download")

    fake = _FakeAdmin()
    monkeypatch.setattr(
        _logic,
        "run_analyze",
        functools.partial(
            _logic.run_analyze, fetch=interrupted, client_factory=fake.factory
        ),
    )
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    argv = ["--host", "h", "--out-dir", str(old_dir), "--cache-dir", str(tmp_path)]
    assert main(["logic", "analyze", *argv]) == 130
    assert fake.connections == []
    assert _kept(old_dir)


def test_a_cache_miss_extracts_the_bundle_in_hand(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_files, "cached_bundle", _forbidden)
    selected = _files.select_catalogue(_ANALYZE, _REF, None, tmp_path, data=_MINI)
    assert selected == _LACKING
    assert cached_catalogue(tmp_path, _MINI_SHA256) == _LACKING
    assert capsys.readouterr().err == ""
