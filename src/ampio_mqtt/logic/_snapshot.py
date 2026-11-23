"""A verbatim capture of an installation's Designer logic, and its JSON form."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from ..errors import AmpioError

SNAPSHOT_FORMAT = "ampio-logic-snapshot/1"

_SHA256 = re.compile(r"[0-9a-f]{64}")


class SnapshotError(AmpioError, ValueError):
    """Raised when a snapshot breaks the ``ampio-logic-snapshot/1`` format."""


@dataclass(frozen=True, slots=True)
class BundleRef:
    """The web bundle a snapshot was captured under.

    Raises :class:`SnapshotError` for an empty ``asset`` or a ``sha256``
    that is not 64 lowercase hex digits.
    """

    asset: str  # the bundle's file name, `index-<hash>.js`
    sha256: str  # hex digest of the bundle bytes

    def __post_init__(self) -> None:
        if not self.asset or not _SHA256.fullmatch(self.sha256):
            raise SnapshotError(
                "a bundle reference needs an asset name and a sha256 of "
                "64 lowercase hex digits"
            )


@dataclass(frozen=True, slots=True)
class SnapshotObject:
    """One object of the catalogue the capturing client held."""

    id: int
    name: str | None
    kind: str  # the object's `typ_komponentu`
    leaf: str  # the object's `leaf_key`


@dataclass(frozen=True, slots=True)
class LogicSnapshot:
    """The replies that hold an installation's logic, as the M-SERV sent them.

    ``device_list`` is the device-list reply, ``data`` the Designer
    key-value table, ``flag_conditions`` the integrations and ``scenes`` the
    scene table. Each is the decoded JSON reply and is otherwise untouched,
    and each holds secrets verbatim. ``bundle`` is None when the capture did
    not fetch the web bundle.

    ``captured_at`` is a timezone-aware time in whole seconds, the precision
    the JSON form keeps. Raises :class:`SnapshotError` otherwise.
    """

    captured_at: datetime
    library: str
    server_version: str | None
    bundle: BundleRef | None
    device_list: Mapping[str, Any]
    data: Mapping[str, Any]
    flag_conditions: Mapping[str, Any]
    scenes: Mapping[str, Any]
    objects: tuple[SnapshotObject, ...]

    def __post_init__(self) -> None:
        if self.captured_at.tzinfo is None or self.captured_at.microsecond:
            raise SnapshotError(
                "captured_at must be a timezone-aware time in whole seconds"
            )


def dump_snapshot(snapshot: LogicSnapshot) -> str:
    """The snapshot as JSON text in the ``ampio-logic-snapshot/1`` format."""
    bundle = snapshot.bundle
    document = {
        "format": SNAPSHOT_FORMAT,
        "captured_at": snapshot.captured_at.astimezone(UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
        "library": snapshot.library,
        "server_version": snapshot.server_version,
        "bundle": None
        if bundle is None
        else {"asset": bundle.asset, "sha256": bundle.sha256},
        "replies": {
            "device_list": snapshot.device_list,
            "data": snapshot.data,
            "flag_conditions": snapshot.flag_conditions,
            "scenes": snapshot.scenes,
        },
        "objects": [
            {"id": obj.id, "name": obj.name, "kind": obj.kind, "leaf": obj.leaf}
            for obj in snapshot.objects
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def load_snapshot(text: str) -> LogicSnapshot:
    """Read a snapshot from its JSON text.

    Raises :class:`SnapshotError` when the text is not JSON, names a format
    other than ``ampio-logic-snapshot/1``, or lacks a field or a reply
    envelope the format requires. A field this release does not know is
    ignored.
    """
    try:
        document = json.loads(text)
    except ValueError as err:
        raise SnapshotError("the snapshot is not JSON") from err
    if not isinstance(document, dict):
        raise SnapshotError("a logic snapshot is a JSON object")
    found = document.get("format")
    if found != SNAPSHOT_FORMAT:
        raise SnapshotError(
            f"unknown snapshot format {found!r}, expected {SNAPSHOT_FORMAT!r}"
        )
    replies = _field(document, "replies", dict)
    return LogicSnapshot(
        captured_at=_timestamp(_field(document, "captured_at", str)),
        library=_field(document, "library", str),
        server_version=_optional_text(document, "server_version"),
        bundle=_bundle(document),
        device_list=_device_list(replies),
        data=_table(replies, "data"),
        flag_conditions=_table(replies, "flag_conditions"),
        scenes=_table(replies, "scenes"),
        objects=tuple(_object(item) for item in _field(document, "objects", list)),
    )


def _present(container: Mapping[str, Any], key: str) -> Any:
    if key not in container:
        raise SnapshotError(f"the snapshot lacks the field {key!r}")
    return container[key]


def _field[T](container: Mapping[str, Any], key: str, kind: type[T]) -> T:
    value = _present(container, key)
    if not isinstance(value, kind):
        raise SnapshotError(f"the snapshot field {key!r} is not a {kind.__name__}")
    return value


def _optional_text(container: Mapping[str, Any], key: str) -> str | None:
    value = _present(container, key)
    if value is not None and not isinstance(value, str):
        raise SnapshotError(f"the snapshot field {key!r} is not a str or null")
    return value


def _timestamp(text: str) -> datetime:
    """The time ``text`` names, in UTC when it carries an offset."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as err:
        raise SnapshotError(f"the snapshot time {text!r} is not a time") from err
    return moment if moment.tzinfo is None else moment.astimezone(UTC)


def _bundle(document: Mapping[str, Any]) -> BundleRef | None:
    raw = _present(document, "bundle")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SnapshotError("the snapshot field 'bundle' is not an object or null")
    return BundleRef(asset=_field(raw, "asset", str), sha256=_field(raw, "sha256", str))


def _device_list(replies: Mapping[str, Any]) -> dict[str, Any]:
    reply = _field(replies, "device_list", dict)
    _field(reply, "devices", list)
    return reply


def _table(replies: Mapping[str, Any], name: str) -> dict[str, Any]:
    reply = _field(replies, name, dict)
    if not all(isinstance(row, dict) for row in _field(reply, "List", list)):
        raise SnapshotError(f"a row of the snapshot table {name!r} is not an object")
    return reply


def _object(item: object) -> SnapshotObject:
    if not isinstance(item, dict):
        raise SnapshotError("a snapshot object is not a JSON object")
    object_id = _field(item, "id", int)
    # JSON true reads as a Python bool, which is an int subclass.
    if isinstance(object_id, bool):
        raise SnapshotError("the snapshot field 'id' is not an int")
    return SnapshotObject(
        id=object_id,
        name=_optional_text(item, "name"),
        kind=_field(item, "kind", str),
        leaf=_field(item, "leaf", str),
    )
