"""Catalogues and Designer web bundles stored on disk, under the bundle sha256.

A bundle is ``<sha256>.js`` and its catalogue is ``<sha256>.json``. Each file
is replaced whole and is readable by its owner only. A catalogue file that
another extractor version wrote reads as a miss, and the catalogue that the
current extractor stores for that bundle overwrites it.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ._catalogue import (
    EXTRACTOR,
    Catalogue,
    CatalogueError,
    _document,
    dump_catalogue,
    is_kind,
    load_document,
)


def default_cache_dir(environ: Mapping[str, str]) -> Path:
    """``$XDG_CACHE_HOME/ampio-mqtt/catalogue``, else the same under ``~/.cache``."""
    base = environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "ampio-mqtt" / "catalogue"


def catalogue_path(cache_dir: Path, sha256: str) -> Path:
    """Where ``cache_dir`` keeps the catalogue of the bundle with ``sha256``."""
    return cache_dir / f"{sha256}.json"


def bundle_path(cache_dir: Path, sha256: str) -> Path:
    """Where ``cache_dir`` keeps the bundle with ``sha256``."""
    return cache_dir / f"{sha256}.js"


def _extractor_of(document: Mapping[str, Any]) -> int:
    """The ``extractor`` version a catalogue document records."""
    value = document.get("extractor")
    if not is_kind(value, int):
        raise CatalogueError("the catalogue file has no extractor version")
    return value


def cached_catalogue(cache_dir: Path, sha256: str) -> Catalogue | None:
    """The stored catalogue for ``sha256``, or None on a miss.

    A file written by another extractor version is a miss. A file that does
    not read as a catalogue raises :class:`CatalogueError`.
    """
    path = catalogue_path(cache_dir, sha256)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as err:
        raise CatalogueError(f"cannot read the cached catalogue {path}: {err}") from err
    document = _document(text)
    if _extractor_of(document) != EXTRACTOR:
        return None
    catalogue = load_document(document)
    if catalogue.bundle_sha256 != sha256:
        raise CatalogueError(f"the cached catalogue {path} is for another bundle")
    return catalogue


def store_catalogue(cache_dir: Path, catalogue: Catalogue) -> Path:
    """Write ``catalogue`` under its bundle sha256 and return the path.

    Raises :class:`CatalogueError` when the file cannot be written, and leaves
    no temporary file behind.
    """
    path = catalogue_path(cache_dir, catalogue.bundle_sha256)
    return _store(path, dump_catalogue(catalogue).encode("utf-8"), "catalogue")


def cached_bundle(cache_dir: Path, sha256: str) -> bytes | None:
    """The stored bundle with this sha256, or None on a miss.

    A file whose bytes hash to another sha256 is a miss. A file that cannot be
    read raises :class:`CatalogueError`.
    """
    path = bundle_path(cache_dir, sha256)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as err:
        raise CatalogueError(f"cannot read the cached bundle {path}: {err}") from err
    if hashlib.sha256(data).hexdigest() != sha256:
        return None
    return data


def store_bundle(cache_dir: Path, data: bytes) -> Path:
    """Write the bundle ``data`` under its sha256 and return the path.

    Raises :class:`CatalogueError` when the file cannot be written, and leaves
    no temporary file behind.
    """
    path = bundle_path(cache_dir, hashlib.sha256(data).hexdigest())
    return _store(path, data, "bundle")


def _store(path: Path, data: bytes, what: str) -> Path:
    """Replace ``path`` with ``data`` through an owner-only temporary file.

    The directory is created first when it does not exist.
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=path.parent, suffix=".tmp", delete=False
        ) as handle:
            try:
                handle.write(data)
                handle.close()
                os.replace(handle.name, path)
            except BaseException:
                Path(handle.name).unlink(missing_ok=True)
                raise
    except OSError as err:
        raise CatalogueError(f"cannot write the cached {what} {path}: {err}") from err
    return path
