"""Changes planned on an installation: what they write, and what is refused."""

from __future__ import annotations

import base64
import json
import os
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from logic_write_kit import (
    ALARM,
    ALARM_RULE,
    BLIND,
    BLIND_FLAG_0,
    BLIND_USER,
    BUTTON_1,
    BUTTON_3,
    BUTTON_4,
    CATALOGUE,
    DATA_ROWS,
    FIRST_OUTPUT,
    FLAG_5,
    FLAG_BITS,
    FLAG_NAME,
    FLAG_STATES,
    IN_BIN,
    IN_OUT_STATES,
    INPUT_NAME,
    JABLOTRON,
    MOTION,
    OBJECTS,
    OUTPUT_0,
    OUTPUT_1,
    OUTPUT_3,
    PANEL,
    RELAY,
    RELAY_CONDITIONS,
    RELAY_DESCRIPTIONS,
    RELAY_LINKS,
    RELAY_RULES,
    ROLLER_0,
    SEND_EVENT,
    SENSOR,
    ZONE_INPUT,
    ZONE_INPUT_STATES,
    ZONE_INPUT_STATES_48,
    channel_name,
    container,
    data_row,
    flag,
    link_entry,
    output,
    snapshot,
)

from ampio_mqtt.logic import (
    ActionId,
    Catalogue,
    ChangeError,
    CompileError,
    LogicSnapshot,
    Plan,
    PlanError,
    SnapshotObject,
    decode,
    dump_plan,
    extract_catalogue,
    load_plan,
    load_snapshot,
    make_plan,
    rebuild,
)
from ampio_mqtt.logic._change import CHANGE_SCHEMA
from ampio_mqtt.logic._codec import (
    MIDDLE_TAIL,
    ConditionRecord,
    LinkTable,
    TermSpec,
    build_record,
    decode_record,
    description_key,
    encode_record,
    split_container,
)
from ampio_mqtt.logic._flags import flag_name
from ampio_mqtt.logic._leaves import leaf_key
from ampio_mqtt.logic._modulemap import LeafTrees, build_module_maps
from ampio_mqtt.logic._plan_file import ModuleFacts, NameRow

type Json = dict[str, Any]

NOW = 1798500000000
CREATED = 1767225600000

# The places of the modules in the kit's device list.
RELAY_ROW, PANEL_ROW, SERVER_ROW, SENSOR_ROW, ALARM_ROW, BLIND_ROW, LIGHTS_ROW = range(
    7
)

# --- the operations -------------------------------------------------------------


def on(leaf: str | Json, value: float = 1, op: str = "equal") -> Json:
    """A trigger on one state of a leaf or of a new flag."""
    named = {"leaf": leaf} if isinstance(leaf, str) else leaf
    return {"combine": "and", "predicates": [{**named, "op": op, "value": value}]}


def toggle(*leaves: str) -> Json:
    return {
        "type": "bin",
        "function": "BASIC",
        "sub_function": "TOGGLE",
        "targets": [{"leaf": leaf} for leaf in leaves],
    }


def send(number: int, module: int = RELAY) -> Json:
    return {
        "type": "event",
        "function": "SEND",
        "event": number,
        "module": f"0x{module:X}",
    }


def linked(*leaves: str) -> Json:
    return {"op": "and", "members": [{"leaf": leaf} for leaf in leaves]}


def ref(ordinal: int, module: int = RELAY) -> str:
    return f"0x{module:X}#{ordinal}"


def add(trigger: Json, action: Json, name: str | None = None, **parts: object) -> Json:
    rule = {"trigger": trigger, "action": action, **parts}
    return {"op": "add", "rule": rule, "description": name}


def edit(rule: str, **parts: object) -> Json:
    return {"op": "edit", "ref": rule, "set": parts}


def delete(rule: str) -> Json:
    return {"op": "delete", "ref": rule}


ADD_TOGGLE = add(on(BUTTON_4), toggle(OUTPUT_3))
EDIT_1 = edit(ref(1), middle={"function": "belowTime", "time_s": 1.0})
DELETE_0, DELETE_2 = delete(ref(0)), delete(ref(2))
# A rule on the relay that reads the new flag "night".
NIGHT = {"flag": "night"}
ADD_NIGHT = add(on(NIGHT), toggle(OUTPUT_3))


def new_flag(name: str = "Night", module: int = RELAY, flag_id: str = "night") -> Json:
    return {"id": flag_id, "module": f"0x{module:X}", "name": name}


def change(*operations: Json, flags: Sequence[Json] = ()) -> str:
    return json.dumps(
        {
            "schema": CHANGE_SCHEMA,
            "operations": list(operations),
            "flags": list(flags),
        }
    )


def plan(
    *operations: Json,
    on_: LogicSnapshot | None = None,
    flags: Sequence[Json] = (),
    catalogue: Catalogue = CATALOGUE,
) -> Plan:
    """The plan of ``operations`` on the kit, or on the installation ``on_``."""
    taken = snapshot() if on_ is None else on_
    return make_plan(taken, catalogue, change(*operations, flags=flags), now_ms=NOW)


# --- the installations ----------------------------------------------------------


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def with_device(
    row: int, taken: LogicSnapshot | None = None, **fields: object
) -> LogicSnapshot:
    """The kit with other fields in the device entry at ``row``."""
    taken = snapshot() if taken is None else taken
    taken.device_list["devices"][row].update(fields)
    return taken


def pressed(
    button: int,
    io: int = 0,
    *,
    links: bytes | None = None,
    source: int = PANEL,
    group: int | None = None,
    disabled: bool = False,
    event: int | None = None,
    released: bool = False,
) -> ConditionRecord:
    """A relay rule on a pressed or a ``released`` button from 1 to 8 that toggles
    an output, or that sends ``event``."""
    bit = 1 << (button - 1)
    sends = event is not None
    return build_record(
        trigger=source,
        disabled=disabled,
        broadcast_type=IN_OUT_STATES,
        id=group,
        links=links,
        function=0,
        terms=(TermSpec(0, 2, bit, 0 if released else bit),),
        destination=SEND_EVENT if sends else FIRST_OUTPUT,
        action_function=1 if sends else 0,
        action_data=(event or 0).to_bytes(2, "little")
        if sends
        else bytes([2, 1 << io]),
    )


def heard(
    number: int,
    action: bytes = b"\x02\x01",
    destination: int = FIRST_OUTPUT,
    *,
    operator: int = 0,
) -> ConditionRecord:
    """A rule that starts on an event, or on each one that ``operator`` lets in."""
    return build_record(
        trigger=None,
        broadcast_type=0,
        function=2,
        terms=(TermSpec(operator, 2, 0xFFFF, number),),
        destination=destination,
        action_function=0,
        action_data=action,
    )


# The operator that tests for another value, and two middle functions.
NOT_EQUAL = 3
NEGATION, EVENT_ONLY = 4, 6


def with_middle(rule: ConditionRecord, function: int) -> ConditionRecord:
    """``rule`` with the middle function of a number, and with 0 in its fields."""
    flags = rule.flags & 0x0F | function << 4
    return replace(rule, flags=flags, tail=bytes(MIDDLE_TAIL[function]))


def sends_on_flag(io: int, number: int) -> ConditionRecord:
    """A relay rule that sends an event while a relay flag from 0 to 7 is on."""
    rule = pressed(io + 1, event=number, source=RELAY)
    return replace(rule, broadcast_type=FLAG_STATES)


def sets_flag(button: int, io: int) -> ConditionRecord:
    """A relay rule on a button from 1 to 8 that switches a relay flag on."""
    new = heard(0, b"\x01" + (1 << io).to_bytes(4, "little"), FLAG_BITS)
    return replace(
        pressed(button), action_head=new.action_head, action_data=new.action_data
    )


def relay(*rules: ConditionRecord, **parts: Any) -> LogicSnapshot:
    return snapshot(relay_conditions=container(*rules), **parts)


def with_extra_types(record: ConditionRecord) -> ConditionRecord:
    """``record``, which has links and no id, with a second broadcast type."""
    return replace(record, flags=0x0D, extra_count=1, extra_types=bytes([FLAG_STATES]))


# A rule that Designer damages when a save moves its link to another index, and a
# table in which its link stands second.
DAMAGED = with_extra_types(pressed(2, 1, links=bytes([1])))
TWO_LINKS = link_entry(RELAY, FLAG_STATES, 2, 5) + link_entry(RELAY, FLAG_STATES, 2, 4)


def damaged_relay(rule: ConditionRecord = DAMAGED) -> LogicSnapshot:
    return relay(pressed(1, links=bytes([0])), rule, relay_links=TWO_LINKS)


def integration(row_id: int, number: int, **fields: object) -> dict[str, object]:
    return {
        "id": row_id,
        "nrFlagi": number,
        "wymuszenie": "zdarzenie",
        "akcja": "push",
        "ipAddr": "",
        "wartosc": 0,
        "value1": "Door bell",
        **fields,
    }


def scene(row_id: int, *actions: str) -> dict[str, object]:
    return {
        "id": row_id,
        "parentId": -1,
        "sceneName": "Evening",
        "sceneIdent": "",
        "active": 1,
        "lp": 0,
        "Actions": [{"action": action, "delay": 0} for action in actions],
        "Schedules": [],
    }


# --- what a plan writes ---------------------------------------------------------


def records(made: Plan) -> tuple[bytes, ...]:
    """The records that a plan leaves on the one module that it writes."""
    (write,) = made.modules
    return split_container(write.after.conditions).records


def driven(raw: bytes) -> int:
    """The output that a relay rule drives."""
    return decode_record(raw).action_data[1].bit_length() - 1


def stored_key(record: ConditionRecord, links: bytes = RELAY_LINKS) -> str:
    return description_key(record, LinkTable(links))


def value(row: NameRow) -> Json:
    """The stored value of a name row."""
    found: Json = json.loads(base64.b64decode(row.after))
    return found


def test_the_first_rule_of_an_empty_module() -> None:
    made = plan(ADD_TOGGLE, on_=snapshot(relay_conditions=b""))
    (write,) = made.modules
    assert write.before.conditions == b""
    (record,) = split_container(write.after.conditions).records
    assert write.after.conditions == record == encode_record(pressed(4, 3))
    assert write.after.links == write.before.links == RELAY_LINKS


def test_refs_name_the_rules_of_the_snapshot() -> None:
    found = records(plan(EDIT_1, DELETE_0, ADD_TOGGLE))
    assert [driven(raw) for raw in found] == [1, 2, 3]
    assert decode_record(found[0]).middle_seconds == 1.0


def test_a_rule_added_after_a_deletion_goes_to_the_end() -> None:
    found = records(plan(DELETE_2, ADD_TOGGLE, EDIT_1))
    assert [driven(raw) for raw in found] == [0, 1, 3]
    assert decode_record(found[1]).middle_seconds == 1.0


def test_untouched_rules_keep_their_bytes_and_the_link_table_grows_at_its_end() -> None:
    made = plan(add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(FLAG_5)), EDIT_1)
    (write,) = made.modules
    before = [encode_record(rule) for rule in RELAY_RULES]
    found = records(made)
    assert (found[0], found[2]) == (before[0], before[2])
    assert decode_record(found[3]).link_indices == bytes([1])
    assert write.before.links == RELAY_LINKS
    assert write.after.links == RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5)


@pytest.mark.parametrize("rest", [b"\xff", b"\x00"])
def test_the_stored_terminator_does_not_come_back(rest: bytes) -> None:
    made = plan(DELETE_0, on_=snapshot(relay_conditions=RELAY_CONDITIONS + rest))
    (write,) = made.modules
    assert write.before.conditions == RELAY_CONDITIONS
    assert write.after.conditions == container(*RELAY_RULES[1:])


@pytest.mark.parametrize("rest", [b"\xff", b"\x00"])
@pytest.mark.parametrize("row", [RELAY_ROW, ALARM_ROW])
def test_a_plan_is_the_same_with_and_without_a_stored_terminator(
    row: int, rest: bytes
) -> None:
    """The server shows the terminator until it reads the module again."""
    bare, ended = snapshot(), snapshot()
    held = base64.b64decode(bare.device_list["devices"][row]["conditions"])
    with_device(row, ended, conditions=b64(held + rest))
    made = plan(DELETE_0, on_=ended)
    assert made == plan(DELETE_0, on_=bare)
    for taken in (bare, ended):
        assert rebuild(made, taken, CATALOGUE).id == made.id
    # The snapshot stays as the server gave it.
    assert ended.device_list["devices"][row]["conditions"] == b64(held + rest)


@pytest.mark.parametrize("rest", [b"\xff\x01", b"\xff\xff", b"\x00\x00"])
def test_a_module_with_bytes_behind_its_last_rule_is_not_written(rest: bytes) -> None:
    taken = snapshot(relay_conditions=RELAY_CONDITIONS + rest)
    with pytest.raises(
        PlanError,
        match="module 0xC0DE cannot be written: other bytes follow its last rule",
    ):
        plan(DELETE_0, on_=taken)


@pytest.mark.parametrize(
    "fields",
    [
        {"conditions": b64(b"\xff\x01")},
        # The library cannot read these rules, so it cannot tell where they end.
        {"conditions": b64(b"\x02\x01\xff"), "protocol": 25},
    ],
    ids=["bytes behind the last rule", "protocol 25"],
)
def test_a_plan_rests_on_all_the_bytes_that_the_library_cannot_place(
    fields: Json,
) -> None:
    whole = with_device(SENSOR_ROW, **fields)
    raw = base64.b64decode(fields["conditions"])
    cut = with_device(SENSOR_ROW, **{**fields, "conditions": b64(raw[:-1])})
    made = plan(DELETE_0, on_=whole)
    assert rebuild(made, whole, CATALOGUE).id == made.id
    assert rebuild(made, cut, CATALOGUE).id != made.id


def test_a_last_rule_that_ends_in_the_terminator_byte_stays_whole() -> None:
    last = pressed(4, 3)
    last = replace(last, action_data=bytes([2, 0xFF]))
    (write,) = plan(DELETE_0, on_=relay(RELAY_RULES[0], last)).modules
    assert write.before.conditions == container(RELAY_RULES[0], last)


def test_the_last_rule_can_go() -> None:
    made = plan(DELETE_0, on_=relay(RELAY_RULES[0]))
    (write,) = made.modules
    assert write.after.conditions == b""


def test_a_plan_holds_the_identity_of_each_module() -> None:
    up = {
        "type": "rol",
        "function": "TIME",
        "sub_function": "START_STOP_START",
        "targets": [{"leaf": ROLLER_0}],
        "params": {"delay_s": 0, "roller_time": 0},
    }
    made = plan(ADD_TOGGLE, add(on(BUTTON_3), up))
    assert [write.facts for write in made.modules] == [
        ModuleFacts(RELAY, RELAY, type=4, board=8, protocol=23, software=11703),
        ModuleFacts(BLIND, BLIND_USER, type=4, board=9, protocol=23, software=10417),
    ]


def test_a_plan_needs_the_bundle_of_the_snapshot() -> None:
    with pytest.raises(PlanError, match="does not name its web bundle"):
        plan(ADD_TOGGLE, on_=replace(snapshot(), bundle=None))
    other = replace(CATALOGUE, bundle_sha256="0" * 64)
    with pytest.raises(PlanError, match="another web bundle"):
        plan(ADD_TOGGLE, catalogue=other)


def test_the_bundle_is_checked_before_the_change_file() -> None:
    with pytest.raises(PlanError, match="does not name its web bundle"):
        make_plan(replace(snapshot(), bundle=None), CATALOGUE, "{}", now_ms=NOW)


def test_a_change_file_that_does_not_read_is_a_change_error() -> None:
    with pytest.raises(ChangeError):
        make_plan(snapshot(), CATALOGUE, "{}", now_ms=NOW)


def test_a_plan_describes_what_it_writes() -> None:
    made = plan(ADD_TOGGLE)
    assert made.preview.startswith("Module: Hallway relay (0xC0DE), 3 rules -> 4\n")
    assert f"  Memory after saving: {_needed(made)} of 4096 bytes\n" in made.preview


def test_the_description_holds_the_names_that_the_plan_writes() -> None:
    held = _row_of_the_new_rule(created=5, description="Gone rule")
    text = plan(ADD_TOGGLE, on_=held).preview
    assert '        name: "Gone rule"\n' in text
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_3), "Porch"), on_=held).preview
    assert '        name: "Porch"\n' in text


# --- a change that a restore cannot undo ----------------------------------------

CANNOT_UNDO = "This change cannot be undone with a restore: "


def cannot_undo(made: Plan) -> str | None:
    """Why a preview says that a restore cannot undo the plan, or None."""
    text = " ".join(made.preview.split())
    if CANNOT_UNDO not in text:
        return None
    return text.split(CANNOT_UNDO)[1].split(" Square brackets")[0]


@pytest.mark.parametrize(
    ("operation", "taken", "reason"),
    [
        (
            delete(ref(1)),
            damaged_relay,
            (
                "module 0xC0DE: rule 0xC0DE#1 of the backup: the rule has links and a "
                "count of extra broadcast types, and Designer would damage it on its "
                "next save of the module. Make this change in Designer."
            ),
        ),
        (
            DELETE_0,
            lambda: with_device(LIGHTS_ROW, macUser=PANEL),
            (
                "rule 0xC0DE#0 of the backup: more than one module has the user mac "
                "0xBEEF, so a rule cannot tell them apart."
            ),
        ),
        (
            DELETE_0,
            lambda: with_device(RELAY_ROW, conditionsMemSize=20),
            "module 0xC0DE: the rules and links need 54 bytes, and the module has 20.",
        ),
        (
            edit(ref(2), description="Dark"),
            snapshot,
            (
                'a restore would change nothing. Name kept: "Dark". The rule had none '
                "before the change."
            ),
        ),
    ],
    ids=["a damaged rule", "a shared mac", "no memory", "a first name"],
)
def test_the_preview_says_that_a_restore_cannot_undo_the_change(
    operation: Json, taken: Callable[[], LogicSnapshot], reason: str
) -> None:
    made = plan(operation, on_=taken())
    assert cannot_undo(made) == reason
    assert rebuild(made, taken(), CATALOGUE) == made


def test_a_change_that_a_restore_undoes_has_no_word_about_it() -> None:
    for made in (plan(EDIT_1, DELETE_0, ADD_TOGGLE), _full_plan()):
        assert cannot_undo(made) is None


# --- the room on a module -------------------------------------------------------


def _needed(made: Plan) -> int:
    (write,) = made.modules
    return len(write.after.conditions) + 1 + len(write.after.links)


def test_the_container_its_terminator_and_the_links_share_the_memory() -> None:
    needed = _needed(plan(ADD_TOGGLE))
    exact = with_device(RELAY_ROW, conditionsMemSize=needed)
    assert _needed(plan(ADD_TOGGLE, on_=exact)) == needed
    short = with_device(RELAY_ROW, conditionsMemSize=needed - 1)
    with pytest.raises(
        PlanError, match=f"module 0xC0DE: .*{needed} bytes.*{needed - 1}"
    ):
        plan(ADD_TOGGLE, on_=short)


def test_a_full_module_takes_every_change_that_needs_no_more_memory() -> None:
    needed = len(RELAY_CONDITIONS) + 1 + len(RELAY_LINKS)
    for rest in (b"", b"\xff"):
        full = with_device(
            RELAY_ROW,
            snapshot(relay_conditions=RELAY_CONDITIONS + rest),
            conditionsMemSize=needed - 10,
        )
        assert plan(edit(ref(1), description="Up"), on_=full)
        assert plan(edit(ref(1), disabled=True), on_=full)
        assert plan(DELETE_0, on_=full)
        assert plan(DELETE_0, add(on(BUTTON_4), toggle(OUTPUT_3)), on_=full)
        for operations in ((ADD_TOGGLE,), (EDIT_1,), (EDIT_1, DELETE_0, ADD_TOGGLE)):
            with pytest.raises(PlanError, match=r"module 0xC0DE: .*bytes"):
                plan(*operations, on_=full)


def test_the_old_rules_fit_beside_the_new_links() -> None:
    """The change ends smaller, and the link table is written before the rules."""
    size = len(RELAY_CONDITIONS) + 1 + len(RELAY_LINKS)
    operations = (
        DELETE_0,
        delete(ref(1)),
        add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(FLAG_5)),
    )
    made = plan(*operations, on_=with_device(RELAY_ROW, conditionsMemSize=size + 6))
    assert _needed(made) < size
    for capacity in (size + 5, size - 1):
        with pytest.raises(
            PlanError,
            match=rf"module 0xC0DE: the old rules and the new links need {size + 6} "
            rf"bytes, and the module has {capacity}",
        ):
            plan(*operations, on_=with_device(RELAY_ROW, conditionsMemSize=capacity))


def test_a_module_without_a_stated_memory_is_refused() -> None:
    with pytest.raises(PlanError, match=r"module 0xC0DE .*memory"):
        plan(ADD_TOGGLE, on_=with_device(RELAY_ROW, conditionsMemSize=None))


# --- new flags ------------------------------------------------------------------


def test_a_new_flag_takes_a_free_slot_and_its_name_in_any_letters() -> None:
    made = plan(ADD_NIGHT, flags=[new_flag("Światło nocne")])
    (write,) = made.modules
    assert made.claimed_flags == ((RELAY, 0),)
    assert flag_name(write.after.descriptions, 0) == "Światło nocne"
    assert write.before.descriptions == RELAY_DESCRIPTIONS
    assert write.after.descriptions.startswith(RELAY_DESCRIPTIONS)
    trigger = decode_record(records(made)[3])
    assert (trigger.address, trigger.broadcast_type) == (RELAY, FLAG_STATES)
    assert trigger.terms[0].mask == 1


def test_a_flag_name_has_at_most_46_bytes() -> None:
    longest = "ł" * 23
    (write,) = plan(ADD_NIGHT, flags=[new_flag(longest)]).modules
    assert flag_name(write.after.descriptions, 0) == longest
    with pytest.raises(CompileError, match=r"flag 0: .*46 bytes"):
        plan(ADD_NIGHT, flags=[new_flag(longest + "a")])


def test_two_new_flags_of_one_module_take_two_slots() -> None:
    dusk = add(on({"flag": "dusk"}), toggle(OUTPUT_1))
    flags = [new_flag(), new_flag("Dusk", flag_id="dusk")]
    made = plan(ADD_NIGHT, dusk, flags=flags)
    (write,) = made.modules
    assert made.claimed_flags == ((RELAY, 0), (RELAY, 1))
    names = [flag_name(write.after.descriptions, slot) for slot in (0, 1)]
    assert names == ["Night", "Dusk"]


@pytest.mark.parametrize(
    "operation",
    [
        add(on(flag(0)), toggle(OUTPUT_1)),
        add(on(BUTTON_4), toggle(OUTPUT_1), link=linked(flag(0))),
        add(on(BUTTON_4), toggle(flag(0))),
        edit(ref(1), trigger=on(flag(0))),
        edit(ref(1), link=linked(flag(0))),
        edit(ref(1), action=toggle(flag(0))),
    ],
)
def test_a_new_flag_does_not_take_a_slot_that_the_change_names(operation: Json) -> None:
    for operations in ((ADD_NIGHT, operation), (operation, ADD_NIGHT)):
        made = plan(*operations, flags=[new_flag()])
        assert made.claimed_flags == ((RELAY, 1),)


@pytest.mark.parametrize("leaf", [BUTTON_1, OUTPUT_0, BLIND_FLAG_0])
def test_another_leaf_with_the_number_of_a_slot_does_not_take_it(leaf: str) -> None:
    operation = add(on(BUTTON_4), toggle(OUTPUT_1), link=linked(leaf))
    assert plan(ADD_NIGHT, operation, flags=[new_flag()]).claimed_flags == ((RELAY, 0),)


def test_a_module_that_gets_only_a_flag_keeps_its_rules() -> None:
    rule = heard(5, b"\x06", SEND_EVENT)
    blinds = with_device(BLIND_ROW, conditions=b64(container(rule)))
    made = plan(ADD_NIGHT, on_=blinds, flags=[new_flag(module=BLIND)])
    writes = {write.facts.factory_mac: write for write in made.modules}
    assert made.claimed_flags == ((BLIND, 0),)
    flagged = writes[BLIND]
    assert flagged.after == replace(
        flagged.before, descriptions=channel_name(FLAG_NAME, 0, "Night")
    )
    assert writes[RELAY].after.descriptions == RELAY_DESCRIPTIONS


def test_no_free_flag_is_refused() -> None:
    taken = b"".join(channel_name(FLAG_NAME, slot, "Taken") for slot in range(32))
    with pytest.raises(CompileError, match="flag 0: module 0xC0DE: no free flag"):
        plan(ADD_NIGHT, on_=snapshot(relay_descriptions=taken), flags=[new_flag()])


@pytest.mark.parametrize(
    "conditions",
    [encode_record(ALARM_RULE)[:1] + b"\x00\x01", b"\x03\x03\x00"],
    ids=["boundary stop", "undecodable record"],
)
def test_a_flag_on_a_module_with_unread_rules_is_refused(conditions: bytes) -> None:
    blinds = with_device(BLIND_ROW, conditions=b64(conditions))
    with pytest.raises(PlanError, match="flag 0: module 0xB11D cannot be written"):
        plan(ADD_NIGHT, on_=blinds, flags=[new_flag(module=BLIND)])


# --- names ----------------------------------------------------------------------


def test_a_new_rule_gets_a_name_row_in_any_letters() -> None:
    (row,) = plan(add(on(BUTTON_4), toggle(OUTPUT_3), "Łazienka, żółte")).names
    assert row == NameRow(None, stored_key(pressed(4, 3)), None, row.after)
    text = base64.b64decode(row.after).decode()
    assert text == f'{{"created":{NOW},"description":"Łazienka, żółte"}}'


def test_a_new_rule_without_a_description_gets_a_row_without_one() -> None:
    (row,) = plan(ADD_TOGGLE).names
    assert (row.id, row.before, value(row)) == (None, None, {"created": NOW})


def test_a_changed_rule_takes_its_name_to_a_new_row() -> None:
    made = plan(EDIT_1)
    (row,) = made.names
    assert row.key == stored_key(decode_record(records(made)[1]))
    assert (row.id, row.before) == (None, None)
    assert value(row) == {"created": NOW, "description": "Hallway by button"}


def test_a_changed_rule_without_a_name_stays_without_one() -> None:
    (row,) = plan(edit(ref(2), disabled=True)).names
    assert (row.id, value(row)) == (None, {"created": NOW})


def test_a_rename_alone_updates_the_row_in_place() -> None:
    made = plan(edit(ref(1), description="Korytarz górny"))
    (row,) = made.names
    assert (row.id, row.key) == (2, stored_key(RELAY_RULES[1]))
    assert row.before == DATA_ROWS[1]["value"]
    assert value(row) == {"created": CREATED, "description": "Korytarz górny"}
    (write,) = made.modules
    assert write.after == write.before


def test_a_rename_keeps_the_other_fields_of_the_value() -> None:
    old = data_row(9, stored_key(RELAY_RULES[1]), description="Old", created=5, x=[1])
    (row,) = plan(edit(ref(1), description="New"), on_=snapshot(data=[old])).names
    assert value(row) == {"description": "New", "created": 5, "x": [1]}


def test_a_description_of_null_removes_the_name() -> None:
    (row,) = plan(edit(ref(1), description=None)).names
    assert (row.id, value(row)) == (2, {"created": CREATED})
    (row,) = plan(edit(ref(1), disabled=True, description=None)).names
    assert (row.id, value(row)) == (None, {"created": NOW})


@pytest.mark.parametrize("stored", [None, "e30="])  # e30= is an empty object
def test_a_row_without_a_name_takes_one(stored: str | None) -> None:
    key = stored_key(RELAY_RULES[2])
    rows = [{"id": 8, "key": key, "type": None, "value": stored}]
    (row,) = plan(edit(ref(2), description="Dark"), on_=snapshot(data=rows)).names
    assert (row.id, row.before) == (8, stored)
    assert value(row)["description"] == "Dark"


def test_the_later_of_two_rows_with_one_key_counts() -> None:
    key = stored_key(RELAY_RULES[1])
    rows = [data_row(4, key, description="Early"), data_row(5, key, description="Late")]
    (row,) = plan(edit(ref(1), description="Third"), on_=snapshot(data=rows)).names
    assert (row.id, row.before) == (5, rows[1]["value"])


def _row_of_the_new_rule(**stored: object) -> LogicSnapshot:
    return snapshot(data=[data_row(6, stored_key(pressed(4, 3)), **stored)])


def test_a_new_rule_reuses_the_row_that_has_its_key() -> None:
    held = _row_of_the_new_rule(created=5, description="Gone rule")
    (row,) = plan(add(on(BUTTON_4), toggle(OUTPUT_3), "Porch"), on_=held).names
    assert (row.id, value(row)) == (6, {"created": 5, "description": "Porch"})


def test_a_row_that_already_says_what_a_new_rule_needs_is_not_written() -> None:
    held = _row_of_the_new_rule(created=5, description="Porch")
    assert plan(add(on(BUTTON_4), toggle(OUTPUT_3), "Porch"), on_=held).names == ()
    # A rule that asks for no name does not take the name of an equal rule.
    assert plan(ADD_TOGGLE, on_=held).names == ()


def _on_both_modules(first: str | None, second: str | None) -> list[Json]:
    """Rules that are equal but for the module that sends the event."""
    return [
        add(on(BUTTON_4), send(9, module), name)
        for module, name in ((RELAY, first), (BLIND, second))
    ]


def test_equal_rules_on_two_modules_share_one_row() -> None:
    (row,) = plan(*_on_both_modules("Bell", "Bell")).names
    assert value(row)["description"] == "Bell"
    for names in (("Bell", None), (None, "Bell")):
        (row,) = plan(*_on_both_modules(*names)).names
        assert value(row)["description"] == "Bell"


def test_equal_rules_on_two_modules_do_not_take_two_names() -> None:
    with pytest.raises(PlanError, match=r"operation 1: .*equal rule"):
        plan(*_on_both_modules("Bell", "Chime"))


def test_a_name_that_a_rule_already_has_is_asked_for_too() -> None:
    """The rules are equal, and the first edit changes a group and no name."""
    rule = pressed(5, event=9, group=7)
    rows = [
        data_row(1, stored_key(rule, b""), created=CREATED, description="Bell"),
        *(data_row(n, f"conditionGroup_{n}", description="Floor") for n in (7, 8)),
    ]
    taken = with_device(
        BLIND_ROW, relay(rule, data=rows), conditions=b64(container(rule))
    )
    keeps = edit(ref(0), description="Bell", group=8)
    renames = edit(ref(0, BLIND), description="Chime")
    for operations in ((keeps, renames), (renames, keeps)):
        with pytest.raises(PlanError, match=r"operation 1: .*equal rule"):
            plan(*operations, on_=taken)
    # An edit that names no description asks for none.
    (row,) = plan(edit(ref(0), group=8), renames, on_=taken).names
    assert (row.id, value(row)["description"]) == (1, "Chime")


# --- a change that changes nothing ----------------------------------------------


@pytest.mark.parametrize(
    "parts",
    [
        {"disabled": False},
        {"action": toggle(OUTPUT_1), "trigger": on("leaf_0_beef_257_1_1")},
        {"description": "Hallway by button"},
        {"description": "Hallway by button", "middle": None},
    ],
)
def test_an_edit_to_the_present_rule_is_refused(parts: Json) -> None:
    with pytest.raises(PlanError, match=r"operation 1: .*already as asked"):
        plan(ADD_TOGGLE, edit(ref(1), **parts))


def test_a_target_that_is_given_twice_is_refused_also_for_the_present_action() -> None:
    for targets in ((OUTPUT_1, OUTPUT_1), (OUTPUT_3, OUTPUT_3)):
        for parts in ({}, {"disabled": True}):
            with pytest.raises(
                CompileError, match=r"operation 0: action\.targets .* twi"
            ):
                plan(edit(ref(1), action=toggle(*targets), **parts))


def test_no_name_is_the_name_that_an_unnamed_rule_has() -> None:
    for empty in (None, ""):
        with pytest.raises(PlanError, match="already as asked"):
            plan(edit(ref(2), description=empty))


# --- the modules that are refused -----------------------------------------------


@pytest.mark.parametrize("name", ["0xC0DE#3", "0xABCD#0"])
def test_a_rule_that_does_not_exist_is_refused(name: str) -> None:
    for operation in (delete(name), edit(name, disabled=True)):
        with pytest.raises(PlanError, match=f"operation 0: .*{name.split('#')[0]}"):
            plan(operation)


def test_an_undecodable_record_is_refused() -> None:
    taken = snapshot(relay_conditions=RELAY_CONDITIONS + b"\x03\x03\x00")
    with pytest.raises(PlanError, match=r"module 0xC0DE .*rule 0xC0DE#3: no action"):
        plan(DELETE_0, on_=taken)


def test_a_container_that_stops_at_a_boundary_is_refused() -> None:
    taken = snapshot(relay_conditions=RELAY_CONDITIONS + b"\x09\x00")
    with pytest.raises(PlanError, match=r"module 0xC0DE .*stops at an invalid record"):
        plan(DELETE_0, on_=taken)


def test_protocol_25_is_refused() -> None:
    with pytest.raises(PlanError, match=r"module 0xC0DE .*protocol 25"):
        plan(DELETE_0, on_=with_device(RELAY_ROW, protocol=25))


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"conditions": "?"}, "conditions field is not base64"),
        ({"linkedConditions": "?"}, "linkedConditions field is not base64"),
        ({"descriptions": "?"}, "descriptions field is not base64"),
        ({"actionTab": "?"}, "'actionTab' is not base64"),
    ],
)
def test_a_module_with_an_unreadable_field_is_refused(
    fields: Json, reason: str
) -> None:
    with pytest.raises(PlanError, match=f"module 0xC0DE cannot be written: .*{reason}"):
        plan(DELETE_0, on_=with_device(RELAY_ROW, **fields))


def test_a_module_that_shares_its_user_mac_is_refused() -> None:
    taken = with_device(LIGHTS_ROW, macUser=RELAY)
    with pytest.raises(PlanError, match=r"module 0xC0DE .*user mac 0xC0DE"):
        plan(DELETE_0, on_=taken)


def test_a_module_that_two_device_entries_claim_is_refused() -> None:
    taken = with_device(LIGHTS_ROW, macProd=RELAY)
    for operation in (DELETE_0, ADD_TOGGLE):
        with pytest.raises(PlanError, match=r"module 0xC0DE .*factory mac"):
            plan(operation, on_=taken)


def test_a_module_whose_link_table_is_not_sound_is_refused() -> None:
    dangling = relay(*RELAY_RULES, pressed(5, links=bytes([1])))
    with pytest.raises(PlanError, match=r"module 0xC0DE .*names link entry 1"):
        plan(ADD_TOGGLE, on_=dangling)
    unknown = snapshot(relay_links=RELAY_LINKS + link_entry(0xABCD, FLAG_STATES, 2, 0))
    with pytest.raises(PlanError, match=r"module 0xC0DE .*link entry 1 names no"):
        plan(ADD_TOGGLE, on_=unknown)


# --- a rule that names a mac of two modules -------------------------------------


@pytest.mark.parametrize("other", [SENSOR_ROW, LIGHTS_ROW])
def test_a_leaf_on_a_shared_mac_is_refused(other: int) -> None:
    taken = with_device(other, macUser=PANEL)
    for operation in (
        add(on(BUTTON_4), toggle(OUTPUT_3)),
        add(on(FLAG_5), toggle(OUTPUT_3), link=linked(BUTTON_4)),
        edit(ref(1), trigger=on(BUTTON_4)),
        # The stored trigger, which stays, names the panel.
        edit(ref(1), action=toggle(OUTPUT_3)),
    ):
        with pytest.raises(PlanError, match=r"operation 0: .*user mac 0xBEEF"):
            plan(operation, on_=taken)
    # The rule no longer names the panel, or is gone.
    assert plan(edit(ref(1), trigger=on(FLAG_5)), DELETE_0, on_=taken)


def test_a_stored_link_on_a_shared_mac_is_refused() -> None:
    links = link_entry(SENSOR, 41, 4, 0)
    rule = pressed(3, 2, links=bytes([0]))
    taken = with_device(SERVER_ROW, relay(rule, relay_links=links), macUser=SENSOR)
    with pytest.raises(PlanError, match=r"operation 0: .*user mac 0xFACE"):
        plan(edit(ref(0), disabled=True), on_=taken)
    assert plan(edit(ref(0), link=None), on_=taken)


# --- events ---------------------------------------------------------------------


def test_event_254_is_refused() -> None:
    for operation in (
        add(on(BUTTON_4), send(254)),
        edit(ref(1), action=send(254)),
    ):
        with pytest.raises(PlanError, match=r"operation 0: .*event 254"):
            plan(operation)


def test_a_number_from_60000_needs_an_event_integration() -> None:
    assert plan(add(on(BUTTON_4), send(59999)))
    operation = add(on(BUTTON_4), send(60000))
    assert plan(operation, on_=snapshot(integrations=[integration(1, 60000)]))
    on_flag = integration(1, 60000, wymuszenie="zbocze_narastajace")
    for rows in ((), (integration(1, 60001),), (on_flag,)):
        with pytest.raises(PlanError, match=r"operation 0: .*event 60000"):
            plan(operation, on_=snapshot(integrations=rows))
    # A disabled rule fires nothing yet, and it needs the integration too.
    with pytest.raises(PlanError, match=r"operation 0: .*event 60000"):
        plan(
            add(on(BUTTON_4), send(60000), disabled=True),
            on_=snapshot(integrations=[on_flag]),
        )


@pytest.mark.parametrize("number", [254, 60001])
def test_a_stored_rule_that_sends_a_refused_event_can_stop_or_change_its_action(
    number: int,
) -> None:
    """The stored rule sends event 254, or one that has no integration."""
    runs = relay(pressed(3, event=number, group=7))
    for parts in (
        {"trigger": on(BUTTON_4)},
        {"middle": {"function": "belowTime", "time_s": 1.0}},
        {"link": linked(FLAG_5)},
        {"group": None, "trigger": on(BUTTON_4)},
    ):
        with pytest.raises(PlanError, match=f"operation 0: .*event {number}"):
            plan(edit(ref(0), **parts), on_=runs)
        assert plan(edit(ref(0), **parts, disabled=True), on_=runs)
    stopped = relay(pressed(3, event=number, disabled=True))
    with pytest.raises(PlanError, match=f"operation 0: .*event {number}"):
        plan(edit(ref(0), disabled=False), on_=stopped)
    for parts in (
        {"description": "Bell"},
        {"group": None},
        {"disabled": True},
        {"action": toggle(OUTPUT_3)},
    ):
        assert plan(edit(ref(0), **parts), on_=runs)
    assert plan(delete(ref(0)), on_=runs)


def test_a_number_above_65535_is_refused() -> None:
    for rows in ((), (integration(1, 65536),)):
        with pytest.raises(CompileError, match=r"operation 0: action\.event 65536"):
            plan(add(on(BUTTON_4), send(65536)), on_=snapshot(integrations=rows))


# --- groups ---------------------------------------------------------------------


def test_a_rule_joins_a_group_that_a_row_or_a_rule_names() -> None:
    nested = 9 | 1 << 10
    taken = relay(*RELAY_RULES, pressed(5, group=nested))
    for group in (7, nested):
        rule = add(on(BUTTON_4), toggle(OUTPUT_3), group=group)
        assert decode_record(records(plan(rule, on_=taken))[4]).id == group
    # Group 9 is known only as the parent of the nested one.
    with pytest.raises(CompileError, match="operation 0: group 9"):
        plan(add(on(BUTTON_4), toggle(OUTPUT_3), group=9), on_=taken)


# --- the alarm ------------------------------------------------------------------

ALARM_REF = ref(0, ALARM)


@pytest.mark.parametrize(
    "operation",
    [
        edit(ALARM_REF, trigger=on(BUTTON_4)),
        edit(ALARM_REF, disabled=True),
        edit(ALARM_REF, description="Arm"),
        delete(ALARM_REF),
    ],
)
def test_a_protected_rule_is_not_touched(operation: Json) -> None:
    with pytest.raises(PlanError, match=f"operation 0: .*{ALARM_REF} .*protected"):
        plan(operation)


def test_a_rule_with_a_path_to_the_alarm_is_refused() -> None:
    with pytest.raises(PlanError, match=f"operation 0: .*operation 0 -> {ALARM_REF}$"):
        plan(add(on(BUTTON_4), send(77)))
    with pytest.raises(PlanError, match=f"operation 0: .*0xC0DE#1 -> {ALARM_REF}$"):
        plan(edit(ref(1), action=send(77)))
    # A disabled rule counts, because one bit enables it.
    with pytest.raises(PlanError, match=ALARM_REF):
        plan(add(on(BUTTON_4), send(77), disabled=True))


@pytest.mark.parametrize(
    "operation",
    [
        delete(ref(3)),
        edit(ref(3), disabled=True),
        edit(ref(3), description="Arm"),
        edit(ref(3), action=toggle(OUTPUT_3)),
    ],
)
def test_a_stored_rule_with_a_path_to_the_alarm_is_not_touched(operation: Json) -> None:
    for disabled in (False, True):
        arms = pressed(5, event=77, disabled=disabled)
        with pytest.raises(
            PlanError,
            match=f"operation 0: rule 0xC0DE#3 .*0xC0DE#3 -> {ALARM_REF}.*in Designer",
        ):
            plan(operation, on_=relay(*RELAY_RULES, arms))


@pytest.mark.parametrize(
    "operation",
    [delete(ref(0, BLIND)), edit(ref(0, BLIND), trigger=on(BUTTON_3))],
)
def test_a_path_that_lasts_between_two_writes_only_is_refused(operation: Json) -> None:
    """The rule on the second module turns event 9 into the alarm's event."""
    forwards = heard(9, b"\x4d", SEND_EVENT)
    taken = with_device(BLIND_ROW, conditions=b64(container(forwards)))
    sends = add(on(BUTTON_4), send(9))
    for operations in ((sends, operation), (operation, sends)):
        with pytest.raises(PlanError, match=f"rule 0xB11D#0 .*{ALARM_REF}"):
            plan(*operations, on_=taken)


def test_two_new_rules_and_a_new_flag_do_not_reach_the_alarm_together() -> None:
    sets = add(on(BUTTON_4), {**toggle(), "targets": [NIGHT]})
    arms = add(on(NIGHT), send(77))
    with pytest.raises(
        PlanError, match=f"operation 0: .*operation 0 -> operation 1 -> {ALARM_REF}$"
    ):
        plan(sets, arms, flags=[new_flag()])


@pytest.mark.parametrize("module", [RELAY, BLIND])
def test_a_new_flag_does_not_send_the_message_that_a_linked_rule_waits_for(
    module: int,
) -> None:
    """The rule on the other module waits with another flag of the same module."""
    other, user = (BLIND, RELAY) if module == RELAY else (RELAY, BLIND_USER)
    waiting = replace(
        pressed(6, event=77, links=bytes([0]), source=user), broadcast_type=FLAG_STATES
    )
    row = BLIND_ROW if other == BLIND else RELAY_ROW
    taken = with_device(
        row,
        relay(),
        conditions=b64(container(waiting)),
        linkedConditions=b64(link_entry(PANEL, IN_OUT_STATES, 2, 1)),
    )
    sets = add(on(BUTTON_4), {**toggle(), "targets": [NIGHT]})
    with pytest.raises(
        PlanError, match=f"operation 0 -> {ref(0, other)} -> {ALARM_REF}$"
    ):
        plan(sets, on_=taken, flags=[new_flag(module=module)])


def test_the_path_names_the_rules_as_the_change_file_does() -> None:
    """Rule 1 becomes rule 0 once the first one is deleted."""
    stored = relay(RELAY_RULES[0], heard(9, b"\x4d", SEND_EVENT))
    operations = (DELETE_0, add(on(BUTTON_4), send(9)))
    with pytest.raises(
        PlanError, match=f"operation 1: .*operation 1 -> 0xC0DE#1 -> {ALARM_REF}$"
    ):
        plan(*operations, on_=stored)


def test_a_path_through_a_door_lock_integration_is_refused() -> None:
    taken = snapshot(integrations=[integration(3, 60001, akcja="tedee_unlock")])
    with pytest.raises(PlanError, match=r"operation 0: .*integration:3"):
        plan(add(on(BUTTON_4), send(60001)), on_=taken)


def _unread(row: int, **fields: Any) -> LogicSnapshot:
    taken = with_device(row, **fields)
    assert decode(taken, CATALOGUE, library="test").document["unsupported"]
    return taken


UNREAD_RULES = [
    {"protocol": 25},
    {"conditions": b64(b"\x03\x03\x00")},
    {"conditions": b64(b"\x09\x00")},
]


@pytest.mark.parametrize("fields", UNREAD_RULES)
def test_unread_rules_on_a_module_with_an_alarm_function_refuse_a_plan(
    fields: Json,
) -> None:
    with pytest.raises(PlanError, match=r"module 0xA1A1 .*alarm function"):
        plan(ADD_TOGGLE, on_=_unread(ALARM_ROW, **fields))


@pytest.mark.parametrize("fields", UNREAD_RULES)
def test_unread_rules_on_another_module_do_not_refuse_a_plan(fields: Json) -> None:
    assert plan(ADD_TOGGLE, on_=_unread(SENSOR_ROW, **fields))


def test_an_alarm_module_that_the_graph_does_not_list_refuses_a_plan() -> None:
    for fields in ({"macProd": None}, {"macProd": PANEL}):
        with pytest.raises(PlanError, match=r"device entry 4 .*alarm function"):
            plan(ADD_TOGGLE, on_=_unread(ALARM_ROW, **fields))
        assert plan(ADD_TOGGLE, on_=_unread(SENSOR_ROW, **fields))


def test_an_alarm_action_of_the_module_itself_is_an_alarm_function() -> None:
    jablotron = b64(bytes([4]))
    for fields in UNREAD_RULES:
        with pytest.raises(PlanError, match=r"module 0xFACE .*alarm function"):
            plan(ADD_TOGGLE, on_=_unread(SENSOR_ROW, **fields, actionTab=jablotron))


def test_unread_rules_and_unread_functions_refuse_a_plan() -> None:
    taken = _unread(SENSOR_ROW, protocol=25, supportedFunctions="?")
    with pytest.raises(PlanError, match=r"module 0xFACE .*alarm function"):
        plan(ADD_TOGGLE, on_=taken)


def test_an_alarm_module_with_an_unread_field_but_read_rules_is_no_obstacle() -> None:
    assert plan(ADD_TOGGLE, on_=_unread(ALARM_ROW, descriptions="?"))


def test_a_key_lock_is_not_an_alarm_function() -> None:
    lock = ActionId("KEY_LOCK_50", 0x50, IN_BIN, "KeyLock")
    catalogue = replace(CATALOGUE, action_ids={**CATALOGUE.action_ids, 9: lock})
    taken = _unread(PANEL_ROW, conditions=b64(b"\x09\x00"))
    assert plan(ADD_TOGGLE, on_=taken, catalogue=catalogue)
    alarm = replace(lock, action_type="Satel")
    catalogue = replace(CATALOGUE, action_ids={**CATALOGUE.action_ids, 9: alarm})
    with pytest.raises(PlanError, match=r"module 0xBEEF .*alarm function"):
        plan(ADD_TOGGLE, on_=taken, catalogue=catalogue)


# --- the rules that a save starts -----------------------------------------------

# Rules of the relay that wait on a state and lead to event 77, which arms.
ON_RELEASE = pressed(5, event=77, released=True)
ARMS_AT_A_SAVE = {
    "a released button": (ON_RELEASE,),
    "a pressed button": (pressed(5, event=77),),
    "a flag": (sends_on_flag(5, 77),),
    "an event between": (pressed(5, event=9), heard(9, b"\x4d", SEND_EVENT)),
    "a flag between": (sets_flag(4, 5), sends_on_flag(5, 77)),
}


@pytest.mark.parametrize("stored", ARMS_AT_A_SAVE.values(), ids=ARMS_AT_A_SAVE)
@pytest.mark.parametrize(
    "operation",
    [
        ADD_TOGGLE,
        add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(FLAG_5)),
        EDIT_1,
        edit(ref(1), disabled=True),
        edit(ref(1), group=7),
        DELETE_0,
        # The last rule but the ones that arm.
        delete(ref(2)),
    ],
)
def test_a_module_with_a_rule_that_can_arm_at_a_save_is_not_written(
    operation: Json, stored: Sequence[ConditionRecord]
) -> None:
    with pytest.raises(PlanError, match="module 0xC0DE: a save starts all of its"):
        plan(operation, on_=relay(*RELAY_RULES, *stored))


def test_the_refusal_of_a_save_names_the_rule_and_its_way() -> None:
    stored = relay(*RELAY_RULES, *ARMS_AT_A_SAVE["an event between"])
    with pytest.raises(PlanError) as refused:
        plan(DELETE_0, on_=stored)
    assert str(refused.value) == (
        "module 0xC0DE: a save starts all of its rules, and rule 0xC0DE#3 can start "
        "something that drives an alarm or a lock, or that cannot be followed: "
        "0xC0DE#3 -> 0xC0DE#4 -> 0xA1A1#0. Change this module in Designer"
    )


def test_an_integration_that_does_not_decode_stops_the_save_of_a_state_rule() -> None:
    taken = relay(
        *RELAY_RULES, sets_flag(4, 5), integrations=[integration(1, 9, wartosc="?")]
    )
    (entry,) = decode(taken, CATALOGUE, library="").document["unsupported"]
    assert entry["reason"].startswith("integration row 0: ")
    with pytest.raises(PlanError, match=r": 0xC0DE#3 -> unsupported:0\. Change this"):
        plan(DELETE_0, on_=taken)


@pytest.mark.parametrize("parts", [{"disabled": False}, {"disabled": True}])
def test_a_plan_does_not_switch_a_rule_that_can_arm(parts: Json) -> None:
    arms = pressed(5, event=77, disabled=not parts["disabled"])
    with pytest.raises(PlanError, match=r"operation 0: rule 0xC0DE#3 is protected"):
        plan(edit(ref(3), **parts), on_=relay(*RELAY_RULES, arms))


def test_a_rule_that_a_save_does_not_start_is_no_obstacle() -> None:
    for quiet in (heard(9, b"\x4d", SEND_EVENT), pressed(5, event=77, disabled=True)):
        for operation in (ADD_TOGGLE, EDIT_1, DELETE_0):
            assert plan(operation, on_=relay(*RELAY_RULES, quiet))


@pytest.mark.parametrize("operation", [ADD_TOGGLE, EDIT_1, DELETE_0])
@pytest.mark.parametrize("operator", [0, NOT_EQUAL], ids=["one event", "other events"])
@pytest.mark.parametrize("function", MIDDLE_TAIL)
def test_an_event_rule_is_an_obstacle_only_when_a_save_can_run_it(
    function: int, operator: int, operation: Json
) -> None:
    arms = with_middle(heard(9, b"\x4d", SEND_EVENT, operator=operator), function)
    taken = relay(*RELAY_RULES, arms)
    waits = {EVENT_ONLY}
    if operator != NOT_EQUAL:
        # The simple one, aboveTime, counter, belowTime and aboveTimeLong.
        waits |= {0, 1, 2, 5, 8}
    if function in waits:
        assert plan(operation, on_=taken)
        return
    with pytest.raises(PlanError, match=r"a save starts all .* 0xC0DE#3 can start"):
        plan(operation, on_=taken)


def test_names_alone_reach_a_module_whose_rules_a_save_must_not_start() -> None:
    assert plan(edit(ref(1), description="Up"), on_=relay(*RELAY_RULES, ON_RELEASE))
    # The blinds get a name for their flag, and the relay gets the rule.
    blinds = with_device(BLIND_ROW, conditions=b64(container(ON_RELEASE)))
    made = plan(ADD_NIGHT, on_=blinds, flags=[new_flag(module=BLIND)])
    written = [write.facts.factory_mac for write in made.modules if write.starts_rules]
    assert (len(made.modules), written) == (2, [RELAY])


@pytest.mark.parametrize("position", [RELAY_ROW, BLIND_ROW])
def test_each_module_of_a_plan_must_be_safe_to_save(position: int) -> None:
    taken = with_device(position, conditions=b64(container(ON_RELEASE)))
    mac = taken.device_list["devices"][position]["macProd"]
    first, second = ADD_TOGGLE, add(on(BUTTON_4), send(9, BLIND))
    for operations in ((first, second), (second, first)):
        with pytest.raises(PlanError, match=f"module 0x{mac:X}: a save starts all"):
            plan(*operations, on_=taken)
    # A module that the plan does not write is not saved.
    assert plan(second if position == RELAY_ROW else first, on_=taken)


# --- new faults -----------------------------------------------------------------


def test_a_new_error_is_refused() -> None:
    taken = relay(heard(5))
    with pytest.raises(PlanError, match=r"0xC0DE#0: .*fires the event"):
        plan(edit(ref(0), action=send(5)), on_=taken)


def test_an_error_that_was_there_before_is_not_refused() -> None:
    loops = heard(5, b"\x05", SEND_EVENT), heard(6, b"\x06", SEND_EVENT)
    taken = relay(RELAY_RULES[0], *loops)
    assert plan(ADD_TOGGLE, on_=taken)
    assert plan(DELETE_0, on_=taken)
    # The one finding about both rules loses the first of them.
    assert plan(delete(ref(1)), on_=taken)
    assert plan(edit(ref(1), action=toggle(OUTPUT_3)), DELETE_0, on_=taken)


def test_a_new_duplicate_is_refused() -> None:
    same = add(on(BUTTON_1), toggle(OUTPUT_0))
    with pytest.raises(PlanError, match=r"operation 0 and 0xC0DE#0: .*equal"):
        plan(same)
    with pytest.raises(PlanError, match=r"0xC0DE#1 and 0xC0DE#0: .*equal"):
        plan(edit(ref(1), trigger=on(BUTTON_1), action=toggle(OUTPUT_0)))
    # The new rule replaces the stored one.
    assert plan(DELETE_0, same)


def test_duplicates_that_were_there_before_are_not_refused() -> None:
    triple = relay(*(RELAY_RULES[0],) * 3)
    assert plan(ADD_TOGGLE, on_=triple)
    for ordinal in range(3):
        assert plan(delete(ref(ordinal)), on_=triple)


def test_a_rule_that_keeps_an_unresolved_leaf_is_refused() -> None:
    taken = relay(pressed(4, source=0xABCD), pressed(4, 1))
    with pytest.raises(PlanError, match=r"operation 0: .*0xABCD"):
        plan(edit(ref(0), disabled=True), on_=taken)
    assert plan(edit(ref(0), trigger=on(BUTTON_3)), on_=taken)
    assert plan(edit(ref(1), disabled=True), on_=taken)


def test_a_new_rule_on_a_leaf_that_does_not_exist_is_refused() -> None:
    with pytest.raises(CompileError, match="operation 0: leaf_0_beef_257_1_40"):
        plan(add(on("leaf_0_beef_257_1_40"), toggle(OUTPUT_3)))
    with pytest.raises(CompileError, match=r"operation 0: action\.targets"):
        plan(add(on(BUTTON_4), toggle(output(8))))


# --- a plan made again ----------------------------------------------------------

TV_SCENE = scene(4, "set/64/turnOn")
# This plan writes the relay only. Neither the integration nor the scene of the
# installation has a part in it.
PLANNED = (EDIT_1, ADD_TOGGLE)


def _installation(**parts: Any) -> LogicSnapshot:
    given: Json = {
        "integrations": [integration(1, 60001)],
        "scenes": [TV_SCENE],
        **parts,
    }
    return snapshot(**given)


def test_a_plan_made_again_is_equal() -> None:
    made = plan(*PLANNED, on_=_installation())
    assert rebuild(made, _installation(), CATALOGUE) == made
    # A live capture has another time, other counters and no bundle.
    live = with_device(PANEL_ROW, _installation(), uptime=7, errCntr=1)
    live = replace(
        live,
        captured_at=live.captured_at + timedelta(days=1),
        library="later",
        bundle=None,
    )
    assert rebuild(made, live, CATALOGUE) == made


def _device_change(row: int, **fields: object) -> Callable[[], LogicSnapshot]:
    return lambda: with_device(row, _installation(), **fields)


def _part_change(**parts: Any) -> Callable[[], LogicSnapshot]:
    return lambda: _installation(**parts)


def _with_button_4_renamed() -> LogicSnapshot:
    names = [f"Button {number}" for number in range(1, 10)]
    names[3] = "Bell"
    frames = (channel_name(INPUT_NAME, io, name) for io, name in enumerate(names))
    return with_device(PANEL_ROW, _installation(), descriptions=b64(b"".join(frames)))


def _renamed(position: int) -> Sequence[Mapping[str, object]]:
    rows = list(DATA_ROWS)
    row = rows[position]
    rows[position] = data_row(1, str(row["key"]), created=CREATED, description="New")
    return rows


@pytest.mark.parametrize(
    "live",
    [
        _part_change(relay_conditions=container(*RELAY_RULES, pressed(5))),
        _part_change(relay_links=RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5)),
        _part_change(relay_descriptions=b""),
        _device_change(BLIND_ROW, conditions=b64(container(heard(9)))),
        _device_change(PANEL_ROW, supportedFunctions=b64(bytes([IN_BIN, 10]))),
        _device_change(RELAY_ROW, soft=11704),
        _with_button_4_renamed,
        _part_change(integrations=[integration(1, 60001, value1="Gate bell")]),
        _part_change(integrations=[]),
        _part_change(scenes=[scene(4, "set/64/turnOff")]),
        _part_change(objects=[replace(OBJECTS[0], name="Lamp"), OBJECTS[1]]),
        _part_change(objects=[*OBJECTS, SnapshotObject(9, "New", "lamp", OUTPUT_3)]),
        _part_change(data=_renamed(0)),
        _part_change(data=_renamed(1)),
    ],
    ids=[
        "a rule of the written module",
        "its link table",
        "its channel names",
        "a rule of another module",
        "a capability",
        "a software version",
        "the channel name of a button that only the new rule names",
        "an integration",
        "no integration",
        "a scene",
        "an object name",
        "an object on a used leaf",
        "the name of another rule",
        "the name of the edited rule",
    ],
)
def test_a_plan_made_on_changed_logic_has_another_id(
    live: Callable[[], LogicSnapshot],
) -> None:
    made = plan(*PLANNED, on_=_installation())
    assert rebuild(made, live(), CATALOGUE).id != made.id


def test_a_new_alarm_listener_elsewhere_stops_a_plan() -> None:
    made = plan(ADD_TOGGLE)
    listener = build_record(
        trigger=RELAY,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 5, 8, 8),),
        destination=0x70,
        action_function=0,
        action_data=bytes([11, 1, 0]),
    )
    live = with_device(ALARM_ROW, conditions=b64(container(ALARM_RULE, listener)))
    with pytest.raises(PlanError, match=r"operation 0: .*0xA1A1#1"):
        rebuild(made, live, CATALOGUE)


def test_a_claimed_slot_that_was_taken_gives_another_plan() -> None:
    made = plan(ADD_NIGHT, flags=[new_flag()])
    live = snapshot(relay_params=bytes([0, 0, 0, 1]) + bytes(28))
    again = rebuild(made, live, CATALOGUE)
    assert again.claimed_flags == ((RELAY, 1),)
    assert again.id != made.id


def test_a_plan_is_made_again_with_its_own_catalogue_only() -> None:
    made = plan(ADD_TOGGLE)
    with pytest.raises(PlanError, match="another web bundle"):
        rebuild(made, snapshot(), replace(CATALOGUE, bundle_sha256="0" * 64))


def test_a_plan_of_another_origin_is_not_made_again() -> None:
    made = replace(plan(ADD_TOGGLE), origin='{"schema": "other/1"}')
    with pytest.raises(PlanError, match="'other/1'"):
        rebuild(made, snapshot(), CATALOGUE)


# --- where a plan can be applied ------------------------------------------------


def test_a_relay_plan_is_writable() -> None:
    assert plan(ADD_TOGGLE).writable is None


def test_another_kind_of_module_is_named() -> None:
    dim = {
        "type": "u8",
        "function": "TIME",
        "sub_function": "TOGGLE",
        "targets": [{"leaf": "leaf_0_d1ce_20_0_0"}],
        "params": {
            "value": 255,
            "value_final": 0,
            "delay_s": 0,
            "speed_up": 255,
            "speed_down": 255,
            "duration_s": 0.5,
        },
    }
    reason = plan(ADD_TOGGLE, add(on(BUTTON_4), dim)).writable
    assert reason is not None
    assert reason.startswith("module 0xD1CE is of type 12 with protocol 23")
    older = plan(ADD_TOGGLE, on_=with_device(RELAY_ROW, protocol=22)).writable
    assert older is not None
    assert "type 4 with protocol 22" in older


# --- the plan file --------------------------------------------------------------


def _full_plan() -> Plan:
    """A plan that fills every field."""
    rule = add(on(NIGHT), toggle(OUTPUT_3), "Łazienka", link=linked(MOTION))
    return plan(EDIT_1, rule, flags=[new_flag("Światło")])


def test_a_plan_reads_back_from_its_text() -> None:
    for made in (_full_plan(), replace(_full_plan(), preview='Lampa "ż" -> on\n')):
        text = dump_plan(made)
        assert load_plan(text) == made
        assert json.loads(text)["id"] == made.id
        assert len(made.id) == 8


def test_the_id_covers_every_field() -> None:
    made = _full_plan()
    (write,) = made.modules
    longer = replace(write, after=replace(write.after, links=b""))
    others = [
        replace(made, **{name: changed})
        for name, changed in {
            "origin": made.origin + " ",
            "bundle": replace(made.bundle, asset="index-other.js"),
            "now_ms": NOW + 1,
            "modules": (longer,),
            "names": made.names[:1],
            "claimed_flags": ((RELAY, 2),),
            "preview": "Module",
            "logic_sha256": "0" * 64,
        }.items()
    ]
    assert len({made.id, *(other.id for other in others)}) == 9


def test_one_changed_character_is_refused() -> None:
    # The escape in the origin loses its backslash to one of the changes.
    origin = change(ADD_TOGGLE).replace('"add"', '"\\u0061dd"')
    text = dump_plan(make_plan(snapshot(), CATALOGUE, origin, now_ms=NOW))
    for index, old in enumerate(text):
        for new in {" ", chr(ord(old) ^ 1)} - {old}:
            with pytest.raises(PlanError):
                load_plan(text[:index] + new + text[index + 1 :])


def test_a_change_that_breaks_a_surrogate_pair_is_refused() -> None:
    origin = change(add(on(BUTTON_4), toggle(OUTPUT_3), "\N{BUG}"))
    assert "\\ud83d" in origin
    text = dump_plan(make_plan(snapshot(), CATALOGUE, origin, now_ms=NOW))
    assert "\\\\ud83d" in text
    with pytest.raises(PlanError):
        load_plan(text.replace("\\\\ud83d", "n\\ud83d", 1))


def test_a_plan_with_a_deep_field_is_refused() -> None:
    document = json.loads(dump_plan(plan(ADD_TOGGLE)))
    text = json.dumps({**document, "preview": 0})
    with pytest.raises(PlanError):
        load_plan(text.replace('"preview": 0', f'"preview": {"[" * 3000 + "]" * 3000}'))


@pytest.mark.parametrize(
    "text", ["", "[]", "{}", '{"schema": "ampio-logic-plan/2"}', "[" * 100_000]
)
def test_text_that_is_not_a_plan_is_refused(text: str) -> None:
    with pytest.raises(PlanError):
        load_plan(text)


# --- a rule that Designer damages -----------------------------------------------


@pytest.mark.parametrize(
    "operation", [delete(ref(0)), edit(ref(0), link=None), ADD_TOGGLE]
)
@pytest.mark.parametrize(
    "rule",
    [DAMAGED, replace(DAMAGED, extra_count=0, extra_types=b"")],
    ids=["one extra type", "a count of 0"],
)
def test_a_module_that_keeps_a_rule_that_designer_damages_is_refused(
    operation: Json, rule: ConditionRecord
) -> None:
    with pytest.raises(PlanError) as refused:
        plan(operation, on_=damaged_relay(rule))
    assert str(refused.value) == (
        "module 0xC0DE: 0xC0DE#1: the rule has links and a count of extra "
        "broadcast types, and Designer would damage it on its next save of the "
        "module. Make this change in Designer"
    )


def test_the_rule_that_designer_damages_can_be_deleted() -> None:
    made = plan(delete(ref(1)), on_=damaged_relay())
    assert records(made) == (encode_record(pressed(1, links=bytes([0]))),)


def test_a_flag_name_is_written_beside_a_rule_that_designer_damages() -> None:
    reads = add(on(BUTTON_4), send(9, BLIND), link={"op": "and", "members": [NIGHT]})
    made = plan(reads, on_=damaged_relay(), flags=[new_flag()])
    (write,) = (w for w in made.modules if w.facts.factory_mac == RELAY)
    assert write.after.descriptions != write.before.descriptions


# --- links that Designer shows as one leaf --------------------------------------

# Two inputs of the alarm module. Designer adds no io offset to an entry, so it
# shows the first one as the second one.
ZONE_INPUT_48, ZONE_INPUT_0, ZONE_INPUT_1 = (
    leaf_key(0, ALARM, JABLOTRON, ZONE_INPUT, io) for io in (48, 0, 1)
)
OFFSET_LINK = link_entry(ALARM, ZONE_INPUT_STATES_48, 2, 0)


def test_a_new_link_that_designer_shows_as_another_leaf_is_refused() -> None:
    taken = relay(pressed(1, links=b"\x01"), relay_links=RELAY_LINKS + OFFSET_LINK)
    links = add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(ZONE_INPUT_0))
    with pytest.raises(PlanError) as refused:
        plan(links, on_=taken)
    assert str(refused.value) == (
        f"module 0xC0DE: Designer would show the new link to {ZONE_INPUT_0} and the "
        f"link to {ZONE_INPUT_48} as the same leaf, and mix them up on its next save "
        "of the module"
    )
    unless = {"op": "and", "members": [{"leaf": ZONE_INPUT_0, "negated": True}]}
    for link in (linked(ZONE_INPUT_1), linked(FLAG_5), unless):
        assert plan(add(on(BUTTON_4), toggle(OUTPUT_3), link=link), on_=taken)


def test_two_stored_links_that_designer_mixes_up_do_not_refuse_a_plan() -> None:
    both = OFFSET_LINK + link_entry(ALARM, ZONE_INPUT_STATES, 2, 0)
    taken = relay(*RELAY_RULES, relay_links=RELAY_LINKS + both)
    for operation in (
        ADD_TOGGLE,
        add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(FLAG_5)),
        # The entry is there already, so it is not a new one.
        add(on(BUTTON_4), toggle(OUTPUT_3), link=linked(ZONE_INPUT_0)),
    ):
        assert plan(operation, on_=taken)


# --- a real capture -------------------------------------------------------------

_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

_gated = pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)


def _present_triggers(document: Mapping[str, Any], module: str | None) -> list[Json]:
    """The distinct triggers of the rules of ``module``, or of every rule, that a
    change file can name."""
    found: dict[str, Json] = {}
    for condition in document["conditions"]:
        trigger = condition["trigger"]
        if trigger["kind"] == "event" or module not in (None, condition["module"]):
            continue
        states = trigger["predicates"]
        if states and all("value" in s and s.get("leaf") for s in states):
            written = {
                "combine": trigger["combine"],
                "predicates": [
                    {k: s[k] for k in ("leaf", "op", "value")} for s in states
                ],
            }
            found[json.dumps(written)] = written
    return list(found.values())


@_gated
def test_a_toggle_rule_is_planned_on_the_relay_modules_of_a_real_capture() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    taken = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    document = decode(taken, catalogue, library="test").document
    trees = LeafTrees(catalogue)
    functions = catalogue.enums["special_function"]
    counts: Counter[str] = Counter()
    modules = 0
    for module in build_module_maps(taken.device_list["devices"], catalogue).modules:
        device, mac, user = module.device, module.factory_mac, module.user_mac
        if device is None or (device.typ, device.protocol) != (4, 23):
            continue
        assert mac is not None and user is not None
        modules += 1
        tree = trees.tree(module, user)
        outputs = leaf_key(
            0,
            user,
            functions["IO_VIRTUAL_IN_OUT_BIN"],
            catalogue.enums["sub_function_in_out"]["out"],
            0,
        )
        flags = leaf_key(0, user, functions["IO_TYPE_FLAG_BIN"], 0, 0)
        target = outputs if outputs in tree else flags
        name = f"0x{mac:X}"
        triggers = _present_triggers(document, name) or _present_triggers(
            document, None
        )
        for number, trigger in enumerate(triggers):
            text = change(add(trigger, toggle(target), "Test"))
            try:
                made = make_plan(taken, catalogue, text, now_ms=NOW)
            except (CompileError, PlanError) as err:
                reason = re.sub(
                    r"0x[0-9A-F]+(#[0-9]+)?|leaf_[0-9a-f_]+", "...", str(err)
                )
                counts[f"refused: {reason}"] += 1
                continue
            (write,) = made.modules
            assert write.after.conditions.startswith(write.before.conditions)
            assert (write.after.links, made.writable) == (write.before.links, None)
            if number == 0:
                assert load_plan(dump_plan(made)) == made
                assert rebuild(made, replace(taken, bundle=None), catalogue) == made
            counts["planned"] += 1
    print(f"\n{modules} relay modules, {counts.total()} toggle rules")
    for reason, count in counts.most_common():
        print(f"{count:5} {reason}")
    assert modules and counts["planned"]
