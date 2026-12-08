"""Read-only decoding of the logic an installer builds in Ampio Designer.

The package is synchronous, with no network access. The admin client
captures the :class:`LogicSnapshot` it reads. :func:`extract_catalogue` reads
Designer's function catalogue from the M-SERV web bundle.
"""

from ._cache import cached_catalogue, default_cache_dir, store_catalogue
from ._catalogue import (
    CATALOGUE_SCHEMA,
    EXTRACTOR,
    ActionFallback,
    ActionId,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    FunctionEntry,
    SpecialFunction,
    SubFunction,
    TableLayout,
    desc_id,
    dump_catalogue,
    load_catalogue,
)
from ._extract import extract_catalogue
from ._snapshot import (
    SNAPSHOT_FORMAT,
    BundleRef,
    LogicSnapshot,
    SnapshotError,
    SnapshotObject,
    dump_snapshot,
    load_snapshot,
)

__all__ = [
    "CATALOGUE_SCHEMA",
    "EXTRACTOR",
    "SNAPSHOT_FORMAT",
    "ActionFallback",
    "ActionId",
    "BroadcastLayout",
    "BundleRef",
    "Catalogue",
    "CatalogueError",
    "FunctionEntry",
    "LogicSnapshot",
    "SnapshotError",
    "SnapshotObject",
    "SpecialFunction",
    "SubFunction",
    "TableLayout",
    "cached_catalogue",
    "default_cache_dir",
    "desc_id",
    "dump_catalogue",
    "dump_snapshot",
    "extract_catalogue",
    "load_catalogue",
    "load_snapshot",
    "store_catalogue",
]
