"""What the logic commands share: their stderr lines, their input files, their
output files and the choice of a catalogue."""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

from ampio_mqtt.cli._common import (
    CACHE_ENV,
    EXIT_CATALOGUE,
    EXIT_INPUT,
    UsageError,
    silence_stdout,
)
from ampio_mqtt.logic import (
    BundleRef,
    Catalogue,
    CatalogueError,
    LogicSnapshot,
    SnapshotError,
    cached_bundle,
    cached_catalogue,
    default_cache_dir,
    extract_catalogue,
    load_catalogue,
    load_snapshot,
    store_bundle,
    store_catalogue,
)
from ampio_mqtt.logic._cache import bundle_path, catalogue_path


def add_cache_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache-dir",
        metavar="DIR",
        help=f"Catalogue cache directory (default: ${CACHE_ENV}/ampio-mqtt/"
        "catalogue, else ~/.cache/ampio-mqtt/catalogue)",
    )


def warn(command: str, message: str) -> None:
    """Print one stderr line for ``command``."""
    print(f"{command}: {message}", file=sys.stderr)


def failed(command: str, message: str, code: int) -> int:
    """Print the one stderr line of a failed run and return its exit code."""
    warn(command, message)
    return code


def cache_dir_of(args: argparse.Namespace, environ: Mapping[str, str]) -> Path:
    """The ``--cache-dir`` directory, else the default one for ``environ``."""
    if args.cache_dir is not None:
        return Path(args.cache_dir)
    return default_cache_dir(environ)


def cache_bundle(command: str, cache_dir: Path, data: bytes) -> None:
    """Store the bundle ``data``, or print one warning when the write fails."""
    try:
        store_bundle(cache_dir, data)
    except CatalogueError as err:
        warn(command, f"cannot cache the bundle: {err}")


def cache_catalogue(command: str, cache_dir: Path, catalogue: Catalogue) -> None:
    """Store ``catalogue``, or print one warning when the write fails."""
    try:
        store_catalogue(cache_dir, catalogue)
    except CatalogueError as err:
        warn(command, f"cannot cache the catalogue: {err}")


def to_stdout(text: str) -> None:
    """Write ``text`` to stdout as UTF-8 bytes, whatever the locale's encoding.

    When the reader closes stdout early, the rest of the text is dropped with
    no error, and stdout then points at the null device for the flush at exit.
    """
    try:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        silence_stdout()


@contextlib.contextmanager
def output(path: str | None) -> Iterator[Callable[[str], None]]:
    """A writer for the command's text: stdout, or ``path`` replaced whole.

    For a path, :func:`_replacing` gives the writer. An empty path, or one that
    names a directory, raises :class:`UsageError` on entry.
    """
    if path is None:
        yield to_stdout
        return
    if not path or Path(path).is_dir():
        raise UsageError(f"--out must name a file, got {path!r}")
    with _replacing(Path(path), f"--out {path!r}") as write:
        yield write


@contextlib.contextmanager
def out_dir(
    path: str, names: Sequence[str]
) -> Iterator[tuple[Callable[[str], None], ...]]:
    """One writer per file of ``names``, in the directory ``path``.

    The directory and its parents are created on entry, and so are the
    temporary files of :func:`_replacing`. An empty path, and a directory
    that cannot be created, raise :class:`UsageError` on entry.
    """
    directory = _made_dir("--out-dir", path)
    with contextlib.ExitStack() as stack:
        yield tuple(
            stack.enter_context(
                _replacing(directory / name, f"{name} in --out-dir {path!r}")
            )
            for name in names
        )


def backup_dir(path: str) -> Path:
    """The ``--backup-dir`` directory ``path``, as an absolute path.

    The directory and its parents are created. A directory that cannot be created
    or that takes no new file raises :class:`UsageError`.
    """
    directory = _made_dir("--backup-dir", path).absolute()
    try:
        tempfile.TemporaryFile(dir=directory).close()
    except OSError as err:
        raise UsageError(
            f"cannot write in --backup-dir {path!r}: {err.strerror}"
        ) from None
    return directory


def _made_dir(flag: str, path: str) -> Path:
    """The directory ``path`` of ``flag``, created with its parents. An empty path
    and a directory that cannot be created raise :class:`UsageError`."""
    if not path:
        raise UsageError(f"{flag} must name a directory, got {path!r}")
    directory = Path(path)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        raise UsageError(f"cannot create {flag} {path!r}: {err.strerror}") from None
    return directory


def write_new(directory: Path, stem: str, text: str) -> Path:
    """Write ``text`` to a new owner-only file, flush the file and ``directory`` to
    the disk, and return the path.

    The file is ``<stem>.json``, or ``<stem>-2.json`` and so on when that name is
    taken. A write that fails leaves no file and raises :class:`UsageError`.
    """
    number, path = 1, directory / f"{stem}.json"
    try:
        while True:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                number += 1
                path = directory / f"{stem}-{number}.json"
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            _flush_dir(directory)
        except BaseException:
            path.unlink()
            raise
    except OSError as err:
        raise UsageError(f"cannot write {str(path)!r}: {err.strerror}") from None
    return path


def _flush_dir(directory: Path) -> None:
    """Flush the entries of ``directory`` to the disk."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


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


def read_snapshot(command: str, path: str) -> LogicSnapshot | int:
    """The ``--snapshot`` file at ``path``, or the exit code of a failure."""
    text = read_text(command, "--snapshot", path)
    if isinstance(text, int):
        return text
    try:
        return load_snapshot(text)
    except SnapshotError as err:
        return failed(command, f"cannot use --snapshot {path!r}: {err}", EXIT_INPUT)


def select_catalogue(
    command: str,
    bundle: BundleRef | None,
    catalogue_file: str | None,
    cache_dir: Path,
    *,
    data: bytes | None = None,
    download: Callable[[], bytes | int] | None = None,
) -> Catalogue | int:
    """The catalogue for a snapshot's ``bundle``, or the exit code of a failure.

    The ``--catalogue`` file wins. Its bundle sha256 must match ``bundle`` when
    the snapshot names one. Otherwise the cached catalogue for the bundle is
    used, or the bundle is extracted and its catalogue cached. A cached
    catalogue from another extractor reads as a miss, and the extracted
    catalogue overwrites it. The bundle is ``data`` when the caller holds its
    bytes, else the cached bundle, else what ``download`` gives: the bytes of the
    bundle, or the exit code of a failure. A failure prints its one stderr line.
    """
    if catalogue_file is not None:
        return _supplied_catalogue(command, bundle, catalogue_file)
    if bundle is None:
        return failed(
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
    if data is None and download is not None:
        fetched = download()
        if isinstance(fetched, int):
            return fetched
        data = fetched
    if data is None:
        return failed(command, "no catalogue matches the snapshot's bundle", EXIT_INPUT)
    try:
        extracted = extract_catalogue(data)
    except CatalogueError as err:
        return failed(command, str(err), EXIT_CATALOGUE)
    cache_catalogue(command, cache_dir, extracted)
    return extracted


def _unusable(command: str, cache_dir: Path, path: Path, err: CatalogueError) -> int:
    """Print why the cache file at ``path`` cannot be used and how to replace
    it, and return the input exit code."""
    return failed(
        command,
        f"cannot use the cache entry for this bundle in {cache_dir}: {err}. "
        f"Remove {path} and run the command again",
        EXIT_INPUT,
    )


def read_text(command: str, flag: str, path: str) -> str | int:
    """The UTF-8 text of the ``flag`` file at ``path``, or the exit code of a
    failure."""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except OSError as err:
        return failed(
            command, f"cannot read {flag} {path!r}: {err.strerror}", EXIT_INPUT
        )
    except UnicodeDecodeError:
        return failed(command, f"{flag} {path!r} is not UTF-8 text", EXIT_INPUT)


def _supplied_catalogue(
    command: str, bundle: BundleRef | None, path: str
) -> Catalogue | int:
    """The ``--catalogue`` file at ``path``, or the exit code of a failure."""
    text = read_text(command, "--catalogue", path)
    if isinstance(text, int):
        return text
    try:
        catalogue = load_catalogue(text)
    except CatalogueError as err:
        return failed(command, f"cannot use --catalogue {path!r}: {err}", EXIT_INPUT)
    if bundle is not None and catalogue.bundle_sha256 != bundle.sha256:
        return failed(command, "the catalogue was read from another bundle", EXIT_INPUT)
    return catalogue
