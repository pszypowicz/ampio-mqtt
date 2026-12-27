"""A backup of what a plan changes, and the plan that puts it back."""

from __future__ import annotations

import base64
import json
import os
import random
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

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
    FLAG_4,
    FLAG_5,
    FLAG_NAME,
    FLAG_STATES,
    MOTION,
    OBJECTS,
    OUTPUT_2,
    OUTPUT_3,
    PANEL,
    RELAY,
    RELAY_CONDITIONS,
    RELAY_DESCRIPTIONS,
    RELAY_LINKS,
    RELAY_RULES,
    SEND_EVENT,
    channel_name,
    container,
    data_row,
    flag,
    link_entry,
    output,
    snapshot,
)
from rule_model import (
    LINKS,
    RUNS_SCENE,
    SCENE,
    SCENE_OBJECT,
    Model,
    some_rules,
)
from test_plan import (
    ADD_NIGHT,
    ADD_TOGGLE,
    ALARM_ROW,
    BLIND_ROW,
    CANNOT_UNDO,
    CREATED,
    DAMAGED,
    DELETE_0,
    DELETE_2,
    EDIT_1,
    LIGHTS_ROW,
    NEGATION,
    NIGHT,
    NOW,
    RELAY_ROW,
    SENSOR_ROW,
    TWO_LINKS,
    Json,
    add,
    b64,
    change,
    damaged_relay,
    delete,
    edit,
    heard,
    linked,
    new_flag,
    on,
    plan,
    pressed,
    ref,
    relay,
    send,
    stored_key,
    toggle,
    with_device,
    with_middle,
)

from ampio_mqtt.logic import (
    Catalogue,
    CompileError,
    LogicSnapshot,
    Plan,
    PlanError,
    decode,
    dump_backup,
    dump_plan,
    extract_catalogue,
    load_backup,
    load_plan,
    load_snapshot,
    make_backup,
    make_plan,
    make_restore_plan,
    rebuild,
)
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkTable,
    decode_record,
    description_key,
    encode_record,
    link_table_from_entries,
    split_container,
)
from ampio_mqtt.logic._effects import Effects
from ampio_mqtt.logic._flags import flag_name
from ampio_mqtt.logic._plan_file import Blobs

TAKEN = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
LATER = NOW + 60_000

# --- an installation while it is changed ----------------------------------------


def backup_of(made: Plan, taken: LogicSnapshot | None = None) -> str:
    """The backup of a run of ``made`` on the kit, or on ``taken``."""
    start = snapshot() if taken is None else taken
    return dump_backup(make_backup(made, start, taken_at=TAKEN))


def restore(live: LogicSnapshot, backup: str, catalogue: Catalogue = CATALOGUE) -> Plan:
    return make_restore_plan(live, catalogue, backup, now_ms=LATER)


ALL = ("conditions", "links", "descriptions", "names")


def applied(
    taken: LogicSnapshot, made: Plan, parts: Sequence[str] = ALL
) -> LogicSnapshot:
    """``taken`` after a run that wrote ``made``, or only some ``parts`` of it."""
    devices = list(taken.device_list["devices"])
    fields = {"links": "linkedConditions", "descriptions": "descriptions"}
    for write in made.modules:
        (index,) = (
            index
            for index, row in enumerate(devices)
            if row["macProd"] == write.facts.factory_mac
        )
        devices[index] = dict(devices[index])
        for part, field in fields.items():
            if part in parts:
                devices[index][field] = b64(getattr(write.after, part))
        if "conditions" in parts:
            devices[index]["conditions"] = b64(write.after.conditions + b"\xff")
    rows = [dict(row) for row in taken.data["List"]]
    for name in made.names if "names" in parts else ():
        if name.id is None:
            new = {"id": 100 + len(rows), "key": name.key, "type": 0}
            rows.append({**new, "value": name.after})
            continue
        (row,) = (row for row in rows if row["id"] == name.id)
        assert row["value"] == name.before
        row["value"] = name.after
    return replace(taken, device_list={"devices": devices}, data={"List": rows})


def changed(
    *operations: Json, on_: LogicSnapshot | None = None, flags: Sequence[Json] = ()
) -> tuple[LogicSnapshot, str]:
    """The installation after a plan of ``operations``, and the backup of it."""
    taken = snapshot() if on_ is None else on_
    made = plan(*operations, on_=taken, flags=flags)
    return applied(taken, made), backup_of(made, taken)


def blobs(taken: LogicSnapshot, row: int = RELAY_ROW) -> Blobs:
    fields = taken.device_list["devices"][row]
    names = ("conditions", "linkedConditions", "descriptions")
    return Blobs(*(base64.b64decode(fields[name]) for name in names))


def records(held: Blobs) -> list[ConditionRecord]:
    return [decode_record(raw) for raw in split_container(held.conditions).records]


type Rules = list[tuple[bytes, list[bytes]]]


def rules(held: Blobs) -> Rules:
    """Each rule as its bytes without the link indices, and the link entries that
    it names."""
    found = []
    for record in records(held):
        bare = replace(record, link_indices=bytes(len(record.link_indices)))
        entries = [held.links[n * 6 : n * 6 + 6] for n in record.link_indices]
        assert all(len(entry) == 6 for entry in entries)
        found.append((encode_record(bare), entries))
    return found


def stored(
    *rows: ConditionRecord, on_: LogicSnapshot, row: int = RELAY_ROW
) -> LogicSnapshot:
    """``on_`` with other rules on the relay, or on the module at ``row``."""
    return with_device(row, on_, conditions=b64(container(*rows) + b"\xff"))


def with_rule(live: LogicSnapshot, *more: ConditionRecord) -> LogicSnapshot:
    """``live`` with more rules at the end of the relay."""
    return stored(*records(blobs(live)), *more, on_=live)


def reordered(
    live: LogicSnapshot, order: Sequence[int], row: int = RELAY_ROW
) -> LogicSnapshot:
    """``live`` after a save in Designer that gave the link entries of the relay, or
    of the module at ``row``, another ``order``."""
    held = blobs(live, row)
    entries = LinkTable(held.links).entries
    assert entries is not None and sorted(order) == list(range(len(entries)))
    moved = [
        replace(rule, link_indices=bytes(order.index(n) for n in rule.link_indices))
        for rule in records(held)
    ]
    table = link_table_from_entries([entries[n] for n in order])
    live = with_device(row, live, linkedConditions=b64(table.raw))
    return stored(*moved, on_=live, row=row)


def linked_rule(leaf: str, name: str | None = None) -> Json:
    return add(on(BUTTON_4), toggle(OUTPUT_3), name, link=linked(leaf))


# The kit's third rule as a new one.
LIKE_2 = add(
    on(BUTTON_3), {**toggle(OUTPUT_2), "sub_function": "ON"}, link=linked(FLAG_4)
)


# --- the backup -----------------------------------------------------------------


def _full_plan() -> Plan:
    """A plan that changes two modules, two names and a flag."""
    return plan(
        EDIT_1,
        edit(ref(0), description="Światło"),
        ADD_NIGHT,
        add(on(BUTTON_4), send(9, BLIND)),
        flags=[new_flag("Łazienka")],
    )


def test_a_backup_holds_what_the_plan_changes() -> None:
    made = _full_plan()
    backup = make_backup(made, snapshot(), taken_at=TAKEN)
    assert (backup.taken_at, backup.bundle) == (TAKEN, made.bundle)
    first, second = made.modules
    assert backup.modules == (
        (first.facts, first.before),
        (second.facts, second.before),
    )
    assert first.before == Blobs(RELAY_CONDITIONS, RELAY_LINKS, RELAY_DESCRIPTIONS)
    assert backup.claimed_flags == ((RELAY, 0, "Łazienka"),)
    renamed = next(name for name in backup.names if name.before is not None)
    assert (renamed.id, renamed.key) == (1, stored_key(RELAY_RULES[0]))
    assert renamed.before == DATA_ROWS[0]["value"]
    assert json.loads(base64.b64decode(renamed.written))["description"] == "Światło"
    added = [name for name in backup.names if name.before is None]
    assert len(added) == 3
    assert all(name.id is None for name in added)


def test_a_backup_holds_the_name_of_every_rule_of_its_modules() -> None:
    elsewhere = data_row(9, stored_key(ALARM_RULE, b""), description="Arm")
    nameless = data_row(8, stored_key(RELAY_RULES[2]), created=CREATED)
    taken = snapshot(data=[*DATA_ROWS, nameless, elsewhere])
    made = plan(EDIT_1, on_=taken)
    names = make_backup(made, taken, taken_at=TAKEN).names
    held = [(name.id, name.key, name.before) for name in names]
    (added,) = made.names
    assert held == [
        (None, added.key, None),
        (1, stored_key(RELAY_RULES[0]), DATA_ROWS[0]["value"]),
        (2, stored_key(RELAY_RULES[1]), DATA_ROWS[1]["value"]),
    ]
    # A name that the plan does not write is the same after the run.
    assert [name.written == name.before for name in names] == [False, True, True]


def test_a_backup_reads_back_from_its_text() -> None:
    ahead = datetime(2026, 12, 8, 11, 0, 0, 5, timezone(timedelta(hours=1)))
    for taken_at in (TAKEN, ahead):
        backup = make_backup(_full_plan(), snapshot(), taken_at=taken_at)
        assert load_backup(dump_backup(backup)) == backup


def test_a_backup_and_its_restore_are_the_same_without_a_stored_terminator() -> None:
    ended = snapshot(relay_conditions=RELAY_CONDITIONS + b"\xff")
    made = plan(DELETE_0, on_=ended)
    backup = backup_of(made, ended)
    assert backup == backup_of(plan(DELETE_0))
    # The server shows the bytes of the write until it reads the module again.
    live = applied(ended, made)
    conditions = b64(made.modules[0].after.conditions)
    read = applied(ended, made)
    with_device(RELAY_ROW, read, conditions=conditions)
    assert blobs(live) != blobs(read)
    assert restore(live, backup) == restore(read, backup)
    assert rebuild(restore(live, backup), read, CATALOGUE) == restore(live, backup)


def test_a_changed_backup_is_refused() -> None:
    text = backup_of(_full_plan())
    for index in range(0, len(text), 7):
        other = " " if text[index] != " " else "x"
        with pytest.raises(PlanError):
            load_backup(text[:index] + other + text[index + 1 :])


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "the backup is not JSON"),
        ("[" * 100_000, "the backup is not JSON"),
        ("[]", "unknown backup schema, expected 'ampio-logic-backup/1'"),
        ('{"schema": ["1234"]}', "unknown backup schema, expected"),
        (json.dumps({"schema": "1234 " * 9}), "unknown backup schema, expected"),
        ('{"schema": "ampio-logic-plan/1"}', "unknown backup schema"),
        ('{"schema": "ampio-logic-backup/1"}', "the backup was changed"),
        (dump_plan(plan(ADD_TOGGLE)), "unknown backup schema"),
    ],
)
def test_text_that_is_not_a_backup_is_refused(text: str, reason: str) -> None:
    for read in (load_backup, lambda text: restore(snapshot(), text)):
        with pytest.raises(PlanError, match=reason):
            read(text)


# --- the rules ------------------------------------------------------------------


def test_a_restore_after_a_change_gives_the_old_records() -> None:
    live, backup = changed(EDIT_1, DELETE_0, linked_rule(FLAG_5))
    (write,) = restore(live, backup).modules
    assert write.after.conditions == RELAY_CONDITIONS
    assert write.after.descriptions == RELAY_DESCRIPTIONS
    # The entry that the change added stays.
    grown = RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5)
    assert write.before.links == write.after.links == grown


def test_a_module_without_rules_gets_none_back() -> None:
    live, backup = changed(ADD_TOGGLE, on_=snapshot(relay_conditions=b""))
    (write,) = restore(live, backup).modules
    assert write.after.conditions == b""


def test_a_restore_after_a_table_reorder_points_each_rule_at_its_leaf() -> None:
    two = relay(
        *RELAY_RULES,
        pressed(4, 3, links=bytes([1])),
        pressed(5, 3, links=bytes([1, 0])),
        relay_links=RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5),
    )
    start = blobs(two)
    live, backup = changed(
        delete(ref(2)), edit(ref(3), disabled=True), edit(ref(4), group=7), on_=two
    )
    live = reordered(live, [1, 0])
    (write,) = restore(live, backup).modules
    assert write.after.links == blobs(live).links
    assert rules(write.after) == rules(start)
    assert [rule.link_indices for rule in records(write.after)] == [
        b"",
        b"",
        b"\x01",
        b"\x00",
        b"\x00\x01",
    ]
    again = applied(live, load_plan(dump_plan(restore(live, backup))))
    links = [
        [member["leaf"] for member in rule["link"]["members"]]
        for rule in decode(again, CATALOGUE, library="").document["conditions"]
        if rule["link"] is not None
    ]
    assert links == [[FLAG_4], [FLAG_5], [FLAG_5, FLAG_4]]


def test_an_entry_that_designer_dropped_comes_back_at_the_end() -> None:
    live, backup = changed(DELETE_2)
    other = link_entry(RELAY, FLAG_STATES, 2, 5)
    live = with_device(RELAY_ROW, live, linkedConditions=b64(other))
    (write,) = restore(live, backup).modules
    assert write.after.links == other + RELAY_LINKS
    assert records(write.after)[2].link_indices == b"\x01"


def test_the_description_keys_of_restored_rules_are_those_of_the_backup() -> None:
    live, backup = changed(DELETE_2, EDIT_1, linked_rule(FLAG_5))
    live = reordered(live, [1, 0])
    (write,) = restore(live, backup).modules
    ((_, saved),) = load_backup(backup).modules
    old, new = (
        [description_key(rule, LinkTable(held.links)) for rule in records(held)]
        for held in (saved, write.after)
    )
    assert write.after.links != saved.links
    assert old == new


def test_a_rule_that_was_added_since_goes() -> None:
    live, backup = changed(EDIT_1)
    made = restore(with_rule(live, pressed(6, 5)), backup)
    (write,) = made.modules
    assert write.after.conditions == RELAY_CONDITIONS
    assert "  - #3  Button 6 is pressed\n" in made.preview


def test_a_run_that_stopped_after_the_link_table_is_restored() -> None:
    start = snapshot()
    made = plan(ADD_NIGHT, linked_rule(FLAG_5), flags=[new_flag()])
    backup = backup_of(made)
    live = applied(start, made, ["descriptions", "links"])
    (write,) = restore(live, backup).modules
    assert rules(write.after) == rules(blobs(start))
    assert write.after.links == blobs(live).links
    assert flag_name(write.after.descriptions, 0) is None


def test_a_run_that_stopped_between_two_modules_is_restored() -> None:
    start = snapshot()
    made = plan(EDIT_1, add(on(BUTTON_4), send(9, BLIND)))
    first = replace(made, modules=made.modules[:1])
    live = applied(start, first, ["conditions"])
    back = restore(live, backup_of(made))
    end = applied(live, back)
    for row in (RELAY_ROW, BLIND_ROW):
        assert rules(blobs(end, row)) == rules(blobs(start, row))
    assert "Module: Bedroom blinds (0xB11D), 0 rules\n" in back.preview


def test_the_order_of_the_rules_comes_back() -> None:
    live, backup = changed(EDIT_1)
    first, second, third = records(blobs(live))
    live = stored(third, second, first, on_=live)
    assert rules(restore(live, backup).modules[0].after) == rules(blobs(snapshot()))


def test_a_restore_of_a_restore_brings_the_change_back() -> None:
    start = snapshot()
    live, backup = changed(EDIT_1, DELETE_0, linked_rule(FLAG_5), on_=start)
    back = restore(live, backup)
    assert back.claimed_flags == ()
    again = restore(applied(live, back), backup_of(back, live))
    assert rules(again.modules[0].after) == rules(blobs(live))


# --- nothing to restore ---------------------------------------------------------


def test_a_restore_that_changes_nothing_is_refused() -> None:
    made = plan(EDIT_1, linked_rule(FLAG_5))
    backup = backup_of(made)
    for live in (snapshot(), applied(snapshot(), made, ["links"])):
        with pytest.raises(PlanError, match="would change nothing"):
            restore(live, backup)


def test_a_table_with_equal_entries_changes_nothing() -> None:
    """A rule names the second of two equal entries."""
    taken = relay(
        RELAY_RULES[0],
        pressed(3, 2, links=bytes([1])),
        relay_links=RELAY_LINKS * 2,
    )
    made = plan(EDIT_1, on_=taken)
    with pytest.raises(PlanError, match="would change nothing"):
        restore(taken, backup_of(made, taken))


# --- the names of rules ---------------------------------------------------------


def renamed_to(live: LogicSnapshot, value: str | None) -> LogicSnapshot:
    """``live`` with another value in the row of the relay's second rule."""
    rows = [dict(row) for row in live.data["List"]]
    rows[1]["value"] = value
    return replace(live, data={"List": rows})


RENAME_0 = edit(ref(0), description="Front")
RENAME_1 = edit(ref(1), description="Upstairs")


def test_a_name_that_was_changed_in_place_comes_back() -> None:
    live, backup = changed(RENAME_1)
    made = restore(live, backup)
    (row,) = made.names
    assert (row.id, row.key) == (2, stored_key(RELAY_RULES[1]))
    assert row.before == live.data["List"][1]["value"]
    assert row.after == DATA_ROWS[1]["value"]
    assert made.preview == (
        "Module: Hallway relay (0xC0DE), 3 rules\n"
        "  ~ #1  Button 2 is pressed\n"
        "        -> toggle Hallway light\n"
        '        name: "Upstairs" -> "Hallway by button"\n'
        "  Memory after saving: 54 of 4096 bytes\n"
        'Name put back: "Upstairs" -> "Hallway by button".\n'
    )
    assert applied(live, made).data == snapshot().data


@pytest.mark.parametrize(
    ("value", "now"),
    [
        (
            data_row(2, "", created=CREATED, description="Third")["value"],
            '"Third"',
        ),
        (None, "none"),
        ("?", "none"),
    ],
)
def test_a_name_that_changed_again_stays(value: str | None, now: str) -> None:
    live, backup = changed(RENAME_1, ADD_TOGGLE)
    made = restore(renamed_to(live, value), backup)
    assert made.names == ()
    text = " ".join(made.preview.split())
    assert (
        f"Name kept: {now}. It changed after the run of this backup, so the old name "
        '"Hallway by button" does not come back.'
    ) in text


def test_a_name_that_changed_stays_when_the_run_did_not_write_it() -> None:
    live, backup = changed(ADD_TOGGLE)
    value = data_row(2, "", created=CREATED, description="Third")["value"]
    made = restore(renamed_to(live, str(value)), backup)
    assert made.names == ()
    text = " ".join(made.preview.split())
    assert (
        'Name kept: "Third". It changed after the run of this backup, so the old name '
        '"Hallway by button" does not come back.'
    ) in text


def edited_in_designer(live: LogicSnapshot) -> LogicSnapshot:
    """``live`` after somebody made the relay's second rule switch its light on in
    Designer, which moves the name row of the rule to the new key."""
    held = records(blobs(live))
    old = stored_key(held[1], blobs(live).links)
    held[1] = replace(held[1], action_data=bytes([1, 2]))
    rows = [dict(row) for row in live.data["List"]]
    (row,) = (row for row in rows if row["key"] == old)
    row["key"] = stored_key(held[1], blobs(live).links)
    return stored(*held, on_=replace(live, data={"List": rows}))


def test_a_rule_that_comes_back_gets_the_name_that_designer_moved() -> None:
    live, backup = changed(ADD_TOGGLE)
    live = edited_in_designer(live)
    made = restore(live, backup)
    (row,) = made.names
    assert (row.id, row.key, row.before) == (None, stored_key(RELAY_RULES[1]), None)
    assert row.after == DATA_ROWS[1]["value"]
    assert made.preview == (
        "Module: Hallway relay (0xC0DE), 4 rules -> 3\n"
        "  - #3  Button 4 is pressed\n"
        "        -> toggle Hallway relay output 4\n"
        "  ~ #1  was: Button 2 is pressed -> Hallway light on\n"
        "        now: Button 2 is pressed -> toggle Hallway light\n"
        "  Memory after saving: 54 of 4096 bytes\n"
        "  Saving starts all rules of this module again. A rule whose trigger is true "
        "then runs once.\n"
        'Name put back: "Hallway by button".\n'
    )
    after = applied(live, made)
    names = [rule["description"] for rule in _rules_of(after)]
    assert names == ["Porch by button", "Hallway by button", None]
    # The row that Designer moved stays.
    assert after.data["List"][: len(live.data["List"])] == live.data["List"]


def test_a_rule_that_only_the_backup_holds_comes_back_with_its_name() -> None:
    live, backup = changed(ADD_TOGGLE)
    kept = [row for row in live.data["List"] if row["id"] != 1]
    live = stored(*RELAY_RULES[1:], on_=replace(live, data={"List": kept}))
    text = restore(live, backup).preview
    assert (
        "  + #0  Button 1 is pressed\n"
        "        -> toggle Porch light\n"
        '        name: "Porch by button"\n'
    ) in text
    assert 'Name put back: "Porch by button".\n' in text


def test_a_name_that_is_gone_comes_back_to_a_rule_that_stayed() -> None:
    """A restore whose names were not saved can run again."""
    live, backup = changed(RENAME_1)
    kept = [row for row in live.data["List"] if row["id"] != 2]
    made = restore(replace(live, data={"List": kept}), backup)
    (row,) = made.names
    assert (row.id, row.after) == (None, DATA_ROWS[1]["value"])
    assert '        name: none -> "Hallway by button"\n' in made.preview
    assert 'Name put back: "Hallway by button".\n' in made.preview


def test_no_row_comes_back_for_a_rule_that_the_backup_lacks_or_without_a_name() -> None:
    gone = pressed(4, 3)  # the rule of ADD_TOGGLE, whose old row the plan writes over
    named = data_row(5, stored_key(gone), created=CREATED, description="Gone")
    nameless = data_row(6, stored_key(RELAY_RULES[2]), created=CREATED)
    taken = snapshot(data=[*DATA_ROWS, named, nameless])
    renames = add(on(BUTTON_4), toggle(OUTPUT_3), "New"), edit(ref(2), description="X")
    live, backup = changed(*renames, on_=taken)
    made = restore(replace(live, data={"List": live.data["List"][:2]}), backup)
    assert made.names == ()


def test_a_name_that_never_reached_the_table_needs_nothing() -> None:
    start = snapshot()
    made = plan(RENAME_1, ADD_TOGGLE)
    live = applied(start, made, ["links", "conditions"])
    back = restore(live, backup_of(made))
    assert back.names == ()
    assert "Name" not in back.preview


def test_a_row_that_the_change_added_stays() -> None:
    live, backup = changed(EDIT_1, ADD_TOGGLE)
    made = restore(live, backup)
    assert made.names == ()
    assert "Name" not in made.preview
    names = [rule["description"] for rule in _rules_of(applied(live, made))]
    assert names == ["Porch by button", "Hallway by button", None]


def test_the_preview_says_that_a_first_name_stays() -> None:
    """The change gave a name to a rule without a row."""
    live, backup = changed(edit(ref(2), description="Dark"), ADD_TOGGLE)
    made = restore(live, backup)
    assert made.names == ()
    text = " ".join(made.preview.split())
    assert 'Name kept: "Dark". The rule had none before the change.' in text
    live, backup = changed(edit(ref(2), description="Dark"))
    with pytest.raises(PlanError, match=r'would change nothing.*Name kept: "Dark"'):
        restore(live, backup)
    # An equal rule without a name takes the place of the old one.
    live, backup = changed(DELETE_2, LIKE_2, EDIT_1)
    assert "Name" not in restore(live, backup).preview


def test_a_name_that_two_modules_share_comes_back_on_both() -> None:
    bell = pressed(5, event=9)
    rows = [data_row(1, stored_key(bell, b""), created=CREATED, description="Bell")]
    taken = with_device(
        BLIND_ROW, relay(bell, data=rows), conditions=b64(container(bell))
    )
    live, backup = changed(edit(ref(0), description="Chime"), on_=taken)
    text = restore(live, backup).preview
    assert "Shared name: these rules equal a changed one" in text
    assert text.count('name: "Chime" -> "Bell"') == 2


def _rules_of(taken: LogicSnapshot, module: int = RELAY) -> list[Json]:
    found = decode(taken, CATALOGUE, library="").document["conditions"]
    return [rule for rule in found if rule["module"] == f"0x{module:X}"]


# --- the names of flags ---------------------------------------------------------


def test_the_name_of_a_claimed_flag_is_cleared() -> None:
    taken = snapshot(relay_descriptions=channel_name(FLAG_NAME, 9, "Kept"))
    live, backup = changed(ADD_NIGHT, on_=taken, flags=[new_flag()])
    # Somebody named another channel since.
    other = blobs(live).descriptions + channel_name(FLAG_NAME, 8, "Later")
    live = with_device(RELAY_ROW, live, descriptions=b64(other))
    made = restore(live, backup)
    (write,) = made.modules
    names = [flag_name(write.after.descriptions, slot) for slot in (0, 8, 9)]
    assert names == [None, "Later", "Kept"]
    assert 'Flag name cleared: slot 1 of 0xC0DE, "Night".\n' in made.preview
    # The slot is free again.
    after = applied(live, made)
    again = plan(ADD_NIGHT, on_=after, flags=[new_flag()])
    assert again.claimed_flags == ((RELAY, 0),)


# A rule that starts on the relay's first flag.
READS_NIGHT = replace(pressed(1, 3, source=RELAY), broadcast_type=FLAG_STATES)


@pytest.mark.parametrize(
    ("rule", "uses"),
    [
        (READS_NIGHT, True),
        (pressed(5, links=bytes([0])), True),
        (pressed(5), False),
        (replace(pressed(2, source=RELAY), broadcast_type=FLAG_STATES), False),
    ],
    ids=["its trigger", "its link", "neither", "another flag"],
)
def test_a_flag_that_a_rule_on_another_module_uses_keeps_its_name(
    rule: ConditionRecord, uses: bool
) -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    live = with_device(
        BLIND_ROW,
        live,
        conditions=b64(container(rule)),
        linkedConditions=b64(link_entry(RELAY, FLAG_STATES, 2, 0)),
    )
    made = restore(live, backup)
    (write,) = made.modules
    name = flag_name(write.after.descriptions, 0)
    assert name == ("Night" if uses else None)
    note = 'Flag name kept: slot 1 of 0xC0DE, "Night", because 0xB11D#0 uses it.\n'
    assert (note in made.preview) == uses


@pytest.mark.parametrize(
    ("fields", "place"),
    [
        ({"conditions": b64(b"\x09\x00")}, "module 0xFACE"),
        ({"macProd": PANEL}, "device entry 3"),
    ],
)
def test_a_flag_that_unread_rules_could_use_keeps_its_name(
    fields: Json, place: str
) -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    made = restore(with_device(SENSOR_ROW, live, **fields), backup)
    (write,) = made.modules
    assert flag_name(write.after.descriptions, 0) == "Night"
    text = " ".join(made.preview.split())
    assert (
        'Flag name kept: slot 1 of 0xC0DE, "Night", because rules that cannot be read '
        f"could use it: {place}."
    ) in text


def test_a_rule_that_the_restore_removes_does_not_keep_the_name_of_a_flag() -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    more = replace(READS_NIGHT, action_data=bytes([2, 1]))
    (write,) = restore(with_rule(live, more), backup).modules
    assert flag_name(write.after.descriptions, 0) is None


@pytest.mark.parametrize("name", ["Dusk", None])
def test_a_flag_that_has_another_name_now_keeps_it(name: str | None) -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    names = b"" if name is None else channel_name(FLAG_NAME, 0, name)
    live = with_device(RELAY_ROW, live, descriptions=b64(names))
    made = restore(live, backup)
    (write,) = made.modules
    assert write.after.descriptions == names
    note = (
        'Flag name kept: slot 1 of 0xC0DE, "Dusk". It was "Night" after the change.\n'
    )
    assert (note in made.preview) == (name is not None)
    assert "Flag name cleared" not in made.preview


@pytest.mark.parametrize(
    "place",
    [{"location": 5}, {"device_type": 2}, {"location": 16383, "device_type": 2}],
)
def test_a_flag_that_got_a_room_or_a_type_since_keeps_its_name(
    place: dict[str, int],
) -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    names = channel_name(FLAG_NAME, 3, "Other") + channel_name(
        FLAG_NAME, 0, "Night", **place
    )
    live = with_device(RELAY_ROW, live, descriptions=b64(names))
    made = restore(live, backup)
    assert made.modules[0].after.descriptions == names
    assert (
        'Flag name kept: slot 1 of 0xC0DE, "Night". It got a room or a device type '
        "after the change.\n"
    ) in made.preview


def test_a_flag_that_somebody_took_out_of_a_room_loses_its_name() -> None:
    """Designer stores 16383 for no room, and a plan stores 0."""
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    names = channel_name(FLAG_NAME, 0, "Night", location=16383)
    live = with_device(RELAY_ROW, live, descriptions=b64(names))
    made = restore(live, backup)
    assert flag_name(made.modules[0].after.descriptions, 0) is None
    assert 'Flag name cleared: slot 1 of 0xC0DE, "Night".\n' in made.preview
    assert "Flag name kept" not in made.preview


def test_channel_names_that_cannot_be_read_are_refused() -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    live = with_device(RELAY_ROW, live, descriptions=b64(b"\x09\x00"))
    with pytest.raises(CompileError, match=r"module 0xC0DE: .*not whole frames"):
        restore(live, backup)


# --- the modules that are refused -----------------------------------------------


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"typ": 12}, "type 12, board 8 and protocol 23.*type 4, board 8"),
        ({"pcb": 9}, "board 9 and protocol 23.*board 8 and protocol 23"),
        ({"protocol": 22}, "protocol 22.*protocol 23"),
        ({"macProd": 0xABCD, "macUser": 0xABCD}, "not in the installation"),
        ({"protocol": 25}, "protocol 25"),
        ({"conditions": "?"}, "not base64"),
        ({"conditions": b64(RELAY_CONDITIONS + b"\x09\x00")}, "invalid record"),
        ({"linkedConditions": b64(RELAY_LINKS[:5])}, "whole number of entries"),
        ({"linkedConditions": ""}, "names link entry 0, and the table has 0"),
        (
            {
                "linkedConditions": b64(
                    RELAY_LINKS + link_entry(0xABCD, FLAG_STATES, 2, 0)
                )
            },
            "link entry 1 names no",
        ),
    ],
)
def test_another_module_and_one_that_cannot_be_read_are_refused(
    fields: Json, reason: str
) -> None:
    live, backup = changed(EDIT_1)
    with pytest.raises(PlanError, match=f"(?s)module 0xC0DE .*{reason}"):
        restore(with_device(RELAY_ROW, live, **fields), backup)


def test_a_module_with_newer_software_is_the_same_one() -> None:
    live, backup = changed(EDIT_1)
    assert restore(with_device(RELAY_ROW, live, soft=11704), backup)


def test_a_module_with_another_user_mac_is_refused() -> None:
    """The old rule starts on a flag of its own module, and another module has that
    address now."""
    own = replace(pressed(5, 3, source=RELAY), broadcast_type=FLAG_STATES)
    live, backup = changed(delete(ref(1)), on_=relay(RELAY_RULES[0], own))
    live = with_device(RELAY_ROW, live, macUser=0xC0DF)
    for swapped in (live, with_device(LIGHTS_ROW, live, macUser=RELAY)):
        with pytest.raises(
            PlanError, match=r"module 0xC0DE has the user mac 0xC0DF, .* had 0xC0DE"
        ):
            restore(swapped, backup)


def test_a_repeated_mac_is_refused() -> None:
    live, backup = changed(EDIT_1)
    for fields, reason in (
        ({"macProd": RELAY}, "factory mac"),
        ({"macUser": RELAY}, "user mac 0xC0DE"),
        # The rule that comes back starts on a button of the panel.
        ({"macUser": PANEL}, "rule 0xC0DE#1 of the backup: .*user mac 0xBEEF"),
    ):
        two = with_device(LIGHTS_ROW, live, **fields)
        with pytest.raises(PlanError, match=reason):
            restore(two, backup)
        live, _ = changed(EDIT_1)


def test_a_repeated_mac_in_a_rule_that_stays_is_no_obstacle() -> None:
    """The rule that comes back starts on an event."""
    live, backup = changed(delete(ref(1)), on_=relay(RELAY_RULES[0], heard(5)))
    assert restore(with_device(LIGHTS_ROW, live, macUser=PANEL), backup)


def test_a_link_to_a_leaf_that_is_gone_is_refused() -> None:
    taken = relay(
        *RELAY_RULES[:2],
        pressed(3, 2, links=bytes([0])),
        relay_links=link_entry(BLIND_USER, FLAG_STATES, 2, 0),
    )
    live, backup = changed(DELETE_2, on_=taken)
    live = with_device(RELAY_ROW, live, linkedConditions="")
    live = with_device(BLIND_ROW, live, macUser=0xABC)
    with pytest.raises(PlanError, match="module 0xC0DE: link entry 0 names no"):
        restore(live, backup)


def test_an_old_link_that_designer_would_mix_up_with_a_new_one_is_refused() -> None:
    inputs = link_entry(ALARM, 70, 2, 0), link_entry(ALARM, 71, 2, 0)
    for old, new in (inputs, inputs[::-1]):
        taken = relay(*RELAY_RULES[:2], pressed(3, 2, links=b"\0"), relay_links=old)
        live, backup = changed(DELETE_2, on_=taken)
        live = with_device(RELAY_ROW, live, linkedConditions=b64(new))
        with pytest.raises(PlanError, match=r"module 0xC0DE: Designer would show the"):
            restore(live, backup)


def test_a_restore_that_does_not_fit_is_refused() -> None:
    live, backup = changed(DELETE_0)
    size = blobs(live).memory
    with pytest.raises(PlanError, match=rf"module 0xC0DE: .*bytes.*{size}"):
        restore(with_device(RELAY_ROW, live, conditionsMemSize=size), backup)


def test_the_present_rules_fit_beside_the_old_links() -> None:
    """The restore ends smaller, and the link table is written before the rules."""
    live, backup = changed(DELETE_2)
    live = with_device(RELAY_ROW, live, linkedConditions="")
    live = with_rule(live, pressed(6, 5), pressed(7, 6))
    size = blobs(live).memory
    roomy = with_device(RELAY_ROW, live, conditionsMemSize=size + 6)
    assert restore(roomy, backup).modules[0].after.memory < size
    with pytest.raises(PlanError, match=f"the new links need {size + 6} bytes"):
        restore(with_device(RELAY_ROW, live, conditionsMemSize=size + 5), backup)


def test_a_table_without_room_for_the_old_entries_is_refused() -> None:
    live, backup = changed(DELETE_2)
    full = b"".join(
        link_entry(source, FLAG_STATES, 2 + io // 8, io % 8, negated=negated)
        for negated in (False, True)
        for source in (RELAY, BLIND_USER, PANEL, 0x1, 0xFACE, ALARM, 0xD1CE)
        for io in range(32)
        if (source, io, negated) != (RELAY, 4, False)
    )
    live = with_device(RELAY_ROW, live, linkedConditions=b64(full[: 256 * 6]))
    with pytest.raises(CompileError, match=r"rule 0xC0DE#2 of the backup: .*257"):
        restore(live, backup)


def test_unread_rules_on_an_alarm_module_refuse_a_restore() -> None:
    live, backup = changed(EDIT_1)
    with pytest.raises(PlanError, match=r"module 0xA1A1 .*alarm function"):
        restore(with_device(ALARM_ROW, live, protocol=25), backup)


def test_a_restore_needs_the_bundle_of_the_snapshot() -> None:
    live, backup = changed(EDIT_1)
    with pytest.raises(PlanError, match="does not name its web bundle"):
        restore(replace(live, bundle=None), backup)
    other = replace(CATALOGUE, bundle_sha256="0" * 64)
    with pytest.raises(PlanError, match="another web bundle"):
        restore(live, backup, other)


# --- the alarm ------------------------------------------------------------------

# A save starts neither of them.
ARMS = pressed(5, event=77, disabled=True)
ARMS_LINKED = pressed(6, event=77, links=bytes([0]), disabled=True)


# A rule that waits on a state and sends an event that no rule hears yet.
SENDS = pressed(5, event=78, released=True)


def arming(live: LogicSnapshot) -> LogicSnapshot:
    """``live`` with a new rule on the alarm module, which arms on that event."""
    hears = replace(ALARM_RULE, data=ALARM_RULE.data[:-2] + bytes([78, 0]))
    return with_device(ALARM_ROW, live, conditions=b64(container(ALARM_RULE, hears)))


def test_a_protected_rule_that_only_the_module_holds_stops_a_restore() -> None:
    live, backup = changed(ADD_TOGGLE)
    with pytest.raises(PlanError, match=r"0xC0DE#4 now\. .*in Designer"):
        restore(with_rule(live, ARMS), backup)


def test_a_protected_rule_that_only_the_backup_holds_stops_a_restore() -> None:
    live, backup = changed(ADD_TOGGLE, on_=relay(*RELAY_RULES, ARMS))
    kept = [rule for rule in records(blobs(live)) if rule != ARMS]
    with pytest.raises(PlanError, match=r"0xC0DE#3 after the restore\. .*in Designer"):
        restore(stored(*kept, on_=live), backup)


def test_protected_rules_that_both_hold_are_no_obstacle() -> None:
    taken = relay(*RELAY_RULES, ARMS, ARMS_LINKED)
    live, backup = changed(DELETE_0, linked_rule(FLAG_5), on_=taken)
    for order in ([0, 1], [1, 0]):
        (write,) = restore(reordered(live, order), backup).modules
        assert rules(write.after) == rules(blobs(taken))


def test_a_protected_rule_that_has_another_link_now_stops_a_restore() -> None:
    taken = relay(ARMS_LINKED)
    live, backup = changed(linked_rule(FLAG_5), on_=taken)
    _, added = records(blobs(live))
    live = stored(replace(ARMS_LINKED, link_indices=b"\x01"), added, on_=live)
    with pytest.raises(
        PlanError, match=r"0xC0DE#0 now and 0xC0DE#0 after the restore\."
    ):
        restore(live, backup)


def test_a_restored_rule_that_can_start_the_alarm_now_stops_a_restore() -> None:
    live, backup = changed(DELETE_0, delete(ref(3)), on_=relay(*RELAY_RULES, SENDS))
    assert restore(live, backup)
    with pytest.raises(PlanError, match=r"0xC0DE#3 after the restore\. .*in Designer"):
        restore(arming(live), backup)


def test_a_path_that_lasts_between_two_writes_only_stops_a_restore() -> None:
    """Between the writes, the rule on the second module sets the flag that lets the
    first module start the alarm."""
    on_blinds = link_entry(BLIND_USER, FLAG_STATES, 2, 0)
    old = replace(ARMS_LINKED, link_indices=b"\x01")
    taken = relay(old, relay_links=RELAY_LINKS + on_blinds)
    live, backup = changed(
        add(on(BUTTON_4), toggle(OUTPUT_3)),
        add(on(BUTTON_4), send(9, BLIND)),
        on_=taken,
    )
    _, added = records(blobs(live))
    live = stored(ARMS_LINKED, added, on_=live)
    (write,) = plan(add(on(BUTTON_1), toggle(BLIND_FLAG_0))).modules
    live = with_device(BLIND_ROW, live, conditions=b64(write.after.conditions))
    with pytest.raises(
        PlanError, match=r"0xC0DE#0 and 0xB11D#0 during the restore\. .*in Designer"
    ):
        restore(live, backup)


# --- the rules that a save starts -----------------------------------------------

_SAVE_STARTS = r"module 0x{:X}: a save starts all of its rules, and rule 0x{:X}#{} can"


def _refuses_the_save(
    live: LogicSnapshot, backup: str, rule: int, mac: int = RELAY
) -> None:
    with pytest.raises(PlanError, match=_SAVE_STARTS.format(mac, mac, rule)):
        restore(live, backup)


def test_a_rule_that_can_arm_at_the_save_of_a_restore_stops_it() -> None:
    # The backup holds the rule too, and it could not arm then.
    live, backup = changed(DELETE_0, on_=relay(*RELAY_RULES, SENDS))
    assert restore(live, backup)
    _refuses_the_save(arming(live), backup, 2)
    # An event rule that runs while no event is sent counts too.
    unsent = with_middle(heard(9, bytes([78]), SEND_EVENT), NEGATION)
    live, backup = changed(DELETE_0, on_=relay(*RELAY_RULES, unsent))
    assert restore(live, backup)
    _refuses_the_save(arming(live), backup, 2)
    # Somebody made the rule since, and the restore would delete it.
    live, backup = changed(DELETE_0)
    _refuses_the_save(with_rule(live, pressed(5, event=77)), backup, 2)


def test_a_restore_does_not_switch_a_rule_that_can_arm() -> None:
    live, backup = changed(edit(ref(3), disabled=True), on_=relay(*RELAY_RULES, SENDS))
    assert restore(live, backup)
    with pytest.raises(PlanError, match=r"0xC0DE#3 now and 0xC0DE#3 after the restore"):
        restore(arming(live), backup)
    stopped = replace(SENDS, head=bytes([SENDS.head[0] | 0x80]) + SENDS.head[1:])
    live, backup = changed(
        edit(ref(3), disabled=False), on_=relay(*RELAY_RULES, stopped)
    )
    _refuses_the_save(arming(live), backup, 3)


def test_a_restore_of_a_restore_does_not_start_a_rule_that_can_arm() -> None:
    live, backup = changed(DELETE_0, on_=relay(*RELAY_RULES, SENDS))
    back = restore(live, backup)
    live, backup = applied(live, back), backup_of(back, live)
    assert restore(live, backup)
    _refuses_the_save(arming(live), backup, 3)


def test_each_module_of_a_restore_must_be_safe_to_save() -> None:
    blinds = with_device(BLIND_ROW, conditions=b64(container(SENDS)))
    live, backup = changed(EDIT_1, add(on(BUTTON_4), send(9, BLIND)), on_=blinds)
    assert len(restore(live, backup).modules) == 2
    _refuses_the_save(arming(live), backup, 0, BLIND)
    # The restore leaves the blinds alone once they have their old rules again.
    assert restore(arming(stored(SENDS, on_=live, row=BLIND_ROW)), backup)


def test_a_restore_of_names_alone_reaches_a_module_that_a_save_must_not_start() -> None:
    live, backup = changed(RENAME_1, on_=relay(*RELAY_RULES, SENDS))
    (row,) = restore(arming(live), backup).names
    assert row.after == DATA_ROWS[1]["value"]


def _steps(taken: LogicSnapshot, made: Plan) -> Iterator[LogicSnapshot]:
    """``taken`` as it is before, between and after the writes of ``made``."""
    yield taken
    for write in made.modules:
        for part in ("links", "conditions"):
            taken = applied(taken, replace(made, modules=(write,)), [part])
            yield taken


def _can_arm_at_a_save(taken: LogicSnapshot, made: Plan) -> bool:
    """Whether a module that ``made`` saves holds a rule in ``taken`` that the save
    starts and that leads to the alarm."""
    saved = {f"0x{w.facts.factory_mac:X}" for w in made.modules if w.starts_rules}
    document = decode(taken, CATALOGUE, library="").document
    effects = Effects(document)
    return any(
        effects.protected_path(rule["ref"]) is not None
        for rule in document["conditions"]
        if rule["module"] in saved
        and not rule["disabled"]
        # The only middle function of the rules here is `negation`.
        and (rule["trigger"]["kind"] != "event" or rule["middle"])
    )


def undoes(live: LogicSnapshot, backup: str) -> bool:
    """Whether a restore of ``backup`` is not refused."""
    try:
        return bool(restore(live, backup))
    except (CompileError, PlanError):
        return False


def _some_rules(rng: random.Random) -> list[ConditionRecord]:
    """Rules that send the events 75 to 78, on a button, on another event or while
    no such event is sent."""
    return [
        rng.choice(
            [
                pressed(n + 1, n),
                pressed(n + 1, event=event, released=True, links=links),
                pressed(n + 1, event=event, disabled=True),
                heard(rng.randint(75, 78), bytes([event]), SEND_EVENT),
                with_middle(heard(75, bytes([event]), SEND_EVENT), NEGATION),
            ]
        )
        for n in range(rng.randint(1, 4))
        for event in [rng.randint(75, 78)]
        for links in [rng.choice([None, b"\x00"])]
    ]


def _leads_to_the_alarm(
    rng: random.Random, before: LogicSnapshot, step: LogicSnapshot, made: Plan
) -> bool:
    """Whether a rule that ``made`` brought to ``step`` leads to event 77 in the
    model of the modules."""
    brought = set()
    for write in made.modules:
        mac = write.facts.factory_mac
        row = RELAY_ROW if mac == RELAY else BLIND_ROW
        old = records(blobs(before, row))
        new = records(blobs(step, row))
        brought.update(ref(n, mac) for n, rule in enumerate(new) if rule not in old)
    document = decode(step, CATALOGUE, library="").document
    return bool(brought) and any(
        Model(document, brought, rng).run(200) for _ in range(10)
    )


def _some_modules(rng: random.Random, module: int) -> LogicSnapshot:
    """Rules on two modules that read and write states, with links. Only the rules
    on the other one than ``module`` arm, because no plan writes to a module that
    can arm at a save."""

    def rules_of(mac: int, flags: tuple[int, int]) -> list[ConditionRecord]:
        if mac == module:
            return some_rules(rng, flags, arms=0)[:2]
        return some_rules(rng, flags, arms=0.9, linked=0.8)

    return with_device(
        BLIND_ROW,
        relay(
            *rules_of(RELAY, (4, 5)),
            relay_links=LINKS,
            integrations=[RUNS_SCENE],
            scenes=[SCENE],
            objects=[*OBJECTS, SCENE_OBJECT],
        ),
        conditions=b64(container(*rules_of(BLIND, (0, 1)))),
        linkedConditions=b64(LINKS),
    )


def _some_operations(rng: random.Random, module: int) -> tuple[list[Json], list[Json]]:
    """One or two new rules of ``module``, or a new rule and an edit, and the new
    flags."""
    leaves = [FLAG_4, FLAG_5] if module == RELAY else [BLIND_FLAG_0]
    # No stored rule reads the new flag, so only its message can run one.
    target = NIGHT if rng.random() < 0.6 else {"leaf": rng.choice(leaves)}
    writes = {**toggle(), "targets": [target]}
    writes["sub_function"] = rng.choice(["ON", "OFF", "TOGGLE", "REWRITE"])
    read = rng.choice([BUTTON_3, BUTTON_4, FLAG_4, BLIND_FLAG_0])
    link = {} if writes["sub_function"] == "REWRITE" else {"link": linked(FLAG_5)}
    operations = [add(on(read), writes, None, **(link if rng.random() < 0.4 else {}))]
    other = rng.random()
    if other < 0.3:
        operations.append(add(on(BUTTON_1), send(rng.choice([75, 76, 78]), module)))
    elif other < 0.6:
        operations.append(edit(ref(0, module), trigger=on(BUTTON_4, 0), middle=None))
    flags = [new_flag(module=module)] if writes["targets"] == [NIGHT] else []
    return operations, flags


def test_no_new_rule_leads_to_the_alarm_in_the_model_of_the_modules() -> None:
    """A plan and a restore bring no such rule, at no moment of their writes."""
    rng = random.Random(20261231)
    counts: Counter[str] = Counter()
    for _ in range(200):
        module = rng.choice([RELAY, BLIND])
        start = _some_modules(rng, module)
        operations, flags = _some_operations(rng, module)
        try:
            made = plan(*operations, on_=start, flags=flags)
        except (CompileError, PlanError):
            counts["plans refused"] += 1
            continue
        counts["plans"] += 1
        for step in _steps(start, made):
            assert not _leads_to_the_alarm(rng, start, step, made)
        live, backup = applied(start, made), backup_of(made, start)
        assert undoes(live, backup) != (CANNOT_UNDO in made.preview)
        row, flags_of = rng.choice([(RELAY_ROW, (4, 5)), (BLIND_ROW, (0, 1))])
        live = stored(*some_rules(rng, flags_of, arms=0.2), on_=live, row=row)
        try:
            back = restore(live, backup)
        except PlanError:
            counts["restores refused"] += 1
            continue
        counts["restores"] += 1
        for step in _steps(live, back):
            assert not _leads_to_the_alarm(rng, live, step, back)
    assert min(counts.values()) >= 10 and len(counts) == 4, counts


def test_no_write_starts_a_rule_that_can_arm_at_any_moment() -> None:
    """Event 77 arms, and so does each event that a rule turns into it."""
    rng = random.Random(20261229)
    counts: Counter[str] = Counter()
    for _ in range(200):
        start = with_device(
            BLIND_ROW,
            relay(*_some_rules(rng)),
            conditions=b64(container(*_some_rules(rng))),
            linkedConditions=b64(RELAY_LINKS),
        )
        operations = [
            add(on(BUTTON_4), send(rng.randint(74, 78), mac), link=linked(FLAG_5))
            for mac in rng.sample([RELAY, BLIND], rng.randint(1, 2))
        ]
        operations.append(rng.choice([DELETE_0, edit(ref(0), disabled=True)]))
        try:
            made = plan(*operations, on_=start)
        except PlanError:
            counts["plans refused"] += 1
            continue
        steps = list(_steps(start, made))
        assert len(steps) == 1 + 2 * len(made.modules)
        assert not any(_can_arm_at_a_save(step, made) for step in steps)
        counts["plans"] += 1
        live, backup = applied(start, made), backup_of(made, start)
        assert undoes(live, backup) != (CANNOT_UNDO in made.preview)
        # Somebody changes the rules of a module since.
        row = rng.choice([RELAY_ROW, BLIND_ROW])
        live = stored(*_some_rules(rng), on_=live, row=row)
        try:
            back = restore(live, backup)
        except PlanError:
            counts["restores refused"] += 1
            continue
        assert not any(_can_arm_at_a_save(step, back) for step in _steps(live, back))
        undone = undoes(applied(live, back), backup_of(back, live))
        assert undone != (CANNOT_UNDO in back.preview)
        counts["restores"] += 1
    assert min(counts.values()) >= 10 and len(counts) == 4, counts


# --- the preview ----------------------------------------------------------------

GOLDEN = """\
Module: Hallway relay (0xC0DE), 4 rules -> 3
  - #2  Night is on
        -> toggle Hallway relay output 4
  - #3  Button 6 is pressed
        -> toggle Hallway relay output 6
  Rules #0 and #1 become #1 and #2.
  + #0  Button 1 is pressed
        -> toggle Porch light
        name: "Porch by button"
  ~ #1  was #0: Button 2 is pressed for less than 1 s -> toggle Hallway light
        now:    Button 2 is pressed -> toggle Hallway light
  Memory after saving: 54 of 4096 bytes
  Saving starts all rules of this module again. A rule whose trigger is true then runs once.
Flag name cleared: slot 1 of 0xC0DE, "Night".
"""


@pytest.mark.parametrize("added_again", [True, False], ids=["live", "in the backup"])
def test_a_restore_that_keeps_a_rule_that_designer_damages_is_refused(
    added_again: bool,
) -> None:
    live, backup = changed(
        delete(ref(1)), edit(ref(0), disabled=True), on_=damaged_relay()
    )
    if added_again:
        live = with_rule(live, DAMAGED)
    with pytest.raises(PlanError, match=r"0xC0DE#1.*: .* Designer would damage"):
        restore(live, backup)


def test_the_preview_lists_what_goes_what_comes_back_and_what_changes() -> None:
    live, backup = changed(DELETE_0, EDIT_1, ADD_NIGHT, flags=[new_flag()])
    live = with_rule(live, pressed(6, 5))
    assert restore(live, backup).preview == GOLDEN


def test_the_preview_says_what_the_save_of_the_old_rules_starts() -> None:
    start, _ = changed(add(on(FLAG_4), toggle(OUTPUT_3)))
    text = restore(*changed(DELETE_0, on_=start)).preview
    assert "\n  Saving starts all rules of this module again. " in text
    assert "\n  These rules can run then: #3 (toggle)\n" in text


def test_the_preview_of_a_restore_says_that_a_restore_cannot_undo_it() -> None:
    live, backup = changed(DELETE_0)
    assert CANNOT_UNDO not in restore(live, backup).preview
    # Somebody made the damaged rule since, and the restore removes it.
    live = with_device(RELAY_ROW, live, linkedConditions=b64(TWO_LINKS))
    live = stored(RELAY_RULES[0], DAMAGED, on_=live)
    text = " ".join(restore(live, backup).preview.split())
    assert f"{CANNOT_UNDO}module 0xC0DE: 0xC0DE#1: the rule has links and" in text


def test_a_restore_of_a_flag_name_alone_starts_no_rule() -> None:
    live, backup = changed(ADD_NIGHT, flags=[new_flag()])
    live = stored(*RELAY_RULES, on_=live)
    made = restore(live, backup)
    assert made.modules[0].after.descriptions != made.modules[0].before.descriptions
    assert "Saving starts" not in made.preview


def test_a_rule_that_stays_is_not_listed_on_another_link_index() -> None:
    live, backup = changed(ADD_TOGGLE, linked_rule(FLAG_5, "Dark"))
    made = restore(reordered(live, [1, 0]), backup)
    marked = re.findall(r"^  [-+~] #\d+", made.preview, re.MULTILINE)
    assert marked == ["  - #3", "  - #4"]
    assert "become" not in made.preview


def test_an_edited_rule_is_a_change_whatever_part_was_edited() -> None:
    for parts in (
        {"trigger": on(BUTTON_4)},
        {"action": toggle(OUTPUT_3)},
        {"link": linked(FLAG_5)},
        {"group": 7},
        {"disabled": True},
    ):
        live, backup = changed(edit(ref(1), **parts))
        made = restore(live, backup)
        marked = re.findall(r"^  [-+~] #\d+", made.preview, re.MULTILINE)
        assert marked == ["  ~ #1"]


def test_a_rule_goes_back_to_its_group() -> None:
    rows = [data_row(n, f"conditionGroup_{n}", description=f"G{n}") for n in (7, 8)]
    taken = relay(pressed(1, group=7), data=rows)
    live, backup = changed(edit(ref(0), group=8), on_=taken)
    made = restore(live, backup)
    assert rules(made.modules[0].after) == rules(blobs(taken))
    assert '        group: "G8" -> "G7"\n' in made.preview


def test_an_edited_rule_goes_to_its_own_old_form() -> None:
    """Both rules start on one button, and both change in the middle."""
    taken = relay(pressed(1, 0), pressed(1, 1))
    middle = {"function": "belowTime", "time_s": 1.0}
    live, backup = changed(
        edit(ref(0), middle=middle), edit(ref(1), middle=middle), on_=taken
    )
    live = stored(*reversed(records(blobs(live))), on_=live)
    text = restore(live, backup).preview
    assert "~ #0  was #1: Button 1 is pressed for less than 1 s -> toggle Porch" in text
    assert "~ #1  was #0: Button 1 is pressed for less than 1 s -> toggle Hall" in text


def test_a_new_finding_is_in_the_preview_and_does_not_stop_a_restore() -> None:
    lost = pressed(4, source=0xABCD)
    live, backup = changed(
        edit(ref(0), trigger=on(BUTTON_4)), on_=relay(lost, pressed(1))
    )
    assert "New finding on 0xC0DE#0: " in restore(live, backup).preview


# --- a restore made again -------------------------------------------------------


def test_a_restore_made_again_is_equal() -> None:
    live, backup = changed(EDIT_1, ADD_NIGHT, RENAME_0, flags=[new_flag()])
    made = restore(live, backup)
    assert (made.origin, made.now_ms) == (backup, LATER)
    assert load_plan(dump_plan(made)) == made
    later = replace(live, captured_at=live.captured_at + timedelta(days=1), bundle=None)
    assert rebuild(made, later, CATALOGUE) == made


@pytest.mark.parametrize(
    "fields",
    [
        {"conditions": b64(container(RELAY_RULES[0]))},
        {"linkedConditions": b64(RELAY_LINKS * 2)},
        {"descriptions": b64(channel_name(FLAG_NAME, 9, "Other"))},
    ],
)
def test_a_restore_made_on_other_blobs_has_another_id(fields: Json) -> None:
    live, backup = changed(EDIT_1)
    made = restore(live, backup)
    assert rebuild(made, with_device(RELAY_ROW, live, **fields), CATALOGUE).id != (
        made.id
    )


# --- many changes ---------------------------------------------------------------


def _random_change(rng: random.Random, taken: LogicSnapshot) -> tuple[Json, ...]:
    """Some operations, each on another rule of the relay, and a new rule."""
    leaves = [FLAG_4, FLAG_5, MOTION, BLIND_FLAG_0, flag(20)]
    parts: list[Json] = [
        {"trigger": on(BUTTON_4)},
        {"middle": {"function": "belowTime", "time_s": 1.0}},
        {"link": linked(*rng.sample(leaves, rng.randint(1, 3)))},
        {"link": None},
        {"action": toggle(output(rng.randrange(8)))},
        {"group": 7},
        {"disabled": True},
        {"description": "Other"},
    ]
    count = len(records(blobs(taken)))
    operations = [
        delete(ref(n)) if rng.random() < 0.3 else edit(ref(n), **rng.choice(parts))
        for n in rng.sample(range(count), rng.randint(0, count))
    ]
    new = add(
        on(rng.choice([BUTTON_4, NIGHT])),
        toggle(output(rng.randrange(8))),
        rng.choice([None, "New"]),
        link=linked(*rng.sample(leaves, rng.randint(1, 3))),
    )
    return (*operations, new)


def _random_rules(rng: random.Random) -> LogicSnapshot:
    pairs = [(button, io) for button in range(1, 9) for io in range(8)]
    links = [RELAY_LINKS, link_entry(0xFACE, 41, 4, 0), link_entry(PANEL, 14, 2, 3)]
    rng.shuffle(links)
    found = [
        pressed(
            button,
            io,
            links=rng.choice([None, bytes(rng.sample(range(3), rng.randint(1, 3)))]),
            group=rng.choice([None, 7]),
            disabled=rng.random() < 0.2,
        )
        for button, io in rng.sample(pairs, rng.randint(1, 6))
    ]
    table = b"".join(links)
    rows = [
        data_row(n, stored_key(rule, table), created=CREATED, description=f"Rule {n}")
        for n, rule in enumerate(found, 1)
    ]
    group = data_row(50, "conditionGroup_7", description="Ground floor")
    return relay(*found, relay_links=table, data=[*rows, group])


def test_any_change_is_undone_whatever_happened_since() -> None:
    rng = random.Random(20261227)
    undone = 0
    for _ in range(80):
        start = _random_rules(rng)
        operations = _random_change(rng, start)
        flags = [new_flag()] if NIGHT in _triggers(operations) else []
        try:
            made = plan(*operations, on_=start, flags=flags)
        except (CompileError, PlanError):
            continue  # an edit without an effect, or two equal rules
        backup = backup_of(made, start)
        parts = ["descriptions", "links", "conditions", "names"]
        live = applied(start, made, parts[: rng.randint(0, 4)])
        if rng.random() < 0.5:
            live = with_rule(live, heard(9, b"\x02\x01", FIRST_OUTPUT))
        entries = len(blobs(live).links) // 6
        live = reordered(live, rng.sample(range(entries), entries))
        try:
            back = restore(live, backup)
        except PlanError as err:
            assert "would change nothing" in str(err)
            back = None
        end = live if back is None else applied(live, back)
        assert rules(blobs(end)) == rules(blobs(start))
        assert blobs(end).links.startswith(blobs(live).links)
        assert flag_name(blobs(end).descriptions, 0) is None
        assert _rules_of(end) == _without_indices(_rules_of(end), _rules_of(start))
        undone += back is not None
    assert undone >= 40


def _triggers(operations: Sequence[Json]) -> list[Json]:
    """The flags and leaves that new rules start on."""
    return [
        {"flag": found["flag"]}
        for operation in operations
        if operation["op"] == "add"
        for found in operation["rule"]["trigger"]["predicates"]
        if "flag" in found
    ]


def _without_indices(end: list[Json], start: list[Json]) -> list[Json]:
    """``start`` with the link indices of ``end``."""
    for new, old in zip(end, start, strict=True):
        if old["link"] is not None:
            for ours, theirs in zip(
                old["link"]["members"], new["link"]["members"], strict=True
            ):
                ours["index"] = theirs["index"]
    return start


# --- a real capture -------------------------------------------------------------

_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

_gated = pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)


def _edited(text: str) -> list[str]:
    """The refs of the rules that a preview marks as changed."""
    refs: list[str] = []
    module = ""
    for line in text.splitlines():
        if heading := re.match(r"Module: .*\((0x[0-9A-F]+)\), \d+ rule", line):
            module = heading[1]
        elif rule := re.match(r"  ~ (#\d+)  ", line):
            refs.append(module + rule[1])
    return refs


@_gated
def test_an_edit_of_each_rule_of_a_real_capture_is_undone() -> None:
    """Two changes, each of every second rule on all modules. Designer then reverses
    the link table of each module that was written."""
    assert _SNAPSHOT is not None and _BUNDLE is not None
    taken = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    places = {
        row["macProd"]: index for index, row in enumerate(taken.device_list["devices"])
    }
    found = decode(taken, catalogue, library="").document["conditions"]
    counts: Counter[str] = Counter()
    for start in (0, 1):
        edits = {
            rule["ref"]: edit(rule["ref"], disabled=not rule["disabled"])
            for rule in found
            if rule["ordinal"] % 2 == start
        }
        made = None
        while made is None:
            text = change(*edits.values())
            try:
                made = make_plan(taken, catalogue, text, now_ms=NOW)
            except (CompileError, PlanError) as err:
                name = re.search(r"operation (\d+)|(0x[0-9A-F]+#\d+)", str(err))
                assert name is not None
                del edits[name[2] or list(edits)[int(name[1])]]
                counts["protected" if "protected" in str(err) else "refused"] += 1
        live = applied(taken, made)
        rows = [places[write.facts.factory_mac] for write in made.modules]
        for row in rows:
            before = blobs(live, row)
            entries = len(before.links) // 6
            live = reordered(live, range(entries)[::-1], row)
            counts["indices moved"] += sum(
                old.link_indices != new.link_indices
                for old, new in zip(
                    records(before), records(blobs(live, row)), strict=True
                )
            )
            assert rules(blobs(live, row)) != rules(blobs(taken, row))
        back = restore(live, backup_of(made, taken), catalogue)
        end = applied(live, back)
        for row in rows:
            assert rules(blobs(end, row)) == rules(blobs(taken, row))
        assert sorted(_edited(back.preview)) == sorted(edits)
        counts["undone"] += len(edits)
    print(f"\n{len(found)} rules: {dict(counts)}")
    assert counts["undone"] and counts["indices moved"]
