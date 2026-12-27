"""The ``ampio-mqtt logic`` commands that serve a change of the logic.

``logic leaves`` lists what a rule can name, and ``logic plan`` turns a change
file into a plan and prints what the plan does. Both read files only. ``logic
apply`` writes a plan to the modules, and ``logic restore`` puts a backup back.
Each of the two writes only with the id that its preview printed.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import shlex
import sys
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from ampio_mqtt import AmpioError, LogicWriter, WriteResult, __version__
from ampio_mqtt._logic_writer import DesignerOpenError
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle, fetch_bundle
from ampio_mqtt.cli._common import (
    EXIT_CATALOGUE,
    EXIT_CONNECTION,
    EXIT_INCOMPLETE,
    EXIT_INPUT,
    EXIT_OK,
    EXIT_REFUSED,
    Connection,
    UsageError,
    add_connection_arguments,
    connection,
)
from ampio_mqtt.cli._files import (
    add_cache_dir,
    backup_dir,
    cache_bundle,
    cache_dir_of,
    failed,
    output,
    read_snapshot,
    read_text,
    select_catalogue,
    to_stdout,
    warn,
    write_new,
)
from ampio_mqtt.logic import (
    Backup,
    BundleRef,
    Catalogue,
    CatalogueError,
    ChangeError,
    CompileError,
    Plan,
    PlanError,
    dump_backup,
    dump_leaves,
    dump_plan,
    list_leaves,
    load_backup,
    load_plan,
    make_plan,
    make_restore_plan,
)
from ampio_mqtt.logic._graph_conditions import written_mac
from ampio_mqtt.logic._leaf_list import UnknownModuleError
from ampio_mqtt.logic._preview import render_rules

_LOGGER = logging.getLogger(__name__)

_LEAVES = "logic leaves"
_PLAN = "logic plan"
_APPLY = "logic apply"
_RESTORE = "logic restore"

_LEAVES_EXAMPLES = """\
examples:
  ampio-mqtt logic leaves --snapshot snapshot.json --out leaves.json
  ampio-mqtt logic leaves --snapshot snapshot.json --catalogue catalogue.json
  ampio-mqtt logic leaves --snapshot snapshot.json --match kitchen --role target
"""

_PLAN_EXAMPLES = """\
examples:
  ampio-mqtt logic plan --snapshot snapshot.json --change change.json --out plan.json
  ampio-mqtt logic plan --snapshot snapshot.json --change change.json \\
      --catalogue catalogue.json --out plan.json
"""

_APPLY_EXAMPLES = """\
examples:
  ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups
  ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups \\
      --confirm 1a2b3c4d
"""

_RESTORE_EXAMPLES = """\
examples:
  ampio-mqtt logic restore --host 192.0.2.10 --backup backup.json --backup-dir backups
  ampio-mqtt logic restore --host 192.0.2.10 --backup backup.json --backup-dir backups \\
      --confirm 1a2b3c4d
"""

# How to do what the refusal of a plan that no longer fits asks for: run the
# analysis again and make a new plan.
_NEW_PLAN = {
    _APPLY: "`logic analyze` runs the analysis, and `logic plan` makes the plan.",
    _RESTORE: "`logic restore` without --confirm does both.",
}
# What to do when the M-SERV serves another web bundle than a file needs.
_OTHER_BUNDLE = {
    _APPLY: "the plan was made with another version of Designer than the M-SERV has "
    "now. Run `logic analyze` again and make a new plan",
    _RESTORE: "the backup was made with another version of Designer than the M-SERV "
    "has now, and the cache does not have that version. Run the command on the "
    "machine where the backup was made, because its cache has it",
}
_STATES = {
    "unchanged": "It holds what it held before this run.",
    "written": "It holds everything that this run had to write.",
    "different": "It holds a part of what this run had to write, or something else.",
    "unknown": "It did not confirm its last write, or it cannot be read.",
}


def add_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the four commands to the logic group."""
    leaves = commands.add_parser(
        "leaves",
        help="List everything that a rule can name",
        description="List every input, output and value of the modules that a rule "
        "can name,\nused or not. The list holds names and macs. A leaf must fit every "
        "search flag\nthat is given.",
        epilog=_LEAVES_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    _add_snapshot_file(leaves)
    _add_catalogue_file(leaves)
    leaves.add_argument(
        "--match",
        metavar="TEXT",
        action="append",
        help="Keep the leaves with TEXT in a name or the key, without account of "
        "case or accents. Repeat it to require more texts",
    )
    leaves.add_argument(
        "--module",
        metavar="MAC",
        help="Keep the leaves of the module with this factory mac, such as 0xC0DE",
    )
    leaves.add_argument(
        "--role",
        choices=("trigger", "link", "target"),
        help="Keep the leaves that a change can name in this role",
    )
    leaves.add_argument(
        "--out",
        metavar="FILE",
        help="Write the list to this file, readable by its owner only, "
        "instead of stdout",
    )
    add_cache_dir(leaves)
    leaves.set_defaults(handler=leaves_main, command_parser=leaves)

    plan = commands.add_parser(
        "plan",
        help="Turn a change file into a plan and print what it does",
        description="Turn a change file into a plan of the bytes to write, and print "
        "what the plan\ndoes and its id. Nothing is written to a module. The plan "
        "file can hold alarm\ndigits.",
        epilog=_PLAN_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    _add_snapshot_file(plan)
    plan.add_argument(
        "--change",
        metavar="FILE",
        required=True,
        help="Read the change from this file",
    )
    _add_catalogue_file(plan)
    plan.add_argument(
        "--out",
        metavar="FILE",
        required=True,
        help="Write the plan to this file, readable by its owner only",
    )
    add_cache_dir(plan)
    plan.set_defaults(handler=plan_main, command_parser=plan)

    apply = commands.add_parser(
        "apply",
        help="Write a plan to the modules",
        description="Write a plan to the modules of the live M-SERV as the "
        "administrator account.\nWithout --confirm, check that the plan still fits, "
        "print what it does and write\nnothing. Close Designer before a run, because "
        "the server cannot tell two writers\napart. A backup of everything that "
        "changes is saved first.",
        epilog=_APPLY_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    apply.add_argument(
        "--plan",
        metavar="FILE",
        required=True,
        help="Read the plan from this file",
    )
    _add_write_arguments(apply)
    apply.set_defaults(handler=apply_main, command_parser=apply)

    restore = commands.add_parser(
        "restore",
        help="Put the rules of a backup back",
        description="Put the modules of a backup back on the live M-SERV as the "
        "administrator account.\nWithout --confirm, print what the restore does now "
        "and write nothing.\nClose Designer before a run, because the server cannot "
        "tell two writers apart.\nA new backup of everything that changes is saved "
        "first.",
        epilog=_RESTORE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    restore.add_argument(
        "--backup",
        metavar="FILE",
        required=True,
        help="Read the backup from this file",
    )
    _add_write_arguments(restore)
    restore.set_defaults(handler=restore_main, command_parser=restore)


def _add_write_arguments(parser: argparse.ArgumentParser) -> None:
    """The flags of both commands that write."""
    parser.add_argument(
        "--backup-dir",
        metavar="DIR",
        required=True,
        help="Save the backup, readable by its owner only, in this directory, and "
        "create it when it does not exist",
    )
    parser.add_argument(
        "--confirm",
        metavar="ID",
        help="Write, if this is the id that the preview printed",
    )
    add_connection_arguments(parser, username=False)
    add_cache_dir(parser)


def _add_snapshot_file(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--snapshot",
        metavar="FILE",
        required=True,
        help="Read the snapshot from this file",
    )


def _add_catalogue_file(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--catalogue",
        metavar="FILE",
        help="Read the catalogue from this file instead of the cache",
    )


def leaves_main(args: argparse.Namespace) -> int:
    """Run ``logic leaves`` with the process environment."""
    return run_leaves(args, os.environ)


def plan_main(args: argparse.Namespace) -> int:
    """Run ``logic plan`` with the process environment."""
    return run_plan(args, os.environ)


def apply_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``logic apply``."""
    conn = connection(args, sys.stdin, os.environ, username=False)
    return run_apply(args, conn, os.environ)


def restore_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``logic restore``."""
    conn = connection(args, sys.stdin, os.environ, username=False)
    return run_restore(args, conn, os.environ)


def run_leaves(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Write the leaves of one snapshot."""
    cache_dir = cache_dir_of(args, environ)
    with output(args.out) as write:
        snapshot = read_snapshot(_LEAVES, args.snapshot)
        if isinstance(snapshot, int):
            return snapshot
        catalogue = select_catalogue(
            _LEAVES, snapshot.bundle, args.catalogue, cache_dir
        )
        if isinstance(catalogue, int):
            return catalogue
        try:
            leaves = list_leaves(
                snapshot,
                catalogue,
                library=__version__,
                match=args.match or (),
                module=args.module,
                role=args.role,
            )
        except UnknownModuleError as err:
            raise UsageError(f"--module: {err}") from None
        except CatalogueError as err:
            return failed(_LEAVES, str(err), EXIT_CATALOGUE)
        write(dump_leaves(leaves))
    return EXIT_OK


def run_plan(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Write the plan of one change, then print its preview and its id.

    A change that must not be written leaves ``--out`` as it was.
    """
    cache_dir = cache_dir_of(args, environ)
    with output(args.out) as write:
        snapshot = read_snapshot(_PLAN, args.snapshot)
        if isinstance(snapshot, int):
            return snapshot
        change = read_text(_PLAN, "--change", args.change)
        if isinstance(change, int):
            return change
        catalogue = select_catalogue(_PLAN, snapshot.bundle, args.catalogue, cache_dir)
        if isinstance(catalogue, int):
            return catalogue
        try:
            plan = make_plan(
                snapshot, catalogue, change, now_ms=time.time_ns() // 1_000_000
            )
        except CatalogueError as err:
            return failed(_PLAN, str(err), EXIT_CATALOGUE)
        except (ChangeError, CompileError, PlanError) as err:
            return failed(_PLAN, str(err), EXIT_REFUSED)
        write(dump_plan(plan))
    text = f"{plan.preview}Plan id: {plan.id}\n"
    if plan.writable is not None:
        text += f"`logic apply` will refuse this plan, because {plan.writable}.\n"
    to_stdout(text)
    return EXIT_OK


def _writer(conn: Connection) -> LogicWriter:
    return LogicWriter(conn.host, conn.password, port=conn.port)


def run_apply(
    args: argparse.Namespace,
    conn: Connection,
    environ: Mapping[str, str],
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
    writer_factory: Callable[[Connection], LogicWriter] = _writer,
) -> int:
    """Check one plan and print its preview, or write it when ``--confirm`` is its
    id. ``fetch`` and ``writer_factory`` are the test seams."""
    cache_dir = cache_dir_of(args, environ)
    directory = backup_dir(args.backup_dir)
    text = read_text(_APPLY, "--plan", args.plan)
    if isinstance(text, int):
        return text
    try:
        plan = load_plan(text)
    except PlanError as err:
        return failed(_APPLY, f"cannot use --plan {args.plan!r}: {err}", EXIT_INPUT)
    if plan.writable is not None:
        return failed(_APPLY, plan.writable, EXIT_REFUSED)
    if args.confirm not in (None, plan.id):
        return failed(
            _APPLY,
            f"--confirm {args.confirm!r} is not the id of this plan. Run the command "
            "without --confirm to see what the plan does, and its id",
            EXIT_REFUSED,
        )
    catalogue = _catalogue_of(_APPLY, plan.bundle, conn, cache_dir, fetch)
    if isinstance(catalogue, int):
        return catalogue
    run = _Run()

    async def work(writer: LogicWriter) -> None:
        if args.confirm is None:
            await _fitting(_APPLY, writer.check(plan, catalogue))
        else:
            await _write(_APPLY, writer, plan, catalogue, directory, run)

    code = _in_session(_APPLY, conn, writer_factory, work, run)
    if code is not None:
        return code
    if run.result is None:
        _print_preview("Plan id", plan)
        return EXIT_OK
    return _report(_APPLY, args, run, run.result)


def run_restore(
    args: argparse.Namespace,
    conn: Connection,
    environ: Mapping[str, str],
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
    writer_factory: Callable[[Connection], LogicWriter] = _writer,
) -> int:
    """Print what putting one backup back does now, or do it when ``--confirm`` is
    the id of that. ``fetch`` and ``writer_factory`` are the test seams."""
    cache_dir = cache_dir_of(args, environ)
    directory = backup_dir(args.backup_dir)
    text = read_text(_RESTORE, "--backup", args.backup)
    if isinstance(text, int):
        return text
    try:
        saved = load_backup(text)
    except PlanError as err:
        return failed(
            _RESTORE, f"cannot use --backup {args.backup!r}: {err}", EXIT_INPUT
        )
    catalogue = _catalogue_of(_RESTORE, saved.bundle, conn, cache_dir, fetch)
    if isinstance(catalogue, int):
        return catalogue
    plans: list[Plan] = []
    run = _Run()

    async def work(writer: LogicWriter) -> None:
        macs = [facts.factory_mac for facts, _ in saved.modules]
        live = replace(await writer.snapshot(refresh=macs), bundle=saved.bundle)
        # The time is a part of the id, so it is that of the backup in every run.
        now_ms = int(saved.taken_at.timestamp() * 1000)
        plan = make_restore_plan(live, catalogue, text, now_ms=now_ms)
        plans.append(plan)
        if plan.writable is None and plan.id == args.confirm:
            await _write(_RESTORE, writer, plan, catalogue, directory, run)

    code = _in_session(_RESTORE, conn, writer_factory, work, run)
    if code is not None:
        return code
    if run.result is not None:
        return _report(_RESTORE, args, run, run.result)
    (plan,) = plans
    _print_preview("Restore id", plan)
    if plan.writable is not None:
        return failed(_RESTORE, plan.writable, EXIT_REFUSED)
    if args.confirm is not None:
        return failed(
            _RESTORE,
            f"--confirm {args.confirm!r} is not the id of this restore. The preview "
            "shows what the restore does now",
            EXIT_REFUSED,
        )
    return EXIT_OK


# --- what the two commands that write share -------------------------------------


@dataclass(slots=True)
class _Run:
    """What a session wrote. It outlives the session, so that an interrupt while the
    connection closes does not lose it."""

    backup: Path | None = None
    result: WriteResult | None = None  # None while nothing can have been written
    rules: str = ""  # what the modules hold after a complete run
    unread: str = "the read was interrupted"  # why there are no rules
    names_only: bool = False  # whether no module had to take rules or links
    designer_open: bool = False


def _catalogue_of(
    command: str,
    bundle: BundleRef,
    conn: Connection,
    cache_dir: Path,
    fetch: Callable[[str], FetchedBundle],
) -> Catalogue | int:
    """The catalogue of ``bundle``, or the exit code of a failure. The bundle is
    downloaded only when the cache has neither the catalogue nor the bundle."""

    def download() -> bytes | int:
        try:
            fetched = fetch(conn.host)
        except BundleFetchError as err:
            return failed(command, str(err), EXIT_CONNECTION)
        if fetched.sha256 != bundle.sha256:
            return failed(command, _OTHER_BUNDLE[command], EXIT_INPUT)
        cache_bundle(command, cache_dir, fetched.data)
        return fetched.data

    return select_catalogue(command, bundle, None, cache_dir, download=download)


def _in_session(
    command: str,
    conn: Connection,
    writer_factory: Callable[[Connection], LogicWriter],
    work: Callable[[LogicWriter], Awaitable[None]],
    run: _Run,
) -> int | None:
    """Do ``work`` in a session of its own. Return the exit code of a failure, which
    is one before any write, or None. A Ctrl-C raises only when ``run`` has no
    result."""

    async def session() -> None:
        async with writer_factory(conn) as writer:
            try:
                await work(writer)
            finally:
                run.designer_open = writer.designer_open

    try:
        asyncio.run(session())
    except (CompileError, PlanError) as err:
        return failed(command, str(err), EXIT_REFUSED)
    except CatalogueError as err:
        return failed(command, str(err), EXIT_CATALOGUE)
    except AmpioError as err:
        return failed(command, str(err), EXIT_CONNECTION)
    except KeyboardInterrupt:
        if run.result is None:
            raise
    return None


async def _fitting[T](command: str, work: Awaitable[T]) -> T:
    """What ``work`` gives. When it refuses a plan that no longer fits, the message
    also names the commands that make a new one."""
    try:
        return await work
    except DesignerOpenError:
        raise
    except PlanError as err:
        raise PlanError(f"{err} {_NEW_PLAN[command]}") from err


async def _write(
    command: str,
    writer: LogicWriter,
    plan: Plan,
    catalogue: Catalogue,
    directory: Path,
    run: _Run,
) -> None:
    """Write ``plan`` after a backup in ``directory``, and keep in ``run`` how that
    ends."""
    macs = [module.facts.factory_mac for module in plan.modules]
    run.names_only = not any(module.starts_rules for module in plan.modules)

    def save_backup(backup: Backup) -> None:
        stem = f"backup-{backup.taken_at:%Y%m%dT%H%M%SZ}-{plan.id}"
        run.backup = write_new(directory, stem, dump_backup(backup))
        # A second Ctrl-C ends the run without a result, and this one stays.
        run.result = WriteResult(
            dict.fromkeys(macs, "unknown"), False, "the run was interrupted"
        )

    written = writer.apply(plan, catalogue, confirm=plan.id, save_backup=save_backup)
    try:
        run.result = await _fitting(command, written)
    except (AmpioError, asyncio.CancelledError):
        run.result = None  # the run ended before its first write
        raise
    if run.result.failure is None:
        try:
            live = replace(await writer.snapshot(), bundle=plan.bundle)
            run.rules = render_rules(live, catalogue, macs)
        except AmpioError as err:
            run.unread = str(err)
        except Exception as err:
            _LOGGER.exception("An unexpected error in the last read of a run")
            run.unread = f"unexpected {type(err).__name__}, see the log"


def _print_preview(label: str, plan: Plan) -> None:
    to_stdout(f"{plan.preview}{label}: {plan.id}\nNothing was written.\n")


def _report(
    command: str, args: argparse.Namespace, run: _Run, result: WriteResult
) -> int:
    """Print how a run that could write ended, and return its exit code."""
    if run.designer_open:
        warn(
            command,
            "a Designer page was open during the run. Close it before somebody saves "
            "in it, because its next save can put old rules back",
        )
    if result.failure is not None:
        lines = [result.failure]
        lines += (
            f"Module {written_mac(mac)}: {state}. {_STATES[state]}"
            for mac, state in result.modules.items()
        )
        lines += [f"Backup: {run.backup}", *_next_steps(command, args, run, result)]
        return failed(command, "\n".join(lines), EXIT_INCOMPLETE)
    # Without the names, a run that had to write nothing else is not complete.
    unsaved = run.names_only and result.names_failure is not None
    if result.names_failure is not None:
        what = "the rules run, but the save of their names"
        if unsaved:
            what = "the save of the rule names"
        names = f"{what} was not confirmed: {result.names_failure}"
        if run.rules:
            names += ". The list shows the names as they are now"
            if unsaved:
                names += ". If they are the old ones, run the command again"
        warn(command, names)
    if not run.rules:
        wrote = "" if unsaved else "every write was read back, but "
        warn(command, f"{wrote}the rules cannot be shown: {run.unread}")
    head = "" if unsaved else "The run is complete.\n"
    to_stdout(f"{head}{run.rules}Backup: {run.backup}\n")
    return EXIT_INCOMPLETE if unsaved else EXIT_OK


def _next_steps(
    command: str, args: argparse.Namespace, run: _Run, result: WriteResult
) -> list[str]:
    """What a person can do after a run that stopped."""
    states = set(result.modules.values())
    unchanged = states <= {"unchanged"}
    shows = "It prints what a restore changes now, and it writes nothing:"
    lines = []
    if "unknown" in states:
        lines.append(
            "A module that is unknown can still finish its last write. Wait a minute "
            "before you restore. The command below then reads the module again."
        )
    if command == _RESTORE:
        lines.append(f"To go on with this restore, start with this command. {shows}")
        lines.append(_restore_command(args, args.backup))
    if unchanged:
        lines.append("This run needs no restore, because every module is unchanged.")
    else:
        lines.append(f"To undo this run, start with this command. {shows}")
        lines.append(_restore_command(args, str(run.backup)))
        when = " after that minute" if "unknown" in states else ""
        lines.append(
            f"If it says{when} that a restore would change nothing, the rules are as "
            "before this run. Only an unused link or the name of a flag can differ."
        )
    if args.password_stdin and (command == _RESTORE or not unchanged):
        lines.append("Give the password on standard input, as in this run.")
    return lines


def _restore_command(args: argparse.Namespace, backup: str) -> str:
    """The line with the command that shows the restore of ``backup``. It has the
    connection flags and the cache of ``args``, and paths that fit every working
    directory."""

    def path(text: str) -> str:
        return str(Path(text).absolute())

    words = ["ampio-mqtt", "logic", "restore", "--backup", path(backup)]
    words += ["--backup-dir", path(args.backup_dir)]
    if args.host is not None:
        words += ["--host", args.host]
    if args.port is not None:
        words += ["--port", str(args.port)]
    if args.password_stdin:
        words.append("--password-stdin")
    if args.cache_dir is not None:
        words += ["--cache-dir", path(args.cache_dir)]
    return f"  {shlex.join(words)}"
