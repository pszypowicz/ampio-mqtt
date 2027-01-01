"""The commands that serve a change: ``logic leaves`` and ``logic plan``, which read
files only, and ``logic apply`` and ``logic restore``, which write."""

from __future__ import annotations

import argparse
import asyncio
import base64
import copy
import functools
import hashlib
import io
import json
import logging
import os
import re
import shlex
import signal
import stat
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import logic_write_kit as kit
import pytest
from conftest import ADMIN_USER, VirtualClockLoop
from test_logic_writer import (
    FULL,
    GONE,
    RENAME,
    TWO_MODULES,
    LogicBroker,
    ask,
    reads,
    writer,
)
from test_plan import (
    ADD_NIGHT,
    DELETE_0,
    NOW,
    add,
    b64,
    edit,
    linked,
    new_flag,
    on,
    plan,
    pressed,
    ref,
    send,
    toggle,
)

from ampio_mqtt import LogicWriter, _logic_writer, _protocol
from ampio_mqtt.cli import _files, _logic_write, main
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle
from ampio_mqtt.cli._common import HOST_ENV, PASSWORD_ENV, PORT_ENV, Connection
from ampio_mqtt.logic import (
    LogicSnapshot,
    Plan,
    cached_bundle,
    cached_catalogue,
    dump_backup,
    dump_catalogue,
    dump_plan,
    dump_snapshot,
    load_backup,
    load_plan,
    make_backup,
    store_bundle,
    store_catalogue,
)
from ampio_mqtt.logic._flags import flag_name

# Holding button 4 for 1 s switches output 3 on for 5 minutes.
_ADD: dict[str, Any] = {
    "op": "add",
    "description": "Hallway light for 5 minutes",
    "rule": {
        "trigger": {
            "combine": "and",
            "predicates": [{"leaf": kit.BUTTON_4, "op": "equal", "value": 1}],
        },
        "middle": {"function": "aboveTime", "time_s": 1.0},
        "action": {
            "type": "bin",
            "function": "TIME",
            "sub_function": "SET",
            "targets": [{"leaf": kit.OUTPUT_3}],
            "params": {
                "value": 1,
                "value_after": 0,
                "delay_s": 0,
                "duration_s": 300,
            },
        },
    },
}


def _change(*operations: object) -> str:
    return json.dumps(
        {"schema": "ampio-logic-change/1", "operations": list(operations)}
    )


class _Files:
    """The input files of the commands in a directory with a warm cache."""

    def __init__(
        self,
        tmp_path: Path,
        snapshot: LogicSnapshot | None = None,
        change: str | None = None,
    ) -> None:
        self.cache = tmp_path / "cache"
        store_catalogue(self.cache, kit.CATALOGUE)
        self.snapshot = tmp_path / "snapshot.json"
        self.snapshot.write_text(
            dump_snapshot(snapshot or kit.snapshot()), encoding="utf-8"
        )
        self.change = tmp_path / "change.json"
        self.change.write_text(change or _change(_ADD), encoding="utf-8")
        self.work = tmp_path / "work"
        self.work.mkdir()
        self.out = self.work / "out.json"

    def leaves(self, *more: str) -> int:
        argv = ["logic", "leaves", "--snapshot", str(self.snapshot)]
        return main([*argv, "--cache-dir", str(self.cache), *more])

    def plan(self, *more: str) -> int:
        argv = ["logic", "plan", "--snapshot", str(self.snapshot)]
        argv += ["--change", str(self.change), "--out", str(self.out)]
        return main([*argv, "--cache-dir", str(self.cache), *more])


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_leaves_writes_the_list_to_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _Files(tmp_path).leaves() == 0
    captured = capsys.readouterr()
    found = json.loads(captured.out)
    assert found["schema"] == "ampio-logic-leaves/1"
    assert kit.BUTTON_9 in {leaf["leaf"] for leaf in found["leaves"]}
    assert captured.err == ""


def test_leaves_replaces_the_out_file_for_its_owner_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = _Files(tmp_path)
    assert files.leaves("--out", str(files.out)) == 0
    assert json.loads(files.out.read_text())["schema"] == "ampio-logic-leaves/1"
    assert _mode(files.out) == 0o600
    assert capsys.readouterr().out == ""


def test_leaves_takes_a_catalogue_file(tmp_path: Path) -> None:
    files = _Files(tmp_path)
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(dump_catalogue(kit.CATALOGUE), encoding="utf-8")
    argv = ["logic", "leaves", "--snapshot", str(files.snapshot)]
    argv += ["--catalogue", str(catalogue), "--cache-dir", str(tmp_path / "empty")]
    assert main(argv) == 0


def test_leaves_writes_what_a_search_finds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    search = ["--match", "hallway", "--match", "button 9"]
    search += ["--module", "0xBEEF", "--role", "trigger"]
    assert _Files(tmp_path).leaves(*search) == 0
    found = json.loads(capsys.readouterr().out)
    assert [leaf["leaf"] for leaf in found["leaves"]] == [kit.BUTTON_9]


def test_leaves_exits_0_for_a_search_without_a_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _Files(tmp_path).leaves("--match", "no such name") == 0
    assert json.loads(capsys.readouterr().out)["leaves"] == []


@pytest.mark.parametrize(
    "search", [("--module", "0xD00D"), ("--role", "other")], ids=["module", "role"]
)
def test_leaves_exits_2_for_a_search_it_cannot_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], search: tuple[str, str]
) -> None:
    files = _Files(tmp_path)
    with pytest.raises(SystemExit) as exc:
        files.leaves("--out", str(files.out), *search)
    assert exc.value.code == 2
    assert search[1] in capsys.readouterr().err
    assert list(files.work.iterdir()) == []


@pytest.mark.parametrize("text", ["", "{}"], ids=["empty", "no format"])
def test_leaves_exits_4_for_a_snapshot_it_cannot_use(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str
) -> None:
    files = _Files(tmp_path)
    files.snapshot.write_text(text, encoding="utf-8")
    assert files.leaves("--out", str(files.out)) == 4
    (line,) = capsys.readouterr().err.splitlines()
    assert line.startswith("logic leaves: cannot use --snapshot ")
    assert list(files.work.iterdir()) == []


def test_plan_writes_the_plan_and_prints_the_preview_and_the_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = _Files(tmp_path)
    assert files.plan() == 0
    captured = capsys.readouterr()
    plan = load_plan(files.out.read_text(encoding="utf-8"))
    assert _mode(files.out) == 0o600
    assert captured.out == f"{plan.preview}Plan id: {plan.id}\n"
    assert captured.err == ""


def test_plan_says_why_apply_will_refuse_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot = kit.snapshot()
    snapshot.device_list["devices"][0]["protocol"] = 22
    files = _Files(tmp_path, snapshot)
    assert files.plan() == 0
    plan = load_plan(files.out.read_text(encoding="utf-8"))
    assert plan.writable is not None
    assert capsys.readouterr().out == (
        f"{plan.preview}Plan id: {plan.id}\n"
        f"`logic apply` will refuse this plan, because {plan.writable}.\n"
    )


_EDIT_NOTHING = {"op": "delete", "ref": "0xC0DE#9"}
_UNWRITABLE: dict[str, Any] = json.loads(json.dumps(_ADD))
_UNWRITABLE["rule"]["action"]["type"] = "Jablotron"


@pytest.mark.parametrize(
    "change",
    ["not JSON", _change(_UNWRITABLE), _change(_EDIT_NOTHING)],
    ids=["ChangeError", "CompileError", "PlanError"],
)
def test_plan_exits_5_with_one_line_and_no_plan_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    files = _Files(tmp_path, change=change)
    assert files.plan() == 5
    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith("logic plan: ")
    assert captured.out == ""
    assert list(files.work.iterdir()) == []


def test_a_refused_plan_keeps_the_file_at_out(tmp_path: Path) -> None:
    files = _Files(tmp_path, change=_change(_EDIT_NOTHING))
    files.out.write_text("old\n", encoding="utf-8")
    assert files.plan() == 5
    assert files.out.read_text(encoding="utf-8") == "old\n"
    assert list(files.work.iterdir()) == [files.out]


@pytest.mark.parametrize("name", ["snapshot", "change"])
def test_plan_exits_4_for_an_input_it_cannot_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    files = _Files(tmp_path)
    getattr(files, name).unlink()
    assert files.plan() == 4
    (line,) = capsys.readouterr().err.splitlines()
    assert line.startswith(f"logic plan: cannot read --{name} ")
    assert list(files.work.iterdir()) == []


def test_plan_exits_4_without_a_catalogue(tmp_path: Path) -> None:
    snapshot = replace(kit.snapshot(), bundle=None)
    files = _Files(tmp_path, snapshot)
    assert files.plan() == 4
    assert list(files.work.iterdir()) == []


@pytest.mark.parametrize("flag", ["--snapshot", "--change", "--out"])
def test_plan_requires_its_files(tmp_path: Path, flag: str) -> None:
    argv = ["logic", "plan"]
    for name in ("--snapshot", "--change", "--out"):
        if name != flag:
            argv += [name, str(tmp_path / "f")]
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


# --- the commands that write ----------------------------------------------------

_LINKS, _RULES, _NAMES = "linked_conditions_wr", "conditions_wr", "descriptions_wr"
_ERROR = '{"p":100,"s":-1}'
_VARIABLES = (HOST_ENV, PORT_ENV, PASSWORD_ENV)
_SECRET = "a-secret-password"
_NOTHING = "Nothing was written."
_WRONG_LIST = "after the read of the modules, the device list shows other rules for module 0xC0DE\n"
_NO_ANSWER = "the read of module 0xC0DE got no answer within 0.05 s\n"
_TAKEN = datetime.fromtimestamp(NOW / 1000, UTC)


def _backup_of(made: Plan) -> str:
    """The backup of a run of ``made`` on the kit."""
    return dump_backup(make_backup(made, kit.snapshot(), taken_at=_TAKEN))


class _Live:
    """``logic apply`` and ``logic restore`` against a scripted broker, with a warm
    cache and a new backup directory."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.broker = LogicBroker()
        self.timeout = 1.0
        self.connections: list[Connection] = []
        self.downloads: list[str] = []
        self.bundle: FetchedBundle | Exception = AssertionError("no download is due")
        self.cache = tmp_path / "cache"
        store_catalogue(self.cache, kit.CATALOGUE)
        self.plan_file = tmp_path / "plan.json"
        self.backups = tmp_path / "back ups"
        run_loop = functools.partial(asyncio.run, loop_factory=VirtualClockLoop)
        monkeypatch.setattr(asyncio, "run", run_loop)
        monkeypatch.setattr(_logic_writer, "_PAGE_TIME", 0.0)
        for name in _VARIABLES:
            monkeypatch.delenv(name, raising=False)
        for name in ("run_apply", "run_restore"):
            seams = {"fetch": self._fetch, "writer_factory": self._writer}
            run = functools.partial(getattr(_logic_write, name), **seams)
            monkeypatch.setattr(_logic_write, name, run)

    def _fetch(self, host: str) -> FetchedBundle:
        self.downloads.append(host)
        if isinstance(self.bundle, Exception):
            raise self.bundle
        return self.bundle

    def _writer(self, conn: Connection) -> LogicWriter:
        self.connections.append(conn)
        return writer(self.broker, self.timeout)

    def apply(self, made: Plan = FULL, *more: str) -> int:
        self.plan_file.write_text(dump_plan(made), encoding="utf-8")
        return self.run("apply", "--plan", str(self.plan_file), *more)

    def restore(self, backup: Path, *more: str) -> int:
        return self.run("restore", "--backup", str(backup), *more)

    def run(self, command: str, *more: str) -> int:
        argv = ["logic", command, "--backup-dir", str(self.backups)]
        argv += ["--host", "h", "--cache-dir", str(self.cache)]
        return main([*argv, *more])

    @property
    def saved(self) -> list[Path]:
        return sorted(self.backups.iterdir())


@pytest.fixture
def live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Live:
    return _Live(tmp_path, monkeypatch)


def _interrupt() -> None:
    signal.raise_signal(signal.SIGINT)


def _later(count: int, then: Callable[[], None]) -> Callable[[], None]:
    """What runs ``then`` at the call with the number ``count``, from 1."""
    calls: list[None] = []

    def called() -> None:
        calls.append(None)
        if len(calls) == count:
            then()

    return called


# --- logic apply ----------------------------------------------------------------


def test_apply_without_an_id_prints_the_preview_and_writes_nothing(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    assert live.apply() == 0
    captured = capsys.readouterr()
    assert captured.out == (f"{FULL.preview}Plan id: {FULL.id}\nNothing was written.\n")
    assert captured.err == ""
    assert live.broker.operations == []
    # The drift check read the module, and then the installation.
    assert live.broker.requests == reads(kit.RELAY)
    assert live.saved == []


def test_apply_with_the_id_writes_the_plan_and_prints_the_rules(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    (backup,) = live.saved
    captured = capsys.readouterr()
    assert captured.out == (
        "The run is complete.\n"
        "Module: Hallway relay (0xC0DE), 4 rules\n"
        "  #0  Button 1 is pressed -> toggle Porch light\n"
        '      name: "Porch by button"\n'
        "  #1  Button 2 is pressed -> toggle Hallway light\n"
        '      name: "Hallway by button"\n'
        "  #2  Button 3 is pressed, only when Hallway relay flag 5 is on"
        " -> Night light on\n"
        "  #3  Button 4 is pressed, only when Night is on"
        " -> toggle Hallway relay output 4\n"
        '      name: "Night toggle"\n'
        f"Backup: {backup}\n"
    )
    assert captured.err == ""
    assert live.broker.operations == [_NAMES, _LINKS, _RULES, "save"]


def test_the_backup_is_an_owner_only_file_with_the_time_and_the_id(
    live: _Live,
) -> None:
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    (path,) = live.saved
    assert _mode(path) == 0o600
    backup = load_backup(path.read_text(encoding="utf-8"))
    taken = backup.taken_at.strftime("%Y%m%dT%H%M%SZ")
    assert path.name == f"backup-{taken}-{FULL.id}.json"
    assert re.fullmatch(r"\d{8}T\d{6}Z", taken)
    ((facts, blobs),) = backup.modules
    assert (facts.factory_mac, blobs.conditions) == (kit.RELAY, kit.RELAY_CONDITIONS)


def test_the_backup_is_on_the_disk_before_the_first_write(
    live: _Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[int] = []
    at_first_write: list[int] = []
    flush = os.fsync

    def fsync(fd: int) -> None:
        flush(fd)
        found = os.fstat(fd)
        assert stat.S_ISDIR(found.st_mode) or found.st_size > 0
        synced.append(found.st_ino)

    monkeypatch.setattr(os, "fsync", fsync)
    live.broker.on[_NAMES] = lambda: at_first_write.extend(synced)
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    (path,) = live.saved
    assert at_first_write == [path.stat().st_ino, live.backups.stat().st_ino]


def test_a_second_backup_with_the_same_name_gets_a_number(tmp_path: Path) -> None:
    paths = [_files.write_new(tmp_path, "backup", text) for text in ("a", "b", "c")]
    names = [path.name for path in paths]
    assert names == ["backup.json", "backup-2.json", "backup-3.json"]
    assert [path.read_text() for path in paths] == ["a", "b", "c"]


@pytest.mark.parametrize("wrong", ["", "0" * 8, FULL.id.upper() + " ", TWO_MODULES.id])
def test_apply_refuses_another_id_before_it_connects(
    live: _Live, capsys: pytest.CaptureFixture[str], wrong: str
) -> None:
    assert live.apply(FULL, "--confirm", wrong) == 5
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert line.startswith(f"logic apply: --confirm {wrong!r} is not the id of ")
    # The way to the id leads over the preview.
    assert FULL.id not in line
    assert live.connections == []


@pytest.mark.parametrize("confirmed", [False, True])
def test_apply_refuses_a_plan_that_cannot_be_applied_before_it_connects(
    live: _Live, capsys: pytest.CaptureFixture[str], confirmed: bool
) -> None:
    made = plan(add(on(kit.BUTTON_4), send(9, kit.PANEL)))
    assert made.writable is not None
    assert live.apply(made, *(["--confirm", made.id] if confirmed else [])) == 5
    assert capsys.readouterr() == ("", f"logic apply: {made.writable}\n")
    assert live.connections == []


@pytest.mark.parametrize("confirmed", [False, True])
def test_apply_refuses_a_module_that_changed_since_the_plan(
    live: _Live, capsys: pytest.CaptureFixture[str], confirmed: bool
) -> None:
    theirs = b64(kit.container(*kit.RELAY_RULES[:2]))
    live.broker.change(kit.RELAY, conditions=theirs)
    assert live.apply(FULL, *(["--confirm", FULL.id] if confirmed else [])) == 5
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert "module 0xC0DE changed since the plan was made" in line
    assert "`logic analyze`" in line
    assert live.broker.operations == []
    assert live.saved == []


def test_a_rule_that_is_saved_during_the_backup_exits_5(live: _Live) -> None:
    theirs = b64(kit.container(pressed(5, 0)))
    change = functools.partial(live.broker.change, kit.RELAY, conditions=theirs)
    live.broker.on["get_data"] = _later(2, change)
    assert live.apply(FULL, "--confirm", FULL.id) == 5
    assert live.broker.operations == []
    # The backup stays, also without a run.
    assert len(live.saved) == 1


def test_a_module_that_does_not_answer_after_the_backup_exits_1(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.timeout = 0.05
    live.broker.on["get_data"] = _later(2, lambda: live.broker.mute.add(kit.RELAY))
    assert live.apply(FULL, "--confirm", FULL.id) == 1
    assert capsys.readouterr() == ("", f"logic apply: {_NO_ANSWER}")
    assert live.broker.operations == []
    assert len(live.saved) == 1


@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("command", ["apply", "restore"])
def test_a_module_that_does_not_answer_exits_1_before_the_backup(
    live: _Live, capsys: pytest.CaptureFixture[str], command: str, confirmed: bool
) -> None:
    live.timeout = 0.05
    live.broker.mute.add(kit.RELAY)
    more = ["--confirm", FULL.id] if confirmed else []
    if command == "apply":
        assert live.apply(FULL, *more) == 1
    else:
        live.plan_file.write_text(_backup_of(FULL))
        assert live.restore(live.plan_file, *more) == 1
    assert capsys.readouterr() == ("", f"logic {command}: {_NO_ANSWER}")
    assert live.broker.operations == []
    assert live.saved == []


@pytest.mark.parametrize("command", ["apply", "restore"])
def test_another_module_that_was_never_read_back_and_does_not_answer_exits_1(
    live: _Live, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    live.timeout = 0.05
    live.broker.device(kit.BLIND)["conditions"] = b64(b"\xff")
    live.broker.mute.add(kit.BLIND)
    if command == "apply":
        assert live.apply(FULL, "--confirm", FULL.id) == 1
    else:
        live.plan_file.write_text(_backup_of(FULL))
        assert live.restore(live.plan_file) == 1
    said = (
        "the read of module 0xB11D got no answer within 0.05 s. The module is asked "
        "because its last save was never read back, and the check for paths to the "
        "alarm needs its rules\n"
    )
    assert capsys.readouterr() == ("", f"logic {command}: {said}")
    assert live.broker.operations == []
    assert live.saved == []


# --- an open Designer page ------------------------------------------------------

_OPEN = "Designer is open. Close every Designer page and run the command again.\n"
_WAS_OPEN = (
    "a Designer page was open during the run. Close it before somebody saves in it, "
    "because its next save can put old rules back\n"
)


def _open_page(live: _Live) -> None:
    live.broker.designer = 0


@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("command", ["apply", "restore"])
def test_an_open_designer_page_exits_5(
    live: _Live, capsys: pytest.CaptureFixture[str], command: str, confirmed: bool
) -> None:
    _open_page(live)
    more = ["--confirm", FULL.id] if confirmed else []
    if command == "apply":
        assert live.apply(FULL, *more) == 5
    else:
        live.plan_file.write_text(_backup_of(FULL))
        assert live.restore(live.plan_file, *more) == 5
    # The plan still fits, so there is no word about a new one.
    assert capsys.readouterr() == ("", f"logic {command}: {_OPEN}")
    assert live.broker.operations == []
    assert live.saved == []


def test_a_designer_page_that_opens_before_the_first_write_exits_5(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on["get_data"] = _later(2, lambda: _open_page(live))
    assert live.apply(FULL, "--confirm", FULL.id) == 5
    assert capsys.readouterr() == ("", f"logic apply: {_OPEN}")
    assert live.broker.operations == []
    assert len(live.saved) == 1


def test_a_designer_page_that_opens_during_a_run_is_a_warning(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on[_RULES] = lambda: _open_page(live)
    made = plan(DELETE_0)
    assert live.apply(made, "--confirm", made.id) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("The run is complete.\nModule: ")
    assert captured.err == f"logic apply: {_WAS_OPEN}"


def test_a_run_that_stops_tells_that_a_designer_page_was_open(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    _refuse_rules(live)
    live.broker.on[_LINKS] = lambda: _open_page(live)
    assert live.apply(FULL, "--confirm", FULL.id) == 6
    text = capsys.readouterr().err
    assert text.startswith(f"logic apply: {_WAS_OPEN}logic apply: the write of the ")
    assert text.count("Designer") == 1


def _as_file(path: Path) -> None:
    path.write_text("a file\n")


def _read_only(path: Path) -> None:
    path.mkdir(mode=0o500)


@pytest.mark.parametrize("make", [_as_file, _read_only])
@pytest.mark.parametrize("command", ["apply", "apply --confirm", "restore"])
def test_a_backup_dir_that_takes_no_file_exits_2_before_the_connection(
    live: _Live,
    capsys: pytest.CaptureFixture[str],
    command: str,
    make: Callable[[Path], None],
) -> None:
    make(live.backups)
    with pytest.raises(SystemExit) as exc:
        if command == "restore":
            live.restore(live.plan_file)
        else:
            live.apply(FULL, *(["--confirm", FULL.id] if " " in command else []))
    assert exc.value.code == 2
    assert f"--backup-dir {str(live.backups)!r}" in capsys.readouterr().err
    assert live.connections == []


@pytest.mark.parametrize("command", ["apply", "restore"])
def test_an_empty_backup_dir_exits_2(
    live: _Live, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    file = {"apply": "--plan", "restore": "--backup"}[command]
    with pytest.raises(SystemExit) as exc:
        live.run(command, file, "f", "--backup-dir", "")
    assert exc.value.code == 2
    assert "--backup-dir must name a directory" in capsys.readouterr().err


def test_a_backup_that_cannot_be_flushed_stops_the_run_and_leaves_no_file(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(SystemExit) as exc:
        live.apply(FULL, "--confirm", FULL.id)
    assert exc.value.code == 2
    assert "No space left on device" in capsys.readouterr().err
    assert live.broker.operations == []
    assert live.saved == []


@pytest.mark.parametrize("command", ["apply", "restore"])
@pytest.mark.parametrize("text", [None, "not JSON", "{}", "changed"])
def test_a_file_that_cannot_be_used_exits_4(
    live: _Live, capsys: pytest.CaptureFixture[str], command: str, text: str | None
) -> None:
    whole = dump_plan(FULL)
    flag, what = "--plan", "plan"
    if command == "restore":
        whole = _backup_of(FULL)
        flag, what = "--backup", "backup"
    if text == "changed":
        text = whole.replace(kit.CATALOGUE.bundle_sha256, "00" * 32)
    if text is not None:
        live.plan_file.write_text(text, encoding="utf-8")
    assert live.run(command, flag, str(live.plan_file)) == 4
    (line,) = capsys.readouterr().err.splitlines()
    verb = "read" if text is None else "use"
    assert line.startswith(f"logic {command}: cannot {verb} {flag} ")
    assert text is None or what in line.split(": ", 2)[2]
    assert live.connections == []


@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("fault", ["refused", "lost", "silent", "unreadable"])
def test_a_connection_that_fails_before_a_write_exits_1(
    live: _Live, capsys: pytest.CaptureFixture[str], confirmed: bool, fault: str
) -> None:
    live.timeout = 0.05
    if fault == "refused":
        live.broker.enter_errors.append(GONE)
    elif fault == "lost":
        live.broker.on["scenes"] = lambda: live.broker.drop(GONE)
        live.broker.silent.add("scenes")
    elif fault == "silent":
        live.broker.silent.add("list")
    else:
        live.broker.data.append({"id": 9, "key": "\ud800"})
    assert live.apply(FULL, *(["--confirm", FULL.id] if confirmed else [])) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert line.startswith("logic apply: ")
    assert live.broker.operations == []


# --- the Designer bundle --------------------------------------------------------

_BUNDLE = b"a synthetic bundle"
_SHA256 = hashlib.sha256(_BUNDLE).hexdigest()
_CATALOGUE = replace(kit.CATALOGUE, bundle_sha256=_SHA256)
_OTHER = FetchedBundle("index-new.js", b"new", hashlib.sha256(b"new").hexdigest())


def _made_with_the_bundle(live: _Live, monkeypatch: pytest.MonkeyPatch) -> Plan:
    """A plan of a bundle that the cache lacks. The server has the bundle."""
    monkeypatch.setattr(_files, "extract_catalogue", lambda data: _CATALOGUE)
    live.bundle = FetchedBundle("index-kit.js", _BUNDLE, _SHA256)
    taken = kit.snapshot()
    taken = replace(taken, bundle=replace(taken.bundle, sha256=_SHA256))  # type: ignore[type-var]
    return plan(DELETE_0, on_=taken, catalogue=_CATALOGUE)


def test_a_missing_bundle_is_downloaded_once_and_cached(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    made = _made_with_the_bundle(live, monkeypatch)
    assert live.apply(made) == 0
    assert live.downloads == ["h"]
    assert cached_bundle(live.cache, _SHA256) == _BUNDLE
    assert cached_catalogue(live.cache, _SHA256) == _CATALOGUE
    assert live.apply(made, "--confirm", made.id) == 0
    assert live.downloads == ["h"]
    assert live.restore(live.saved[0]) == 0
    assert live.downloads == ["h"]
    assert capsys.readouterr().err == ""


def test_a_cached_bundle_is_not_downloaded(
    live: _Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _made_with_the_bundle(live, monkeypatch)
    store_bundle(live.cache, _BUNDLE)
    assert live.apply(made) == 0
    assert live.downloads == []


@pytest.mark.parametrize("command", ["apply", "restore"])
def test_another_bundle_on_the_server_exits_4_and_is_not_cached(
    live: _Live,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
) -> None:
    made = _made_with_the_bundle(live, monkeypatch)
    live.bundle = _OTHER
    if command == "apply":
        assert live.apply(made, "--confirm", made.id) == 4
        advice = "Run `logic analyze` again and make a new plan"
    else:
        live.plan_file.write_text(_backup_of(made))
        assert live.restore(live.plan_file) == 4
        advice = "on the machine where the backup was made"
    captured = capsys.readouterr()
    assert captured.out == ""
    (line,) = captured.err.splitlines()
    assert advice in line
    assert cached_bundle(live.cache, _OTHER.sha256) is None
    assert live.connections == []


def test_a_download_that_fails_exits_1(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    made = _made_with_the_bundle(live, monkeypatch)
    live.bundle = BundleFetchError("cannot read http://h/: refused")
    assert live.apply(made) == 1
    assert capsys.readouterr().err == "logic apply: cannot read http://h/: refused\n"
    assert live.connections == []


# --- a run that is complete, with a warning -------------------------------------


def _refused_names(live: _Live) -> None:
    live.broker.refusing.add("save")
    live.broker.silent.add("save")
    live.broker.on["save"] = lambda: live.broker.deliver(
        f"ampio/fromDB/{ADMIN_USER}/config/statusSave/9", "1"
    )


def _saved_names_without_an_answer(live: _Live) -> None:
    live.timeout = 0.1
    live.broker.silent.add("save")


def _interrupted_names(live: _Live) -> None:
    live.broker.silent.add("save")
    live.broker.on["save"] = _interrupt


@pytest.mark.parametrize(
    ("fail", "reason", "named"),
    [
        (_refused_names, "the server refused the save", False),
        (
            _saved_names_without_an_answer,
            "the save of the rule names got no answer within 0.1 s",
            True,
        ),
        (_interrupted_names, "the run was canceled", True),
    ],
)
def test_names_whose_save_is_not_confirmed_are_one_warning(
    live: _Live,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    fail: Callable[[_Live], None],
    reason: str,
    named: bool,
) -> None:
    fail(live)
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("The run is complete.\nModule: ")
    assert ('name: "Night toggle"' in captured.out) == named
    assert captured.err == (
        "logic apply: the rules run, but the save of their names was not confirmed: "
        f"{reason}. The list shows the names as they are now\n"
    )
    # Without a logging setup, Python prints a warning of the library on stderr too.
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


_OLD, _NEW = 'name: "Porch by button"', 'name: "Porch"'


@pytest.mark.parametrize(
    ("fail", "reason", "saved"),
    [
        (_refused_names, "the server refused the save", False),
        (
            _saved_names_without_an_answer,
            "the save of the rule names got no answer within 0.1 s",
            True,
        ),
        (_interrupted_names, "the run was canceled", True),
    ],
)
@pytest.mark.parametrize("command", ["apply", "restore"])
def test_names_alone_whose_save_is_not_confirmed_do_not_complete_a_run(
    live: _Live,
    capsys: pytest.CaptureFixture[str],
    command: str,
    fail: Callable[[_Live], None],
    reason: str,
    saved: bool,
) -> None:
    argv = ["--confirm", RENAME.id]
    run = functools.partial(live.apply, RENAME)
    if command == "restore":
        assert run(*argv) == 0
        run = functools.partial(live.restore, live.saved[0])
        capsys.readouterr()
        assert run() == 0
        argv = ["--confirm", _restore_id(capsys.readouterr().out)]
    fail(live)
    assert run(*argv) == 6
    captured = capsys.readouterr()
    assert captured.out.startswith("Module: Hallway relay (0xC0DE), 3 rules\n")
    assert captured.out.splitlines()[-1] in {f"Backup: {path}" for path in live.saved}
    assert (_NEW in captured.out) == (saved == (command == "apply"))
    assert (_OLD in captured.out) != (_NEW in captured.out)
    assert captured.err == (
        f"logic {command}: the save of the rule names was not confirmed: {reason}. The "
        "list shows the names as they are now. If they are the old ones, run the "
        "command again\n"
    )
    # The advice holds: the same id still fits when nothing was saved.
    live.broker.silent.clear()
    live.broker.refusing.clear()
    live.broker.on.clear()
    assert run(*argv) == (5 if saved else 0)


def test_names_alone_without_a_list_have_no_word_about_it(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.timeout = 0.1
    live.broker.silent.add("save")
    live.broker.on["save"] = lambda: live.broker.silent.add("scenes")
    assert live.apply(RENAME, "--confirm", RENAME.id) == 6
    captured = capsys.readouterr()
    assert captured.out == f"Backup: {live.saved[0]}\n"
    names, rules = captured.err.splitlines()
    assert names.endswith("got no answer within 0.1 s")
    assert rules.startswith("logic apply: the rules cannot be shown: the request for ")


def test_a_cleared_flag_name_and_unsaved_rule_names_do_not_complete_a_run(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    """The restore of a run that stopped after the name of the flag."""
    made = plan(edit(ref(0), description="Porch"), ADD_NIGHT, flags=[new_flag()])
    live.plan_file.write_text(_backup_of(made))
    (write,) = made.modules
    live.broker.change(kit.RELAY, descriptions=b64(write.after.descriptions))
    live.broker.data[0]["value"] = made.names[0].after
    assert live.restore(live.plan_file) == 0
    restore_id = _restore_id(capsys.readouterr().out)
    _refused_names(live)
    assert live.restore(live.plan_file, "--confirm", restore_id) == 6
    assert live.broker.operations == [_NAMES, "save"]
    assert "The run is complete." not in capsys.readouterr().out


def test_a_warning_about_the_names_does_not_name_a_list_that_is_not_there(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.timeout = 0.1
    live.broker.silent.add("save")
    live.broker.on["save"] = lambda: live.broker.silent.add("scenes")
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    names, rules = capsys.readouterr().err.splitlines()
    assert names.endswith(
        "not confirmed: the save of the rule names got no answer within 0.1 s"
    )
    assert "the rules cannot be shown" in rules


def _no_scenes(live: _Live) -> None:
    live.broker.silent.add("scenes")


def _lost(live: _Live) -> None:
    live.broker.silent.add("scenes")
    live.broker.drop(GONE)


@pytest.mark.parametrize("fail", [_no_scenes, _lost])
def test_rules_that_cannot_be_read_at_the_end_are_a_warning(
    live: _Live, capsys: pytest.CaptureFixture[str], fail: Callable[[_Live], None]
) -> None:
    live.timeout = 0.1
    live.broker.on["scenes"] = _later(2, lambda: fail(live))
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    (backup,) = live.saved
    captured = capsys.readouterr()
    assert captured.out == f"The run is complete.\nBackup: {backup}\n"
    (line,) = captured.err.splitlines()
    assert line.startswith("logic apply: every write was read back, but the rules ")


def _without_the_module(live: _Live) -> None:
    live.broker.devices.remove(live.broker.device(kit.RELAY))


def _without_rules(live: _Live) -> None:
    live.broker.device(kit.RELAY)["conditions"] = None


def _with_a_cut_rule(live: _Live) -> None:
    rules = base64.b64decode(live.broker.device(kit.RELAY)["conditions"])
    live.broker.device(kit.RELAY)["conditions"] = b64(rules[:-1])


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        (_without_the_module, "the device list has no entry for module 0xC0DE"),
        (_without_rules, "the rules of module 0xC0DE cannot be read: "),
        (_with_a_cut_rule, "the rules of module 0xC0DE cannot be read: "),
    ],
)
def test_a_module_without_readable_rules_at_the_end_is_a_warning(
    live: _Live,
    capsys: pytest.CaptureFixture[str],
    damage: Callable[[_Live], None],
    reason: str,
) -> None:
    # Every module is read back before the names are saved.
    live.broker.on["save"] = lambda: damage(live)
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    captured = capsys.readouterr()
    assert captured.out == f"The run is complete.\nBackup: {live.saved[0]}\n"
    (line,) = captured.err.splitlines()
    assert f"but the rules cannot be shown: {reason}" in line


@pytest.mark.parametrize(
    ("module", "name"),
    [(_protocol, "parse_device_list"), (_logic_write, "render_rules")],
)
def test_an_unexpected_error_at_the_end_keeps_the_path_of_the_backup(
    live: _Live,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    module: ModuleType,
    name: str,
) -> None:
    def fail(*_args: object) -> None:
        raise ValueError("boom")

    live.broker.on["save"] = lambda: monkeypatch.setattr(module, name, fail)
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    captured = capsys.readouterr()
    assert captured.out == f"The run is complete.\nBackup: {live.saved[0]}\n"
    assert captured.err == (
        "logic apply: every write was read back, but the rules cannot be shown: "
        "unexpected ValueError, see the log\n"
    )
    assert "Traceback" in caplog.text
    assert "ValueError: boom" in caplog.text


# --- a run that stops -----------------------------------------------------------

_NO_CHANGE = (
    "If it says that a restore would change nothing, the rules are as before this "
    "run. Only an unused link or the name of a flag can differ."
)
_PASSWORD_LINE = "Give the password on standard input, as in this run."


def _printed_command(text: str) -> list[str]:
    """The arguments of the last command that ``text`` shows."""
    start = "  ampio-mqtt logic restore "
    *_, line = (line for line in text.splitlines() if line.startswith(start))
    return shlex.split(line)[1:]


def _refuse_rules(live: _Live) -> None:
    live.broker.refusing.add(_RULES)
    live.broker.answers[_RULES] = [_ERROR]


def test_a_stop_reports_the_modules_and_the_way_back(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    before = copy.deepcopy(live.broker.devices)
    _refuse_rules(live)
    assert live.apply(FULL, "--confirm", FULL.id) == 6
    (backup,) = live.saved
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "logic apply: the write of the rules of module 0xC0DE ended with error -1\n"
        "Module 0xC0DE: different. It holds a part of what this run had to write, or "
        "something else.\n"
        f"Backup: {backup}\n"
        "To undo this run, start with this command. It prints what a restore changes "
        "now, and it writes nothing:\n"
        f"  ampio-mqtt logic restore --backup '{backup}' --backup-dir "
        f"'{live.backups}' --host h --cache-dir {live.cache}\n"
        f"{_NO_CHANGE}\n"
    )
    # The printed command works as it is, and its id then puts everything back.
    live.broker.refusing.clear()
    live.broker.answers.clear()
    argv = _printed_command(captured.err)
    assert main(argv) == 0
    (restore_id,) = re.findall(
        r"^Restore id: (\w+)$", capsys.readouterr().out, re.MULTILINE
    )
    assert main([*argv, "--confirm", restore_id]) == 0
    relay, *others = live.broker.devices
    # The new link and the empty name of the flag stay, and both do nothing.
    assert relay["conditions"] == before[0]["conditions"]
    assert flag_name(base64.b64decode(relay["descriptions"]), 0) is None
    assert others == before[1:]


def test_the_printed_command_has_only_the_settings_that_were_flags(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name, value in zip(_VARIABLES, ("env-h", "1999", _SECRET), strict=True):
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("XDG_CACHE_HOME", str(live.cache.parent))
    store_catalogue(live.cache.parent / "ampio-mqtt" / "catalogue", kit.CATALOGUE)
    _refuse_rules(live)
    live.plan_file.write_text(dump_plan(FULL), encoding="utf-8")
    monkeypatch.chdir(live.cache.parent)
    argv = ["logic", "apply", "--plan", "plan.json", "--backup-dir", "saved"]
    argv += ["--confirm", FULL.id]
    assert main(argv) == 6
    text = capsys.readouterr().err
    assert _SECRET not in text
    directory = live.cache.parent / "saved"
    (backup,) = directory.iterdir()
    expected = ["logic", "restore", "--backup", str(backup)]
    expected += ["--backup-dir", str(directory)]
    assert _printed_command(text) == expected
    assert _PASSWORD_LINE not in text
    assert live.connections == [Connection("env-h", 1999, None, _SECRET)]
    live.broker = LogicBroker()
    _refuse_rules(live)
    assert main([*argv, "--host", "a b", "--port", "1884"]) == 6
    text = capsys.readouterr().err
    assert _printed_command(text)[6:] == ["--host", "a b", "--port", "1884"]


def test_a_module_that_can_still_finish_is_named_before_the_restore(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.timeout = 0.05
    live.broker.refusing.add(_RULES)
    live.broker.silent.add(_RULES)
    assert live.apply(FULL, "--confirm", FULL.id) == 6
    lines = capsys.readouterr().err.splitlines()
    assert lines[1].startswith("Module 0xC0DE: unknown. ")
    (wait,) = (n for n, line in enumerate(lines) if "Wait a minute" in line)
    (command,) = (n for n, line in enumerate(lines) if "logic restore" in line)
    assert wait < command
    assert lines[wait].endswith("The command below then reads the module again.")
    assert lines[-1] == _NO_CHANGE.replace("says that", "says after that minute that")


def test_a_restore_sees_a_write_that_a_module_finished_after_the_run(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.timeout = 0.05
    live.broker.refusing.add(_RULES)
    live.broker.silent.add(_RULES)
    made = plan(DELETE_0)
    assert live.apply(made, "--confirm", made.id) == 6
    argv = _printed_command(capsys.readouterr().err)
    # The last read of the run put the old rules into the device list.
    live.broker.store(*live.broker.written[-1])
    assert live.broker.device(kit.RELAY)["conditions"] == b64(kit.RELAY_CONDITIONS)
    live.broker.refusing.clear()
    live.broker.silent.clear()
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert out.startswith("Module: Hallway relay (0xC0DE), 2 rules -> 3\n")
    assert main([*argv, "--confirm", _restore_id(out)]) == 0
    relay = live.broker.modules[kit.RELAY]
    assert relay["conditions"] == b64(kit.RELAY_CONDITIONS)


def test_a_restore_does_not_rest_on_a_list_that_shows_the_old_rules(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    made = plan(DELETE_0)
    assert live.apply(made, "--confirm", made.id) == 0
    live.broker.device(kit.RELAY)["conditions"] = b64(kit.RELAY_CONDITIONS)
    live.broker.stale = True
    capsys.readouterr()
    assert live.restore(live.saved[0]) == 1
    assert capsys.readouterr() == (
        "",
        f"logic restore: {_WRONG_LIST}",
    )


def test_a_module_that_keeps_its_old_rules_is_not_reported_as_written(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    """The write reports success, and only the device list shows the new rules."""
    live.broker.refusing.add(_RULES)
    made = plan(DELETE_0)
    assert live.apply(made, "--confirm", made.id) == 6
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Module 0xC0DE: unchanged. " in captured.err


def test_the_printed_command_reads_the_password_as_the_run_did(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{_SECRET}\n"))
    _refuse_rules(live)
    assert live.apply(FULL, "--confirm", FULL.id, "--password-stdin") == 6
    text = capsys.readouterr().err
    assert "--password-stdin" in _printed_command(text)
    assert text.count(_PASSWORD_LINE) == 1
    assert _SECRET not in text
    assert [conn.password for conn in live.connections] == [_SECRET]


def test_a_stop_after_the_links_leaves_the_rules_as_they_were(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    link = linked(kit.OUTPUT_3)
    made = plan(add(on(kit.BUTTON_4), toggle(kit.OUTPUT_3), link=link))
    _refuse_rules(live)
    assert live.apply(made, "--confirm", made.id) == 6
    text = capsys.readouterr().err
    assert "Module 0xC0DE: different. " in text
    assert text.splitlines()[-1] == _NO_CHANGE
    assert main(_printed_command(text)) == 5
    assert "a restore would change nothing" in capsys.readouterr().err
    relay = live.broker.modules[kit.RELAY]
    assert relay["conditions"] == b64(kit.RELAY_CONDITIONS)
    assert relay["linkedConditions"] != b64(kit.RELAY_LINKS)


def test_a_stop_that_changed_no_module_needs_no_restore(
    live: _Live, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{_SECRET}\n"))
    live.broker.refusing.add(_NAMES)
    live.broker.answers[_NAMES] = [_ERROR]
    # Without a command there is no word about the password either.
    assert live.apply(FULL, "--confirm", FULL.id, "--password-stdin") == 6
    (backup,) = live.saved
    assert capsys.readouterr().err.splitlines()[1:] == [
        "Module 0xC0DE: unchanged. It holds what it held before this run.",
        f"Backup: {backup}",
        "This run needs no restore, because every module is unchanged.",
    ]


def test_a_stop_names_the_state_of_each_module(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on[_RULES] = _later(2, lambda: _refuse_rules(live))
    assert live.apply(TWO_MODULES, "--confirm", TWO_MODULES.id) == 6
    assert capsys.readouterr().err.splitlines()[1:3] == [
        "Module 0xC0DE: written. It holds everything that this run had to write.",
        "Module 0xB11D: unchanged. It holds what it held before this run.",
    ]


# --- Ctrl-C ---------------------------------------------------------------------


@pytest.mark.parametrize("confirmed", [False, True])
def test_ctrl_c_before_a_write_exits_130(
    live: _Live, capsys: pytest.CaptureFixture[str], confirmed: bool
) -> None:
    live.broker.on["scenes"] = _interrupt
    assert live.apply(FULL, *(["--confirm", FULL.id] if confirmed else [])) == 130
    assert capsys.readouterr() == ("", "")
    assert live.broker.operations == []
    assert live.saved == []


def test_ctrl_c_between_the_backup_and_the_first_write_exits_130(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on["get_data"] = _later(2, _interrupt)
    assert live.apply(FULL, "--confirm", FULL.id) == 130
    assert capsys.readouterr() == ("", "")
    assert live.broker.operations == []
    assert len(live.saved) == 1


def test_ctrl_c_during_a_write_reports_the_run_and_exits_6(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on[_RULES] = _interrupt
    live.broker.silent.add(_RULES)
    assert live.apply(FULL, "--confirm", FULL.id) == 6
    text = capsys.readouterr().err
    assert text.startswith("logic apply: the run was canceled")
    assert "Module 0xC0DE: " in text
    assert _printed_command(text)[3] == str(live.saved[0])


@pytest.mark.parametrize("at_once", [True, False])
def test_a_second_ctrl_c_during_a_write_still_reports_the_run(
    live: _Live, capsys: pytest.CaptureFixture[str], at_once: bool
) -> None:
    loops: list[asyncio.AbstractEventLoop] = []

    def twice() -> None:
        loops.append(asyncio.get_running_loop())
        live.broker.silent.add("get_data")
        loops[0].call_later(0.01, _interrupt)
        _interrupt()
        if at_once:
            _interrupt()

    live.timeout = 30.0
    live.broker.on[_RULES] = twice
    live.broker.silent.add(_RULES)
    assert live.apply(FULL, "--confirm", FULL.id) == 6
    assert loops[0].time() < 30.0
    text = capsys.readouterr().err
    end = "interrupted" if at_once else "canceled"
    assert text.startswith(f"logic apply: the run was {end}")
    assert "Module 0xC0DE: unknown. " in text
    assert _printed_command(text)[3] == str(live.saved[0])


def test_ctrl_c_after_the_last_write_does_not_hide_that_the_run_is_complete(
    live: _Live, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker.on["scenes"] = _later(2, _interrupt)
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    captured = capsys.readouterr()
    assert captured.out == f"The run is complete.\nBackup: {live.saved[0]}\n"
    assert "the read was interrupted" in captured.err


@pytest.mark.parametrize("stops", [False, True])
def test_ctrl_c_while_the_session_closes_does_not_hide_the_result(
    live: _Live,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    stops: bool,
) -> None:
    async def leave(_self: LogicBroker, *_exc: object) -> None:
        _interrupt()
        await asyncio.sleep(1)

    monkeypatch.setattr(LogicBroker, "__aexit__", leave)
    if stops:
        _refuse_rules(live)
    assert live.apply(FULL, "--confirm", FULL.id) == (6 if stops else 0)
    captured = capsys.readouterr()
    assert f"Backup: {live.saved[0]}\n" in captured.err + captured.out


# --- logic restore --------------------------------------------------------------


@pytest.fixture
def changed(live: _Live, capsys: pytest.CaptureFixture[str]) -> Path:
    """The backup of a run that wrote ``FULL``."""
    assert live.apply(FULL, "--confirm", FULL.id) == 0
    capsys.readouterr()
    live.broker.published.clear()
    (backup,) = live.saved
    return backup


def _restore_id(text: str) -> str:
    (found,) = re.findall(r"^Restore id: ([0-9a-f]{8})$", text, re.MULTILINE)
    return str(found)


def test_restore_without_an_id_prints_what_it_would_do(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert live.restore(changed) == 0
    captured = capsys.readouterr()
    lines = captured.out.splitlines()
    assert lines[0] == "Module: Hallway relay (0xC0DE), 4 rules -> 3"
    assert lines[1].startswith("  - #3  Button 4 is pressed")
    assert 'Flag name cleared: slot 1 of 0xC0DE, "Night".' in lines
    assert lines[-2:] == [f"Restore id: {_restore_id(captured.out)}", _NOTHING]
    assert live.broker.requests == reads(kit.RELAY)
    assert captured.err == ""
    assert live.broker.operations == []
    assert live.saved == [changed]


def test_the_id_of_a_restore_does_not_depend_on_the_time(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ids = []
    for _ in range(2):
        assert live.restore(changed) == 0
        ids.append(_restore_id(capsys.readouterr().out))
        time.sleep(0.005)
    assert ids[0] == ids[1]


def test_restore_with_its_id_puts_the_modules_back(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live.restore(changed)
    restore_id = _restore_id(capsys.readouterr().out)
    live.broker.published.clear()
    assert live.restore(changed, "--confirm", restore_id) == 0
    # The backup is saved before the module is asked the third time.
    first = [*reads(kit.RELAY) * 2, ask(kit.RELAY)]
    assert live.broker.requests[: len(first)] == first
    assert live.broker.requests[len(first)][0].endswith("_wr")
    (own,) = {*live.saved} - {changed}
    assert own.name.endswith(f"-{restore_id}.json")
    captured = capsys.readouterr()
    assert captured.out.startswith(
        "The run is complete.\nModule: Hallway relay (0xC0DE), 3 rules\n  #0  "
    )
    assert captured.out.endswith(f"\nBackup: {own}\n")
    assert captured.err == ""
    relay = live.broker.modules[kit.RELAY]
    assert relay["conditions"] == b64(kit.RELAY_CONDITIONS)
    assert flag_name(base64.b64decode(relay["descriptions"]), 0) is None


def test_restore_refuses_an_id_that_no_longer_fits_and_prints_the_new_preview(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live.restore(changed)
    old = capsys.readouterr().out
    # Somebody adds a rule after the preview.
    theirs = b64(kit.container(*kit.RELAY_RULES, pressed(5, 0)))
    live.broker.change(kit.RELAY, conditions=theirs)
    assert live.restore(changed, "--confirm", _restore_id(old)) == 5
    captured = capsys.readouterr()
    assert _restore_id(captured.out) != _restore_id(old)
    assert "Button 5 is pressed" in captured.out
    assert captured.out.endswith(f"{_NOTHING}\n")
    (line,) = captured.err.splitlines()
    assert line.startswith(f"logic restore: --confirm {_restore_id(old)!r} is not ")
    assert live.broker.operations == []
    assert live.saved == [changed]


def test_a_module_that_changes_while_the_restore_starts_exits_5(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live.restore(changed)
    restore_id = _restore_id(capsys.readouterr().out)
    theirs = b64(kit.container(pressed(5, 0)))
    change = functools.partial(live.broker.change, kit.RELAY, conditions=theirs)
    live.broker.on["get_data"] = _later(2, change)
    assert live.restore(changed, "--confirm", restore_id) == 5
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "module 0xC0DE changed since" in captured.err
    assert "`logic restore` without --confirm" in captured.err
    assert live.broker.operations == []


@pytest.mark.parametrize("confirmed", [False, True])
def test_restore_prints_the_preview_of_a_module_that_it_cannot_write(
    live: _Live, capsys: pytest.CaptureFixture[str], confirmed: bool
) -> None:
    made = plan(add(on(kit.BUTTON_4), send(9, kit.PANEL)))
    written = b64(made.modules[0].after.conditions)
    live.broker.change(kit.PANEL, conditions=written)
    text = _backup_of(made)
    live.plan_file.write_text(text, encoding="utf-8")
    assert live.restore(live.plan_file) == 5
    out = capsys.readouterr().out
    more = ["--confirm", _restore_id(out)] if confirmed else []
    assert live.restore(live.plan_file, *more) == 5
    captured = capsys.readouterr()
    assert captured.out == out
    assert out.startswith("Module: Hallway panel (0xBEEF), 1 rule -> 0\n")
    assert captured.err.startswith("logic restore: module 0xBEEF is of type 11 ")
    assert live.broker.operations == []


def test_a_restore_that_would_change_nothing_exits_5(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live.broker = LogicBroker()
    assert live.restore(changed) == 5
    assert "would change nothing" in capsys.readouterr().err


def test_a_restore_that_stops_shows_how_to_go_on_and_how_to_undo_it(
    live: _Live, changed: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live.restore(changed)
    restore_id = _restore_id(capsys.readouterr().out)
    _refuse_rules(live)
    assert live.restore(changed, "--confirm", restore_id) == 6
    (own,) = {*live.saved} - {changed}
    text = capsys.readouterr().err
    lines = text.splitlines()
    commands = [shlex.split(line) for line in lines if line.startswith("  ampio-mqtt")]
    assert [command[4] for command in commands] == [str(changed), str(own)]
    assert f"Backup: {own}" in lines
    # The sentence is about the command that undoes the run, which comes last.
    assert lines[-2].startswith("  ampio-mqtt")
    assert lines[-1] == _NO_CHANGE
    # The first command goes on from what the stopped run left.
    live.broker.refusing.clear()
    live.broker.answers.clear()
    argv = commands[0][1:]
    assert main(argv) == 0
    restore_id = _restore_id(capsys.readouterr().out)
    assert main([*argv, "--confirm", restore_id]) == 0
    relay = live.broker.modules[kit.RELAY]
    assert relay["conditions"] == b64(kit.RELAY_CONDITIONS)


def test_a_restore_that_stops_without_a_change_shows_only_how_to_go_on(
    live: _Live,
    changed: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    live.restore(changed)
    restore_id = _restore_id(capsys.readouterr().out)
    live.broker.refusing.add(_NAMES)
    live.broker.answers[_NAMES] = [_ERROR]
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{_SECRET}\n"))
    assert live.restore(changed, "--confirm", restore_id, "--password-stdin") == 6
    text = capsys.readouterr().err
    assert _printed_command(text)[3] == str(changed)
    assert text.splitlines()[-2:] == [
        "This run needs no restore, because every module is unchanged.",
        _PASSWORD_LINE,
    ]
    assert text.count("  ampio-mqtt logic restore ") == 1


def test_ctrl_c_before_a_restore_writes_exits_130(live: _Live, changed: Path) -> None:
    live.broker.on["scenes"] = _interrupt
    assert live.restore(changed) == 130
    assert live.broker.operations == []


# --- the settings ---------------------------------------------------------------


@pytest.mark.parametrize("command", ["apply", "restore"])
def test_a_command_that_writes_takes_its_settings_as_the_others_do(
    monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    seen: list[tuple[Connection, str | None]] = []

    def run(args: argparse.Namespace, conn: Connection, environ: object) -> int:
        assert environ is os.environ
        seen.append((conn, args.confirm))
        return 0

    monkeypatch.setattr(_logic_write, f"run_{command}", run)
    for name, value in zip(_VARIABLES, ("env-h", "1884", "pw"), strict=True):
        monkeypatch.setenv(name, value)
    file = {"apply": "--plan", "restore": "--backup"}[command]
    argv = ["logic", command, file, "f", "--backup-dir", "d", "--host", "flag-h"]
    assert main(argv) == 0
    assert main([*argv, "--confirm", "0a1b2c3d"]) == 0
    conn = Connection("flag-h", 1884, None, "pw")
    assert seen == [(conn, None), (conn, "0a1b2c3d")]


def test_the_writer_gets_the_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[tuple[str, str | None, int]] = []
    made = object()

    def build(host: str, password: str | None, *, port: int) -> object:
        built.append((host, password, port))
        return made

    monkeypatch.setattr(_logic_write, "LogicWriter", build)
    assert _logic_write._writer(Connection("h", 1884, None, "pw")) is made
    assert built == [("h", "pw", 1884)]


@pytest.mark.parametrize("command", ["apply", "restore"])
def test_the_help_asks_to_close_designer(
    capsys: pytest.CaptureFixture[str], command: str
) -> None:
    with pytest.raises(SystemExit):
        main(["logic", command, "--help"])
    assert "Close Designer" in capsys.readouterr().out
