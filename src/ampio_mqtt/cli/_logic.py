"""ampio-mqtt logic: read, decode and check the logic built in Designer.

``logic catalogue`` writes the function catalogue of a Designer web bundle,
and ``logic snapshot`` captures the Designer logic from the live M-SERV.
``logic decode`` decodes a snapshot into the logic graph, and ``logic check``
writes the findings of a graph. Each of these four writes JSON to stdout as
UTF-8, or replaces the ``--out`` file whole when it completes.
``logic analyze`` captures, decodes and checks in one run, and replaces its
three files in ``--out-dir`` whole when the check completes.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import hashlib
import os
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from ampio_mqtt import AmpioAdminClient, AmpioError, __version__
from ampio_mqtt.cli._bundle import BundleFetchError, FetchedBundle, fetch_bundle
from ampio_mqtt.cli._common import (
    CACHE_ENV,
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
from ampio_mqtt.logic import (
    BundleRef,
    Catalogue,
    CatalogueError,
    GraphError,
    LogicSnapshot,
    SnapshotError,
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
from ampio_mqtt.logic._cache import bundle_path, catalogue_path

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
        help="Read the logic an installer builds in Ampio Designer",
        description="Read the logic an installer builds in Ampio Designer.",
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
    _add_cache_dir(parser)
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
    _add_cache_dir(parser)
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
    _add_cache_dir(parser)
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
    _add_cache_dir(parser)
    parser.set_defaults(handler=analyze_main, command_parser=parser)


def _add_cache_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache-dir",
        metavar="DIR",
        help=f"Catalogue cache directory (default: ${CACHE_ENV}/ampio-mqtt/"
        "catalogue, else ~/.cache/ampio-mqtt/catalogue)",
    )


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


def _warn(command: str, message: str) -> None:
    """Print one stderr line for ``command``."""
    print(f"{command}: {message}", file=sys.stderr)


def _failed(command: str, message: str, code: int) -> int:
    """Print the one stderr line of a failed run and return its exit code."""
    _warn(command, message)
    return code


def _cache_dir(args: argparse.Namespace, environ: Mapping[str, str]) -> Path:
    """The ``--cache-dir`` directory, else the default one for ``environ``."""
    if args.cache_dir is not None:
        return Path(args.cache_dir)
    return default_cache_dir(environ)


def _cache_bundle(command: str, cache_dir: Path, data: bytes) -> None:
    """Store the bundle ``data``, or print one warning when the write fails."""
    try:
        store_bundle(cache_dir, data)
    except CatalogueError as err:
        _warn(command, f"cannot cache the bundle: {err}")


def _cache_catalogue(command: str, cache_dir: Path, catalogue: Catalogue) -> None:
    """Store ``catalogue``, or print one warning when the write fails."""
    try:
        store_catalogue(cache_dir, catalogue)
    except CatalogueError as err:
        _warn(command, f"cannot cache the catalogue: {err}")


def _to_stdout(text: str) -> None:
    """Write ``text`` to stdout as UTF-8 bytes, whatever the locale's encoding.

    When the reader closes stdout early, the rest of the text is dropped with
    no error, and stdout then points at the null device for the flush at exit.
    """
    try:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)


@contextlib.contextmanager
def _output(path: str | None) -> Iterator[Callable[[str], None]]:
    """A writer for the command's text: stdout, or ``path`` replaced whole.

    For a path, :func:`_replacing` gives the writer. An empty path, or one that
    names a directory, raises :class:`UsageError` on entry.
    """
    if path is None:
        yield _to_stdout
        return
    if not path or Path(path).is_dir():
        raise UsageError(f"--out must name a file, got {path!r}")
    with _replacing(Path(path), f"--out {path!r}") as write:
        yield write


@contextlib.contextmanager
def _out_dir(path: str) -> Iterator[tuple[Callable[[str], None], ...]]:
    """One writer per ``logic analyze`` file, in the directory ``path``.

    The directory and its parents are created on entry, and so are the
    temporary files of :func:`_replacing`. An empty path, and a directory
    that cannot be created, raise :class:`UsageError` on entry.
    """
    if not path:
        raise UsageError(f"--out-dir must name a directory, got {path!r}")
    directory = Path(path)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise UsageError(f"cannot create --out-dir {path!r}: {err.strerror}") from None
    with contextlib.ExitStack() as stack:
        yield tuple(
            stack.enter_context(
                _replacing(directory / name, f"{name} in --out-dir {path!r}")
            )
            for name in _ANALYZE_FILES
        )


@contextlib.contextmanager
def _replacing(target: Path, label: str) -> Iterator[Callable[[str], None]]:
    """A writer that replaces ``target`` whole with an owner-only file.

    The temporary file is created next to ``target`` on entry, so a target
    that cannot be written fails before any other work. The writer fills the
    file as UTF-8 and moves it over ``target``. When the writer does not
    complete, the temporary file is removed and ``target`` stays as it was.
    Each failure to open or write the file raises :class:`UsageError`, which
    names ``label``.
    """
    try:
        fd, temp = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
        )
    except OSError as err:
        raise UsageError(f"cannot open {label}: {err.strerror}") from None
    replaced = False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:

        def write(text: str) -> None:
            nonlocal replaced
            try:
                handle.write(text)
                handle.close()
                os.replace(temp, target)
            except OSError as err:
                raise UsageError(f"cannot write {label}: {err.strerror}") from None
            replaced = True

        try:
            yield write
        finally:
            if not replaced:
                handle.close()
                Path(temp).unlink(missing_ok=True)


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
    cache_dir = _cache_dir(args, environ)
    with _output(args.out) as write:
        if bundle is not None:
            try:
                data = Path(bundle).read_bytes()
            except OSError as err:
                return _failed(
                    _CATALOGUE,
                    f"cannot read --bundle {bundle!r}: {err.strerror}",
                    EXIT_INPUT,
                )
            sha256 = hashlib.sha256(data).hexdigest()
        else:
            try:
                fetched = fetch(host)
            except BundleFetchError as err:
                return _failed(_CATALOGUE, str(err), EXIT_CONNECTION)
            data, sha256 = fetched.data, fetched.sha256
        _cache_bundle(_CATALOGUE, cache_dir, data)
        catalogue: Catalogue | None = None
        if not args.refresh:
            try:
                catalogue = cached_catalogue(cache_dir, sha256)
            except CatalogueError as err:
                return _failed(
                    _CATALOGUE,
                    f"cannot use the cache entry for this bundle in {cache_dir}: "
                    f"{err}. Give --refresh to replace it",
                    EXIT_INPUT,
                )
        if catalogue is None:
            try:
                catalogue = extract_catalogue(data)
            except CatalogueError as err:
                return _failed(_CATALOGUE, str(err), EXIT_CATALOGUE)
            _cache_catalogue(_CATALOGUE, cache_dir, catalogue)
        write(dump_catalogue(catalogue))
    return EXIT_OK


def select_catalogue(
    command: str,
    bundle: BundleRef | None,
    catalogue_file: str | None,
    cache_dir: Path,
    *,
    data: bytes | None = None,
) -> Catalogue | int:
    """The catalogue for a snapshot's ``bundle``, or the exit code of a failure.

    The ``--catalogue`` file wins. Its bundle sha256 must match ``bundle`` when
    the snapshot names one. Otherwise the cached catalogue for the bundle is
    used, or the bundle is extracted and its catalogue cached. A cached
    catalogue from another extractor reads as a miss, and the extracted
    catalogue overwrites it. The bundle is ``data`` when the caller holds its
    bytes, else the cached bundle. A failure prints its one stderr line.
    """
    if catalogue_file is not None:
        return _supplied_catalogue(command, bundle, catalogue_file)
    if bundle is None:
        return _failed(
            command, "the snapshot names no bundle, so pass --catalogue", EXIT_INPUT
        )
    sha256 = bundle.sha256
    try:
        found = cached_catalogue(cache_dir, sha256)
    except CatalogueError as err:
        return _unusable(command, cache_dir, catalogue_path(cache_dir, sha256), err)
    if found is not None:
        return found
    if data is None:
        try:
            data = cached_bundle(cache_dir, sha256)
        except CatalogueError as err:
            return _unusable(command, cache_dir, bundle_path(cache_dir, sha256), err)
    if data is None:
        return _failed(
            command, "no catalogue matches the snapshot's bundle", EXIT_INPUT
        )
    try:
        extracted = extract_catalogue(data)
    except CatalogueError as err:
        return _failed(command, str(err), EXIT_CATALOGUE)
    _cache_catalogue(command, cache_dir, extracted)
    return extracted


def _unusable(command: str, cache_dir: Path, path: Path, err: CatalogueError) -> int:
    """Print why the cache file at ``path`` cannot be used and how to replace
    it, and return the input exit code."""
    return _failed(
        command,
        f"cannot use the cache entry for this bundle in {cache_dir}: {err}. "
        f"Remove {path} and run the command again",
        EXIT_INPUT,
    )


def _read_text(command: str, flag: str, path: str) -> str | int:
    """The UTF-8 text of the ``flag`` file at ``path``, or the exit code of a
    failure."""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except OSError as err:
        return _failed(
            command, f"cannot read {flag} {path!r}: {err.strerror}", EXIT_INPUT
        )
    except UnicodeDecodeError:
        return _failed(command, f"{flag} {path!r} is not UTF-8 text", EXIT_INPUT)


def _supplied_catalogue(
    command: str, bundle: BundleRef | None, path: str
) -> Catalogue | int:
    """The ``--catalogue`` file at ``path``, or the exit code of a failure."""
    text = _read_text(command, "--catalogue", path)
    if isinstance(text, int):
        return text
    try:
        catalogue = load_catalogue(text)
    except CatalogueError as err:
        return _failed(command, f"cannot use --catalogue {path!r}: {err}", EXIT_INPUT)
    if bundle is not None and catalogue.bundle_sha256 != bundle.sha256:
        return _failed(
            command, "the catalogue was read from another bundle", EXIT_INPUT
        )
    return catalogue


def run_decode(args: argparse.Namespace, environ: Mapping[str, str]) -> int:
    """Write the graph of one snapshot, decoded with its catalogue."""
    cache_dir = _cache_dir(args, environ)
    with _output(args.out) as write:
        text = _read_text(_DECODE, "--snapshot", args.snapshot)
        if isinstance(text, int):
            return text
        try:
            snapshot = load_snapshot(text)
        except SnapshotError as err:
            return _failed(
                _DECODE, f"cannot use --snapshot {args.snapshot!r}: {err}", EXIT_INPUT
            )
        catalogue = select_catalogue(
            _DECODE, snapshot.bundle, args.catalogue, cache_dir
        )
        if isinstance(catalogue, int):
            return catalogue
        try:
            graph = decode(snapshot, catalogue, library=__version__, reveal=args.reveal)
        except CatalogueError as err:
            return _failed(_DECODE, str(err), EXIT_CATALOGUE)
        write(dump_graph(graph))
    return EXIT_OK


def run_check(args: argparse.Namespace) -> int:
    """Write the findings of one graph. A finding does not change the exit code."""
    with _output(args.out) as write:
        text = _read_text(_CHECK, "--graph", args.graph)
        if isinstance(text, int):
            return text
        refused = f"cannot use --graph {args.graph!r}"
        try:
            graph = load_graph(text)
            findings = check(graph)
        except GraphError as err:
            return _failed(_CHECK, f"{refused}: {err}", EXIT_INPUT)
        revealed = graph.document.get("revealed")
        if not isinstance(revealed, bool):
            return _failed(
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
        return _failed(command, str(err), EXIT_CONNECTION)
    _cache_bundle(command, cache_dir, fetched.data)
    try:
        snapshot = asyncio.run(_capture(conn, client_factory))
    except AmpioError as err:
        return _failed(command, str(err), EXIT_CONNECTION)
    if snapshot is None:
        return _failed(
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
    cache_dir = _cache_dir(args, environ)
    with _output(args.out) as write:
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
    cache_dir = _cache_dir(args, environ)
    with _out_dir(args.out_dir) as writers:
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
            return _failed(_ANALYZE, str(err), EXIT_CATALOGUE)
        findings = check(graph)
        texts = (
            dump_snapshot(snapshot),
            dump_graph(graph),
            dump_findings(findings, library=__version__, revealed=args.reveal),
        )
        for write, text in zip(writers, texts, strict=True):
            write(text)
    return EXIT_OK
