"""The data table reader."""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from ampio_mqtt.logic._data import DescriptionRow, iso_created, read_data


def _value(**fields: Any) -> str:
    return base64.b64encode(json.dumps(fields).encode()).decode()


def _row(key: str, value: Any, row_id: int = 1) -> dict[str, Any]:
    return {"id": row_id, "key": key, "type": None, "value": value}


def _read(*rows: Any) -> Any:
    return read_data({"List": list(rows), "Status": 0})


def test_iso_created() -> None:
    assert iso_created(0) == "1970-01-01T00:00:00.000Z"
    assert iso_created(1_700_000_000_123) == "2023-11-14T22:13:20.123Z"
    assert iso_created(-1) == "1969-12-31T23:59:59.999Z"
    assert iso_created(-62_135_596_800_000) == "0001-01-01T00:00:00.000Z"


@pytest.mark.parametrize("ms", [2**70, -62_135_596_800_001, 253_402_300_800_000])
def test_iso_created_range(ms: int) -> None:
    with pytest.raises(OverflowError):
        iso_created(ms)


def test_description_rows_and_empty_text() -> None:
    table = _read(
        _row("0|a", _value(created=5, description="Hall"), 7),
        _row("0|b", _value(description="")),
        _row("0|c", None),
        _row("0|d", _value()),
    )
    assert table.descriptions["0|a"] == DescriptionRow(0, 7, "0|a", 5, "Hall")
    assert table.descriptions["0|b"].description is None
    assert table.descriptions["0|c"] == DescriptionRow(2, 1, "0|c", None, None)
    assert table.descriptions["0|d"].created is None
    assert table.refused == ()


def test_later_row_wins_and_earlier_is_shadowed() -> None:
    table = _read(
        _row("0|a", _value(description="one"), 1),
        _row("0|a", _value(description="two"), 2),
        _row("0|a", _value(description="three"), 3),
    )
    assert table.descriptions["0|a"].description == "three"
    assert [r.description for r in table.shadowed] == ["one", "two"]
    assert [r.position for r in table.shadowed] == [0, 1]


def test_tmp_rows_keep_their_key() -> None:
    table = _read(
        _row("0|a", _value(description="x")),
        _row("0|a_tmp", _value(description="y")),
        _row("canGroup_1_tmp", "not base64 at all"),
        _row("conditionGroup_2_tmp", "!"),
    )
    assert set(table.descriptions) == {"0|a", "0|a_tmp"}
    assert table.shadowed == ()
    assert table.groups == {}
    assert table.refused == ()


def test_groups() -> None:
    table = _read(
        _row("conditionGroup_3", _value(description="Lights")),
        _row("conditionGroup_1030", _value(description="")),
        _row("conditionGroup_4", None),
        _row("conditionGroup_3", _value(description="Lamps")),
        _row("conditionGroup_0", "!"),
        _row("conditionGroup_03", "!"),
        _row("conditionGroup_x", "!"),
    )
    assert table.groups == {3: "Lamps", 1030: None, 4: None}
    assert table.refused == ()


def test_other_keys_are_skipped_unread() -> None:
    table = _read(
        _row("canGroup_1", "!"),
        _row("accessControlDesc_1", 5),
        _row("other", "!"),
    )
    assert table.descriptions == {}
    assert table.refused == ()


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        ({"key": "0|a"}, "the id is not an integer"),
        ({"id": True, "key": "0|a"}, "the id is not an integer"),
        ({"id": 1.5, "key": "0|a"}, "the id is not an integer"),
        ({"id": 1}, "the key is not a string"),
        ({"id": 1, "key": 3}, "the key is not a string"),
    ],
)
def test_refused_rows_keep_the_rest(row: Any, reason: str) -> None:
    table = _read(_row("0|a", _value(description="x")), row)
    assert table.refused == ((1, reason),)
    assert "0|a" in table.descriptions


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        (5, "the value is not a string"),
        ("%%%", "the value is not base64 of UTF-8 text"),
        ("\u00e9", "the value is not base64 of UTF-8 text"),
        (base64.b64encode(b"\xff").decode(), "the value is not base64 of UTF-8 text"),
        (base64.b64encode(b"{").decode(), "the value is not a JSON object"),
        (base64.b64encode(b"[1]").decode(), "the value is not a JSON object"),
        (_value(created="5"), "created is not an integer"),
        (_value(created=True), "created is not an integer"),
        (_value(created=1.5), "created is not an integer"),
        (_value(created=None), "created is not an integer"),
        (_value(created=10**20), "created is out of range"),
        (_value(description=5), "the description is not a string"),
        (_value(description=None), "the description is not a string"),
        (_value(description="a\ud800"), "the value holds a lone surrogate"),
        (_value(created=1, note="\udc00"), "the value holds a lone surrogate"),
    ],
)
def test_value_refusals(value: Any, reason: str) -> None:
    for key in ("0|a", "conditionGroup_2"):
        table = _read(_row(key, value))
        assert table.refused == ((0, reason),)
        assert table.descriptions == {}
        assert table.groups == {}


def test_a_value_nested_too_deep_is_refused() -> None:
    depth = 100_000
    nested = base64.b64encode(b"[" * depth + b"]" * depth).decode()
    table = _read(_row("0|a", nested))
    assert table.refused == ((0, "the value is not a JSON object"),)


def test_an_escaped_surrogate_pair_reads_as_its_character() -> None:
    table = _read(_row("0|a", _value(description="\U0001f600")))
    assert table.refused == ()
    assert table.descriptions["0|a"].description == "\U0001f600"
