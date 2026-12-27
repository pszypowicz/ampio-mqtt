"""The change file: what it reads as, and what it refuses."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from typing import Any

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic._change import (
    CHANGE_SCHEMA,
    ActionSpec,
    Add,
    Change,
    ChangeError,
    Delete,
    Edit,
    FlagRef,
    LinkMemberSpec,
    LinkSpec,
    MiddleSpec,
    NewFlag,
    PredicateSpec,
    RuleRef,
    RuleSpec,
    TriggerSpec,
    load_change,
    resolve_flags,
)

EXAMPLE = """{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "edit",
      "ref": "0xC0DE#1",
      "set": { "middle": { "function": "belowTime", "time_s": 1.0 } }
    },
    {
      "op": "add",
      "description": "Hallway light for 5 minutes",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            { "leaf": "leaf_0_beef_257_1_1", "op": "equal", "value": 1 }
          ]
        },
        "middle": { "function": "aboveTime", "time_s": 1.0 },
        "link": {
          "op": "and",
          "members": [{ "leaf": "leaf_0_c0de_3_0_4", "negated": false }]
        },
        "action": {
          "type": "bin",
          "function": "TIME",
          "sub_function": "SET",
          "targets": [{ "leaf": "leaf_0_c0de_257_2_0" }],
          "params": {
            "value": 1,
            "value_after": 0,
            "delay_s": 0,
            "duration_s": 300
          }
        }
      }
    }
  ]
}
"""

BUTTON, OUTPUT = "leaf_0_beef_257_1_0", "leaf_0_c0de_257_2_0"
TRIGGER: dict[str, Any] = {
    "combine": "and",
    "predicates": [{"leaf": BUTTON, "op": "equal", "value": 1}],
}
ACTION: dict[str, Any] = {
    "type": "bin",
    "function": "BASIC",
    "sub_function": "TOGGLE",
    "targets": [{"leaf": OUTPUT}],
}
SEND: dict[str, Any] = {
    "type": "event",
    "function": "SEND",
    "event": 300,
    "module": "0xC0DE",
}
RULE: dict[str, Any] = {"trigger": TRIGGER, "action": ACTION}
ADD: dict[str, Any] = {"op": "add", "rule": RULE}
DELETE_1 = {"op": "delete", "ref": "0xC0DE#1"}
EDIT_1 = {"op": "edit", "ref": "0xC0DE#1", "set": {"disabled": True}}
NIGHT = {"id": "night", "module": "0xC0DE", "name": "Night"}

TRIGGER_SPEC = TriggerSpec("and", (PredicateSpec(BUTTON, "equal", 1),))
ACTION_SPEC = ActionSpec("bin", "BASIC", "TOGGLE", (OUTPUT,), {}, None, None)


def document(*operations: object, **fields: object) -> str:
    return json.dumps(
        {"schema": CHANGE_SCHEMA, "operations": list(operations), **fields}
    )


def changed(item: Mapping[str, Any], path: str, value: object) -> Any:
    """A copy of ``item`` with the field at a dotted path set to ``value``."""
    copied = copy.deepcopy(dict(item))
    *parents, last = (int(key) if key.isdigit() else key for key in path.split("."))
    place: Any = copied
    for key in parents:
        place = place[key]
    place[last] = value
    return copied


def refused(text: str, message: str) -> None:
    with pytest.raises(ChangeError, match=f"^{re.escape(message)}$"):
        load_change(text)


# --- what a change file reads as ----------------------------------------------


def test_the_example_document_parses() -> None:
    assert load_change(EXAMPLE) == Change(
        operations=(
            Edit(RuleRef(0xC0DE, 1), {"middle": MiddleSpec("belowTime", 1.0, None)}),
            Add(
                RuleSpec(
                    trigger=TriggerSpec(
                        "and", (PredicateSpec("leaf_0_beef_257_1_1", "equal", 1),)
                    ),
                    middle=MiddleSpec("aboveTime", 1.0, None),
                    link=LinkSpec("and", (LinkMemberSpec("leaf_0_c0de_3_0_4", False),)),
                    action=ActionSpec(
                        type="bin",
                        function="TIME",
                        sub_function="SET",
                        targets=("leaf_0_c0de_257_2_0",),
                        params={
                            "value": 1,
                            "value_after": 0,
                            "delay_s": 0,
                            "duration_s": 300,
                        },
                        event=None,
                        module=None,
                    ),
                    disabled=False,
                    group=None,
                ),
                "Hallway light for 5 minutes",
            ),
        ),
        flags=(),
    )


def test_a_change_error_is_a_library_error_and_a_value_error() -> None:
    assert issubclass(ChangeError, AmpioError)
    assert issubclass(ChangeError, ValueError)


def test_a_rule_without_optional_parts_is_enabled_and_has_none_of_them() -> None:
    assert load_change(document(ADD)).operations == (
        Add(RuleSpec(TRIGGER_SPEC, None, None, ACTION_SPEC, False, None), None),
    )


def test_a_rule_holds_every_part() -> None:
    rule = {
        "trigger": {
            "combine": "or",
            "predicates": [
                {"leaf": "leaf_0_face_34_0_0", "op": "less", "value": 40.5},
                {"leaf": "leaf_0_1_5_5_0", "op": "equal", "value": 21},
            ],
        },
        "middle": {"function": "counter", "time_s": 2, "count": 3},
        "link": {
            "op": "or",
            "members": [
                {"leaf": BUTTON, "negated": True},
                {"leaf": OUTPUT},
            ],
        },
        "action": SEND,
        "disabled": True,
        "group": 1031,
    }
    assert load_change(document({"op": "add", "rule": rule})).operations == (
        Add(
            RuleSpec(
                TriggerSpec(
                    "or",
                    (
                        PredicateSpec("leaf_0_face_34_0_0", "less", 40.5),
                        PredicateSpec("leaf_0_1_5_5_0", "equal", 21),
                    ),
                ),
                MiddleSpec("counter", 2, 3),
                LinkSpec(
                    "or", (LinkMemberSpec(BUTTON, True), LinkMemberSpec(OUTPUT, False))
                ),
                ActionSpec("event", "SEND", None, (), {}, 300, 0xC0DE),
                True,
                1031,
            ),
            None,
        ),
    )


def test_an_event_action_can_carry_an_empty_target_list() -> None:
    operation = changed(ADD, "rule.action", {**SEND, "targets": []})
    (found,) = load_change(document(operation)).operations
    assert isinstance(found, Add)
    assert found.rule.action.targets == ()


def test_an_edit_holds_only_the_named_parts() -> None:
    change = load_change(
        document(
            {
                "op": "edit",
                "ref": "0xC0DE#1",
                "set": {"middle": {"function": "belowTime", "time_s": 1.0}},
            }
        )
    )
    assert change.operations == (
        Edit(RuleRef(0xC0DE, 1), {"middle": MiddleSpec("belowTime", 1.0, None)}),
    )


def test_an_edit_reads_each_part() -> None:
    parts = {
        "trigger": TRIGGER,
        "middle": {"function": "negation"},
        "link": {"op": "and", "members": [{"leaf": BUTTON, "negated": True}]},
        "action": ACTION,
        "disabled": True,
        "group": 7,
        "description": "Za\u017c\u00f3\u0142\u0107",
    }
    (edit,) = load_change(
        document({"op": "edit", "ref": "0x1#12", "set": parts})
    ).operations
    assert edit == Edit(
        RuleRef(1, 12),
        {
            "trigger": TRIGGER_SPEC,
            "middle": MiddleSpec("negation", None, None),
            "link": LinkSpec("and", (LinkMemberSpec(BUTTON, True),)),
            "action": ACTION_SPEC,
            "disabled": True,
            "group": 7,
            "description": "Za\u017c\u00f3\u0142\u0107",
        },
    )


def test_a_delete_names_its_rule() -> None:
    assert load_change(document(DELETE_1)).operations == (Delete(RuleRef(0xC0DE, 1)),)


# --- null ---------------------------------------------------------------------


def test_null_removes_a_part_in_an_edit() -> None:
    parts = {"middle": None, "link": None, "group": None, "description": None}
    (edit,) = load_change(document({**EDIT_1, "set": parts})).operations
    assert edit == Edit(RuleRef(0xC0DE, 1), parts)


def test_null_leaves_a_part_out_of_a_new_rule() -> None:
    parts = {"middle": None, "link": None, "group": None}
    operation = {"op": "add", "description": None, "rule": {**RULE, **parts}}
    assert load_change(document(operation)) == load_change(document(ADD))


_FULL = {
    **ADD,
    "rule": {
        **RULE,
        "middle": {"function": "counter", "time_s": 2, "count": 3},
        "link": {"op": "and", "members": [{"leaf": BUTTON, "negated": True}]},
        "action": {**ACTION, "params": {"value": 1}},
    },
}


@pytest.mark.parametrize(
    "path",
    [
        "op",
        "rule",
        "rule.trigger",
        "rule.trigger.combine",
        "rule.trigger.predicates",
        "rule.trigger.predicates.0.leaf",
        "rule.trigger.predicates.0.op",
        "rule.trigger.predicates.0.value",
        "rule.middle.function",
        "rule.middle.time_s",
        "rule.middle.count",
        "rule.link.op",
        "rule.link.members",
        "rule.link.members.0.leaf",
        "rule.link.members.0.negated",
        "rule.action",
        "rule.action.type",
        "rule.action.function",
        "rule.action.sub_function",
        "rule.action.targets",
        "rule.action.targets.0.leaf",
        "rule.action.params",
        "rule.action.params.value",
        "rule.disabled",
    ],
)
def test_null_is_refused_in_every_other_field(path: str) -> None:
    load_change(document(_FULL))
    with pytest.raises(ChangeError, match=r"^operation 0: "):
        load_change(document(changed(_FULL, path, None)))


@pytest.mark.parametrize("key", ["targets", "event", "module"])
def test_null_is_refused_in_an_event_action(key: str) -> None:
    operation = changed(ADD, "rule.action", {**SEND, key: None})
    with pytest.raises(ChangeError, match=rf"^operation 0: rule\.action\.{key} is not"):
        load_change(document(operation))


@pytest.mark.parametrize("part", ["trigger", "action", "disabled"])
def test_null_is_refused_for_a_part_that_a_rule_needs(part: str) -> None:
    with pytest.raises(ChangeError, match=rf"^operation 0: set\.{part} is not"):
        load_change(document({**EDIT_1, "set": {part: None}}))


# --- the refusals -------------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "message"),
    [
        ({**DELETE_1, "colour": 1}, "unknown key 'colour' in the operation"),
        ({**EDIT_1, "rule": RULE}, "unknown key 'rule' in the operation"),
        ({**EDIT_1, "set": {"trigers": 1}}, "unknown key 'trigers' in set"),
        (changed(ADD, "rule.description", "x"), "unknown key 'description' in rule"),
        (changed(ADD, "rule.trigger.kind", 1), "unknown key 'kind' in rule.trigger"),
        (
            changed(ADD, "rule.trigger.predicates.0.unit", "V"),
            "unknown key 'unit' in rule.trigger.predicates[0]",
        ),
        (
            changed(ADD, "rule.middle", {"function": "belowTime", "time": 1}),
            "unknown key 'time' in rule.middle",
        ),
        (
            changed(ADD, "rule.link", {"op": "and", "members": [], "x": 1}),
            "unknown key 'x' in rule.link",
        ),
        (
            changed(ADD, "rule.action.targets.0.group", 1),
            "unknown key 'group' in rule.action.targets[0]",
        ),
        (
            changed(ADD, "rule.action.module", "0xC0DE"),
            "unknown key 'module' in rule.action of type 'bin'",
        ),
        (
            changed(ADD, "rule.action.event", 300),
            "unknown key 'event' in rule.action of type 'bin'",
        ),
    ],
)
def test_an_unknown_key_names_its_operation(operation: object, message: str) -> None:
    refused(document(DELETE_1 | {"ref": "0x1#0"}, operation), f"operation 1: {message}")


def test_an_unknown_key_outside_the_operations_is_refused() -> None:
    refused(document(ADD, note="x"), "unknown key 'note' in the change file")
    refused(
        document(ADD, flags=[{**NIGHT, "slot": 5}]),
        "flag 0: unknown key 'slot' in the flag",
    )


@pytest.mark.parametrize(
    ("text", "key", "message"),
    [
        (EXAMPLE, '"ref": "0xC0DE#1"', "operation 0: the operation holds 'ref' twice"),
        (EXAMPLE, '"time_s": 1.0', "operation 0: set.middle holds 'time_s' twice"),
        (
            EXAMPLE,
            '"duration_s": 300',
            "operation 1: rule.action.params holds 'duration_s' twice",
        ),
        (
            EXAMPLE,
            '"schema": "ampio-logic-change/1"',
            "the change file holds 'schema' twice",
        ),
        (
            document(ADD, flags=[NIGHT]),
            '"name": "Night"',
            "flag 0: the flag holds 'name' twice",
        ),
    ],
)
def test_a_key_given_twice_is_refused(text: str, key: str, message: str) -> None:
    assert key in text
    refused(text.replace(key, f"{key}, {key}", 1), message)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
@pytest.mark.parametrize(
    ("old", "message"),
    [
        ('"value": 1 ', "operation 1: rule.trigger.predicates[0].value"),
        ('"time_s": 1.0', "operation 0: set.middle.time_s"),
        ('"duration_s": 300', "operation 1: rule.action.params.duration_s"),
    ],
)
def test_a_number_that_is_not_finite_is_refused(
    number: str, old: str, message: str
) -> None:
    assert old in EXAMPLE
    text = EXAMPLE.replace(old, f"{old.split(':')[0]}: {number} ", 1)
    refused(text, f"{message} is not a finite number")


def test_an_integer_past_the_range_of_a_float_is_refused() -> None:
    operation = changed(ADD, "rule.trigger.predicates.0.value", 10**400)
    refused(
        document(operation),
        "operation 0: rule.trigger.predicates[0].value is not a finite number",
    )


@pytest.mark.parametrize("second", [EDIT_1, DELETE_1])
def test_two_operations_on_one_rule_are_refused(second: object) -> None:
    refused(document(DELETE_1, second), "operation 1: 0xC0DE#1 already has operation 0")


def test_operations_on_other_rules_of_one_module_are_kept_in_order() -> None:
    change = load_change(document(DELETE_1, {**EDIT_1, "ref": "0xC0DE#2"}, ADD, ADD))
    assert [type(operation) for operation in change.operations] == [
        Delete,
        Edit,
        Add,
        Add,
    ]


def test_a_change_without_an_operation_is_refused() -> None:
    refused(document(), "operations is empty")


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        ("op", "replace", 'op is not "add", "edit" or "delete"'),
        ("description", 5, "description is not a string"),
        ("description", "\ud800", "description holds a lone surrogate"),
        ("rule", [], "rule is not an object"),
        ("rule", {"trigger": TRIGGER}, "rule lacks 'action'"),
        ("rule.disabled", 1, "rule.disabled is not a boolean"),
        ("rule.group", 1.0, "rule.group is not an integer"),
        ("rule.trigger.combine", "xor", 'rule.trigger.combine is not "and" or "or"'),
        ("rule.trigger.predicates", [], "rule.trigger.predicates is empty"),
        ("rule.trigger.predicates", {}, "rule.trigger.predicates is not an array"),
        (
            "rule.trigger.predicates.0.value",
            True,
            "rule.trigger.predicates[0].value is not a number",
        ),
        (
            "rule.trigger.predicates.0.value",
            "1",
            "rule.trigger.predicates[0].value is not a number",
        ),
        (
            "rule.trigger.predicates.0.leaf",
            "leaf_0_BEEF_257_1_0",
            "rule.trigger.predicates[0].leaf is not a leaf key",
        ),
        (
            "rule.trigger.predicates.0.leaf",
            f"leaf_0_beef_257_1_{'9' * 5000}",
            "rule.trigger.predicates[0].leaf is not a leaf key",
        ),
        (
            "rule.trigger.predicates.0",
            {"op": "equal", "value": 1},
            "rule.trigger.predicates[0] needs one of 'leaf' and 'flag'",
        ),
        (
            "rule.middle",
            {"function": "counter", "time_s": 1, "count": 2.0},
            "rule.middle.count is not an integer",
        ),
        ("rule.link", {"op": "and", "members": []}, "rule.link.members is empty"),
        (
            "rule.link",
            {"op": "and", "members": [{"leaf": BUTTON, "negated": 0}]},
            "rule.link.members[0].negated is not a boolean",
        ),
        ("rule.action.targets", [], "rule.action.targets is empty"),
        (
            "rule.action.params",
            {"value": "1"},
            "rule.action.params.value is not a number",
        ),
        (
            "rule.action.params",
            {"\ud800": 1},
            "a key of rule.action.params holds a lone surrogate",
        ),
        (
            "rule.action",
            {key: value for key, value in ACTION.items() if key != "targets"},
            "rule.action of type 'bin' lacks 'targets'",
        ),
        (
            "rule.action",
            {key: value for key, value in SEND.items() if key != "module"},
            "rule.action of type 'event' lacks 'module'",
        ),
        (
            "rule.action",
            {key: value for key, value in SEND.items() if key != "event"},
            "rule.action of type 'event' lacks 'event'",
        ),
        (
            "rule.action",
            {**SEND, "targets": [{"leaf": OUTPUT}]},
            "rule.action.targets is not empty, but an event action has no target",
        ),
        (
            "rule.action",
            {**SEND, "module": "0xc0de"},
            "rule.action.module is not a module such as 0xC0DE",
        ),
        (
            "rule.action",
            {**SEND, "module": 0xC0DE},
            "rule.action.module is not a string",
        ),
    ],
)
def test_a_field_with_a_wrong_value_is_named(
    path: str, value: object, message: str
) -> None:
    refused(document(changed(ADD, path, value)), f"operation 0: {message}")


@pytest.mark.parametrize(
    "ref", ["0xC0DE", "0xC0DE#", "0xc0de#1", "0x0C0DE#1", "C0DE#1", "0xC0DE#01", "#1"]
)
def test_a_ref_in_another_form_is_refused(ref: str) -> None:
    refused(
        document({**DELETE_1, "ref": ref}),
        "operation 0: ref is not a rule such as 0xC0DE#1",
    )


def test_an_edit_without_a_part_is_refused() -> None:
    refused(document({**EDIT_1, "set": {}}), "operation 0: set names no part")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{", "the change file is not JSON"),
        ("[" * 100_000, "the change file is not JSON"),
        ("[]", "the change file is not an object"),
        ("{}", "unknown change schema, expected 'ampio-logic-change/1'"),
        ('{"schema": 7}', "unknown change schema, expected 'ampio-logic-change/1'"),
        (
            json.dumps({"schema": "a" * 41}),
            "unknown change schema, expected 'ampio-logic-change/1'",
        ),
        (
            json.dumps({"schema": "a" * 40}),
            f"unknown change schema '{'a' * 40}', expected 'ampio-logic-change/1'",
        ),
        (
            '{"schema": "/2", "steps": []}',
            "unknown change schema '/2', expected 'ampio-logic-change/1'",
        ),
        (
            '{"schema": "ampio-logic-change/1"}',
            "the change file lacks 'operations'",
        ),
        (document(5), "operation 0: the operation is not an object"),
        (document(ADD, flags={}), "flags is not an array"),
        (document(ADD, flags=[5]), "flag 0: the flag is not an object"),
    ],
)
def test_text_that_is_no_change_file_is_refused(text: str, message: str) -> None:
    refused(text, message)


# --- new flags ----------------------------------------------------------------

SETS_NIGHT = changed(ADD, "rule.action.targets", [{"flag": "night"}])


def test_a_new_flag_stands_in_each_place_of_a_leaf() -> None:
    reads_night = {
        "op": "edit",
        "ref": "0xC0DE#1",
        "set": {
            "trigger": {
                "combine": "and",
                "predicates": [{"flag": "night", "op": "equal", "value": 1}],
            },
            "link": {"op": "and", "members": [{"flag": "night", "negated": True}]},
        },
    }
    change = load_change(document(SETS_NIGHT, reads_night, flags=[NIGHT]))
    assert change.flags == (NewFlag("night", 0xC0DE, "Night"),)
    add, edit = change.operations
    assert isinstance(add, Add)
    assert add.rule.action.targets == (FlagRef("night"),)
    assert isinstance(edit, Edit)
    assert edit.parts == {
        "trigger": TriggerSpec("and", (PredicateSpec(FlagRef("night"), "equal", 1),)),
        "link": LinkSpec("and", (LinkMemberSpec(FlagRef("night"), True),)),
    }


def test_resolving_puts_a_leaf_in_place_of_each_flag() -> None:
    night, leaf = {"flag": "night"}, "leaf_0_c0de_3_0_5"
    parts = {
        "trigger": changed(
            TRIGGER, "predicates.0", {**night, "op": "equal", "value": 1}
        ),
        "link": {"op": "or", "members": [night, {"leaf": BUTTON}]},
        "action": {**ACTION, "targets": [{"leaf": OUTPUT}, night]},
    }
    operations = (
        {"op": "add", "rule": {**parts, "middle": {"function": "negation"}}},
        {**EDIT_1, "set": {**parts, "middle": None, "group": 7}},
        {**DELETE_1, "ref": "0xC0DE#2"},
    )
    change = load_change(document(*operations, flags=[NIGHT]))
    written = document(*operations).replace('"flag": "night"', f'"leaf": "{leaf}"')
    resolved = resolve_flags(change, {"night": leaf})
    assert resolved.operations == load_change(written).operations
    assert resolved.flags == change.flags


def test_a_flag_that_is_used_but_not_listed_is_refused() -> None:
    refused(
        document(SETS_NIGHT),
        "operation 0: rule.action.targets[0].flag 'night' is not listed in flags",
    )


def test_a_listed_flag_that_no_rule_uses_is_refused() -> None:
    day = {**NIGHT, "id": "day"}
    refused(document(SETS_NIGHT, flags=[NIGHT, day]), "flag 1: no rule uses 'day'")


def test_a_flag_listed_twice_is_refused() -> None:
    refused(
        document(SETS_NIGHT, flags=[NIGHT, NIGHT]),
        "flag 1: 'night' is already listed",
    )


def test_a_leaf_and_a_flag_in_one_place_are_refused() -> None:
    both = changed(ADD, "rule.action.targets.0.flag", "night")
    refused(
        document(both, flags=[NIGHT]),
        "operation 0: rule.action.targets[0] needs one of 'leaf' and 'flag'",
    )


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("id", 5, "id is not a string"),
        ("name", None, "name is not a string"),
        ("module", "C0DE", "module is not a module such as 0xC0DE"),
    ],
)
def test_a_flag_field_with_a_wrong_value_is_named(
    key: str, value: object, message: str
) -> None:
    refused(document(SETS_NIGHT, flags=[{**NIGHT, key: value}]), f"flag 0: {message}")


def test_a_flag_without_a_name_is_refused() -> None:
    nameless = {key: value for key, value in NIGHT.items() if key != "name"}
    refused(document(SETS_NIGHT, flags=[nameless]), "flag 0: the flag lacks 'name'")
