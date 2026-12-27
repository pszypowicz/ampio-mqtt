"""docs/logic-changes.md and the writer of the Designer logic pin each other.

The examples of the page are planned on the installation of the write tests, and
its tables of writable forms are compared with the constants and the layouts.
"""

from __future__ import annotations

import base64
import functools
import json
import re
from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from logic_write_kit import (
    BLIND,
    CATALOGUE,
    DIMMER,
    IN_OUT,
    LIGHTS,
    RELAY,
    RGBW,
    ROLLER,
    snapshot,
)

from ampio_mqtt.logic import LogicSnapshot, load_change, make_plan
from ampio_mqtt.logic import _change as change_module
from ampio_mqtt.logic._compile import WRITABLE_MIDDLES
from ampio_mqtt.logic._modulemap import build_module_maps
from ampio_mqtt.logic._pack_action import WRITABLE_ACTIONS, ActionForm, _layout, _params
from ampio_mqtt.logic._pack_trigger import WRITABLE_TRIGGERS
from ampio_mqtt.logic._plan_file import Plan

_PAGE = Path(__file__).resolve().parents[1] / "docs" / "logic-changes.md"
_NAME = re.compile(r"`([^`]+)`")
_EXAMPLE = re.compile(
    r"^### Example (\d+):(.*?)^```json\n(.*?)^```$", re.MULTILINE | re.DOTALL
)
_NOW = 1_800_000_000_000
# A module and a function on which each action type has a layout.
_HOLDERS = {
    "bin": (RELAY, IN_OUT),
    "u8": (LIGHTS, DIMMER),
    "rgbw": (LIGHTS, RGBW),
    "rol": (BLIND, ROLLER),
}


def _tables() -> Iterator[list[dict[str, str]]]:
    """Every table of the page as its rows, each cell under its column."""
    block: list[list[str]] = []
    for line in [*_PAGE.read_text().splitlines(), ""]:
        if line.startswith("|"):
            block.append([cell.strip() for cell in line.strip("|").split("|")])
        elif block:
            header, _, *rows = block
            yield [dict(zip(header, row, strict=True)) for row in rows]
            block = []


def _table(*columns: str) -> list[dict[str, str]]:
    """The one table with these columns among its own."""
    (found,) = [rows for rows in _tables() if set(columns) <= set(rows[0])]
    return found


def _names(cell: str) -> tuple[str, ...]:
    return tuple(_NAME.findall(cell))


def _one(cell: str) -> str | None:
    """The name in a cell, or None for a cell without one."""
    names = _names(cell)
    return names[0] if names else None


def _examples() -> dict[int, tuple[str, str]]:
    """The text before each example's change file, and that file."""
    return {
        int(number): (before, text)
        for number, before, text in _EXAMPLE.findall(_PAGE.read_text())
    }


def _written(before: LogicSnapshot, plan: Plan) -> LogicSnapshot:
    """``before`` once ``plan`` is written."""

    def text(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    devices = [dict(row) for row in before.device_list["devices"]]
    for write in plan.modules:
        (row,) = [r for r in devices if r["macProd"] == write.facts.factory_mac]
        row["conditions"] = text(write.after.conditions)
        row["linkedConditions"] = text(write.after.links)
        row["descriptions"] = text(write.after.descriptions)
    data = {row["key"]: dict(row) for row in before.data["List"]}
    for index, name in enumerate(plan.names):
        row_id = 100 + index if name.id is None else name.id
        data[name.key] = {"id": row_id, "key": name.key, "type": 0, "value": name.after}
    return replace(
        before,
        device_list={"devices": devices},
        data={"List": list(data.values())},
    )


@functools.cache
def _planned(number: int) -> tuple[LogicSnapshot, Plan]:
    """The snapshot that an example is planned on, and its plan."""
    before, change = _examples()[number]
    base = re.search(r"builds\s+on\s+example\s+(\d+)", before)
    start = snapshot() if base is None else _written(*_planned(int(base[1])))
    return start, make_plan(start, CATALOGUE, change, now_ms=_NOW)


def test_the_page_holds_ten_examples() -> None:
    assert sorted(_examples()) == list(range(1, 11))


@pytest.mark.parametrize("number", range(1, 11))
def test_every_example_loads_and_plans(number: int) -> None:
    change = _examples()[number][1]
    load_change(change)
    _, plan = _planned(number)
    assert plan.modules
    assert plan.writable is None


def test_the_preview_of_the_page_is_that_of_its_example() -> None:
    (preview,) = re.findall(
        r"^```text\n(Module:.*?)^```$", _PAGE.read_text(), re.MULTILINE | re.DOTALL
    )
    assert preview == _planned(2)[1].preview


def test_the_trigger_table_pins_the_writable_triggers() -> None:
    documented = {
        (_one(row["Type"]), _one(row["Function"]), _one(row["Sub-function"])): (
            _names(row["`op`"]),
            row["`value`"],
        )
        for row in _table("Type", "Function", "Sub-function", "`op`")
    }
    writable = {}
    for form in WRITABLE_TRIGGERS:
        low = -form.offset / form.per_unit
        high = (form.top - form.offset) / form.per_unit
        values = f"{low:g} to {high:g}"
        if form.per_unit != 1:
            values += f" in steps of {1 / form.per_unit:g}"
        key = (form.type, form.function, form.sub_function)
        writable[key] = (form.operators, values)
    assert documented == writable


def test_the_middle_table_pins_the_writable_middle_functions() -> None:
    documented = {
        _one(row["`function`"]): (row["`time_s`"], row["`count`"])
        for row in _table("`function`", "`time_s`", "`count`")
    }
    writable = {
        name: (
            "none" if times is None else f"{times[0] / 10:g} to {times[1] / 10:.1f}",
            "1 to 255" if name == "counter" else "none",
        )
        for name, times in WRITABLE_MIDDLES.items()
    }
    assert documented == writable


def _param_fields(form: ActionForm) -> dict[str, tuple[int, int, int]]:
    """Each param of a form: its highest stored number, its divisor and its
    offset."""
    if form.type == "event":
        return {}
    maps = build_module_maps(snapshot().device_list["devices"], CATALOGUE)
    mac, function = _HOLDERS[form.type]
    _, layout = _layout(form, maps.by_factory_mac[mac], function, CATALOGUE)
    return {
        str(scalar.name): (
            1 if scalar.name in form.on_off else (1 << 8 * scalar.width) - 1,
            scalar.divisor or 1,
            scalar.offset,
        )
        for scalar in _params(layout)
    }


def test_the_action_table_pins_the_writable_actions() -> None:
    documented = {
        (_one(row["`type`"]), _one(row["`function`"])): (
            set(_names(row["`sub_function`"])),
            set(_names(row["`params`"])),
        )
        for row in _table("`type`", "`function`", "`sub_function`", "`params`")
    }
    writable = {
        (form.type, form.function): (
            {name for name in form.sub_functions if name is not None},
            set(_param_fields(form)),
        )
        for form in WRITABLE_ACTIONS
    }
    assert documented == writable


def test_the_range_table_pins_the_params_of_the_layouts() -> None:
    documented = {
        (_one(row["`type`"]), name): (row["From"], row["To"], row["Step"])
        for row in _table("`type`", "`params`", "From", "To", "Step")
        for name in _names(row["`params`"])
    }
    writable = {
        (form.type, name): (
            f"{offset / divisor:g}",
            f"{(top + offset) / divisor:.10g}",
            f"{1 / divisor:g}",
        )
        for form in WRITABLE_ACTIONS
        for name, (top, divisor, offset) in _param_fields(form).items()
    }
    assert documented == writable


# The sections that hold the tables of the change file, each with what stands
# before the names in its "Key" column.
_KEY_TABLES = {
    "## The change file": "",
    "### Operations": "",
    "### Rules": "rule.",
    "## Triggers": "rule.trigger.",
    "## Middle functions": "rule.middle.",
    "## Links": "rule.link.",
    "## Actions": "rule.action.",
}
# One change file with every kind of object that the parser reads.
_EVERY_OBJECT = {
    "schema": change_module.CHANGE_SCHEMA,
    "flags": [{"id": "f", "module": "0xC0DE", "name": "F"}],
    "operations": [
        {
            "op": "add",
            "rule": {
                "trigger": {
                    "combine": "and",
                    "predicates": [{"flag": "f", "op": "equal", "value": 1}],
                },
                "middle": {"function": "negation"},
                "link": {"op": "and", "members": [{"flag": "f"}]},
                "action": {
                    "type": "bin",
                    "function": "BASIC",
                    "targets": [{"flag": "f"}],
                },
            },
        },
        {
            "op": "add",
            "rule": {
                "trigger": {
                    "combine": "and",
                    "predicates": [{"flag": "f", "op": "equal", "value": 1}],
                },
                "action": {
                    "type": "event",
                    "function": "SEND",
                    "event": 1,
                    "module": "0xC0DE",
                },
            },
        },
        {"op": "edit", "ref": "0xC0DE#0", "set": {"disabled": True}},
        {"op": "delete", "ref": "0xC0DE#1"},
    ],
}
# What the parser calls an object, by the name of its key in a change file.
_PATHS = {"the change file": "", "the flag": "flags[]", "the operation": "operations[]"}


def _parser_keys(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """The full name of every key that the parser accepts."""
    found: set[str] = set()
    read = change_module._fields

    def spy(
        value: object,
        path: str,
        required: Collection[str],
        optional: Collection[str] = (),
    ) -> object:
        name = path.partition(" of type ")[0]
        name = _PATHS.get(name, re.sub(r"\[\d+\]", "[]", name))
        # The parts of a "set" are those of a rule.
        name = re.sub(r"^set\.", "rule.", name)
        found.update(f"{name}.{key}".lstrip(".") for key in (*required, *optional))
        return read(value, path, required, optional)

    monkeypatch.setattr(change_module, "_fields", spy)
    load_change(json.dumps(_EVERY_OBJECT))
    return found


def _documented_keys() -> set[str]:
    """The full names in the tables of the change file."""
    found: set[str] = set()
    heading, prefix = "", ""
    for line in _PAGE.read_text().splitlines():
        if line.startswith("#"):
            heading = line
        elif line.startswith("| Key "):
            prefix = _KEY_TABLES.get(heading)
        elif line.startswith("| Part of `set` "):
            prefix = "set."
        elif not line.startswith("|"):
            prefix = None
        elif prefix is not None:
            found.update(prefix + name for name in _names(line.split("|")[1]))
    return found


def test_the_tables_name_the_fields_of_the_change_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    documented = _documented_keys()
    parts = {name for name in documented if name.startswith("set.")}
    accepted = _parser_keys(monkeypatch)
    assert documented - parts == {n for n in accepted if not n.startswith("set.")}
    assert parts == {n for n in accepted if re.fullmatch(r"set\.\w+", n)}
