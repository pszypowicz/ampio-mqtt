"""Read-only decoding of the logic an installer builds in Ampio Designer.

The package is pure and synchronous. The admin client captures the
:class:`LogicSnapshot` it reads.
"""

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
    "SNAPSHOT_FORMAT",
    "BundleRef",
    "LogicSnapshot",
    "SnapshotError",
    "SnapshotObject",
    "dump_snapshot",
    "load_snapshot",
]
