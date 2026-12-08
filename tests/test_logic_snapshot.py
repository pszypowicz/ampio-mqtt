"""LogicSnapshot and its JSON form."""

from __future__ import annotations

import ast
import json
import sys
import types
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    SNAPSHOT_FORMAT,
    BundleRef,
    LogicSnapshot,
    SnapshotError,
    SnapshotObject,
    dump_snapshot,
    load_snapshot,
)

_NAME = "\u0141azienka"  # a name that is not ASCII
_TIME = datetime(2026, 11, 19, 10, 0, 0, tzinfo=UTC)


def _snapshot(**changes: Any) -> LogicSnapshot:
    fields: dict[str, Any] = {
        "captured_at": _TIME,
        "library": "0.80.0",
        "server_version": "4.1.2",
        "bundle": None,
        "device_list": {
            "devices": [{"macProd": 1, "macUser": 1, "conditions": "AA=="}]
        },
        "data": {
            "List": [{"id": 1, "key": "k", "type": 0, "value": "v"}],
            "Status": "OK",
            "Time": 1,
        },
        "flag_conditions": {"List": [], "Status": "OK", "Time": 1},
        "scenes": {"List": []},
        "objects": (
            SnapshotObject(
                id=64, name=_NAME, kind="przekaznik", leaf="leaf_0_1_257_2_0"
            ),
        ),
    }
    fields.update(changes)
    return LogicSnapshot(**fields)


def _document(snapshot: LogicSnapshot | None = None) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(dump_snapshot(snapshot or _snapshot()))
    return document


def test_the_format_name() -> None:
    assert SNAPSHOT_FORMAT == "ampio-logic-snapshot/1"


def test_a_snapshot_error_is_a_library_error_and_a_value_error() -> None:
    assert issubclass(SnapshotError, AmpioError)
    assert issubclass(SnapshotError, ValueError)


def test_the_json_form_has_the_documented_shape() -> None:
    bundle = BundleRef(asset="index-abc.js", sha256="0" * 64)
    document = _document(_snapshot(bundle=bundle))
    assert list(document) == [
        "format",
        "captured_at",
        "library",
        "server_version",
        "bundle",
        "replies",
        "objects",
    ]
    assert document["format"] == "ampio-logic-snapshot/1"
    assert document["captured_at"] == "2026-11-19T10:00:00Z"
    assert document["library"] == "0.80.0"
    assert document["server_version"] == "4.1.2"
    assert document["bundle"] == {"asset": "index-abc.js", "sha256": "0" * 64}
    assert list(document["replies"]) == [
        "device_list",
        "data",
        "flag_conditions",
        "scenes",
    ]
    assert document["replies"]["data"] == _snapshot().data
    assert document["objects"] == [
        {"id": 64, "name": _NAME, "kind": "przekaznik", "leaf": "leaf_0_1_257_2_0"}
    ]


def test_the_json_form_is_indented_unescaped_text_with_a_final_newline() -> None:
    text = dump_snapshot(_snapshot())
    assert _NAME in text
    assert text.startswith('{\n  "format": ')
    assert text.endswith("}\n")


def test_a_snapshot_without_a_bundle_writes_null() -> None:
    assert _document()["bundle"] is None


@pytest.mark.parametrize(
    "snapshot",
    [
        _snapshot(),
        _snapshot(
            bundle=BundleRef(asset="index-abc.js", sha256="f" * 64),
            server_version=None,
        ),
        _snapshot(
            objects=(
                SnapshotObject(id=1, name=None, kind="flaga", leaf="leaf_x"),
                SnapshotObject(id=2, name="", kind="", leaf=""),
            )
        ),
        _snapshot(
            captured_at=datetime(
                2026,
                1,
                1,
                10,
                0,
                0,
                500000,
                tzinfo=timezone(timedelta(microseconds=500000)),
            )
        ),
    ],
)
def test_a_snapshot_survives_a_round_trip(snapshot: LogicSnapshot) -> None:
    text = dump_snapshot(snapshot)
    assert load_snapshot(text) == snapshot
    assert dump_snapshot(load_snapshot(text)) == text


def test_the_capture_time_is_written_in_utc() -> None:
    local = datetime(2026, 11, 19, 11, 0, 0, tzinfo=timezone(timedelta(hours=1)))
    assert _document(_snapshot(captured_at=local))["captured_at"] == (
        "2026-11-19T10:00:00Z"
    )


@pytest.mark.parametrize(
    "moment",
    [
        datetime(2026, 11, 19, 10, 0, 0),
        _TIME.replace(microsecond=1),
        datetime(2026, 1, 1, tzinfo=timezone(timedelta(microseconds=500000))),
        datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=1))),
    ],
)
def test_a_snapshot_refuses_a_time_the_json_form_cannot_keep(
    moment: datetime,
) -> None:
    with pytest.raises(SnapshotError):
        _snapshot(captured_at=moment)


@pytest.mark.parametrize(
    ("asset", "sha256"),
    [("", "0" * 64), ("index-abc.js", "0" * 63), ("index-abc.js", "F" * 64)],
)
def test_a_bundle_reference_refuses_a_malformed_value(asset: str, sha256: str) -> None:
    with pytest.raises(SnapshotError):
        BundleRef(asset=asset, sha256=sha256)


def test_load_reads_the_capture_time_as_utc() -> None:
    document = _document()
    document["captured_at"] = "2026-11-19T11:00:00+01:00"
    loaded = load_snapshot(json.dumps(document)).captured_at
    assert loaded == _TIME
    assert loaded.tzinfo is UTC


def test_load_ignores_a_field_it_does_not_know() -> None:
    document = _document()
    document["added_later"] = 1
    document["replies"]["added_later"] = {}
    document["objects"][0]["added_later"] = 2
    assert load_snapshot(json.dumps(document)) == _snapshot()


def test_load_refuses_another_format() -> None:
    document = _document()
    document["format"] = "ampio-logic-snapshot/2"
    with pytest.raises(SnapshotError, match="ampio-logic-snapshot/2"):
        load_snapshot(json.dumps(document))


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["replies"]["data"]["List"][0].update(value="\ud800"),
        lambda d: d["replies"]["scenes"].update({"\udc00": 1}),
        lambda d: d["objects"][0].update(name="\ud83d"),
        lambda d: d.update(added_later=["\udc00"]),
    ],
)
def test_load_refuses_a_lone_surrogate(edit: Any) -> None:
    document = _document()
    edit(document)
    with pytest.raises(SnapshotError, match="lone surrogate"):
        load_snapshot(json.dumps(document))


@pytest.mark.parametrize(
    ("changes", "what"),
    [
        ({"flag_conditions": {"List": [{"name": "\ud800"}]}}, "'flag_conditions'"),
        ({"flag_conditions": {"List": [], "\udc00": 1}}, "'flag_conditions'"),
        ({"device_list": {"devices": ["\ud83d"]}}, "'device_list'"),
        ({"data": {"List": [{"\ud800": 1}]}}, "'data'"),
        ({"scenes": {"List": [], "Status": ["\udc00"]}}, "'scenes'"),
        ({"library": "\ud800"}, "the snapshot"),
        ({"server_version": "\udc00"}, "the snapshot"),
    ],
)
def test_a_snapshot_refuses_a_lone_surrogate(
    changes: dict[str, Any], what: str
) -> None:
    with pytest.raises(SnapshotError, match="lone surrogate") as caught:
        _snapshot(**changes)
    assert what in str(caught.value)


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "\ud800", "kind": "flaga", "leaf": "leaf_x"},
        {"name": None, "kind": "\udc00", "leaf": "leaf_x"},
        {"name": None, "kind": "flaga", "leaf": "\ud83d"},
    ],
)
def test_a_snapshot_object_refuses_a_lone_surrogate(fields: dict[str, Any]) -> None:
    with pytest.raises(SnapshotError, match="lone surrogate"):
        SnapshotObject(id=1, **fields)


def test_a_bundle_reference_refuses_a_lone_surrogate() -> None:
    with pytest.raises(SnapshotError, match="lone surrogate"):
        BundleRef(asset="index-\ud800.js", sha256="0" * 64)


def test_a_snapshot_keeps_a_surrogate_pair() -> None:
    snapshot = _snapshot(flag_conditions={"List": [{"name": "\U0001f600"}]})
    assert load_snapshot(dump_snapshot(snapshot)) == snapshot


def test_load_reads_an_escaped_surrogate_pair() -> None:
    document = _document()
    document["objects"][0]["name"] = "\U0001f600"
    text = json.dumps(document)
    assert "\\ud83d\\ude00" in text
    assert load_snapshot(text).objects[0].name == "\U0001f600"


def test_a_year_below_1000_is_written_with_four_digits() -> None:
    snapshot = _snapshot(captured_at=datetime(999, 1, 1, tzinfo=UTC))
    assert _document(snapshot)["captured_at"] == "0999-01-01T00:00:00Z"
    assert load_snapshot(dump_snapshot(snapshot)) == snapshot


@pytest.mark.parametrize("text", ["not json", "[]", "null", '"text"', "[" * 200000])
def test_load_refuses_text_that_is_no_snapshot(text: str) -> None:
    with pytest.raises(SnapshotError):
        load_snapshot(text)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("device_list", {}),
        ("device_list", {"devices": {}}),
        ("data", {}),
        ("flag_conditions", {"List": [1]}),
        ("scenes", {"List": 5}),
        ("scenes", types.MappingProxyType({"List": []})),
    ],
)
def test_a_snapshot_refuses_a_reply_without_its_envelope(
    field: str, value: object
) -> None:
    with pytest.raises(SnapshotError):
        _snapshot(**{field: value})


def test_a_snapshot_object_refuses_a_bool_id() -> None:
    with pytest.raises(SnapshotError):
        SnapshotObject(id=True, name=None, kind="flaga", leaf="leaf_x")


def test_a_snapshot_refuses_a_repeated_object_id() -> None:
    first = SnapshotObject(id=64, name="A", kind="flaga", leaf="leaf_x")
    second = SnapshotObject(id=64, name="B", kind="flaga", leaf="leaf_y")
    with pytest.raises(SnapshotError, match="two snapshot objects have one id"):
        _snapshot(objects=(first, second))


_MISSING = object()


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("format",), _MISSING),
        (("captured_at",), _MISSING),
        (("captured_at",), 5),
        (("captured_at",), "yesterday"),
        (("captured_at",), "2026-11-19T10:00:00"),
        (("captured_at",), "2026-11-19T10:00:00.5Z"),
        (("captured_at",), "0001-01-01T00:00:00+01:00"),
        (("library",), _MISSING),
        (("library",), 5),
        (("server_version",), _MISSING),
        (("server_version",), 5),
        (("bundle",), _MISSING),
        (("bundle",), "index-abc.js"),
        (("bundle",), {"asset": "index-abc.js"}),
        (("bundle",), {"asset": 1, "sha256": "0" * 64}),
        (("bundle",), {"asset": "index-abc.js", "sha256": "not-a-digest"}),
        (("replies",), _MISSING),
        (("replies",), []),
        (("replies", "device_list"), _MISSING),
        (("replies", "device_list"), {}),
        (("replies", "device_list", "devices"), {}),
        (("replies", "data"), []),
        (("replies", "data"), {}),
        (("replies", "flag_conditions", "List"), [1]),
        (("replies", "scenes"), _MISSING),
        (("replies", "scenes", "List"), 5),
        (("objects",), _MISSING),
        (("objects",), {}),
        (("objects", 0), "64"),
        (("objects", 0, "id"), _MISSING),
        (("objects", 0, "id"), "64"),
        (("objects", 0, "id"), True),
        (("objects", 0, "name"), _MISSING),
        (("objects", 0, "name"), 5),
        (("objects", 0, "kind"), None),
        (("objects", 0, "leaf"), _MISSING),
    ],
)
def test_load_refuses_a_malformed_snapshot(
    path: tuple[str | int, ...], value: object
) -> None:
    document = _document()
    *parents, last = path
    target: Any = document
    for key in parents:
        target = target[key]
    if value is _MISSING:
        del target[last]
    else:
        target[last] = value
    with pytest.raises(SnapshotError):
        load_snapshot(json.dumps(document))


# The logic package may import the standard library, itself and the error
# base. It refuses the connection, the store, the client and the standard
# network modules, because it is pure and synchronous. The URL parser only
# splits text, so it is the one network-package module it may import.
_ALLOWED_OWN = ("ampio_mqtt.logic", "ampio_mqtt.errors")
_NETWORK = ("asyncio", "http", "socket", "ssl", "urllib")
_URL_PARSER = "urllib.parse"


def _import_candidates(source: str, package: str) -> list[tuple[str, ...]]:
    """Each import of a source, as the absolute names it can refer to.

    ``from X import Y`` names either the module ``X.Y`` or a name in ``X``,
    so it yields both.
    """
    found: list[tuple[str, ...]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((alias.name,) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.rsplit(".", node.level - 1)[0]
                module = f"{base}.{node.module}" if node.module else base
            else:
                module = node.module or ""
            found.extend((module, f"{module}.{alias.name}") for alias in node.names)
    return found


def _allowed(name: str) -> bool:
    top = name.split(".")[0]
    if name == _URL_PARSER:
        return True
    if top in _NETWORK:
        return False
    if top == "__future__" or top in sys.stdlib_module_names:
        return True
    return any(name == own or name.startswith(f"{own}.") for own in _ALLOWED_OWN)


def _refused(source: str, package: str) -> list[tuple[str, ...]]:
    return [
        names
        for names in _import_candidates(source, package)
        if not any(_allowed(name) for name in names)
    ]


def test_the_logic_package_imports_only_the_standard_library_and_itself() -> None:
    src = Path(__file__).resolve().parents[1] / "src"
    files = sorted((src / "ampio_mqtt" / "logic").rglob("*.py"))
    assert files
    for path in files:
        package = ".".join(path.parent.relative_to(src).parts)
        assert _refused(path.read_text(), package) == [], path.name


@pytest.mark.parametrize(
    "source",
    [
        "import aiomqtt",
        "import ampio_mqtt.client",
        "from ampio_mqtt import client",
        "from ampio_mqtt import AmpioClient",
        "from ampio_mqtt._store import AdminStore",
        "from .. import _connection",
        "from ..client import AmpioAdminClient",
        "import asyncio",
        "from urllib.request import urlopen",
        "from urllib import request",
        "import urllib",
        "import http.client",
    ],
)
def test_the_import_check_refuses_a_session_import(source: str) -> None:
    assert _refused(source, "ampio_mqtt.logic")


@pytest.mark.parametrize(
    "source",
    [
        "from __future__ import annotations",
        "import json",
        "from collections.abc import Mapping",
        "from ._snapshot import LogicSnapshot",
        "from ..errors import AmpioError",
        "from .. import errors",
        "from ampio_mqtt.logic import load_snapshot",
        "from urllib.parse import urlsplit",
        "from urllib import parse",
    ],
)
def test_the_import_check_accepts_the_standard_library_and_the_package(
    source: str,
) -> None:
    assert _refused(source, "ampio_mqtt.logic") == []
