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


def _check_utf8(value: object, what: str) -> None:
    """Refuse ``value`` when its JSON text holds a lone surrogate."""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as err:
        raise SnapshotError(f"{what} holds a lone surrogate") from err


def _check_reply(
    name: str, reply: object, rows: str, *, rows_are_objects: bool
) -> None:
    """Refuse a reply that lacks the envelope its capture always carries.

    A lone surrogate anywhere in the reply, in a key or a value, is refused too.
    """
    if not isinstance(reply, dict):
        raise SnapshotError(f"the snapshot reply {name!r} is not a JSON object")
    found = reply.get(rows)
    if not isinstance(found, list):
        raise SnapshotError(f"the snapshot reply {name!r} has no {rows!r} list")
    if rows_are_objects and not all(isinstance(row, dict) for row in found):
        raise SnapshotError(f"a row of the snapshot reply {name!r} is not an object")
    _check_utf8(reply, f"the snapshot reply {name!r}")


@dataclass(frozen=True, slots=True)
class BundleRef:
    """The web bundle a snapshot was captured under.

    Raises :class:`SnapshotError` for an empty ``asset``, an ``asset`` with a
    lone surrogate, or a ``sha256`` that is not 64 lowercase hex digits.
    """

    asset: str  # the bundle's file name, `index-<hash>.js`
    sha256: str  # hex digest of the bundle bytes

    def __post_init__(self) -> None:
        if not self.asset or not _SHA256.fullmatch(self.sha256):
            raise SnapshotError(
                "a bundle reference needs an asset name and a sha256 of "
                "64 lowercase hex digits"
            )
        _check_utf8(self.asset, "the bundle reference")


@dataclass(frozen=True, slots=True)
class SnapshotObject:
    """One object of the catalogue the capturing client held.

    Raises :class:`SnapshotError` for a bool ``id``, and for a lone surrogate
    in ``name``, ``kind`` or ``leaf``.
    """

    id: int
    name: str | None
    kind: str  # the object's `typ_komponentu`
    leaf: str  # the object's `leaf_key`

    def __post_init__(self) -> None:
        # JSON true reads as a Python bool, which is an int subclass.
        if isinstance(self.id, bool):
            raise SnapshotError("the snapshot object id is not an int")
        _check_utf8([self.name, self.kind, self.leaf], "a snapshot object")


@dataclass(frozen=True, slots=True)
class LogicSnapshot:
    """The replies that hold an installation's logic, as the M-SERV sent them.

    ``device_list`` is the device-list reply, ``data`` the Designer
    key-value table, ``flag_conditions`` the integrations and ``scenes`` the
    scene table. Each is the decoded JSON reply and is otherwise untouched,
    and each holds secrets verbatim. The device list must carry a ``devices``
    list and each table a ``List`` of objects, else :class:`SnapshotError`.
    A lone surrogate in a reply, ``library`` or ``server_version`` raises
    :class:`SnapshotError` too, and so do two objects with one id.
    ``bundle`` is None when the capture did not fetch the web bundle.

    ``captured_at`` is a timezone-aware time that falls on a whole second in
    UTC, the precision the JSON form keeps. Raises :class:`SnapshotError`
    otherwise.
    """

    captured_at: datetime
    library: str
    server_version: str | None
    bundle: BundleRef | None
    device_list: dict[str, Any]
    data: dict[str, Any]
    flag_conditions: dict[str, Any]
    scenes: dict[str, Any]
    objects: tuple[SnapshotObject, ...]

    def __post_init__(self) -> None:
        if self.captured_at.utcoffset() is None:
            raise SnapshotError("captured_at must be a timezone-aware time")
        try:
            utc = self.captured_at.astimezone(UTC)
        except OverflowError:
            raise SnapshotError("captured_at is out of range in UTC") from None
        if utc.microsecond:
            raise SnapshotError("captured_at must be a whole second in UTC")
        _check_reply("device_list", self.device_list, "devices", rows_are_objects=False)
        _check_reply("data", self.data, "List", rows_are_objects=True)
        _check_reply(
            "flag_conditions", self.flag_conditions, "List", rows_are_objects=True
        )
        _check_reply("scenes", self.scenes, "List", rows_are_objects=True)
        _check_utf8([self.library, self.server_version], "the snapshot")
        if len({obj.id for obj in self.objects}) < len(self.objects):
            raise SnapshotError("two snapshot objects have one id")


def captured_text(captured_at: datetime) -> str:
    """A capture time as the JSON form writes it: UTC, whole seconds, ``Z``."""
    return (
        captured_at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def dump_snapshot(snapshot: LogicSnapshot) -> str:
    """The snapshot as JSON text in the ``ampio-logic-snapshot/1`` format."""
    bundle = snapshot.bundle
    document = {
        "format": SNAPSHOT_FORMAT,
        "captured_at": captured_text(snapshot.captured_at),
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

    Raises :class:`SnapshotError` when the text is not JSON, holds a lone
    surrogate, names a format other than ``ampio-logic-snapshot/1``, or lacks
    a field or a reply envelope the format requires. A field this release does
    not know is ignored.
    """
    try:
        document = json.loads(text)
    except (ValueError, RecursionError) as err:
        raise SnapshotError("the snapshot is not JSON") from err
    if not isinstance(document, dict):
        raise SnapshotError("a logic snapshot is a JSON object")
    _check_utf8(document, "the snapshot")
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
        device_list=_field(replies, "device_list", dict),
        data=_field(replies, "data", dict),
        flag_conditions=_field(replies, "flag_conditions", dict),
        scenes=_field(replies, "scenes", dict),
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
        return moment if moment.tzinfo is None else moment.astimezone(UTC)
    except (ValueError, OverflowError) as err:
        raise SnapshotError(f"the snapshot time {text!r} is not a time") from err


def _bundle(document: Mapping[str, Any]) -> BundleRef | None:
    raw = _present(document, "bundle")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise SnapshotError("the snapshot field 'bundle' is not an object or null")
    return BundleRef(asset=_field(raw, "asset", str), sha256=_field(raw, "sha256", str))


def _object(item: object) -> SnapshotObject:
    if not isinstance(item, dict):
        raise SnapshotError("a snapshot object is not a JSON object")
    return SnapshotObject(
        id=_field(item, "id", int),
        name=_optional_text(item, "name"),
        kind=_field(item, "kind", str),
        leaf=_field(item, "leaf", str),
    )
