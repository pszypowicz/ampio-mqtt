"""ampio-mqtt logic: read, check and change the logic built in Designer.

``logic catalogue`` writes the function catalogue of a Designer web bundle,
and ``logic snapshot`` captures the Designer logic from the live M-SERV.
``logic decode`` decodes a snapshot into the logic graph, and ``logic check``
writes the findings of a graph. Each of these four writes JSON to stdout as
UTF-8, or replaces the ``--out`` file whole when it completes.
``logic analyze`` captures, decodes and checks in one run, and replaces its
three files in ``--out-dir`` whole when the check completes.
:mod:`ampio_mqtt.cli._logic_write` holds the commands that serve a change.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from ampio_mqtt import AmpioAdminClient, AmpioError, __version__
from ampio_mqtt.cli import _logic_write
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle, fetch_bundle
from ampio_mqtt.cli._common import (
    EXIT_CATALOGUE,
    EXIT_CONNECTION,
    EXIT_INPUT,
    EXIT_OK,
    HOST_ENV,
    Connection,
    UsageError,
    add_connection_arguments,
    connection,
)
from ampio_mqtt.cli._files import (
    add_cache_dir,
    cache_bundle,
    cache_catalogue,
    cache_dir_of,
    failed,
    out_dir,
    output,
    read_snapshot,
    read_text,
    select_catalogue,
)
from ampio_mqtt.logic import (
    BundleRef,
    Catalogue,
    CatalogueError,
    GraphError,
    LogicSnapshot,
    cached_catalogue,
    check,
    decode,
    dump_catalogue,
    dump_findings,
    dump_graph,
    dump_snapshot,
    extract_catalogue,
    load_graph,
)

_CATALOGUE = "logic catalogue"
_SNAPSHOT = "logic snapshot"
_DECODE = "logic decode"
_CHECK = "logic check"
_ANALYZE = "logic analyze"
# The files `logic analyze` writes into --out-dir, in the order it writes them.
_ANALYZE_FILES = ("snapshot.json", "graph.json", "findings.json")

_LOGIC_EXAMPLES = """\
examples:
  ampio-mqtt logic catalogue --host 192.0.2.10 --out catalogue.json
  ampio-mqtt logic snapshot --host 192.0.2.10 --out snapshot.json
  ampio-mqtt logic decode --snapshot snapshot.json --out graph.json
  ampio-mqtt logic check --graph graph.json --out findings.json
  ampio-mqtt logic analyze --host 192.0.2.10 --out-dir analysis
  ampio-mqtt logic leaves --snapshot snapshot.json --out leaves.json
  ampio-mqtt logic plan --snapshot snapshot.json --change change.json --out plan.json
  ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups
  ampio-mqtt logic restore --host 192.0.2.10 --backup backup.json --backup-dir backups
"""

_CATALOGUE_EXAMPLES = """\
examples:
  ampio-mqtt logic catalogue --host 192.0.2.10
  ampio-mqtt logic catalogue --bundle index-a1b2c3.js --out catalogue.json
  ampio-mqtt logic catalogue --host 192.0.2.10 --refresh --cache-dir ./cache
"""

_SNAPSHOT_EXAMPLES = """\
examples:
  ampio-mqtt logic snapshot --host 192.0.2.10 --out snapshot.json
  printf '%s\\n' "$ADMIN_PASSWORD" | \\
      ampio-mqtt logic snapshot --password-stdin --out snapshot.json
  ampio-mqtt logic snapshot --host 192.0.2.10 --cache-dir ./cache
"""

_DECODE_EXAMPLES = """\
examples:
  ampio-mqtt logic decode --snapshot snapshot.json --out graph.json
  ampio-mqtt logic decode --snapshot snapshot.json --catalogue catalogue.json
  ampio-mqtt logic decode --snapshot snapshot.json --reveal --out graph.json
"""

_CHECK_EXAMPLES = """\
examples:
  ampio-mqtt logic check --graph graph.json
  ampio-mqtt logic check --graph graph.json --out findings.json
"""

_ANALYZE_EXAMPLES = """\
examples:
  ampio-mqtt logic analyze --host 192.0.2.10 --out-dir analysis
  printf '%s\\n' "$ADMIN_PASSWORD" | \\
      ampio-mqtt logic analyze --password-stdin --out-dir analysis
  ampio-mqtt logic analyze --host 192.0.2.10 --out-dir analysis --reveal
"""


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the logic group and its commands."""
    parser = commands.add_parser(
        "logic",
        help="Read and change the logic an installer builds in Ampio Designer",
        description="Read and change the logic an installer builds in Ampio Designer.",
        epilog=_LOGIC_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    logic = parser.add_subparsers(
        dest="logic_command", required=True, metavar="COMMAND"
    )
    _add_catalogue(logic)
    _add_snapshot(logic)
    _add_decode(logic)
    _add_check(logic)
    _add_analyze(logic)
    _logic_write.add_parsers(logic)


def _add_catalogue(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "catalogue",
        help="Write Designer's function catalogue for a web bundle",
        description="Write Designer's function catalogue for a web bundle, read "
        "from a file\nor downloaded from the M-SERV. The bundle and its catalogue "
        "are cached under\nthe bundle's sha256.",
        epilog=_CATALOGUE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--host", help=f"M-SERV host to download the bundle from (default: ${HOST_ENV})"
    )
    parser.add_argument(
        "--bundle",
        metavar="FILE",
        help="Read the bundle from this file instead of downloading it",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Extract the catalogue again and replace its cache entry",
    )
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="Write the catalogue to this file instead of stdout",
    )
    add_cache_dir(parser)
    parser.set_defaults(handler=catalogue_main, command_parser=parser)


def _add_snapshot(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "snapshot",
        help="Capture the Designer logic from the M-SERV as the admin account",
        description="Capture the Designer logic from the live M-SERV as the "
        "administrator account,\nwith a reference to the web bundle it was "
        "captured under. The bundle is cached\nunder its sha256. The snapshot "
        "holds integration secrets verbatim.",
        epilog=_SNAPSHOT_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    add_connection_arguments(parser, username=False)
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="Write the snapshot to this file, readable by its owner only, "
        "instead of stdout",
    )
    add_cache_dir(parser)
    parser.set_defaults(handler=snapshot_main, command_parser=parser)


def _add_decode(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "decode",
        help="Decode a logic snapshot into the logic graph",
        description="Decode a logic snapshot into the logic graph, with the "
        "catalogue of the bundle\nthe snapshot was captured under. The graph "
        "masks secrets and edit times unless\n--reveal is given.",
        epilog=_DECODE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--snapshot",
        metavar="FILE",
        required=True,
        help="Read the snapshot from this file",
    )
    parser.add_argument(
        "--catalogue",
        metavar="FILE",
        help="Read the catalogue from this file instead of the cache",
    )
    parser.add_argument(
        "--reveal",
        action="store_true",
        help="Write the masked values verbatim, integration secrets included",
    )
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="Write the graph to this file, readable by its owner only, "
        "instead of stdout",
    )
    add_cache_dir(parser)
    parser.set_defaults(handler=decode_main, command_parser=parser)


def _add_check(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "check",
        help="Check a logic graph and write its findings",
        description="Check a logic graph against Designer's rules and for "
        "structural faults, and\nwrite the findings. A finding does not change "
        "the exit code.",
        epilog=_CHECK_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        "--graph",
        metavar="FILE",
        required=True,
        help="Read the graph from this file",
    )
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="Write the findings to this file, readable by its owner only, "
        "instead of stdout",
    )
    parser.set_defaults(handler=check_main, command_parser=parser)


def _add_analyze(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "analyze",
        help="Capture, decode and check the Designer logic in one run",
        description="Capture the Designer logic from the live M-SERV as the "
        "administrator account,\ndecode it and check it. Write snapshot.json, "
        "graph.json and findings.json into\none directory. The graph masks "
        "secrets and edit times unless --reveal is given.\nThe snapshot holds "
        "integration secrets verbatim.",
        epilog=_ANALYZE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    add_connection_arguments(parser, username=False)
    parser.add_argument(
        "--out-dir",
        metavar="DIR",
        required=True,
        help="Write the three files, readable by their owner only, into this "
        "directory, and create it when it does not exist",
    )
    parser.add_argument(
        "--reveal",
        action="store_true",
        help="Write the masked values of the graph verbatim, integration "
        "secrets included",
    )
    add_cache_dir(parser)
    parser.set_defaults(handler=analyze_main, command_parser=parser)


def catalogue_main(args: argparse.Namespace) -> int:
    """Run ``logic catalogue`` with the process environment."""
    return run_catalogue(args, os.environ)


def snapshot_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``logic snapshot``."""
    conn = connection(args, sys.stdin, os.environ, username=False)
    return run_snapshot(args, conn, os.environ)


def decode_main(args: argparse.Namespace) -> int:
    """Run ``logic decode`` with the process environment."""
    return run_decode(args, os.environ)


def check_main(args: argparse.Namespace) -> int:
    """Run ``logic check``."""
    return run_check(args)


def analyze_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``logic analyze``."""
    conn = connection(args, sys.stdin, os.environ, username=False)
    return run_analyze(args, conn, os.environ)


def run_catalogue(
    args: argparse.Namespace,
    environ: Mapping[str, str],
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
) -> int:
    """Write the catalogue of one bundle. ``fetch`` is the test seam."""
    bundle: str | None = args.bundle
    host = ""
    if bundle is None:
        host = args.host if args.host is not None else environ.get(HOST_ENV, "")
        if not host:
            raise UsageError(f"missing --bundle, or --host (or {HOST_ENV})")
    cache_dir = cache_dir_of(args, environ)
    with output(args.out) as write:
        if bundle is not None:
            try:
                data = Path(bundle).read_bytes()
            except OSError as err:
                return failed(
                    _CATALOGUE,
                    f"cannot read --bundle {bundle!r}: {err.strerror}",
                    EXIT_INPUT,
                )
            sha256 = hashlib.sha256(data).hexdigest()
        else:
            try:
                fetched = fetch(host)
            except BundleFetchError as err:
                return failed(_CATALOGUE, str(err), EXIT_CONNECTION)
            data, sha256 = fetched.data, fetched.sha256
        cache_bundle(_CATALOGUE, cache_dir, data)
        catalogue: Catalogue | None = None
        if not args.refresh:
            try:
                catalogue = cached_catalogue(cache_dir, sha256)
            except CatalogueError as err:
                return failed(
                    _CATALOGUE,
                    f"cannot use the cache entry for this bundle in {cache_dir}: "
                    f"{err}. Give --refresh to replace it",
                    EXIT_INPUT,
                )
        if catalogue is None:
            try:
                catalogue = extract_catalogue(data)
            except CatalogueError as err:
                return failed(_CATALOGUE, str(err), EXIT_CATALOGUE)
            cache_catalogue(_CATALOGUE, cache_dir, catalogue)
        write(dump_catalogue(catalogue))
    return EXIT_OK


def run_decode(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Write the graph of one snapshot, decoded with its catalogue."""
    cache_dir = cache_dir_of(args, environ)
    with output(args.out) as write:
        snapshot = read_snapshot(_DECODE, args.snapshot)
        if isinstance(snapshot, int):
            return snapshot
        catalogue = select_catalogue(
            _DECODE, snapshot.bundle, args.catalogue, cache_dir
        )
        if isinstance(catalogue, int):
            return catalogue
        try:
            graph = decode(snapshot, catalogue, library=__version__, reveal=args.reveal)
        except CatalogueError as err:
            return failed(_DECODE, str(err), EXIT_CATALOGUE)
        write(dump_graph(graph))
    return EXIT_OK


def run_check(args: argparse.Namespace) -> int:
    """Write the findings of one graph. A finding does not change the exit code."""
    with output(args.out) as write:
        text = read_text(_CHECK, "--graph", args.graph)
        if isinstance(text, int):
            return text
        refused = f"cannot use --graph {args.graph!r}"
        try:
            graph = load_graph(text)
            findings = check(graph)
        except GraphError as err:
            return failed(_CHECK, f"{refused}: {err}", EXIT_INPUT)
        revealed = graph.document.get("revealed")
        if not isinstance(revealed, bool):
            return failed(
                _CHECK, f"{refused}: the graph's revealed is not a bool", EXIT_INPUT
            )
        write(dump_findings(findings, library=__version__, revealed=revealed))
    return EXIT_OK


def _admin_client(conn: Connection) -> AmpioAdminClient:
    return AmpioAdminClient(conn.host, conn.password, port=conn.port)


async def _capture(
    conn: Connection, client_factory: Callable[[Connection], AmpioAdminClient]
) -> LogicSnapshot | None:
    """The captured logic, or None when the initial discovery did not complete.

    The client disconnects in every path. An :class:`AmpioError` propagates.
    """
    client = client_factory(conn)
    try:
        if not await client.connect():
            return None
        return await client.capture_logic()
    finally:
        await client.disconnect()


def _captured(
    command: str,
    conn: Connection,
    cache_dir: Path,
    fetch: Callable[[str], FetchedBundle],
    client_factory: Callable[[Connection], AmpioAdminClient],
) -> tuple[LogicSnapshot, bytes] | int:
    """The snapshot with its bundle reference, and the bundle bytes, or the
    exit code of a failure.

    The download runs in the calling thread outside the event loop, so a
    Ctrl-C stops it at once. The downloaded bundle is cached before the
    capture. A failure prints its one stderr line.
    """
    try:
        fetched = fetch(conn.host)
    except BundleFetchError as err:
        return failed(command, str(err), EXIT_CONNECTION)
    cache_bundle(command, cache_dir, fetched.data)
    try:
        snapshot = asyncio.run(_capture(conn, client_factory))
    except AmpioError as err:
        return failed(command, str(err), EXIT_CONNECTION)
    if snapshot is None:
        return failed(
            command,
            "discovery did not complete, so the list of objects is incomplete",
            EXIT_CONNECTION,
        )
    bundle = BundleRef(asset=fetched.asset, sha256=fetched.sha256)
    return dataclasses.replace(snapshot, bundle=bundle), fetched.data


def run_snapshot(
    args: argparse.Namespace,
    conn: Connection,
    environ: Mapping[str, str],
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
    client_factory: Callable[[Connection], AmpioAdminClient] = _admin_client,
) -> int:
    """Capture one snapshot. ``fetch`` and ``client_factory`` are the test seams."""
    cache_dir = cache_dir_of(args, environ)
    with output(args.out) as write:
        captured = _captured(_SNAPSHOT, conn, cache_dir, fetch, client_factory)
        if isinstance(captured, int):
            return captured
        snapshot, _ = captured
        write(dump_snapshot(snapshot))
    return EXIT_OK


def run_analyze(
    args: argparse.Namespace,
    conn: Connection,
    environ: Mapping[str, str],
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
    client_factory: Callable[[Connection], AmpioAdminClient] = _admin_client,
) -> int:
    """Capture, decode and check one snapshot, and write the snapshot, the
    graph and the findings into ``--out-dir``. ``fetch`` and ``client_factory``
    are the test seams.

    The files are written only after the capture, the decode and the check
    complete. A finding does not change the exit code.
    """
    cache_dir = cache_dir_of(args, environ)
    with out_dir(args.out_dir, _ANALYZE_FILES) as writers:
        captured = _captured(_ANALYZE, conn, cache_dir, fetch, client_factory)
        if isinstance(captured, int):
            return captured
        snapshot, data = captured
        catalogue = select_catalogue(
            _ANALYZE, snapshot.bundle, None, cache_dir, data=data
        )
        if isinstance(catalogue, int):
            return catalogue
        try:
            graph = decode(snapshot, catalogue, library=__version__, reveal=args.reveal)
        except CatalogueError as err:
            return failed(_ANALYZE, str(err), EXIT_CATALOGUE)
        findings = check(graph)
        texts = (
            dump_snapshot(snapshot),
            dump_graph(graph),
            dump_findings(findings, library=__version__, revealed=args.reveal),
        )
        for write, text in zip(writers, texts, strict=True):
            write(text)
    return EXIT_OK
