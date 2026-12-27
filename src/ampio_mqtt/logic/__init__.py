"""Decoding of the logic an installer builds in Ampio Designer, and plans to
change it.

The package is synchronous, with no network access. The admin client
captures the :class:`LogicSnapshot` it reads. :func:`extract_catalogue` reads
Designer's function catalogue from the M-SERV web bundle. :func:`decode` turns
a snapshot and its catalogue into a :class:`LogicGraph`, and :func:`check` finds
the faults in a graph. :func:`make_plan` turns a change file into a
:class:`Plan`, which holds the bytes to write and writes nothing, and
:func:`make_restore_plan` does so with a :class:`Backup`.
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
from ._change import Change, ChangeError, load_change
from ._checks import Finding, check, dump_findings
from ._extract import extract_catalogue
from ._graph import GraphError, LogicGraph, decode, dump_graph, load_graph
from ._leaf_list import dump_leaves, list_leaves
from ._link_table import CompileError
from ._plan import make_plan
from ._plan_file import Plan, PlanError, dump_plan, load_plan
from ._restore import (
    Backup,
    dump_backup,
    load_backup,
    make_backup,
    make_restore_plan,
    rebuild,
)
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
    "Backup",
    "BroadcastLayout",
    "BundleRef",
    "Catalogue",
    "CatalogueError",
    "Change",
    "ChangeError",
    "CompileError",
    "Finding",
    "FunctionEntry",
    "GraphError",
    "LogicGraph",
    "LogicSnapshot",
    "Plan",
    "PlanError",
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
    "dump_backup",
    "dump_catalogue",
    "dump_findings",
    "dump_graph",
    "dump_leaves",
    "dump_plan",
    "dump_snapshot",
    "extract_catalogue",
    "list_leaves",
    "load_backup",
    "load_catalogue",
    "load_change",
    "load_graph",
    "load_plan",
    "load_snapshot",
    "make_backup",
    "make_plan",
    "make_restore_plan",
    "rebuild",
    "store_bundle",
    "store_catalogue",
]
