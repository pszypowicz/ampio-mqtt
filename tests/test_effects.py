"""What a changed rule can start, traced over a logic graph."""

from __future__ import annotations

import base64
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from logic_write_kit import (
    ALARM,
    BLIND,
    BLIND_USER,
    CATALOGUE,
    COLOR_0,
    COLOR_1,
    COLOR_STATES,
    DIMMER,
    DIMMER_0,
    DIMMER_1,
    DIMMER_LEVEL,
    DIMMER_STATES,
    FIRST_OUTPUT,
    FLAG_4,
    FLAG_5,
    FLAG_BITS,
    FLAG_STATES,
    IN_BIN,
    IN_OUT_STATES,
    LIGHTS,
    OBJECTS,
    OUT_BIN,
    OUTPUT_1,
    PANEL,
    RELAY,
    RELAY_LINKS,
    RGBW,
    ROLLER,
    ROLLER_0,
    ROLLER_0_MOVEMENT,
    SEND_EVENT,
    container,
    link_entry,
    snapshot,
)
from rule_model import LINKS, RUNS_SCENE, SCENE, SCENE_OBJECT, Model, some_rules

from ampio_mqtt.logic import SnapshotObject, decode
from ampio_mqtt.logic._codec import ConditionRecord, TermSpec, build_record
from ampio_mqtt.logic._effects import Effects, is_toggle

ALARM_REF = f"0x{ALARM:X}#0"
R0, R1, R2 = (f"0x{RELAY:X}#{n}" for n in range(3))

# The sub-function ids of an on/off action.
ON, TOGGLE, REWRITE = 1, 2, 3

FLAG_OBJECT = SnapshotObject(90, "Helper", "flaga", FLAG_4)


def _rule(
    destination: int,
    data: bytes,
    *,
    function: int = 0,
    button: int | None = None,
    flag: int | None = None,
    event: int | None = None,
    disabled: bool = False,
    links: bytes | None = None,
) -> ConditionRecord:
    """A relay rule that starts on a button from 1, a flag by io, or an event."""
    if event is not None:
        trigger, broadcast, reads = None, 0, 2
        term = TermSpec(0, 2, 0xFFFF, event)
    elif flag is not None:
        trigger, broadcast, reads = RELAY, FLAG_STATES, 0
        term = TermSpec(0, 2 + flag // 8, 1 << flag % 8, 1 << flag % 8)
    else:
        assert button is not None
        trigger, broadcast, reads = PANEL, IN_OUT_STATES, 0
        term = TermSpec(0, 2, 1 << (button - 1), 1 << (button - 1))
    return build_record(
        trigger=trigger,
        broadcast_type=broadcast,
        function=reads,
        terms=(term,),
        destination=destination,
        action_function=function,
        action_data=data,
        disabled=disabled,
        links=links,
    )


def set_flag(io: int, **trigger: Any) -> ConditionRecord:
    return _rule(FLAG_BITS, bytes([ON]) + (1 << io).to_bytes(4, "little"), **trigger)


def set_output(io: int, **trigger: Any) -> ConditionRecord:
    return _rule(FIRST_OUTPUT, bytes([TOGGLE, 1 << io]), **trigger)


def send(number: int, **trigger: Any) -> ConditionRecord:
    return _rule(SEND_EVENT, bytes([number]), **trigger)


def integration(
    row_id: int,
    kind: str,
    number: int,
    *,
    on: str = "zdarzenie",
    selector: str = "",
    mode: int = 0,
) -> dict[str, object]:
    return {
        "id": row_id,
        "nrFlagi": number,
        "wymuszenie": on,
        "akcja": kind,
        "ipAddr": selector,
        "wartosc": mode,
        "value1": "",
    }


def scene(row_id: int, name: str, *actions: str, ident: str = "") -> dict[str, object]:
    return {
        "id": row_id,
        "parentId": -1,
        "sceneName": name,
        "sceneIdent": ident,
        "active": 1,
        "lp": 0,
        "Actions": [{"action": action, "delay": 0} for action in actions],
        "Schedules": [],
    }


def document(
    *rules: ConditionRecord,
    integrations: Sequence[Mapping[str, object]] = (),
    scenes: Sequence[Mapping[str, object]] = (),
    objects: Sequence[SnapshotObject] = (*OBJECTS, FLAG_OBJECT),
    reveal: bool = False,
    relay_links: bytes = RELAY_LINKS,
    devices: Mapping[int, Mapping[str, object]] | None = None,
) -> Mapping[str, Any]:
    """The graph of the kit with ``rules`` on the relay, and the given fields
    on the device entries at the positions ``devices`` names."""
    captured = snapshot(
        relay_conditions=container(*rules),
        relay_links=relay_links,
        integrations=integrations,
        scenes=scenes,
        objects=objects,
    )
    for position, fields in (devices or {}).items():
        captured.device_list["devices"][position].update(fields)
    return decode(captured, CATALOGUE, library="test", reveal=reveal).document


def effects(*rules: ConditionRecord, **parts: Any) -> Effects:
    return Effects(document(*rules, **parts))


# --- protected rules --------------------------------------------------------


def test_the_kit_alarm_rule_is_protected() -> None:
    found = effects(set_output(0, button=1))
    assert found.is_protected(ALARM_REF)
    assert found.protected_path(ALARM_REF) == (ALARM_REF,)
    assert not found.is_protected(R0)
    assert found.protected_path(R0) is None


def test_an_undecoded_action_counts_as_protected() -> None:
    found = effects(_rule(0x50, bytes([1]), button=1))
    assert found.is_protected(R0)
    assert found.protected_path(R0) == (R0,)


def test_a_flag_that_leads_to_the_alarm_event_gives_the_path() -> None:
    found = effects(set_flag(5, button=1), send(77, flag=5))
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)
    assert not found.is_protected(R0)


def test_a_disabled_rule_still_carries_a_protected_path() -> None:
    found = effects(set_flag(5, button=1), send(77, flag=5, disabled=True))
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)


def test_a_link_on_a_set_flag_leads_to_the_rule() -> None:
    # The kit's link table names flag 4, and the third rule reads it.
    linked = build_record(
        trigger=PANEL,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 2, 2, 2),),
        links=bytes([0]),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    found = effects(set_flag(4, button=1), linked)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)


@pytest.mark.parametrize(
    "kind",
    [
        "GroupControl",
        "IR",
        "KNX",
        "LoRa",
        "ModbusOrders",
        "ModbusReg",
        "Rs232IntSys",
        "ZWave",
    ],
)
def test_an_action_the_graph_cannot_follow_counts_as_protected(kind: str) -> None:
    graph = document(set_flag(5, button=1), set_output(0, flag=5))
    next(c for c in graph["conditions"] if c["ref"] == R1)["action"]["type"] = kind
    found = Effects(graph)
    assert found.is_protected(R1)
    assert found.protected_path(R1) == (R1,)
    assert not found.is_protected(R0)
    assert found.protected_path(R0) == (R0, R1)


# --- rules that a message of another state can run ----------------------------

# A link of the relay on button 2, and the rule that waits on it with flag 5.
ON_BUTTON_2 = link_entry(PANEL, IN_OUT_STATES, 2, 1)


def _waits(**parts: Any) -> ConditionRecord:
    return send(77, links=bytes([0]), **parts)


@pytest.mark.parametrize("rule", [set_flag(4, button=1), set_output(0, button=1)])
def test_a_linked_rule_is_reached_by_each_state_of_its_trigger_module(
    rule: ConditionRecord,
) -> None:
    found = effects(rule, _waits(flag=5), relay_links=ON_BUTTON_2)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)
    # The lists of a preview name only what reads the change.
    assert found.started(R0) == ()
    assert effects(rule, send(77, flag=5)).protected_path(R0) is None


def test_a_linked_rule_is_not_reached_from_another_module_or_by_an_event() -> None:
    rules = set_flag(4, button=1), send(9, button=1)
    for waiting in (_waits(button=1), _waits(event=12)):
        found = effects(*rules, waiting, relay_links=ON_BUTTON_2)
        assert found.protected_path(R0) is None
        assert found.protected_path(R1) is None
    found = effects(*rules, _waits(flag=5), relay_links=ON_BUTTON_2)
    assert found.protected_path(R1) is None


def test_a_linked_rule_does_not_reach_itself() -> None:
    waiting = set_flag(4, flag=5, links=bytes([0]))
    found = effects(waiting, relay_links=ON_BUTTON_2)
    assert found.protected_path(R0) is None
    assert found.loop(R0) is None


def test_the_module_of_a_trigger_is_known_by_its_user_mac() -> None:
    writes = _own_rule(BLIND_USER, FLAG_STATES, bytes([3, 1, 0, 0, 0, 0]))
    waiting = build_record(
        trigger=BLIND_USER,
        broadcast_type=FLAG_STATES,
        function=0,
        terms=(TermSpec(0, 2, 1, 1),),
        links=bytes([0]),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    graph = document(
        waiting,
        relay_links=ON_BUTTON_2,
        devices={BLINDS_AT: {"conditions": _b64(container(writes))}},
    )
    writer = f"0x{BLIND:X}#0"
    assert Effects(graph).protected_path(writer) == (writer, R0, ALARM_REF)


def test_a_rule_that_copies_its_trigger_runs_at_each_message() -> None:
    copies = _rule(FLAG_BITS, bytes([REWRITE, 1 << 6, 0, 0, 0]), flag=5)
    found = effects(set_flag(4, button=1), copies, send(77, flag=6))
    assert found.protected_path(R0) == (R0, R1, R2, ALARM_REF)
    assert found.started(R0) == ()


@pytest.mark.parametrize(
    ("function", "sub_function"),
    [("REWRITE_VALUE", "SIMPLE"), ("REWRITE_ADVANCED", "SET"), ("BASIC", "REWRITE")],
)
def test_every_action_that_copies_a_value_runs_at_each_message(
    function: str, sub_function: str
) -> None:
    graph = document(set_flag(4, button=1), set_flag(6, flag=5), send(77, flag=6))
    copies = next(c for c in graph["conditions"] if c["ref"] == R1)
    copies["action"] |= {"function": function, "sub_function": sub_function}
    found = Effects(graph)
    assert found.protected_path(R0) == (R0, R1, R2, ALARM_REF)
    assert found.runs_on_save(R1)


@pytest.mark.parametrize(
    ("middle", "waits"),
    [
        ("differentPrevState", True),
        ("eventCnt", True),
        ("unknown_99", True),
        ("aboveTime", False),
        ("negation", False),
    ],
)
def test_a_middle_function_without_a_known_rule_can_run_at_each_message(
    middle: str, waits: bool
) -> None:
    graph = document(set_flag(4, button=1), send(77, flag=5))
    rule = next(c for c in graph["conditions"] if c["ref"] == R1)
    rule["middle"] = {"function": middle}
    way = (R0, R1, ALARM_REF) if waits else None
    assert Effects(graph).protected_path(R0) == way


def test_an_event_chain_reaches_a_linked_rule() -> None:
    found = effects(
        send(9, button=1),
        set_flag(4, event=9),
        _waits(flag=5),
        relay_links=ON_BUTTON_2,
    )
    assert found.protected_path(R0) == (R0, R1, R2, ALARM_REF)


def test_a_scene_reaches_a_linked_rule() -> None:
    found = effects(
        send(9, button=1),
        _waits(flag=5),
        relay_links=ON_BUTTON_2,
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/90/turnOn")],
    )
    way = (R0, "integration:5", "scene:2", R1, ALARM_REF)
    assert found.protected_path(R0) == way


def test_a_dangling_link_is_reached_from_every_module() -> None:
    waiting = send(77, button=1, links=bytes([5]))
    found = effects(set_flag(4, button=2), waiting)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)


def test_no_rule_leads_to_the_alarm_in_the_model_without_a_path() -> None:
    rng = random.Random(20261230)
    counts: Counter[tuple[bool, bool]] = Counter()
    for _ in range(250):
        # The rules of one module send event 77.
        first, second = rng.sample([0, 0.6], 2)
        rules = some_rules(rng, (0, 1), arms=first, dangling=True)
        blinds = {
            "conditions": _b64(container(*rules)),
            "linkedConditions": _b64(LINKS),
        }
        graph = document(
            *some_rules(rng, (4, 5), arms=second, dangling=True),
            relay_links=LINKS,
            integrations=[RUNS_SCENE],
            scenes=[SCENE],
            objects=[*OBJECTS, SCENE_OBJECT],
            devices={BLINDS_AT: blinds},
        )
        found = Effects(graph)
        for rule in graph["conditions"]:
            ref = rule["ref"]
            if rule["disabled"] or ref == ALARM_REF:
                continue
            safe = found.protected_path(ref) is None
            arms = any(Model(graph, {ref}, rng).run(200) for _ in range(3))
            assert not (safe and arms), (ref, graph["conditions"])
            counts[safe, arms] += 1
    # The model finds most of the paths, so it would find a missing one.
    assert counts[False, True] > counts[False, False], counts
    assert counts[True, False] >= 200, counts


# --- integrations -----------------------------------------------------------


def test_the_event_of_a_door_lock_integration_gives_the_path() -> None:
    found = effects(send(9, button=1), integrations=[integration(3, "tedee_unlock", 9)])
    assert found.protected_path(R0) == (R0, "integration:3")


@pytest.mark.parametrize("on", ["zbocze_narastajace", "zbocze_opadajace"])
@pytest.mark.parametrize("number", [5, 6])
def test_the_flag_of_a_door_lock_integration_gives_the_path(
    on: str, number: int
) -> None:
    found = effects(
        set_flag(5, button=1),
        integrations=[integration(3, "tedee_lock", number, on=on)],
    )
    assert found.protected_path(R0) == (R0, "integration:3")


@pytest.mark.parametrize("number", [4, 7])
def test_another_flag_number_gives_no_path(number: int) -> None:
    row = integration(3, "tedee_lock", number, on="zbocze_narastajace")
    found = effects(set_flag(5, button=1), integrations=[row])
    assert found.protected_path(R0) is None


def test_an_output_is_not_a_flag() -> None:
    row = integration(3, "tedee_lock", 1, on="zbocze_narastajace")
    found = effects(set_output(0, button=1), integrations=[row])
    assert found.protected_path(R0) is None


def test_an_integration_without_a_trigger_is_never_started() -> None:
    found = effects(
        send(9, button=1), integrations=[integration(3, "tedee_pull", 9, on="")]
    )
    assert found.protected_path(R0) is None


@pytest.mark.parametrize("rule", [send(5, button=1), set_flag(5, button=1)])
def test_an_unknown_trigger_is_started_by_an_event_and_a_flag(
    rule: ConditionRecord,
) -> None:
    row = integration(3, "tedee_pull", 5, on="something")
    found = effects(rule, integrations=[row])
    assert found.protected_path(R0) == (R0, "integration:3")


@pytest.mark.parametrize("kind", ["gate_open", ""])
def test_an_integration_of_an_unknown_kind_counts_as_protected(kind: str) -> None:
    found = effects(send(9, button=1), integrations=[integration(3, kind, 9)])
    assert found.protected_path(R0) == (R0, "integration:3")


def test_a_refused_integration_row_counts_as_protected() -> None:
    row = integration(3, "push", 9) | {"nrFlagi": "9"}
    found = effects(
        send(9, button=1),
        set_flag(5, button=2),
        set_output(0, button=3),
        integrations=[row],
    )
    assert found.protected_path(R0) == (R0, "unsupported:0")
    assert found.protected_path(R1) == (R1, "unsupported:0")
    assert found.protected_path(R2) is None


# --- scenes -----------------------------------------------------------------


def _run_scene(selector: str, mode: int = 2) -> dict[str, object]:
    return integration(5, "run_scene", 9, selector=selector, mode=mode)


@pytest.mark.parametrize("reveal", [False, True])
@pytest.mark.parametrize("kind", ["run_scene", "undo_scene", "off_scene"])
@pytest.mark.parametrize("verb", ["arm", "disarm"])
def test_a_scene_with_an_alarm_verb_gives_the_path(
    verb: str, kind: str, reveal: bool
) -> None:
    found = effects(
        send(9, button=1),
        integrations=[integration(5, kind, 9, selector="Leave", mode=2)],
        scenes=[scene(2, "Leave", f"set/64/{verb}/1234")],
        reveal=reveal,
    )
    assert found.protected_path(R0) == (R0, "integration:5", "scene:2")


@pytest.mark.parametrize(
    ("selector", "mode"),
    [("eav", 0), ("leave-1", 1), ("Leave home", 2), ("LEAVE HOME", 2)],
)
def test_each_selection_mode_finds_its_scene(selector: str, mode: int) -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene(selector, mode)],
        scenes=[scene(2, "Leave home", "set/64/disarm/1", ident="leave-1")],
    )
    assert found.protected_path(R0) == (R0, "integration:5", "scene:2")


@pytest.mark.parametrize(
    ("selector", "mode"), [("Absent", 0), ("absent", 1), ("Absent", 2), ("Calm", 7)]
)
def test_a_scene_that_cannot_be_found_counts_as_protected(
    selector: str, mode: int
) -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene(selector, mode)],
        scenes=[scene(2, "Calm", "set/64/turnOn")],
    )
    assert found.protected_path(R0) == (R0, "integration:5")


def test_a_refused_scene_row_makes_every_scene_integration_protected() -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene("Calm", 0)],
        scenes=[scene(2, "Calm", "set/64/turnOn"), scene(3, "Calm 2") | {"lp": "0"}],
    )
    assert found.protected_path(R0) == (R0, "integration:5")


@pytest.mark.parametrize("reveal", [False, True])
@pytest.mark.parametrize("action", ["disarm the house", "set/999/turnOn"])
def test_a_scene_action_that_cannot_be_followed_counts_as_protected(
    action: str, reveal: bool
) -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", action)],
        reveal=reveal,
    )
    assert found.protected_path(R0) == (R0, "integration:5", "scene:2")


@pytest.mark.parametrize("verb", ["turnOn", "turnOff", "setValue/1"])
def test_any_verb_on_an_alarm_object_gives_the_path(verb: str) -> None:
    found = effects(
        set_flag(5, button=1),
        send(9, flag=5),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", f"set/92/{verb}")],
        objects=[SnapshotObject(92, "Zone", "satel_alarm", OUTPUT_1)],
    )
    assert found.protected_path(R0) == (R0, R1, "integration:5", "scene:2")


def test_a_scene_object_without_a_leaf_counts_as_protected() -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/91/turnOn")],
        objects=[SnapshotObject(91, "Loose", "flaga", "")],
    )
    assert found.protected_path(R0) == (R0, "integration:5", "scene:2")


def test_a_scene_leads_to_the_rules_its_objects_start() -> None:
    found = effects(
        send(9, button=1),
        send(77, flag=4),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/90/turnOn")],
    )
    assert found.protected_path(R0) == (
        R0,
        "integration:5",
        "scene:2",
        R1,
        ALARM_REF,
    )


def test_a_scene_that_sets_a_flag_leads_to_its_integration() -> None:
    found = effects(
        send(9, button=1),
        integrations=[
            _run_scene("Calm"),
            integration(3, "tedee_lock", 4, on="zbocze_narastajace"),
        ],
        scenes=[scene(2, "Calm", "set/90/turnOn")],
    )
    assert found.protected_path(R0) == (
        R0,
        "integration:5",
        "scene:2",
        "integration:3",
    )


def test_a_harmless_scene_gives_no_path() -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/64/turnOn")],
    )
    assert found.protected_path(R0) is None


# --- loops ------------------------------------------------------------------


def test_a_cycle_of_two_rules_is_reported_once() -> None:
    found = effects(set_flag(5, flag=4), set_flag(4, flag=5))
    assert found.loop(R0) == (R0, R1)
    assert found.loop(R1) == (R1, R0)
    assert found.protected_path(R0) is None


def test_a_rule_that_sets_its_own_trigger_is_a_loop() -> None:
    assert effects(set_flag(4, flag=4)).loop(R0) == (R0,)


@pytest.mark.parametrize("sub_function", [ON, TOGGLE])
def test_a_rule_that_sets_its_own_link_is_not_a_loop(sub_function: int) -> None:
    data = bytes([sub_function, 1 << 4, 0, 0, 0])
    linked = _rule(FLAG_BITS, data, button=1, links=bytes([0]))
    assert effects(linked).loop(R0) is None


def test_a_timed_rule_that_sets_its_own_link_is_a_loop() -> None:
    """The later value can make the link true again while the trigger lasts."""
    timed = b"\x01\x01\x01\x00" + bytes(6)  # on output 0
    linked = _rule(FIRST_OUTPUT, timed, function=1, button=1, links=bytes([0]))
    found = effects(linked, relay_links=link_entry(RELAY, IN_OUT_STATES, 5, 0))
    assert found.loop(R0) == (R0,)
    assert found.started(R0) == ()
    # The kit's link names a flag.
    assert effects(linked).loop(R0) is None


def test_a_cycle_elsewhere_is_not_a_loop_of_the_rule_that_enters_it() -> None:
    found = effects(set_flag(4, button=1), set_flag(5, flag=4), set_flag(4, flag=5))
    assert found.loop(R0) is None


def test_a_loop_runs_through_an_integration_and_its_scene() -> None:
    found = effects(
        send(9, flag=4),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/90/turnOn")],
    )
    assert found.loop(R0) == (R0, "integration:5", "scene:2")


@pytest.mark.parametrize("disabled", [0, 1])
def test_a_disabled_rule_makes_no_loop(disabled: int) -> None:
    found = effects(
        set_flag(5, flag=4, disabled=disabled == 0),
        set_flag(4, flag=5, disabled=disabled == 1),
    )
    assert found.loop(R0) is None


# --- shared triggers and targets --------------------------------------------


def test_the_rules_that_share_a_button() -> None:
    found = effects(
        set_output(0, button=1),
        set_output(1, button=1),
        set_output(2, button=1, disabled=True),
        set_output(3, button=2),
    )
    assert found.same_trigger(R0) == (R1,)
    assert found.same_trigger(R2) == (R0, R1)


def test_the_rules_that_share_an_event() -> None:
    found = effects(set_output(0, event=77), set_output(1, event=12))
    assert found.same_trigger(R0) == (ALARM_REF,)
    assert found.same_trigger(R1) == ()


def test_the_rules_that_share_a_target() -> None:
    found = effects(
        set_output(0, button=1),
        set_output(0, button=2),
        set_output(0, button=3, disabled=True),
        set_output(1, button=4),
    )
    assert found.same_target(R0) == (R1,)
    assert found.same_target(R2) == (R0, R1)


def test_the_users_of_a_leaf_name_it_in_any_part() -> None:
    found = effects(
        set_flag(4, button=1),
        set_flag(5, button=2),
        set_output(0, flag=4, disabled=True),
        set_output(0, button=3, links=bytes([0])),
    )
    assert found.users(FLAG_4) == (R0, R2, "0xC0DE#3")
    assert found.users(FLAG_5) == (R1,)


# --- states read on another leaf --------------------------------------------

# The positions of the kit's blinds and lights in the device list.
BLINDS_AT, LIGHTS_AT = 5, 6


def _b64(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _own_rule(
    mac: int, broadcast_type: int, data: bytes, *, action_function: int = 0
) -> ConditionRecord:
    """A rule on the module ``mac`` that starts on its own broadcast and writes
    its first output."""
    return build_record(
        trigger=mac,
        broadcast_type=broadcast_type,
        function=0,
        terms=(TermSpec(0, 2, 0xFF, 1),),
        destination=FIRST_OUTPUT,
        action_function=action_function,
        action_data=data,
    )


def _color_document() -> Mapping[str, Any]:
    """A relay rule that starts on color io 1 and sends event 77, and a rule of
    the lights that writes color io 0."""
    reads = build_record(
        trigger=LIGHTS,
        broadcast_type=COLOR_STATES,
        function=0,
        terms=(TermSpec(0, 3, 0xFF, 1),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    writes = _own_rule(LIGHTS, DIMMER_STATES, bytes([0, 0, 1]), action_function=11)
    lights = {
        "actionTab": _b64(bytes([3])),
        "supportedFunctions": _b64(bytes([RGBW, 4, DIMMER, 2])),
        "conditions": _b64(container(writes)),
    }
    return document(reads, devices={LIGHTS_AT: lights})


def test_an_rgbw_target_is_heard_on_each_of_its_channels() -> None:
    graph = _color_document()
    writer = f"0x{LIGHTS:X}#0"
    rules = {c["ref"]: c for c in graph["conditions"]}
    assert rules[writer]["action"]["targets"] == [{"leaf": COLOR_0}]
    assert rules[R0]["trigger"]["predicates"][0]["leaf"] == COLOR_1
    assert Effects(graph).protected_path(writer) == (writer, R0, ALARM_REF)


def test_a_roller_target_is_heard_on_its_movement_and_loops() -> None:
    writes = _own_rule(BLIND_USER, FLAG_STATES, bytes([3, 1, 0, 0, 0, 0]))
    blinds = {"conditions": _b64(container(writes))}
    graph = document(send(77, flag=5), devices={BLINDS_AT: blinds})
    writer = f"0x{BLIND:X}#0"
    rules = {c["ref"]: c for c in graph["conditions"]}
    assert rules[writer]["action"]["targets"] == [{"leaf": ROLLER_0}]
    rules[R0]["trigger"]["predicates"] = [{"leaf": ROLLER_0_MOVEMENT}]
    rules[writer]["trigger"]["predicates"] = [{"leaf": ROLLER_0_MOVEMENT}]
    found = Effects(graph)
    assert found.protected_path(writer) == (writer, R0, ALARM_REF)
    assert found.loop(writer) == (writer,)


def test_an_output_is_heard_on_its_own_leaf_only() -> None:
    other = build_record(
        trigger=RELAY,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 5, 2, 2),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    found = effects(set_output(0, button=1), other)
    assert found.protected_path(R0) is None


@pytest.mark.parametrize("function", ["DALI_GROUP_CNT", "DALI_BROADCAST_CNT"])
def test_a_dali_group_target_is_heard_on_a_dali_device(function: str) -> None:
    graph = document(set_output(0, button=1), send(77, flag=5))
    rules = {c["ref"]: c for c in graph["conditions"]}
    group, device = f"leaf_0_{RELAY:x}_501_0_0", f"leaf_0_{RELAY:x}_500_0_7"
    graph["leaves"][group] = {"function": function}
    graph["leaves"][device] = {"function": "DALI_DEVICE_CNT"}
    rules[R0]["action"]["targets"] = [{"leaf": group}]
    rules[R1]["trigger"]["predicates"] = [{"leaf": device}]
    assert Effects(graph).protected_path(R0) == (R0, R1, ALARM_REF)


# --- what a write can change on its module -----------------------------------


def _reader(mac: int, broadcast_type: int, byte: int, mask: int = 1) -> ConditionRecord:
    """A relay rule that starts on one term of ``mac`` and sends event 77."""
    return build_record(
        trigger=mac,
        broadcast_type=broadcast_type,
        function=0,
        terms=(TermSpec(0, byte, mask, mask),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )


def _roller_writer(reader: ConditionRecord) -> Mapping[str, Any]:
    """The relay rule ``reader`` and a rule of the blinds, which also have
    inputs and outputs, that moves roller 0."""
    writes = _own_rule(BLIND_USER, FLAG_STATES, bytes([3, 1, 0, 0, 0, 0]))
    blinds = {
        "supportedFunctions": _b64(bytes([ROLLER, 2, IN_BIN, 2, OUT_BIN, 2])),
        "conditions": _b64(container(writes)),
    }
    return document(reader, devices={BLINDS_AT: blinds})


def test_a_roller_write_is_heard_on_an_output_state_of_its_module() -> None:
    graph = _roller_writer(_reader(BLIND_USER, IN_OUT_STATES, 5))
    writer = f"0x{BLIND:X}#0"
    assert Effects(graph).protected_path(writer) == (writer, R0, ALARM_REF)
    assert Effects(graph).loop(writer) is None


@pytest.mark.parametrize(
    "reader",
    [_reader(BLIND_USER, IN_OUT_STATES, 2), _reader(BLIND_USER, FLAG_STATES, 2)],
    ids=["input", "flag"],
)
def test_a_roller_write_is_not_heard_on_an_input_or_a_flag(
    reader: ConditionRecord,
) -> None:
    found = Effects(_roller_writer(reader))
    assert found.protected_path(f"0x{BLIND:X}#0") is None


def _dimmer_writer(
    *rules: ConditionRecord, trigger: ConditionRecord | None = None
) -> Mapping[str, Any]:
    """The relay ``rules`` and a rule of the lights that sets dimmer 0."""
    writes = trigger or _dimmer_rule(FLAG_STATES, 2)
    lights = {
        "supportedFunctions": _b64(bytes([DIMMER, 2, OUT_BIN, 2])),
        "conditions": _b64(container(writes)),
    }
    return document(*rules, devices={LIGHTS_AT: lights})


def _dimmer_rule(broadcast_type: int, byte: int) -> ConditionRecord:
    """A rule of the lights on its own broadcast that sets dimmer 0."""
    return build_record(
        trigger=LIGHTS,
        broadcast_type=broadcast_type,
        function=0,
        terms=(TermSpec(0, byte, 0xFF, 1),),
        destination=DIMMER_LEVEL,
        action_function=6,
        action_data=bytes([0, 1, 200, 0, 1]),
    )


def test_a_dimmer_write_is_heard_on_an_on_off_state_of_its_module() -> None:
    graph = _dimmer_writer(_reader(LIGHTS, IN_OUT_STATES, 5))
    writer = f"0x{LIGHTS:X}#0"
    rules = {c["ref"]: c for c in graph["conditions"]}
    assert rules[writer]["action"]["targets"] == [{"leaf": DIMMER_0}]
    assert Effects(graph).protected_path(writer) == (writer, R0, ALARM_REF)


def test_a_dimmer_rule_on_another_channel_is_no_loop() -> None:
    writer = f"0x{LIGHTS:X}#0"
    graph = _dimmer_writer(trigger=_dimmer_rule(DIMMER_STATES, 3))
    rules = {c["ref"]: c for c in graph["conditions"]}
    assert rules[writer]["trigger"]["predicates"][0]["leaf"] == DIMMER_1
    assert Effects(graph).loop(writer) is None


@pytest.mark.parametrize(
    "function", ["IO_TYPE_FLAG_ANALOG_U8", "IO_TYPE_FLAG_ANALOG_I16"]
)
def test_an_analog_flag_is_heard_on_its_own_leaf_only(function: str) -> None:
    graph = document(set_output(0, button=1), send(77, flag=5))
    rules = {c["ref"]: c for c in graph["conditions"]}
    number = 600  # the kit has no analog flag, so the leaves are set here
    first, second = (f"leaf_0_{RELAY:x}_{number}_0_{io}" for io in range(2))
    for leaf in (first, second):
        graph["leaves"][leaf] = {"function": function}
    rules[R0]["action"]["targets"] = [{"leaf": first}]
    rules[R1]["trigger"]["predicates"] = [{"leaf": second}]
    assert Effects(graph).protected_path(R0) is None
    rules[R1]["trigger"]["predicates"] = [{"leaf": first}]
    assert Effects(graph).protected_path(R0) == (R0, R1, ALARM_REF)


def _two_in_out_functions(function: str, io: int) -> Mapping[str, Any]:
    """A rule that writes output 0 of the in/out function 257, and one that
    reads output ``io`` of the in/out function ``function`` on the same module."""
    graph = document(set_output(0, button=1), send(77, flag=5))
    rules = {c["ref"]: c for c in graph["conditions"]}
    # The kit has one in/out function, so the other one's leaf is set here.
    other = f"leaf_0_{RELAY:x}_600_2_{io}"
    graph["leaves"][other] = {"function": function}
    rules[R1]["trigger"]["predicates"] = [{"leaf": other}]
    return graph


@pytest.mark.parametrize("function", ["IN_OUT_BIN_STATE", "R14_BIN_IN_OUT"])
def test_an_output_is_heard_on_its_io_under_every_in_out_function(
    function: str,
) -> None:
    same = Effects(_two_in_out_functions(function, 0))
    assert same.protected_path(R0) == (R0, R1, ALARM_REF)
    assert Effects(_two_in_out_functions(function, 1)).protected_path(R0) is None


def test_an_output_write_is_heard_on_a_dimmer_level_of_its_module() -> None:
    relay = {"supportedFunctions": _b64(bytes([OUT_BIN, 8, DIMMER, 2]))}
    graph = document(
        set_output(0, button=1),
        _reader(RELAY, DIMMER_STATES, 2, 0xFF),
        devices={0: relay},
    )
    assert graph["conditions"][1]["trigger"]["predicates"][0]["leaf"] == (
        f"leaf_0_{RELAY:x}_{DIMMER}_0_0"
    )
    assert Effects(graph).protected_path(R0) == (R0, R1, ALARM_REF)


def test_an_output_write_is_not_heard_on_a_flag_of_its_module() -> None:
    found = effects(set_output(0, button=1), _reader(RELAY, FLAG_STATES, 2))
    assert found.protected_path(R0) is None


# --- states that name no leaf -----------------------------------------------

# A broadcast type that the kit has no layout for.
EVENT_STATES = 46
# A link entry on that type, which gives no leaf.
OPEN_LINK = link_entry(RELAY, EVENT_STATES, 2, 0)


@pytest.mark.parametrize(
    ("links", "table"), [(bytes([0]), OPEN_LINK), (bytes([5]), RELAY_LINKS)]
)
def test_an_event_rule_with_an_open_or_dangling_link_is_reached(
    links: bytes, table: bytes
) -> None:
    linked = send(77, event=12, links=links)
    found = effects(set_output(0, button=1), linked, relay_links=table)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)
    assert found.loop(R0) is None


def test_an_event_rule_with_a_resolved_link_is_reached_by_its_leaf() -> None:
    linked = send(77, event=12, links=bytes([0]))
    found = effects(set_flag(4, button=1), linked, set_output(0, button=2))
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)
    assert found.protected_path(R2) is None


def test_a_link_table_that_cannot_be_read_leaves_every_link_dangling() -> None:
    graph = document(
        set_output(0, button=1),
        send(77, event=12, links=bytes([0])),
        devices={0: {"linkedConditions": "not base64"}},
    )
    assert Effects(graph).protected_path(R0) == (R0, R1, ALARM_REF)


def test_a_term_that_covers_no_leaf_hears_its_whole_source() -> None:
    always = build_record(
        trigger=RELAY,
        broadcast_type=FLAG_STATES,
        function=0,
        terms=(TermSpec(0, 2, 0, 0),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    graph = document(set_output(0, button=1), always)
    assert graph["conditions"][1]["trigger"]["predicates"][0]["leaves"] == []
    assert Effects(graph).protected_path(R0) == (R0, R1, ALARM_REF)


def test_an_event_trigger_without_a_number_hears_every_event() -> None:
    unnumbered = build_record(
        trigger=None,
        broadcast_type=0,
        function=2,
        terms=(TermSpec(0, 2, 0xFF, 12),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    graph = document(send(9, button=1), unnumbered)
    assert graph["conditions"][1]["trigger"]["event"] is None
    found = Effects(graph)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)
    assert found.loop(R0) is None


def test_a_trigger_on_a_type_without_a_layout_hears_its_whole_source() -> None:
    hears = build_record(
        trigger=RELAY,
        broadcast_type=EVENT_STATES,
        function=0,
        terms=(TermSpec(0, 2, 1, 1),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    found = effects(set_output(0, button=1), hears)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)


@pytest.mark.parametrize(
    ("broadcast_type", "extra_types"),
    [(EVENT_STATES, b""), (FLAG_STATES, bytes([EVENT_STATES]))],
)
def test_a_rule_on_a_module_hears_the_events_it_sends(
    broadcast_type: int, extra_types: bytes
) -> None:
    hears = build_record(
        trigger=RELAY,
        broadcast_type=broadcast_type,
        extra_types=extra_types,
        function=0,
        terms=(TermSpec(0, 2, 1, 1),),
        destination=SEND_EVENT,
        action_function=0,
        action_data=bytes([77]),
    )
    found = effects(send(9, button=1), hears)
    assert found.protected_path(R0) == (R0, R1, ALARM_REF)


# --- other shapes -----------------------------------------------------------


@pytest.mark.parametrize("function", ["IO_TYPE_FLAG_BIN", "IO_TYPE_FLAG_BIN_SIMPLE"])
def test_both_on_off_flag_functions_fire_a_flag_integration(function: str) -> None:
    graph = document(
        set_flag(5, button=1),
        integrations=[integration(3, "tedee_lock", 5, on="zbocze_narastajace")],
    )
    graph["leaves"][FLAG_5]["function"] = function
    assert Effects(graph).protected_path(R0) == (R0, "integration:3")


@pytest.mark.parametrize("reveal", [False, True])
def test_a_scene_verb_that_the_graph_does_not_know_counts_as_protected(
    reveal: bool,
) -> None:
    found = effects(
        send(9, button=1),
        integrations=[_run_scene("Calm")],
        scenes=[scene(2, "Calm", "set/64/unlatch")],
        reveal=reveal,
    )
    assert found.protected_path(R0) == (R0, "integration:5", "scene:2")


# --- what an action starts --------------------------------------------------


def test_an_event_starts_the_rules_and_the_integrations_that_hear_it() -> None:
    found = effects(
        send(9, button=1),
        set_output(0, event=9),
        set_output(1, event=9, disabled=True),
        set_output(2, event=8),
        integrations=[integration(3, "push", 9), integration(4, "push", 8)],
    )
    assert found.started(R0) == (R1, "integration:3")
    assert found.started(R1) == ()


def test_the_events_of_the_started_rules_lead_on() -> None:
    found = effects(
        send(9, button=1),
        send(10, event=9),
        send(9, event=10),
        integrations=[integration(3, "push", 10)],
    )
    assert found.started(R0) == (R1, R2, "integration:3")


def test_a_flag_starts_the_rules_and_the_integrations_that_read_it() -> None:
    found = effects(
        set_flag(4, button=1),
        set_output(0, flag=4),
        set_output(1, button=2, links=bytes([0])),
        set_output(2, flag=4, disabled=True),
        set_output(3, flag=5),
        integrations=[integration(3, "push", 4, on="zbocze_narastajace")],
    )
    assert found.started(R0) == (R1, R2, "integration:3")


def test_the_rules_that_a_leaf_starts_lead_on_with_the_nearest_first() -> None:
    on_output = _reader(RELAY, IN_OUT_STATES, 5)  # sends event 77 for output 1
    found = effects(
        set_flag(4, button=1), on_output, set_output(0, flag=4), set_flag(4, event=77)
    )
    assert found.started(R0) == (R2, R1, "0xC0DE#3", ALARM_REF)


def test_the_integrations_behind_a_rule_come_with_the_way_to_them() -> None:
    found = effects(
        set_flag(5, button=1),
        send(9, flag=5),
        send(10, flag=5, disabled=True),
        integrations=[
            integration(3, "push", 9),
            integration(4, "push", 5, on="zbocze_narastajace"),
            integration(6, "push", 10),
        ],
    )
    assert found.integrations(R0) == {"integration:4": (), "integration:3": (R1,)}
    assert found.integrations(R1) == {"integration:3": ()}


def test_a_scene_leads_on_to_an_integration() -> None:
    found = effects(
        send(9, button=1),
        send(10, flag=4),
        integrations=[_run_scene("Helper"), integration(3, "push", 10)],
        scenes=[scene(2, "Helper", "set/90/turnOn")],
    )
    assert found.integrations(R0) == {
        "integration:5": (),
        "integration:3": ("integration:5", "scene:2", R1),
    }


def test_every_kind_of_toggle_turns_something_round() -> None:
    names = ["TOGGLE", "TOGGLE_LATER", "SLOW_TOGGLE", "ON", "***", None]
    found = [is_toggle({"sub_function": name}) for name in names]
    assert found == [True, True, True, False, False, False]
    assert not is_toggle({"unresolved": True})


@pytest.mark.parametrize(
    "method",
    [
        "is_protected",
        "protected_path",
        "loop",
        "same_trigger",
        "same_target",
        "started",
        "integrations",
        "runs_on_save",
    ],
)
def test_an_unknown_ref_is_refused(method: str) -> None:
    with pytest.raises(KeyError):
        getattr(effects(set_output(0, button=1)), method)("0x1#9")
