"""The list of everything that a rule can name."""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

import logic_write_kit as kit
import pytest
from test_compile import COLOR, COLORS, RAMP, ROLLER_PARAMS, TIMED

from ampio_mqtt.logic import CompileError, LogicSnapshot, dump_leaves, list_leaves
from ampio_mqtt.logic._change import (
    ActionSpec,
    LinkMemberSpec,
    LinkSpec,
    PredicateSpec,
    RuleSpec,
    TriggerSpec,
)
from ampio_mqtt.logic._codec import LinkTable
from ampio_mqtt.logic._compile import RuleCompiler
from ampio_mqtt.logic._leaf_list import UnknownModuleError
from ampio_mqtt.logic._modulemap import LeafTrees, build_module_maps
from ampio_mqtt.logic._pack_action import WRITABLE_ACTIONS

_MAPS = build_module_maps(kit.snapshot().device_list["devices"], kit.CATALOGUE)
_COMPILER = RuleCompiler(_MAPS, LeafTrees(kit.CATALOGUE), kit.CATALOGUE, groups=set())


def _list(snapshot: LogicSnapshot | None = None, **search: Any) -> Mapping[str, Any]:
    taken = snapshot or kit.snapshot()
    return list_leaves(taken, kit.CATALOGUE, library="1.2.3", **search)


def _by_key(found: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {leaf["leaf"]: leaf for leaf in found["leaves"]}


_LEAVES = _by_key(_list())


def test_the_document_names_its_schema_and_library() -> None:
    found = _list()
    assert (found["schema"], found["library"]) == ("ampio-logic-leaves/1", "1.2.3")
    assert found["unread"] == []
    assert json.loads(dump_leaves(found)) == found
    assert dump_leaves(found).endswith("\n")


def test_an_unused_button_is_listed() -> None:
    assert _LEAVES[kit.BUTTON_9] == {
        "leaf": kit.BUTTON_9,
        "module": "0xBEEF",
        "module_name": "Hallway panel",
        "function": "IO_VIRTUAL_IN_OUT_BIN",
        "sub_function": "in",
        "channel": 8,
        "objects": [],
        "name": "Button 9",
        "label": "Button 9",
        "value_type": "on_off",
        "unit": None,
        "roles": ["trigger", "link"],
        "rules": [],
        "free_flag": False,
    }


def test_an_object_and_a_channel_name_stand_apart() -> None:
    porch = _LEAVES[kit.OUTPUT_0]
    assert porch["objects"] == [{"id": "64", "name": "Porch light"}]
    assert (porch["name"], porch["label"]) == (None, "Porch light")
    night = _LEAVES[kit.OUTPUT_2]
    assert (night["objects"], night["name"]) == ([], "Night light")
    unnamed = _LEAVES[kit.OUTPUT_3]
    assert unnamed["label"] == "Hallway relay output 4"


def test_the_rules_of_a_leaf_are_those_that_name_it() -> None:
    assert _LEAVES[kit.BUTTON_1]["rules"] == ["0xC0DE#0"]
    assert _LEAVES[kit.OUTPUT_2]["rules"] == ["0xC0DE#2"]
    assert _LEAVES[kit.FLAG_4]["rules"] == ["0xC0DE#2"]  # by its link
    assert _LEAVES[kit.ALARM_ZONE_0]["rules"] == ["0xA1A1#0"]


def test_a_disabled_rule_counts() -> None:
    first = replace(
        kit.RELAY_RULES[0], head=bytes([0x80]) + kit.RELAY_RULES[0].head[1:]
    )
    conditions = kit.container(first, *kit.RELAY_RULES[1:])
    leaves = _by_key(_list(kit.snapshot(relay_conditions=conditions)))
    assert leaves[kit.BUTTON_1]["rules"] == ["0xC0DE#0"]


def test_each_leaf_has_the_roles_that_the_compiler_accepts() -> None:
    roles = {
        kit.BUTTON_1: ["trigger", "link"],
        kit.OUTPUT_0: ["trigger", "link", "target"],
        kit.FLAG_5: ["trigger", "link", "target"],
        kit.CLOCK_HOUR: ["trigger"],
        kit.CLOCK_DAY_NIGHT: ["trigger"],
        kit.SENSOR_VALUE: ["trigger"],
        kit.COLOR_0: ["trigger", "target"],
        kit.DIMMER_0: ["target"],
        kit.ROLLER_0: ["target"],
        kit.ROLLER_0_MOVEMENT: [],
        kit.MOTION: ["trigger", "link"],
        kit.ALARM_ZONE_0: [],
        # Its layout starts at io 48, so no link entry can name it.
        kit.ALARM_INPUT_48: ["trigger"],
    }
    assert {leaf: _LEAVES[leaf]["roles"] for leaf in roles} == roles


def _accepts(rule: RuleSpec) -> bool:
    """Whether the compiler builds a new ``rule``."""
    try:
        holder = _COMPILER.holder(rule.action)
        _COMPILER.build(rule, holder, LinkTable(b""))
    except CompileError:
        return False
    return True


def _rule(
    *,
    trigger: PredicateSpec | None = None,
    link: str | None = None,
    action: ActionSpec | None = None,
) -> RuleSpec:
    """A rule that button 1 starts and that toggles output 0, with the parts
    that are given in its place."""
    return RuleSpec(
        TriggerSpec("and", (trigger or PredicateSpec(kit.BUTTON_1, "equal", 1),)),
        None,
        None if link is None else LinkSpec("and", (LinkMemberSpec(link, False),)),
        action or _action("bin", "BASIC", "TOGGLE", kit.OUTPUT_0, {}),
        False,
        None,
    )


def _action(
    kind: str,
    function: str,
    sub_function: str,
    target: str,
    params: Mapping[str, float],
) -> ActionSpec:
    return ActionSpec(kind, function, sub_function, (target,), params, None, None)


_PARAMS: Mapping[tuple[str, str], Mapping[str, float]] = {
    ("bin", "BASIC"): {},
    ("bin", "TIME"): TIMED,
    ("u8", "TIME"): RAMP,
    ("rgbw", "BASIC"): {**COLOR, "step_size": 1},
    ("rgbw", "TIME"): COLORS,
    ("rol", "TIME"): ROLLER_PARAMS,
}


def _compiled_roles(leaf: str) -> list[str]:
    """The roles in which the compiler builds a rule with ``leaf``."""
    triggers = (
        _rule(trigger=PredicateSpec(leaf, op, value))
        for op in ("equal", "less", "greater")
        for value in (0, 1)
    )
    targets = (
        _rule(action=_action(form.type, form.function, name, leaf, params))
        for form in WRITABLE_ACTIONS
        if (params := _PARAMS.get((form.type, form.function))) is not None
        for name in form.sub_functions
        if name is not None
    )
    roles = {
        "trigger": any(map(_accepts, triggers)),
        "link": _accepts(_rule(link=leaf)),
        "target": any(map(_accepts, targets)),
    }
    return [role for role, accepted in roles.items() if accepted]


def test_the_roles_of_every_leaf_are_those_that_the_compiler_builds() -> None:
    compiled = {leaf: _compiled_roles(leaf) for leaf in _LEAVES}
    assert {leaf: entry["roles"] for leaf, entry in _LEAVES.items()} == compiled


def test_value_types_and_units() -> None:
    types = {
        kit.BUTTON_1: ("on_off", None),
        kit.CLOCK_HOUR: ("clock", None),
        kit.CLOCK_MINUTE: ("clock", None),
        kit.CLOCK_DAY_NIGHT: ("on_off", None),
        kit.SENSOR_VALUE: ("number", "lux"),
        kit.DIMMER_0: ("number", None),
    }
    found = {k: (_LEAVES[k]["value_type"], _LEAVES[k]["unit"]) for k in types}
    assert found == types


def test_a_flag_says_whether_it_is_free() -> None:
    assert _LEAVES[kit.FLAG_4]["free_flag"] is False  # a rule links it
    assert _LEAVES[kit.FLAG_5]["free_flag"] is True
    # The place of the power-on flags is not known for this board.
    snapshot = kit.snapshot()
    snapshot.device_list["devices"][0]["pcb"] = 1
    assert _by_key(_list(snapshot))[kit.FLAG_5]["free_flag"] is None


def test_a_module_without_a_map_is_unread() -> None:
    snapshot = kit.snapshot()
    snapshot.device_list["devices"][1]["protocol"] = 25
    found = _list(snapshot)
    (unread,) = found["unread"]
    assert (unread["mac"], unread["name"]) == ("0xBEEF", "Hallway panel")
    assert "protocol 25" in unread["reason"]
    assert kit.BUTTON_1 not in _by_key(found)


def _found(**search: Any) -> list[str]:
    return [leaf["leaf"] for leaf in _list(**search)["leaves"]]


@pytest.mark.parametrize(
    ("text", "leaf"),
    [
        ("porch LIGHT", kit.OUTPUT_0),  # an object name
        ("night li", kit.OUTPUT_2),  # a channel name
        ("relay output 4", kit.OUTPUT_3),  # the label
        (kit.BUTTON_9.upper(), kit.BUTTON_9),  # the leaf key
    ],
)
def test_a_search_looks_at_every_name(text: str, leaf: str) -> None:
    assert _found(match=[text]) == [leaf]


def test_every_text_of_a_search_must_be_found() -> None:
    assert _found(match=["hallway panel", "button 9"]) == [kit.BUTTON_9]
    assert _found(match=["hallway panel", "porch"]) == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("O\u015bwietlenie", "oswietlenie"),
        ("\u017b\u00f3\u0142ty", "zolty"),
        ("\u0141azienka", "lazienka"),
        ("Lazienka", "\u0141AZIENKA"),
    ],
)
def test_a_search_takes_no_account_of_case_or_accents(name: str, text: str) -> None:
    snapshot = kit.snapshot()
    encoded = base64.b64encode(name.encode()).decode()
    snapshot.device_list["devices"][1]["name"] = encoded
    found = _list(snapshot, match=[text])["leaves"]
    assert {leaf["module_name"] for leaf in found} == {name}


def test_a_search_by_module_and_role() -> None:
    found = _list(module="0xBEEF")["leaves"]
    assert {leaf["module"] for leaf in found} == {"0xBEEF"}
    targets = _list(module="0xC0DE", role="target", match=["output"])["leaves"]
    assert kit.OUTPUT_3 in {leaf["leaf"] for leaf in targets}
    assert all("target" in leaf["roles"] for leaf in targets)
    assert _found(module="0xBEEF", role="target", match=["button"]) == []


def test_a_search_keeps_the_rest_of_the_document() -> None:
    whole, found = _list(), _list(match=["no such name"])
    assert found == {**whole, "leaves": []}


def test_an_unknown_module_is_refused() -> None:
    with pytest.raises(UnknownModuleError, match="0xD00D"):
        _list(module="0xD00D")


def test_nothing_is_masked() -> None:
    snapshot = kit.snapshot()
    name = base64.b64encode(b"Kitchen panel").decode()
    snapshot.device_list["devices"][1]["name"] = name
    assert _by_key(_list(snapshot))[kit.BUTTON_1]["module_name"] == "Kitchen panel"
