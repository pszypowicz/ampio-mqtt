"""ampio-mqtt logic: Designer's function catalogue and the logic snapshot.

``logic catalogue`` writes the function catalogue of a Designer web bundle,
and ``logic snapshot`` captures the Designer logic from the live M-SERV. Both
write JSON to stdout as UTF-8, or replace the ``--out`` file whole when they
complete.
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

from ampio_mqtt import AmpioAdminClient, AmpioError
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
    LogicSnapshot,
    cached_catalogue,
    default_cache_dir,
    dump_catalogue,
    dump_snapshot,
    extract_catalogue,
    store_catalogue,
)

_CATALOGUE = "logic catalogue"
_SNAPSHOT = "logic snapshot"

_LOGIC_EXAMPLES = """\
examples:
  ampio-mqtt logic catalogue --host 192.0.2.10 --out catalogue.json
  ampio-mqtt logic snapshot --host 192.0.2.10 --out snapshot.json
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


def _add_catalogue(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "catalogue",
        help="Write Designer's function catalogue for a web bundle",
        description="Write Designer's function catalogue for a web bundle, read "
        "from a file\nor downloaded from the M-SERV. The catalogue of each bundle "
        "is cached under\nthe bundle's sha256.",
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
    parser.add_argument(
        "--cache-dir",
        metavar="DIR",
        help=f"Catalogue cache directory (default: ${CACHE_ENV}/ampio-mqtt/"
        "catalogue, else ~/.cache/ampio-mqtt/catalogue)",
    )
    parser.set_defaults(handler=catalogue_main, command_parser=parser)


def _add_snapshot(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    parser = commands.add_parser(
        "snapshot",
        help="Capture the Designer logic from the M-SERV as the admin account",
        description="Capture the Designer logic from the live M-SERV as the "
        "administrator account,\nwith a reference to the web bundle it was "
        "captured under. The snapshot holds\nintegration secrets verbatim.",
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
    parser.set_defaults(handler=snapshot_main, command_parser=parser)


def catalogue_main(args: argparse.Namespace) -> int:
    """Run ``logic catalogue`` with the process environment."""
    return run_catalogue(args, os.environ)


def snapshot_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``logic snapshot``."""
    return run_snapshot(args, connection(args, sys.stdin, os.environ, username=False))


def _failed(command: str, message: str, code: int) -> int:
    """Print the one stderr line of a failed run and return its exit code."""
    print(f"{command}: {message}", file=sys.stderr)
    return code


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

    For a path, an owner-only temporary file is created next to it on entry,
    so a path that cannot be written fails before any other work. An empty
    path, or one that names a directory, fails on entry too. The writer fills
    the file as UTF-8 and moves it over ``path``. When the writer does not
    complete, the temporary file is removed and ``path`` stays as it was.
    Each failure to open or write the file raises :class:`UsageError`.
    """
    if path is None:
        yield _to_stdout
        return
    target = Path(path)
    if not path or target.is_dir():
        raise UsageError(f"--out must name a file, got {path!r}")
    try:
        fd, temp = tempfile.mkstemp(
            dir=target.parent, prefix=f".{target.name}.", suffix=".tmp"
        )
    except OSError as err:
        raise UsageError(f"cannot open --out {path!r}: {err.strerror}") from None
    replaced = False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:

        def write(text: str) -> None:
            nonlocal replaced
            try:
                handle.write(text)
                handle.close()
                os.replace(temp, target)
            except OSError as err:
                raise UsageError(
                    f"cannot write --out {path!r}: {err.strerror}"
                ) from None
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
    cache_dir = (
        Path(args.cache_dir)
        if args.cache_dir is not None
        else default_cache_dir(environ)
    )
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
            try:
                store_catalogue(cache_dir, catalogue)
            except CatalogueError as err:
                print(
                    f"{_CATALOGUE}: cannot cache the catalogue: {err}",
                    file=sys.stderr,
                )
        write(dump_catalogue(catalogue))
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


def run_snapshot(
    args: argparse.Namespace,
    conn: Connection,
    *,
    fetch: Callable[[str], FetchedBundle] = fetch_bundle,
    client_factory: Callable[[Connection], AmpioAdminClient] = _admin_client,
) -> int:
    """Capture one snapshot. ``fetch`` and ``client_factory`` are the test seams.

    The download runs in the calling thread outside the event loop, so a
    Ctrl-C stops it at once.
    """
    with _output(args.out) as write:
        try:
            fetched = fetch(conn.host)
        except BundleFetchError as err:
            return _failed(_SNAPSHOT, str(err), EXIT_CONNECTION)
        try:
            snapshot = asyncio.run(_capture(conn, client_factory))
        except AmpioError as err:
            return _failed(_SNAPSHOT, str(err), EXIT_CONNECTION)
        if snapshot is None:
            return _failed(
                _SNAPSHOT,
                "discovery did not complete, so the list of objects is incomplete",
                EXIT_CONNECTION,
            )
        bundle = BundleRef(asset=fetched.asset, sha256=fetched.sha256)
        write(dump_snapshot(dataclasses.replace(snapshot, bundle=bundle)))
    return EXIT_OK
