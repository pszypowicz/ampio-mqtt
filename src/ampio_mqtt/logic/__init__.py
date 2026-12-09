"""Read-only decoding of the logic an installer builds in Ampio Designer.

The package is synchronous, with no network access. The admin client
captures the :class:`LogicSnapshot` it reads. :func:`extract_catalogue` reads
Designer's function catalogue from the M-SERV web bundle. :func:`decode` turns
a snapshot and its catalogue into a :class:`LogicGraph`, and :func:`check` finds
the faults in a graph.
"""

from ._cache import (
    cached_bundle,
    cached_catalogue,
    default_cache_dir,
    store_bundle,
    store_catalogue,
)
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
    dump_catalogue,
    load_catalogue,
)
from ._checks import Finding, check, dump_findings
from ._extract import extract_catalogue
from ._graph import GraphError, LogicGraph, decode, dump_graph, load_graph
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
    "Finding",
    "FunctionEntry",
    "GraphError",
    "LogicGraph",
    "LogicSnapshot",
    "SnapshotError",
    "SnapshotObject",
    "SpecialFunction",
    "SubFunction",
    "TableLayout",
    "cached_bundle",
    "cached_catalogue",
    "check",
    "decode",
    "default_cache_dir",
    "dump_catalogue",
    "dump_findings",
    "dump_graph",
    "dump_snapshot",
    "extract_catalogue",
    "load_catalogue",
    "load_graph",
    "load_snapshot",
    "store_bundle",
    "store_catalogue",
]
