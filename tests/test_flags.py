"""Free flag slots, and the names in a module's description record."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Any

import pytest
from logic_write_kit import (
    BLIND,
    BLIND_FLAG_0,
    BLIND_USER,
    CATALOGUE,
    FLAG,
    FLAG_BITS,
    FLAG_NAME,
    FLAG_STATES,
    IN_OUT_STATES,
    LIGHTS,
    OUTPUT_NAME,
    RELAY,
    RELAY_DESCRIPTIONS,
    RELAY_LINKS,
    RELAY_RULES,
    channel_name,
    container,
    flag,
    link_entry,
    snapshot,
)

from ampio_mqtt.logic import LogicSnapshot, SnapshotObject, decode
from ampio_mqtt.logic._change import Change, NewFlag
from ampio_mqtt.logic._codec import ConditionRecord, TermSpec, build_record
from ampio_mqtt.logic._flags import (
    FLAG_DEFAULTS,
    assign_flags,
    clear_flag,
    flag_name,
    free_flags,
    name_differences,
    name_flag,
)
from ampio_mqtt.logic._leaves import leaf_key
from ampio_mqtt.logic._link_table import CompileError
from ampio_mqtt.logic._modulemap import ModuleMaps, build_module_maps

# The places of the modules in the kit's device list.
_RELAY, _ALARM, _BLIND, _LIGHTS = 0, 4, 5, 6

# Every slot of the relay but flag 4, which the kit's rules link.
_RELAY_FREE = tuple(slot for slot in range(32) if slot != 4)

ROOM_FRAME = channel_name(OUTPUT_NAME, 0, "Sofa", location=5, device_type=2)
OUTPUT_FRAME = channel_name(OUTPUT_NAME, 1, "Lamp")


def _maps(taken: LogicSnapshot) -> ModuleMaps:
    return build_module_maps(taken.device_list["devices"], CATALOGUE)


def _document(taken: LogicSnapshot) -> Mapping[str, Any]:
    return decode(taken, CATALOGUE, library="test").document


def _free(taken: LogicSnapshot, index: int = _RELAY) -> tuple[int, ...] | None:
    row = taken.device_list["devices"][index]
    return free_flags(_maps(taken).modules[index], row, _document(taken))


def _without(*slots: int) -> tuple[int, ...]:
    return tuple(slot for slot in _RELAY_FREE if slot not in slots)


def _field(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _integration(trigger: str, number: int) -> dict[str, object]:
    return {
        "id": 1,
        "nrFlagi": number,
        "wymuszenie": trigger,
        "akcja": "push",
        "ipAddr": "",
        "wartosc": 0,
        "value1": "",
    }


def _flag_rule(
    *, byte: int = 2, bit: int = 0, links: bytes | None = None
) -> ConditionRecord:
    """A rule that starts on a flag of the relay and drives its output 0."""
    return build_record(
        trigger=RELAY,
        broadcast_type=FLAG_STATES,
        function=0,
        terms=(TermSpec(0, byte, 1 << bit, 1 << bit),),
        links=links,
        destination=0,
        action_function=0,
        action_data=bytes([1, 1]),
    )


def _with_alarm_rule(record: ConditionRecord) -> LogicSnapshot:
    taken = snapshot()
    taken.device_list["devices"][_ALARM]["conditions"] = _field(container(record))
    return taken


def test_a_flag_that_a_link_names_is_not_free() -> None:
    assert _free(snapshot()) == _RELAY_FREE


def test_a_flag_that_a_trigger_of_another_module_names_is_not_free() -> None:
    assert _free(_with_alarm_rule(_flag_rule(bit=7))) == _without(7)


def test_a_flag_that_a_target_names_is_not_free() -> None:
    sets_flag = build_record(
        trigger=None,
        broadcast_type=0,
        function=2,
        terms=(TermSpec(0, 2, 0xFFFF, 5),),
        destination=FLAG_BITS,
        action_function=0,
        action_data=bytes([1, 1 << 6]),
    )
    taken = snapshot(relay_conditions=container(*RELAY_RULES, sets_flag))
    assert _free(taken) == _without(6)


def test_a_flag_under_an_object_is_not_free() -> None:
    lamp = SnapshotObject(66, "Night mode", "flaga", flag(2))
    assert _free(snapshot(objects=(lamp,))) == _without(2)


def test_a_flag_with_a_name_is_not_free() -> None:
    named = RELAY_DESCRIPTIONS + channel_name(FLAG_NAME, 1, "Night")
    assert _free(snapshot(relay_descriptions=named)) == _without(1)


def test_a_flag_with_a_cleared_name_is_free() -> None:
    cleared = channel_name(FLAG_NAME, 1, ".", location=16383)
    assert _free(snapshot(relay_descriptions=cleared)) == _RELAY_FREE


@pytest.mark.parametrize("trigger", ["zbocze_narastajace", "zbocze_opadajace"])
def test_the_number_of_a_flag_integration_blocks_both_counts(trigger: str) -> None:
    taken = snapshot(integrations=(_integration(trigger, 9),))
    assert _free(taken) == _without(8, 9)
    assert _free(taken, _BLIND) == tuple(s for s in range(32) if s not in (8, 9))


def test_the_number_of_an_event_integration_blocks_nothing() -> None:
    taken = snapshot(integrations=(_integration("zdarzenie", 9),))
    assert _free(taken) == _RELAY_FREE


@pytest.mark.parametrize(("index", "offset"), [(_RELAY, 3), (_BLIND, 2)])
def test_a_flag_that_starts_on_is_not_free(index: int, offset: int) -> None:
    taken = snapshot()
    params = bytearray(32)
    params[offset], params[offset + 3] = 0x01, 0x80  # flags 0 and 31
    taken.device_list["devices"][index]["params"] = _field(bytes(params))
    free = _free(taken, index)
    assert free is not None
    assert {0, 31}.isdisjoint(free)
    assert {1, 30} <= set(free)


def test_the_boards_with_a_known_power_on_mask() -> None:
    assert FLAG_DEFAULTS == {(4, 8): 3, (4, 9): 2}


def test_free_flags_are_not_known_on_another_board() -> None:
    assert _free(snapshot(), _LIGHTS) is None


def test_free_flags_are_not_known_with_short_params() -> None:
    assert _free(snapshot(relay_params=bytes(6))) is None
    assert _free(snapshot(relay_params=bytes(7))) == _RELAY_FREE


def test_free_flags_are_not_known_with_a_broken_description_record() -> None:
    assert _free(snapshot(relay_descriptions=ROOM_FRAME + b"\x00")) is None


@pytest.mark.parametrize(
    "record",
    [
        _flag_rule(byte=6),  # past the 32 flags
        build_record(
            trigger=None,
            broadcast_type=0,
            links=b"\x00",
            function=0,
            destination=0,
            action_function=0,
        ),
    ],
    ids=["trigger", "link"],
)
def test_no_flag_is_free_beside_an_unresolved_state_of_the_module(
    record: ConditionRecord,
) -> None:
    taken = _with_alarm_rule(record)
    alarm = taken.device_list["devices"][_ALARM]
    alarm["linkedConditions"] = _field(link_entry(RELAY, FLAG_STATES, 6, 0))
    assert _free(taken) == ()
    assert _free(taken, _BLIND) == tuple(range(32))
    with pytest.raises(CompileError, match="unresolved"):
        _assign(taken, NewFlag("night", RELAY, "Night"))


def test_naming_a_flag_leaves_every_other_frame_alone() -> None:
    named = name_flag(ROOM_FRAME + OUTPUT_FRAME, 7, "Night")
    frame = bytes.fromhex("0f00 0600 0700 0000 0000") + b"Night"
    assert named == ROOM_FRAME + OUTPUT_FRAME + frame


def test_naming_a_flag_rewrites_its_frame_in_place() -> None:
    old = channel_name(FLAG_NAME, 7, ".", location=16383)
    other = channel_name(FLAG_NAME, 8, "Day")
    named = name_flag(ROOM_FRAME + old + other, 7, "Night")
    assert named == ROOM_FRAME + channel_name(FLAG_NAME, 7, "Night") + other


def test_clearing_a_flag_writes_the_cleared_form() -> None:
    old = channel_name(FLAG_NAME, 7, "Night", location=5, device_type=2)
    cleared = clear_flag(ROOM_FRAME + old + OUTPUT_FRAME, 7)
    frame = bytes.fromhex("0b00 0600 0700 ff3f 0000") + b"."
    assert cleared == ROOM_FRAME + frame + OUTPUT_FRAME
    assert flag_name(cleared, 7) is None


def test_the_name_of_a_flag() -> None:
    record = name_flag(ROOM_FRAME, 1, "Zażółć")
    assert flag_name(record, 1) == "Zażółć"
    assert flag_name(record, 0) is None  # frame 0 names an output
    assert len(record) == len(ROOM_FRAME) + 10 + 10


@pytest.mark.parametrize("name", ["a", "a" * 46, "ż" * 23])
def test_a_name_of_up_to_46_bytes_is_written(name: str) -> None:
    assert flag_name(name_flag(b"", 0, name), 0) == name


@pytest.mark.parametrize("name", ["", ".", "a" * 47, "ż" * 23 + "a"])
def test_a_name_that_cannot_be_stored_is_refused(name: str) -> None:
    with pytest.raises(CompileError):
        name_flag(b"", 0, name)


@pytest.mark.parametrize(
    "tail",
    [b"\x00", bytes(10), channel_name(FLAG_NAME, 0, "Night")[:-1]],
    ids=["odd byte", "zero length", "cut frame"],
)
def test_a_record_that_does_not_parse_to_its_end_is_refused(tail: bytes) -> None:
    record = ROOM_FRAME + tail
    with pytest.raises(CompileError):
        name_flag(record, 0, "Night")
    with pytest.raises(CompileError):
        clear_flag(record, 0)
    with pytest.raises(CompileError):
        flag_name(record, 0)


def _assign(taken: LogicSnapshot, *flags: NewFlag) -> Mapping[str, tuple[int, str]]:
    return assign_flags(
        Change((), flags),
        _maps(taken),
        taken.device_list["devices"],
        _document(taken),
        CATALOGUE,
    )


def test_new_flags_take_the_lowest_free_slots_of_their_modules() -> None:
    assigned = _assign(
        snapshot(objects=(SnapshotObject(66, "Open", "flaga", BLIND_FLAG_0),)),
        NewFlag("night", RELAY, "Night"),
        NewFlag("shade", BLIND, "Shade"),
        NewFlag("away", RELAY, "Away"),
    )
    assert assigned == {
        "night": (0, flag(0)),
        "shade": (1, leaf_key(0, BLIND_USER, FLAG, 0, 1)),
        "away": (1, flag(1)),
    }


@pytest.mark.parametrize(
    ("module", "message"),
    [(LIGHTS, "not known"), (0x99, "no module")],
)
def test_a_new_flag_is_refused(module: int, message: str) -> None:
    with pytest.raises(CompileError, match=message):
        _assign(snapshot(), NewFlag("night", module, "Night"))


def test_a_new_flag_is_refused_when_no_slot_is_free() -> None:
    taken = snapshot(relay_params=b"\x00" * 3 + b"\xff" * 4)
    with pytest.raises(CompileError, match="no free flag"):
        _assign(taken, NewFlag("night", RELAY, "Night"))


def test_a_change_without_new_flags_assigns_nothing() -> None:
    assert _assign(snapshot(relay_links=RELAY_LINKS, relay_params=b"")) == {}


def _assert_none_free(taken: LogicSnapshot, index: int, reason: str) -> None:
    module = _maps(taken).modules[index]
    assert module.factory_mac is not None
    assert _free(taken, index) == ()
    with pytest.raises(CompileError, match=reason):
        _assign(taken, NewFlag("night", module.factory_mac, "Night"))


def test_no_flag_is_free_beside_an_action_that_does_not_decode() -> None:
    rule = build_record(
        trigger=None,
        broadcast_type=0,
        function=2,
        terms=(TermSpec(0, 2, 0xFFFF, 5),),
        destination=0x50,
        action_function=0,
    )
    taken = snapshot()
    taken.device_list["devices"][_BLIND]["conditions"] = _field(container(rule))
    _assert_none_free(taken, _BLIND, r"the action of rule 0xB11D#0 did not decode$")
    assert _free(taken) == _RELAY_FREE


def test_no_flag_is_free_beside_a_trigger_with_extra_broadcast_types() -> None:
    rule = build_record(
        trigger=RELAY,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 5, 1, 1),),
        extra_types=bytes([FLAG_STATES]),
        destination=0,
        action_function=0,
        action_data=bytes([1, 1]),
    )
    taken = _with_alarm_rule(rule)
    _assert_none_free(taken, _RELAY, r"rule 0xA1A1#0 .*more broadcast types")
    assert _free(taken, _BLIND) == tuple(range(32))


@pytest.mark.parametrize(
    "terms", [(), (TermSpec(0, 2, 0, 0),)], ids=["no terms", "empty mask"]
)
def test_no_flag_is_free_beside_a_flag_trigger_that_names_no_leaf(
    terms: tuple[TermSpec, ...],
) -> None:
    rule = build_record(
        trigger=RELAY,
        broadcast_type=FLAG_STATES,
        function=0,
        terms=terms,
        destination=0,
        action_function=0,
        action_data=bytes([1, 1]),
    )
    taken = _with_alarm_rule(rule)
    _assert_none_free(taken, _RELAY, r"rule 0xA1A1#0 .*names no flag")
    assert _free(taken, _BLIND) == tuple(range(32))


@pytest.mark.parametrize(("location", "device_type"), [(5, 0), (0, 2), (16383, 2)])
def test_a_flag_with_a_room_or_a_device_type_is_not_free(
    location: int, device_type: int
) -> None:
    frame = channel_name(FLAG_NAME, 1, ".", location=location, device_type=device_type)
    assert _free(snapshot(relay_descriptions=frame)) == _without(1)


def test_the_number_of_an_integration_of_an_unknown_kind_blocks_both_counts() -> None:
    taken = snapshot(integrations=(_integration("cos_nowego", 9),))
    assert _free(taken) == _without(8, 9)


def test_free_flags_are_not_known_with_descriptions_that_are_not_base64() -> None:
    taken = snapshot()
    taken.device_list["devices"][_RELAY]["descriptions"] = "!"
    assert _free(taken) is None
    with pytest.raises(CompileError, match="not base64"):
        _assign(taken, NewFlag("night", RELAY, "Night"))


def test_free_flags_are_not_known_for_a_module_without_a_map() -> None:
    taken = snapshot()
    taken.device_list["devices"][_RELAY]["protocol"] = 25
    assert _free(taken) is None
    with pytest.raises(CompileError, match="protocol 25"):
        _assign(taken, NewFlag("night", RELAY, "Night"))


def test_a_state_on_a_leaf_outside_the_tree_blocks_that_leaf_only() -> None:
    taken = _with_alarm_rule(_flag_rule(bit=7))
    # From protocol 24 on the module lists its functions itself, and this one
    # lists no flags.
    taken.device_list["devices"][_RELAY]["protocol"] = 24
    state = _document(taken)["conditions"][-1]["trigger"]["predicates"][0]
    assert state["unresolved"] and state["leaf"] == flag(7)
    assert _free(taken) == _without(7)


_NIGHT = channel_name(FLAG_NAME, 7, "Night")


def test_the_order_of_the_names_is_no_difference() -> None:
    held = _NIGHT + OUTPUT_FRAME + ROOM_FRAME
    assert name_differences(held, ROOM_FRAME + OUTPUT_FRAME + _NIGHT) == []


@pytest.mark.parametrize(
    ("held", "found"),
    [
        (b"", "flag slot 8: missing"),
        (_NIGHT + channel_name(FLAG_NAME, 8, "x"), "flag slot 9: not expected"),
        (_NIGHT + channel_name(12, 3, "x"), "channel 3 of class 12: not expected"),
        (channel_name(FLAG_NAME, 7, "Day"), "flag slot 8: other text"),
        (
            channel_name(FLAG_NAME, 7, "Night", location=5),
            "flag slot 8: other location",
        ),
        (
            channel_name(FLAG_NAME, 7, "Day", location=5, device_type=2),
            "flag slot 8: other text and location and type",
        ),
        (
            _NIGHT + channel_name(FLAG_NAME, 7, "Night", location=5),
            "flag slot 8: not expected",
        ),
        (_NIGHT + b"\x00", "the descriptions field is not whole frames"),
    ],
)
def test_a_difference_names_the_channel_and_no_content(held: bytes, found: str) -> None:
    assert name_differences(held, _NIGHT) == [found]
