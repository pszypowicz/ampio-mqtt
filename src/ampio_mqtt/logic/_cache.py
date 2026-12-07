"""Catalogues stored on disk, one file per bundle sha256.

A file that another extractor version wrote reads as a miss, and the
catalogue that the current extractor stores for that bundle overwrites it.
"""

from __future__ import annotations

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
    path = cache_dir / f"{sha256}.json"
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
    path = cache_dir / f"{catalogue.bundle_sha256}.json"
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=cache_dir, suffix=".tmp", delete=False
        ) as handle:
            try:
                handle.write(dump_catalogue(catalogue))
                handle.close()
                os.replace(handle.name, path)
            except BaseException:
                Path(handle.name).unlink(missing_ok=True)
                raise
    except OSError as err:
        raise CatalogueError(
            f"cannot write the cached catalogue {path}: {err}"
        ) from err
    return path
