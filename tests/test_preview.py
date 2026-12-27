"""The text that describes a plan: its sentences, its layout and its warnings."""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from logic_write_kit import (
    ALARM,
    ALARM_RULE,
    BLIND,
    BLIND_USER,
    BUTTON_1,
    BUTTON_2,
    BUTTON_3,
    BUTTON_4,
    CATALOGUE,
    CLOCK,
    CLOCK_DAY_NIGHT,
    CLOCK_HOUR,
    CLOCK_MINUTE,
    COLOR_0,
    COLOR_1,
    COLOR_2,
    COLOR_3,
    COVER_LOCKS,
    COVER_MOVEMENTS,
    COVER_NAME,
    COVER_POSITIONS,
    COVER_SLATS,
    DAY_NIGHT,
    DIMMER,
    DIMMER_0,
    FIRST_OUTPUT,
    FLAG_4,
    FLAG_5,
    FLAG_BITS,
    FLAG_NAME,
    FLAG_STATES,
    IN_OUT_STATES,
    LUX,
    MOTION,
    MOTION_BITS,
    OBJECTS,
    OUT_BIN,
    OUTPUT_0,
    OUTPUT_1,
    OUTPUT_2,
    OUTPUT_3,
    OUTPUT_NAME,
    PANEL,
    RELAY,
    RELAY_LINKS,
    RELAY_RULES,
    RGBW,
    ROLLER_0,
    ROLLER_1,
    SEND_EVENT,
    SENSOR,
    SENSOR_VALUE,
    SIMPLE_FLAG,
    channel_name,
    container,
    data_row,
    flag,
    link_entry,
    output,
    simple_flag,
    snapshot,
)
from test_plan import (
    ADD_NIGHT,
    ADD_TOGGLE,
    ALARM_ROW,
    BLIND_ROW,
    DELETE_0,
    EDIT_1,
    EVENT_ONLY,
    LIGHTS_ROW,
    NEGATION,
    NIGHT,
    NOT_EQUAL,
    PANEL_ROW,
    RELAY_ROW,
    SENSOR_ROW,
    Json,
    add,
    b64,
    delete,
    edit,
    heard,
    integration,
    linked,
    new_flag,
    on,
    plan,
    pressed,
    records,
    ref,
    relay,
    scene,
    send,
    stored_key,
    toggle,
    with_device,
    with_middle,
)

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    LogicSnapshot,
    SnapshotObject,
    decode,
    extract_catalogue,
    load_snapshot,
)
from ampio_mqtt.logic._codec import (
    MIDDLE_TAIL,
    ConditionRecord,
    TermSpec,
    build_record,
)
from ampio_mqtt.logic._compile import WRITABLE_MIDDLES
from ampio_mqtt.logic._graph_conditions import RUNS
from ampio_mqtt.logic._leaves import leaf_key
from ampio_mqtt.logic._pack_action import WRITABLE_ACTIONS
from ampio_mqtt.logic._pack_trigger import WRITABLE_TRIGGERS
from ampio_mqtt.logic._preview import render, render_rules
from ampio_mqtt.logic._sentences import Phrases, sentence

TIMED = {"value": 1, "value_after": 0, "delay_s": 0, "duration_s": 300}


def action(
    kind: str, function: str, sub_function: str | None, *targets: str, **params: float
) -> Json:
    return {
        "type": kind,
        "function": function,
        "sub_function": sub_function,
        "targets": [{"leaf": leaf} for leaf in targets],
        "params": params,
    }


def middle(function: str, **values: float) -> Json:
    return {"function": function, **values}


def lights(taken: LogicSnapshot | None = None) -> LogicSnapshot:
    """The kit with a color light on the module that has the dimmers."""
    supported = b64(bytes([DIMMER, 2, RGBW, 4]))
    return with_device(
        LIGHTS_ROW, taken, supportedFunctions=supported, actionTab=b64(bytes([5, 3]))
    )


def document(taken: LogicSnapshot, *, reveal: bool = False) -> Mapping[str, Any]:
    return decode(taken, CATALOGUE, library="test", reveal=reveal).document


def reads(rule: ConditionRecord | bytes, **parts: Any) -> str:
    """The sentence of the one rule of the relay."""
    raw = rule if isinstance(rule, bytes) else container(rule)
    graph = document(lights(snapshot(relay_conditions=raw, **parts)))
    return sentence(graph["conditions"][0], graph)


def added(rule: Json, taken: LogicSnapshot | None = None) -> str:
    """The sentence of a new rule, from the preview of its plan."""
    made = plan(rule, on_=lights() if taken is None else taken)
    found = re.search(
        r"^  \+ #\d+  (.*?)\n        (?=-> )", made.preview, re.MULTILINE | re.DOTALL
    )
    assert found is not None, made.preview
    rest = made.preview[found.end() :]
    runs = re.split(r"\n(?!           )", rest, maxsplit=1)[0]
    return re.sub(r"\s*\n\s*", " ", f"{found[1]} {runs}")


# --- the whole text -------------------------------------------------------------

GOLDEN = """\
Module: Hallway relay (0xC0DE), 3 rules -> 4
  ~ #1  was: Button 2 is pressed -> toggle Hallway light
        now: Button 2 is pressed for less than 1 s -> toggle Hallway light
  + #3  Button 2 is pressed for 1 s, only when Night is on
        -> Hallway light on, then off after 5 min
        name: "Hallway light for 5 minutes"
        Also on this trigger:
          0xC0DE#1  Button 2 is pressed for less than 1 s -> toggle Hallway light
  New flag: slot 1, "Night"
  Memory after saving: 89 of 4096 bytes
  Saving starts all rules of this module again. A rule whose trigger is true then runs once.
Connecting can start these rules, because they hear event 254:
  0xA1A1#1  event 254 is sent -> send event 5
"""

# What follows the memory of a module whose rules or links the plan writes.
SAVING = (
    "  Saving starts all rules of this module again. A rule whose trigger is true then "
    "runs once."
)

HOLD = add(
    on(BUTTON_2),
    action("bin", "TIME", "SET", OUTPUT_1, **TIMED),
    "Hallway light for 5 minutes",
    middle=middle("aboveTime", time_s=1.0),
    link={"op": "and", "members": [NIGHT]},
)


def hears_a_refresh(**parts: Any) -> LogicSnapshot:
    """The kit with a second rule on the alarm module, on event 254."""
    rules = container(ALARM_RULE, heard(254, b"\x05", SEND_EVENT))
    return with_device(ALARM_ROW, snapshot(**parts), conditions=b64(rules))


def test_a_plan_reads_as_the_change_of_each_rule_and_what_it_touches() -> None:
    made = plan(EDIT_1, HOLD, flags=[new_flag()], on_=hears_a_refresh())
    assert made.preview == GOLDEN


def test_a_deleted_rule_leaves_new_numbers_behind() -> None:
    assert plan(DELETE_0, EDIT_1).preview == (
        "Module: Hallway relay (0xC0DE), 3 rules -> 2\n"
        "  - #0  Button 1 is pressed\n"
        "        -> toggle Porch light\n"
        '        name: "Porch by button"\n'
        "  Rules #1 and #2 become #0 and #1.\n"
        "  ~ #0  was #1: Button 2 is pressed -> toggle Hallway light\n"
        "        now:    Button 2 is pressed for less than 1 s -> toggle Hallway light\n"
        "  Memory after saving: 41 of 4096 bytes\n"
        f"{SAVING}\n"
    )


def test_each_run_of_rules_that_move_alike_is_one_sentence() -> None:
    rules = relay(*(pressed(1 + n % 8, n % 8, group=7) for n in range(7)))
    text = plan(delete(ref(1)), delete(ref(3)), on_=rules).preview
    assert "\n  Rule #2 becomes #1. Rules #4 to #6 become #2 to #4.\n" in text
    assert "become" not in plan(delete(ref(6)), on_=rules).preview


def test_each_module_has_its_own_block() -> None:
    up = action("rol", "TIME", "OPEN_ABSOLUTELY", ROLLER_0, delay_s=0, roller_time=0)
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_3)), add(on(BUTTON_4), up)).preview
    assert text == (
        "Module: Hallway relay (0xC0DE), 3 rules -> 4\n"
        "  + #3  Button 4 is pressed\n"
        "        -> toggle Hallway relay output 4\n"
        "  Memory after saving: 69 of 4096 bytes\n"
        f"{SAVING}\n"
        "Module: Bedroom blinds (0xB11D), 0 rules -> 1\n"
        "  + #0  Button 4 is pressed\n"
        "        -> open Bedroom blinds cover 1\n"
        "        Also on this trigger:\n"
        "          0xC0DE#3  Button 4 is pressed -> toggle Hallway relay output 4\n"
        "  Memory after saving: 20 of 4096 bytes\n"
        f"{SAVING}\n"
    )


def test_a_disabled_rule_reads_so() -> None:
    text = plan(edit(ref(1), disabled=True)).preview
    assert "now: Button 2 is pressed -> toggle Hallway light (disabled)\n" in text
    assert "New finding" not in text
    enabled = plan(
        edit(ref(0), disabled=False), on_=relay(pressed(1, disabled=True))
    ).preview
    assert "was: Button 1 is pressed -> toggle Porch light (disabled)\n" in enabled
    assert "now: Button 1 is pressed -> toggle Porch light\n" in enabled


def test_a_change_of_the_name_or_the_group_alone_shows_the_rule_once() -> None:
    made = plan(edit(ref(1), description="Upstairs", group=7))
    assert made.preview == (
        "Module: Hallway relay (0xC0DE), 3 rules\n"
        "  ~ #1  Button 2 is pressed\n"
        "        -> toggle Hallway light\n"
        '        name: "Hallway by button" -> "Upstairs"\n'
        '        group: none -> "Ground floor"\n'
        "  Memory after saving: 56 of 4096 bytes\n"
        f"{SAVING}\n"
    )
    unnamed = plan(edit(ref(1), description=None)).preview
    assert '        name: "Hallway by button" -> none\n' in unnamed
    left = plan(edit(ref(0), group=None), on_=relay(pressed(1, group=7))).preview
    assert '        group: "Ground floor" -> none\n' in left


def test_a_new_rule_shows_its_group_and_a_group_without_a_name_its_id() -> None:
    nested = 9 | 1 << 10
    rule = add(on(BUTTON_4), toggle(OUTPUT_3), group=nested)
    made = plan(rule, on_=relay(pressed(1, group=nested)))
    assert f"        group: {nested}\n" in made.preview


def test_a_rule_that_is_stored_in_another_form_reads_as_before() -> None:
    """One state joined by `or` means what it means joined by `and`."""
    either = {**on(BUTTON_2), "combine": "or"}
    text = plan(edit(ref(1), trigger=either)).preview
    assert "  ~ #1  Button 2 is pressed\n" in text
    assert "        The stored rule changes, but it reads as before.\n" in text


SECOND_CLOCK = leaf_key(0, SENSOR, CLOCK, DAY_NIGHT, 0)


def two_clocks(relay_conditions: bytes) -> LogicSnapshot:
    """The kit with other rules on the relay and with a clock on the porch sensor."""
    supported = b64(bytes([LUX, 1, MOTION_BITS, 1, CLOCK, 1]))
    taken = snapshot(relay_conditions=relay_conditions)
    return with_device(SENSOR_ROW, taken, supportedFunctions=supported)


def test_a_rule_on_another_clock_shows_both_clocks() -> None:
    night = add(on(CLOCK_DAY_NIGHT, 0), toggle(OUTPUT_3))
    (raw,) = records(plan(night, on_=two_clocks(b"")))
    change_clock = edit(ref(0), trigger=on(SECOND_CLOCK, 0))
    text = plan(change_clock, on_=two_clocks(raw + container(pressed(4, 3)))).preview
    assert text == (
        "Module: Hallway relay (0xC0DE), 2 rules\n"
        "  ~ #0  was: it is night (trigger on Server (0x1)) -> toggle Hallway relay output "
        "4\n"
        "        now: it is night (trigger on Porch sensor (0xFACE)) -> toggle Hallway "
        "relay output 4\n"
        "        Also drives this output:\n"
        "          0xC0DE#1  Button 4 is pressed -> toggle Hallway relay output 4\n"
        "  Memory after saving: 37 of 4096 bytes\n"
        f"{SAVING}\n"
        "  These rules can run then: #0 (toggle)\n"
    )


def test_a_link_and_a_target_show_their_modules_too() -> None:
    graph = document(snapshot())
    rule = graph["conditions"][2]
    assert Phrases(graph).modules(rule) == {
        "trigger": ["Hallway panel (0xBEEF)"],
        "link": ["Hallway relay (0xC0DE)"],
        "target": ["Hallway relay (0xC0DE)"],
    }
    # No link entry can name a clock, so the documents are set here.
    documents = []
    for source, leaf in (("0x1", CLOCK_DAY_NIGHT), ("0xFACE", SECOND_CLOCK)):
        graph = document(two_clocks(container(*RELAY_RULES)))
        for clock in (CLOCK_DAY_NIGHT, SECOND_CLOCK):
            entry = {**graph["leaves"][FLAG_4], "function": "IO_TYPE_SEND_TIME"}
            graph["leaves"][clock] = entry
        (member,) = graph["conditions"][2]["link"]["members"]
        member |= {"leaf": leaf, "source": source}
        documents.append(graph)
    made = plan(edit(ref(2), disabled=True))
    text = render(made, *documents, moved={}, asked=())
    assert (
        "  ~ #2  was: Button 3 is pressed, only when it is day (link on Server (0x1)) -> "
        "Night light on\n"
        "        now: Button 3 is pressed, only when it is day (link on Porch sensor "
        "(0xFACE))\n"
        "             -> Night light on\n"
    ) in text


# --- a sentence for each writable form ------------------------------------------

# The leaf, the value and the words of each writable state.
TRIGGERS = {
    ("bin", None, "equal"): (FLAG_4, 1, "Hallway relay flag 5 is on"),
    ("binInOut", None, "equal"): (BUTTON_1, 1, "Button 1 is pressed"),
    ("time", "DayNight", "equal"): (CLOCK_DAY_NIGHT, 0, "it is night"),
    ("time", "Hour", "equal"): (CLOCK_HOUR, 22, "the hour is 22"),
    ("time", "Min", "equal"): (CLOCK_MINUTE, 30, "the minute is 30"),
    ("u8", None, "greater"): (COLOR_0, 9, "Lounge lights color strip red is above 9"),
    ("ampio16", None, "less"): (
        SENSOR_VALUE,
        10.5,
        "Porch sensor value 1 is below 10.5 lux",
    ),
    ("ampio16", None, "greater"): (
        SENSOR_VALUE,
        20,
        "Porch sensor value 1 is above 20 lux",
    ),
}
MIDDLES = {
    "aboveTime": (middle("aboveTime", time_s=1.5), "Button 4 is pressed for 1.5 s"),
    "aboveTimeLong": (
        middle("aboveTimeLong", time_s=1800),
        "Button 4 is pressed for 30 min",
    ),
    "belowTime": (
        middle("belowTime", time_s=1),
        "Button 4 is pressed for less than 1 s",
    ),
    "counter": (
        middle("counter", time_s=1, count=2),
        "Button 4 is pressed, 2 times within 1 s",
    ),
    "negation": (middle("negation"), "Button 4 is no longer pressed"),
}
RAMP = {
    "value": 200,
    "value_final": 0,
    "delay_s": 0,
    "speed_up": 255,
    "speed_down": 9,
    "duration_s": 90,
}
COLOR = {"red": 9, "green": 0, "blue": 7, "white": 0}
COLORS = {
    **COLOR,
    **{f"{name}_final": 0 for name in COLOR},
    "delay_s": 0,
    "step_size": 1,
    "step_size_final": 2,
    "duration_s": 15,
}
COVER = {"delay_s": 0, "roller_time": 0}
STRIP_LEAVES = COLOR_0, COLOR_1, COLOR_2, COLOR_3
DIM, STRIP, BLIND_2 = (
    "Lounge lights dimmer 1",
    "Lounge lights color strip",
    "Bedroom blinds cover 2",
)
# The targets, the params and the words of each writable action.
ACTIONS: Mapping[
    tuple[str, str, str | None], tuple[Sequence[str], Mapping[str, float], str]
] = {
    ("bin", "BASIC", "OFF"): ([OUTPUT_1], {}, "Hallway light off"),
    ("bin", "BASIC", "ON"): ([OUTPUT_1], {}, "Hallway light on"),
    ("bin", "BASIC", "TOGGLE"): ([OUTPUT_1], {}, "toggle Hallway light"),
    ("bin", "BASIC", "REWRITE"): (
        [OUTPUT_1],
        {},
        "copy this state to Hallway light, on or off",
    ),
    ("bin", "TIME", "SET"): (
        [OUTPUT_1],
        TIMED,
        "Hallway light on, then off after 5 min",
    ),
    ("bin", "TIME", "OFF_IF_ON"): (
        [OUTPUT_1],
        TIMED,
        "Hallway light off if on, else on, then off after 5 min",
    ),
    ("u8", "TIME", "TOGGLE"): (
        [DIMMER_0],
        RAMP,
        (
            f"toggle {DIM} at level 200 of 255, then off after 1 min 30 s "
            "(fades at speed 255 up and 9 down)"
        ),
    ),
    ("u8", "TIME", "OFF_SET_ON_TIME"): (
        [DIMMER_0],
        RAMP,
        (
            f"{DIM} off if on, else at level 200 of 255, then off after 1 min 30 s "
            "(fades at speed 255 up and 9 down)"
        ),
    ),
    ("rgbw", "BASIC", "SET"): (
        STRIP_LEAVES,
        {**COLOR, "step_size": 3},
        f"{STRIP} at red 9, green 0, blue 7 and white 0 (fades in steps of 3)",
    ),
    ("rgbw", "BASIC", "TOGGLE"): (
        STRIP_LEAVES,
        {**COLOR, "step_size": 3},
        f"toggle {STRIP} at red 9, green 0, blue 7 and white 0 (fades in steps of 3)",
    ),
    ("rgbw", "TIME", "SET"): (
        STRIP_LEAVES,
        COLORS,
        (
            f"{STRIP} at red 9, green 0, blue 7 and white 0, then off after 15 s "
            "(fades in steps of 1, then of 2)"
        ),
    ),
    ("rgbw", "TIME", "TOGGLE"): (
        STRIP_LEAVES,
        COLORS,
        (
            f"toggle {STRIP} at red 9, green 0, blue 7 and white 0, then off after 15 s "
            "(fades in steps of 1, then of 2)"
        ),
    ),
    ("rol", "TIME", "START_STOP_START"): (
        [ROLLER_1],
        COVER,
        f"start or stop {BLIND_2} in turn",
    ),
    ("rol", "TIME", "OPEN_ON_HOLD"): (
        [ROLLER_1],
        COVER,
        f"open {BLIND_2} while this lasts",
    ),
    ("rol", "TIME", "CLOSE_ON_HOLD"): (
        [ROLLER_1],
        COVER,
        f"close {BLIND_2} while this lasts",
    ),
    ("rol", "TIME", "CLOSE_ABSOLUTELY"): ([ROLLER_1], COVER, f"close {BLIND_2}"),
    ("rol", "TIME", "OPEN_ABSOLUTELY"): ([ROLLER_1], COVER, f"open {BLIND_2}"),
    ("rol", "TIME", "CLOSE_STOP"): (
        [ROLLER_1],
        COVER,
        f"close {BLIND_2}, or stop it when it moves",
    ),
    ("rol", "TIME", "OPEN_STOP"): (
        [ROLLER_1],
        COVER,
        f"open {BLIND_2}, or stop it when it moves",
    ),
}


@pytest.mark.parametrize(
    ("kind", "sub_function", "op"),
    [
        (form.type, form.sub_function, op)
        for form in WRITABLE_TRIGGERS
        for op in form.operators
    ],
)
def test_each_writable_state_has_words(
    kind: str, sub_function: str | None, op: str
) -> None:
    leaf, value, words = TRIGGERS[kind, sub_function, op]
    rule = add(on(leaf, value, op), toggle(OUTPUT_3))
    assert added(rule) == f"{words} -> toggle Hallway relay output 4"


@pytest.mark.parametrize("function", WRITABLE_MIDDLES)
def test_each_writable_middle_function_has_words(function: str) -> None:
    part, words = MIDDLES[function]
    rule = add(on(BUTTON_4), toggle(OUTPUT_3), middle=part)
    assert added(rule) == f"{words} -> toggle Hallway relay output 4"


@pytest.mark.parametrize(
    ("kind", "function", "sub_function"),
    [
        (form.type, form.function, sub_function)
        for form in WRITABLE_ACTIONS
        for sub_function in form.sub_functions
    ],
)
def test_each_writable_action_has_words(
    kind: str, function: str, sub_function: str | None
) -> None:
    if kind == "event":
        assert (
            added(add(on(BUTTON_4), send(9))) == "Button 4 is pressed -> send event 9"
        )
        return
    leaves, params, words = ACTIONS[kind, function, sub_function]
    rule = add(on(BUTTON_4), action(kind, function, sub_function, *leaves, **params))
    assert added(rule) == f"Button 4 is pressed -> {words}"


# --- the words of a rule --------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (0.5, "0.5 s"),
        (59.9, "59.9 s"),
        (60, "1 min"),
        (90.3, "1 min 30.3 s"),
        (3600, "1 h"),
        (5400, "1 h 30 min"),
        (90061, "25 h 1 min 1 s"),
    ],
)
def test_a_time_reads_as_people_write_it(seconds: float, words: str) -> None:
    rule = add(
        on(BUTTON_4), toggle(OUTPUT_3), middle=middle("aboveTime", time_s=seconds)
    )
    assert added(rule).startswith(f"Button 4 is pressed for {words} -> ")


def both(op: str, *states: tuple[str, float]) -> Json:
    """A trigger on several states."""
    predicates = [
        {"leaf": leaf, "op": "equal", "value": value} for leaf, value in states
    ]
    return {"combine": op, "predicates": predicates}


@pytest.mark.parametrize(
    ("trigger", "words"),
    [
        (
            both("and", (BUTTON_1, 1), (BUTTON_2, 0)),
            "Button 1 is pressed and Button 2 is released",
        ),
        (
            both("or", (BUTTON_1, 1), (BUTTON_2, 0)),
            "Button 1 is pressed or Button 2 is released",
        ),
        (
            both("and", (BUTTON_1, 1), (BUTTON_2, 1)),
            "Button 1 and Button 2 are both pressed",
        ),
        (
            both("and", (BUTTON_1, 0), (BUTTON_2, 0), (BUTTON_3, 0)),
            "Button 1, Button 2 and Button 3 are all released",
        ),
        (
            both("or", *((output(io), 1) for io in (0, 3, 4, 5, 7))),
            "any of Porch light and Hallway relay outputs 4 to 6 and 8 is on",
        ),
        (both("and", (CLOCK_MINUTE, 5), (CLOCK_HOUR, 7)), "it is 07:05"),
        (
            both("and", (CLOCK_HOUR, 22), (CLOCK_MINUTE, 0), (CLOCK_DAY_NIGHT, 1)),
            "it is 22:00 and it is day",
        ),
        (
            both("or", (CLOCK_HOUR, 22), (CLOCK_MINUTE, 0)),
            "the hour is 22 or the minute is 0",
        ),
    ],
)
def test_several_states_read_as_one_condition(trigger: Json, words: str) -> None:
    assert added(add(trigger, toggle(OUTPUT_1))) == f"{words} -> toggle Hallway light"


@pytest.mark.parametrize(
    ("part", "words"),
    [
        (middle("aboveTime", time_s=2), ", and that lasts 2 s"),
        (middle("belowTime", time_s=2), ", and that lasts less than 2 s"),
        (middle("counter", time_s=2, count=1), ", 1 time within 2 s"),
        (middle("negation"), ", and that ends"),
    ],
)
def test_a_middle_function_is_about_all_the_states(part: Json, words: str) -> None:
    trigger = both("or", (BUTTON_1, 1), (BUTTON_2, 1))
    assert added(add(trigger, toggle(OUTPUT_1), middle=part)) == (
        f"any of Button 1 and Button 2 is pressed{words} -> toggle Hallway light"
    )


def test_a_link_reads_as_the_only_time_that_a_rule_runs() -> None:
    members = [{"leaf": FLAG_4}, {"leaf": BUTTON_1, "negated": True}]
    for op in ("and", "or"):
        rule = add(on(BUTTON_4), toggle(OUTPUT_1), link={"op": op, "members": members})
        assert added(rule) == (
            f"Button 4 is pressed, only when Hallway relay flag 5 is on {op} Button 1 is "
            "released -> toggle Hallway light"
        )


@pytest.mark.parametrize(
    ("params", "words"),
    [
        ({"delay_s": 2}, "wait 2 s, then Hallway light on, then off after 5 min"),
        ({"duration_s": 0}, "Hallway light on, and it stays on"),
        (
            {"duration_s": 0, "value": 0, "value_after": 1},
            "Hallway light off, and it stays off (the later value, on, is not used)",
        ),
        (
            {"duration_s": 0, "delay_s": 2},
            "wait 2 s, then Hallway light on, and it stays on",
        ),
        ({"value": 0, "value_after": 1}, "Hallway light off, then on after 5 min"),
    ],
)
def test_a_timed_action_tells_its_steps(params: Json, words: str) -> None:
    timed = action("bin", "TIME", "SET", OUTPUT_1, **{**TIMED, **params})
    assert added(add(on(BUTTON_4), timed)) == f"Button 4 is pressed -> {words}"


def test_a_time_of_0_keeps_all_targets_in_the_first_state() -> None:
    timed = action(
        "bin", "TIME", "SET", OUTPUT_0, OUTPUT_1, **{**TIMED, "duration_s": 0}
    )
    assert added(add(on(BUTTON_4), timed)) == (
        "Button 4 is pressed -> Porch light and Hallway light on, and they stay on"
    )


@pytest.mark.parametrize(
    ("kind", "sub_function", "leaf", "params", "words"),
    [
        ("bin", "OFF_IF_ON", OUTPUT_1, TIMED, "Hallway light off if on, else on"),
        (
            "u8",
            "TOGGLE",
            DIMMER_0,
            {
                "value": 9,
                "value_final": 0,
                "delay_s": 0,
                "speed_up": 1,
                "speed_down": 1,
            },
            "toggle Lounge lights dimmer 1 at level 9 of 255",
        ),
    ],
)
def test_a_time_of_0_has_no_known_meaning_in_other_actions(
    kind: str, sub_function: str, leaf: str, params: Json, words: str
) -> None:
    timed = action(kind, "TIME", sub_function, leaf, **{**params, "duration_s": 0})
    assert added(add(on(BUTTON_4), timed)).startswith(
        f"Button 4 is pressed -> {words}, with a stored time of 0"
    )


def color(sub_function: str, *leaves: str, **levels: float) -> str:
    """What a rule sets a color strip to."""
    given = {**dict.fromkeys(COLOR, 0), "step_size": 1, **levels}
    function = "TIME" if "duration_s" in levels else "BASIC"
    rule = add(on(BUTTON_4), action("rgbw", function, sub_function, *leaves, **given))
    return added(rule).removeprefix("Button 4 is pressed -> ")


def test_a_strip_with_every_color_at_level_0_is_off() -> None:
    assert color("SET", *STRIP_LEAVES) == f"{STRIP} off (fades in steps of 1)"


def test_a_color_action_tells_the_levels_of_the_colors_that_it_drives() -> None:
    assert color("SET", COLOR_0) == f"{STRIP} at red 0 (fades in steps of 1)"
    assert color("SET", COLOR_1, COLOR_3, green=5) == (
        f"{STRIP} at green 5 and white 0 (fades in steps of 1)"
    )
    assert color("SET", COLOR_0, blue=200) == (
        f"{STRIP} at red 0 (also stores blue 200, which it does not drive) (fades in "
        "steps of 1)"
    )


def test_a_timed_color_action_tells_the_later_levels_too() -> None:
    timed = {
        **{f"{name}_final": 0 for name in COLOR},
        "delay_s": 0,
        "step_size_final": 1,
        "duration_s": 15,
    }
    fades = " (fades in steps of 1, then of 1)"
    assert color("SET", COLOR_0, **timed, red=9) == (
        f"{STRIP} at red 9, then at red 0 after 15 s{fades}"
    )
    held = {**timed, "green": 8, "blue_final": 7}
    assert color("TOGGLE", COLOR_0, **held) == (
        f"toggle {STRIP} at red 0, then at red 0 after 15 s (also stores green 8 and "
        f"later blue 7, which it does not drive){fades}"
    )
    at_once = {**timed, "duration_s": 0, "red": 9}
    assert color("SET", COLOR_0, **at_once) == (
        f"{STRIP} at red 9, with a stored time of 0{fades}"
    )
    assert color("SET", COLOR_0, **{**at_once, "red_final": 3}) == (
        f"{STRIP} at red 9, with a stored time of 0 (the later value is at red 3){fades}"
    )


def test_a_roller_time_and_a_delay_show() -> None:
    moves = action("rol", "TIME", "CLOSE_STOP", ROLLER_1, delay_s=1, roller_time=4)
    assert added(add(on(BUTTON_4), moves)) == (
        f"Button 4 is pressed -> wait 1 s, then close {BLIND_2}, or stop it when it "
        "moves (roller time 4)"
    )


# --- a part without plain words -------------------------------------------------


def stored(**parts: Any) -> ConditionRecord:
    """A relay rule on button 1 that toggles output 0, with other parts."""
    given: Json = {
        "trigger": PANEL,
        "broadcast_type": IN_OUT_STATES,
        "function": 0,
        "terms": (TermSpec(0, 2, 1, 1),),
        "destination": FIRST_OUTPUT,
        "action_function": 0,
        "action_data": b"\x02\x01",
    }
    return build_record(**{**given, **parts})


NOTE = "Square brackets hold Designer's own names"


@pytest.mark.parametrize(
    ("rule", "words"),
    [
        (
            stored(destination=0x50),
            "Button 1 is pressed -> an action that cannot be read",
        ),
        (
            stored(action_function=5),
            "Button 1 is pressed -> [bin] that cannot be read",
        ),
        (
            stored(action_function=1, action_data=b"\x01\x01\x01\x00" + bytes(6)),
            (
                "Button 1 is pressed -> [bin TIME TOGGLE] on Porch light with value 1, "
                "value_after 0, delay_s 0, duration_s 0"
            ),
        ),
        (
            stored(action_data=b"\x01\x00"),
            "Button 1 is pressed -> nothing on",
        ),
        (
            stored(terms=(TermSpec(3, 2, 3, 1),)),
            (
                "the mix of Button 1 and Button 2 is unclear [and1byte; byte 2, mask 3, "
                "op notEqual, value 1] -> toggle Porch light"
            ),
        ),
        (
            stored(terms=(TermSpec(0, 2, 0, 0),)),
            "something on Hallway panel (0xBEEF) is unclear [and1byte; byte 2, mask 0, op equal, value 0] -> toggle Porch light",
        ),
        (
            stored(terms=()),
            (
                "Hallway panel (0xBEEF) sends any message 14 [and1byte] -> toggle Porch "
                "light"
            ),
        ),
        (
            stored(trigger=0xABCD, broadcast_type=FLAG_STATES),
            (
                "0xABCD flag 1 is unreadable [message 128, byte 2, bit 0] [and1byte; byte 2, "
                "mask 1, op equal, value 1] -> toggle Porch light"
            ),
        ),
        (
            stored(broadcast_type=99),
            (
                "something on Hallway panel (0xBEEF) is unreadable [message 99] [and1byte; "
                "byte 2, mask 1, op equal, value 1] -> toggle Porch light"
            ),
        ),
        (
            stored(middle_function=3),
            "Button 1 is pressed [differentPrevState] -> toggle Porch light",
        ),
        (
            stored(links=b"\x00\x07"),
            (
                "Button 1 is pressed, only when Hallway relay flag 5 is on and link entry 7 "
                "is missing -> toggle Porch light"
            ),
        ),
        (
            stored(extra_types=b"\x24"),
            (
                "Button 1 is pressed, and it also listens to message 36 of the same module "
                "-> toggle Porch light"
            ),
        ),
        (
            stored(extra_types=b"\x24\x25"),
            (
                "Button 1 is pressed, and it also listens to messages 36 and 37 of the same "
                "module -> toggle Porch light"
            ),
        ),
        (heard(9), "event 9 is sent -> toggle Porch light"),
        (
            stored(
                trigger=None,
                broadcast_type=0,
                function=2,
                terms=(TermSpec(0, 2, 0xFF, 9),),
            ),
            (
                "an event is sent, and its number cannot be read [first value 9] -> "
                "toggle Porch light"
            ),
        ),
        (
            stored(trigger=None, broadcast_type=0, function=2, terms=()),
            "an event is sent, and its number cannot be read -> toggle Porch light",
        ),
        (
            stored(
                trigger=SENSOR,
                broadcast_type=41,
                terms=(TermSpec(0, 4, 1, 0),),
            ),
            "Porch sensor [MOTION_BITS] 1 is off -> toggle Porch light",
        ),
        (
            stored(destination=SEND_EVENT, action_data=b"\x05\x09\x07"),
            "Button 1 is pressed -> send event 2309 (and data that is not shown)",
        ),
    ],
)
def test_a_part_without_plain_words_shows_the_names_of_the_graph(
    rule: ConditionRecord, words: str
) -> None:
    assert reads(rule) == words


def test_an_unread_link_shows_its_place() -> None:
    links = link_entry(0xABCD, FLAG_STATES, 2, 3, negated=True)
    assert reads(stored(links=b"\x00"), relay_links=links) == (
        "Button 1 is pressed, only when 0xABCD flag 4 is unreadable [not message 128, "
        "byte 2, bit 3] -> toggle Porch light"
    )


def test_the_text_explains_its_brackets_only_when_it_has_some() -> None:
    assert NOTE in plan(add(on(MOTION), toggle(OUTPUT_3))).preview
    named = [replace(OBJECTS[1], name="Lamp [old]")]
    text = plan(EDIT_1, on_=snapshot(objects=named)).preview
    assert '-> toggle "Lamp [old]"\n' in text
    assert NOTE not in text


# --- names ----------------------------------------------------------------------


def test_a_leaf_takes_its_name_from_an_object_then_a_channel_then_its_place() -> None:
    names = channel_name(OUTPUT_NAME, 1, "Channel two") + channel_name(
        OUTPUT_NAME, 2, "Channel three"
    )
    rule = add(on(BUTTON_4), toggle(OUTPUT_1, OUTPUT_2, OUTPUT_3, output(4)))
    assert added(rule, snapshot(relay_descriptions=names)) == (
        "Button 4 is pressed -> toggle Hallway light, Channel three and Hallway relay "
        "outputs 4 and 5"
    )
    objects = [SnapshotObject(9, None, "przekaznik", OUTPUT_1), *OBJECTS]
    assert added(add(on(BUTTON_4), toggle(OUTPUT_1)), snapshot(objects=objects)) == (
        "Button 4 is pressed -> toggle Hallway light"
    )


def test_two_leaves_with_one_name_show_their_places() -> None:
    objects = [replace(OBJECTS[0], name="Button 4"), OBJECTS[1]]
    assert added(add(on(BUTTON_4), toggle(OUTPUT_0)), snapshot(objects=objects)) == (
        "Button 4 (Hallway panel input 4) is pressed -> toggle Button 4 (Hallway relay "
        "output 1)"
    )


def twins(**parts: Any) -> LogicSnapshot:
    """The kit with a relay that also has simple flags."""
    return with_device(
        0,
        snapshot(**parts),
        supportedFunctions=b64(bytes([OUT_BIN, 8, SIMPLE_FLAG, 32])),
    )


def test_two_kinds_of_flag_have_words_of_their_own() -> None:
    texts = [
        plan(edit(ref(1), trigger=on(leaf)), on_=twins()).preview
        for leaf in (flag(10), simple_flag(10))
    ]
    assert "now: Hallway relay flag 11 is on -> " in texts[0]
    assert "now: Hallway relay simple flag 11 is on -> " in texts[1]


# The in/out functions and the other functions with words that the kit lacks.
MORE_FUNCTIONS = {
    600: ("IN_OUT_BIN_STATE", {1: "in", 2: "out"}),
    601: ("R14_BIN_IN_OUT", {1: "in", 2: "out"}),
    602: ("OC_U8_CNT", {0: None}),
    603: ("IO_TYPE_BACKLIGHT_RGBW", {0: None}),
    604: ("LED_WW_CNT", {0: None, 1: "Power", 2: None}),
}


@pytest.mark.parametrize("name", [None, "Lamp"])
def test_no_two_leaves_of_a_module_share_their_words(name: str | None) -> None:
    functions = {
        sf_id: (sf.name, {0: None} | {n: s.name for n, s in sf.sub_functions.items()})
        for sf_id, sf in CATALOGUE.special_functions.items()
    } | MORE_FUNCTIONS
    leaves = {
        leaf_key(0, RELAY, sf_id, sub, io): {
            "module": f"0x{RELAY:X}",
            "function": function,
            "sub_function": sub_name,
            "objects": [],
            "can_name": name,
        }
        for sf_id, (function, subs) in functions.items()
        for sub, sub_name in subs.items()
        for io in range(6)
        # An in/out function has no channel outside its two halves.
        if sub or "IN_OUT" not in function
    }
    words = Phrases({**document(snapshot()), "leaves": leaves})
    texts = Counter(map(words.leaf, leaves))
    assert len(texts) == len(leaves), texts.most_common(3)


@pytest.mark.parametrize(
    ("broadcast_type", "term", "words"),
    [
        (COVER_POSITIONS, TermSpec(2, 2, 0xFF, 50), "Blind 1 position is above 50"),
        (COVER_SLATS, TermSpec(2, 2, 0xFF, 50), "Blind 1 slat is above 50"),
        (COVER_MOVEMENTS, TermSpec(0, 2, 3, 1), "Blind 1 movement is 1"),
        (COVER_LOCKS, TermSpec(0, 2, 3, 1), "Blind 1 lock is 1"),
    ],
)
def test_the_parts_of_a_cover_have_words_of_their_own(
    broadcast_type: int, term: TermSpec, words: str
) -> None:
    rule = stored(trigger=BLIND_USER, broadcast_type=broadcast_type, terms=(term,))
    names = b64(channel_name(COVER_NAME, 0, "Blind 1"))
    taken = with_device(BLIND_ROW, relay(rule), descriptions=names)
    text = plan(edit(ref(0), disabled=True), on_=taken).preview
    assert f"  ~ #0  was: {words} -> toggle Porch light\n" in text
    moves = action("rol", "TIME", "OPEN_ABSOLUTELY", ROLLER_0, **COVER)
    assert added(add(on(BUTTON_4), moves), taken).endswith("-> open Blind 1")


def test_a_strip_gives_its_name_to_its_colors() -> None:
    strip = [*OBJECTS, SnapshotObject(70, "Sofa strip", "rgbw", COLOR_0)]
    taken = lights(snapshot(objects=strip))
    lit = {
        "combine": "or",
        "predicates": [
            {"leaf": leaf, "op": "greater", "value": 0} for leaf in STRIP_LEAVES
        ],
    }
    assert added(add(lit, toggle(OUTPUT_1)), taken).startswith(
        "any of Sofa strip red, green, blue and white is above 0 -> "
    )
    green = add(on(COLOR_1, 9, "greater"), toggle(OUTPUT_1))
    assert added(green, taken).startswith("Sofa strip green is above 9 -> ")
    sets = action("rgbw", "BASIC", "SET", COLOR_1, **{**COLOR, "green": 3}, step_size=1)
    assert added(add(on(BUTTON_4), sets), taken).startswith(
        "Button 4 is pressed -> Sofa strip at green 3 (also stores red 9 and blue 7"
    )


def test_a_name_shows_its_place_when_an_unused_channel_has_it_too() -> None:
    """No rule and no object uses output 7, and button 9 is another module's."""
    names = channel_name(OUTPUT_NAME, 3, "Lamp") + channel_name(OUTPUT_NAME, 7, "Lamp")
    taken = snapshot(relay_descriptions=names)
    rule = add(on(BUTTON_4), toggle(OUTPUT_3))
    assert added(rule, taken).endswith("toggle Lamp (Hallway relay output 4)")
    names = channel_name(OUTPUT_NAME, 3, "Button 9")
    assert added(rule, snapshot(relay_descriptions=names)).endswith(
        "toggle Button 9 (Hallway relay output 4)"
    )
    # A name that reads like the place of another channel.
    names = channel_name(OUTPUT_NAME, 3, "Hallway relay output 5")
    assert added(rule, snapshot(relay_descriptions=names)).endswith(
        'toggle "Hallway relay output 5" (Hallway relay output 4)'
    )


GROUP_WORDS = "Hallway relay output"  # of the relay's outputs without a name


def test_a_target_with_the_words_of_the_unnamed_ones_stays_in_the_text() -> None:
    taken = snapshot(relay_descriptions=channel_name(OUTPUT_NAME, 3, GROUP_WORDS))
    rule = add(on(BUTTON_4), toggle(*map(output, (3, 4, 5))))
    assert added(rule, taken) == (
        'Button 4 is pressed -> toggle "Hallway relay output" and Hallway relay outputs '
        "5 and 6"
    )


def test_a_state_with_the_words_of_the_unnamed_ones_stays_in_the_text() -> None:
    taken = snapshot(relay_descriptions=channel_name(OUTPUT_NAME, 3, GROUP_WORDS))
    trigger = both("and", *((output(io), 1) for io in (3, 4, 5)))
    assert added(add(trigger, toggle(OUTPUT_1)), taken).startswith(
        '"Hallway relay output" and Hallway relay outputs 5 and 6 are all on -> '
    )


def counted_leaves(text: str) -> int:
    """How many leaves a list names, where a quoted name is one leaf and
    `outputs 4 to 6` is three."""
    items = re.split(r", | and ", re.sub(r'"[^"]*"', "name", text))
    spans = [re.search(r"(\d+) to (\d+)$", item) for item in items]
    return sum(1 if s is None else int(s[2]) - int(s[1]) + 1 for s in spans)


def test_a_list_names_as_many_leaves_as_the_rule_has() -> None:
    names = [
        None,
        "Lamp",
        "Hallway relay",
        GROUP_WORDS,
        f"{GROUP_WORDS}s",
        f"{GROUP_WORDS} 5",
        f"{GROUP_WORDS}s 4 to 6",
        "6",
        "5 to 7",
    ]
    leaves = [output(io) for io in range(3, 7)]
    graph = dict(document(snapshot()))
    rule = graph["conditions"][0]
    state = {"op": "equal", "value": 1, "unit": None, "bit": 0}
    states = [{**state, "leaf": leaf} for leaf in leaves]
    targets = [{"leaf": leaf} for leaf in leaves]
    rule = {
        **rule,
        "trigger": {**rule["trigger"], "predicates": states},
        "action": {**rule["action"], "targets": targets},
    }
    entry = graph["leaves"][OUTPUT_0]
    for given in product(names, repeat=len(leaves)):
        named = zip(leaves, given, strict=True)
        graph["leaves"] = {
            leaf: {**entry, "objects": [], "can_name": name} for leaf, name in named
        }
        starts, runs = Phrases(graph).rule(rule)
        assert counted_leaves(starts.removesuffix(" are all on")) == 4, starts
        assert counted_leaves(runs.removeprefix("toggle ")) == 4, runs


def test_two_modules_with_equal_words_for_a_flag_show_their_macs() -> None:
    supported = b64(bytes([SIMPLE_FLAG, 32]))
    taken = with_device(PANEL_ROW, supportedFunctions=supported, name=b64(b"Hall"))
    with_device(0, taken, name=b64(b"Hall simple"))
    states = [on(flag(4)), on(leaf_key(0, PANEL, SIMPLE_FLAG, 0, 4))]
    assert [added(add(state, toggle(OUTPUT_1)), taken) for state in states] == [
        "Hall simple (0xC0DE) flag 5 is on -> toggle Hallway light",
        "Hall (0xBEEF) simple flag 5 is on -> toggle Hallway light",
    ]


def test_two_values_named_like_the_clock_are_not_a_time() -> None:
    names = [
        replace(OBJECTS[0], name="the hour"),
        replace(OBJECTS[1], name="the minute"),
    ]
    graph = document(snapshot(objects=names))
    state = {"op": "equal", "unit": None, "bit": None}
    states = [
        {**state, "leaf": OUTPUT_0, "value": 7},
        {**state, "leaf": OUTPUT_1, "value": 5},
    ]
    rule = graph["conditions"][0]
    rule = {**rule, "trigger": {**rule["trigger"], "predicates": states}}
    assert sentence(rule, graph).startswith("the hour is 7 and the minute is 5 -> ")


def test_a_leaf_that_a_trigger_tests_twice_stands_twice() -> None:
    twice = stored(terms=(TermSpec(0, 2, 1, 1), TermSpec(0, 2, 1, 1)))
    assert reads(twice) == (
        "Button 1 is pressed and Button 1 is pressed -> toggle Porch light"
    )


def test_a_name_that_only_the_change_uses_does_not_change_another_rule() -> None:
    """The new rule is the first one to use the second leaf named `Lamp`."""
    names = channel_name(OUTPUT_NAME, 2, "Lamp") + channel_name(OUTPUT_NAME, 3, "Lamp")
    made = plan(
        add(on(BUTTON_4), toggle(OUTPUT_3)),
        edit(ref(2), action=toggle(OUTPUT_2)),
        on_=snapshot(relay_descriptions=names),
    )
    assert "was: Button 3 is pressed, only when Hallway relay flag 5 is on\n" in (
        made.preview
    )
    assert made.preview.count("Lamp (Hallway relay output 3)") == 2
    alone = plan(
        add(on(BUTTON_4), toggle(OUTPUT_3)), on_=snapshot(relay_descriptions=names)
    )
    assert "~" not in alone.preview


def test_modules_with_one_name_or_none_show_their_macs() -> None:
    same = with_device(BLIND_ROW, name=b64(b"Hallway relay"))
    assert added(add(on(BUTTON_4), toggle(OUTPUT_3)), same).endswith(
        "toggle Hallway relay (0xC0DE) output 4"
    )
    bare = with_device(0, name="")
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_3)), on_=bare).preview
    assert text.startswith("Module: 0xC0DE, 3 rules -> 4\n")
    assert "-> toggle 0xC0DE output 4\n" in text


@pytest.mark.parametrize(
    "name",
    ["Łazienka żółta", "Lamp (hall) 1", "Lamp #1", "A/B & C's 5%", "Sandy orchid"],
)
def test_a_plain_name_stands_in_a_sentence_as_it_is(name: str) -> None:
    taken = snapshot(objects=[replace(OBJECTS[1], name=name)])
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_1), name), on_=taken).preview
    assert f"        -> toggle {name}\n" in text
    assert f'        name: "{name}"\n' in text


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Hall, left", '"Hall, left"'),
        ("Lamp -> off", '"Lamp -> off"'),
        ("Lamp (disabled)", '"Lamp (disabled)"'),
        ("Lamp and fan", '"Lamp and fan"'),
        ("Lamp or fan", '"Lamp or fan"'),
        ("Lamp; fan", '"Lamp; fan"'),
        ('The "big" one', r'"The \"big\" one"'),
        ("Hall\nModule: Alarm, 0 rules", r'"Hall\nModule: Alarm, 0 rules"'),
        ("a\r\t\x1b[2J\u2028\u202eb\\n", r'"a\r\t\x1b[2J\u2028\u202eb\\n"'),
        (" ", '" "'),
    ],
)
def test_a_name_that_could_break_the_text_stands_in_quotes_on_one_line(
    name: str, shown: str
) -> None:
    taken = snapshot(objects=[replace(OBJECTS[1], name=name)])
    taken.device_list["devices"][0]["name"] = b64(name.encode())
    rule = add(on(BUTTON_4), toggle(OUTPUT_1), name)
    text = plan(rule, on_=taken).preview
    assert text.startswith(f"Module: {shown} (0xC0DE), 3 rules -> 4\n")
    assert f"        -> toggle {shown}\n        name: {shown}\n" in text
    assert text.replace("\n", "").isprintable()


def test_lines_break_at_100_characters() -> None:
    names = b"".join(
        channel_name(OUTPUT_NAME, io, f"A lamp with a rather long name {io}")
        for io in range(2, 8)
    )
    rules = [
        add(on(BUTTON_4), toggle(*map(output, range(2, 8))), "word " * 30),
        edit(ref(2), action=toggle(*map(output, range(2, 8)))),
    ]
    lines = plan(*rules, on_=snapshot(relay_descriptions=names)).preview.split("\n")
    assert max(map(len, lines)) in range(90, 101)
    first = next(n for n, line in enumerate(lines) if "now: " in line)
    assert lines[first + 1].startswith("             -> toggle A lamp")
    assert re.match(" {16}[^ ]", lines[first + 2])


# --- what stays hidden, and what a byte changes ---------------------------------


def _texts(value: object) -> set[str]:
    if isinstance(value, Mapping):
        return {t for item in value.values() for t in _texts(item)}
    if isinstance(value, list):
        return {t for item in value for t in _texts(item)}
    return {str(value)}


def test_the_text_holds_no_value_that_the_graph_masks() -> None:
    rows = [
        integration(
            1, 60001, akcja="url_execute", ipAddr="https://joe:pw77@cam.example/key55"
        ),
        integration(2, 60001, akcja="bash_function", ipAddr="unlock --code 8642"),
        integration(3, 60001, akcja="push", value1="Secret words", ipAddr="legacy99"),
        integration(4, 60001, akcja="sonos_play", ipAddr="10.11.12.13"),
    ]
    unread = stored(destination=0x50, action_data=b"\x7b\x7c")
    taken = with_device(
        BLIND_ROW,
        hears_a_refresh(integrations=rows),
        conditions=b64(container(unread)),
    )
    text = plan(add(on(BUTTON_1), send(60001), "Call"), on_=taken).preview
    text = " ".join(text.split())
    assert "integration 1 event 60001 is sent -> url_execute: calls " in text
    assert "https://***@cam.example/***, and this tool cannot tell" in text
    assert "0xB11D#0 Button 1 is pressed -> an action that cannot be read" in text
    shown, secret = (
        _texts(
            [
                document(taken, reveal=reveal)[key]
                for key in ("integrations", "conditions")
            ]
        )
        for reveal in (False, True)
    )
    hidden = {value for value in secret - shown if len(value) > 3}
    assert {"unlock --code 8642", "Secret words", "legacy99", "10.11.12.13"} <= hidden
    assert not [value for value in hidden if value in text]
    for word in ("pw77", "key55", "8642", "joe"):
        assert word not in text


# --- the rules of a module ------------------------------------------------------


def test_the_rules_of_some_modules_read_as_in_a_preview() -> None:
    taken = snapshot(
        relay_conditions=container(pressed(1, group=7), pressed(4, 3, disabled=True)),
        # Output 7 has the name too, and no rule uses it.
        relay_descriptions=channel_name(OUTPUT_NAME, 3, "Lamp")
        + channel_name(OUTPUT_NAME, 7, "Lamp"),
    )
    assert render_rules(taken, CATALOGUE, [RELAY, BLIND]) == (
        "Module: Hallway relay (0xC0DE), 2 rules\n"
        "  #0  Button 1 is pressed -> toggle Porch light\n"
        '      group: "Ground floor"\n'
        "  #1  Button 4 is pressed -> toggle Lamp (Hallway relay output 4) (disabled)\n"
        "Module: Bedroom blinds (0xB11D), 0 rules\n"
    )


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"conditions": None}, "the rules of module 0xC0DE cannot be read: the cond"),
        ({"conditions": "DwwA"}, "the rules of module 0xC0DE cannot be read: "),
        ({"macProd": BLIND}, "the device list has no entry for module 0xC0DE"),
    ],
)
def test_a_module_whose_rules_cannot_be_read_has_no_text(
    fields: Json, reason: str
) -> None:
    taken = with_device(RELAY_ROW, **fields)
    with pytest.raises(AmpioError, match=f"^{reason}"):
        render_rules(taken, CATALOGUE, [SENSOR, RELAY])
    # The rules of the other modules do not depend on it.
    assert render_rules(taken, CATALOGUE, [SENSOR]).startswith("Module: Porch sensor")


def test_links_that_cannot_be_read_do_not_hide_the_rules() -> None:
    taken = with_device(RELAY_ROW, linkedConditions=None)
    text = render_rules(taken, CATALOGUE, [RELAY])
    assert "Button 1 is pressed -> toggle Porch light" in text
    assert "link entry 0 is missing" in text


def test_the_rules_of_a_module_hold_no_masked_value() -> None:
    taken = snapshot()
    shown = render_rules(taken, CATALOGUE, [ALARM])
    assert shown.startswith("Module: Alarm gateway (0xA1A1), 1 rule\n  #0  event 77 ")
    secret = _texts([document(taken, reveal=True)["conditions"]])
    hidden = secret - _texts([document(taken)["conditions"]])
    assert hidden
    assert not [value for value in hidden if value in shown]


def test_the_function_of_a_secret_action_stays_masked() -> None:
    graph = document(snapshot())
    rule = {
        **graph["conditions"][0],
        "action": {
            **graph["conditions"][3]["action"],
            "type": "JablotronPin",
            "function": "***",
            "sub_function": "***",
        },
    }
    assert sentence(rule, graph) == (
        "Button 1 is pressed -> [JablotronPin *** ***] on Alarm gateway [JABLOTRON "
        "6 Zone] 1"
    )


def test_every_byte_that_the_graph_shows_changes_the_sentence() -> None:
    rule = add(
        on(BUTTON_2),
        action("bin", "TIME", "SET", OUTPUT_1, **TIMED),
        middle=middle("aboveTime", time_s=1),
        link=linked(FLAG_4),
        group=7,
    )
    (raw,) = records(plan(rule, on_=snapshot(relay_conditions=b"")))

    def shows(data: bytes) -> tuple[str, Json]:
        graph = document(snapshot(relay_conditions=data))
        found = graph["conditions"][0]
        # A lone state means the same whether it joins others by `and` or `or`.
        trigger = {
            k: v
            for k, v in found["trigger"].items()
            if k in ("source", "predicates", "extra_types")
        }
        means = {**{part: found[part] for part in RUNS}, "trigger": trigger}
        return sentence(found, graph), means

    text, means = shows(raw)
    changed = Counter[int]()
    for place, old in enumerate(raw):
        for new in {0, 255, old ^ 1, old ^ 2, old ^ 4, old ^ 0x80} - {old}:
            data = raw[:place] + bytes([new]) + raw[place + 1 :]
            graph = document(snapshot(relay_conditions=data))
            if not any(c["module"] == f"0x{RELAY:X}" for c in graph["conditions"]):
                continue
            found = shows(data)
            assert (found[0] != text) == (found[1] != means), (place, new)
            changed[place] += found[0] != text
    # The trigger, the middle function, the link and every byte of the action.
    assert {4, 5, 6, 7, 11, 14, 15, 17, 18, *range(19, len(raw))} <= {
        place for place, count in changed.items() if count
    }


def test_the_text_comes_from_the_bytes_and_not_from_the_change_file() -> None:
    """The plan was asked for output 3, and its bytes drive output 1."""
    asked = plan(add(on(BUTTON_4), toggle(OUTPUT_3)))
    other = plan(add(on(BUTTON_4), toggle(OUTPUT_1)))
    wrong = replace(asked, modules=other.modules)
    (write,) = other.modules
    after = document(snapshot(relay_conditions=write.after.conditions))
    moved = {ref(n): ref(n) for n in range(3)}
    text = render(wrong, document(snapshot()), after, moved=moved, asked=())
    assert "-> toggle Hallway light\n" in text
    assert text == other.preview


def test_a_changed_rule_that_no_operation_names_shows() -> None:
    made = plan(DELETE_0)
    (write,) = made.modules
    broken = container(pressed(2, 3), RELAY_RULES[2])
    wrong = replace(
        made, modules=(replace(write, after=replace(write.after, conditions=broken)),)
    )
    after = document(snapshot(relay_conditions=broken))
    moved = {ref(0): None, ref(1): ref(0), ref(2): ref(1)}
    text = render(wrong, document(snapshot()), after, moved=moved, asked=())
    assert "  ~ #0  was #1: Button 2 is pressed -> toggle Hallway light\n" in text
    assert (
        "        now:    Button 2 is pressed -> toggle Hallway relay output 4\n" in text
    )


# --- what else a change touches -------------------------------------------------


def warnings(text: str, heading: str) -> list[str]:
    """The items under the first such heading, each on one line."""
    lines = text.split("\n")
    start = next((n for n, line in enumerate(lines) if line.strip() == heading), None)
    if start is None:
        return []
    pad = re.match(" *", lines[start])
    assert pad is not None
    items: list[str] = []
    for line in lines[start + 1 :]:
        if not line.startswith(pad[0] + "  "):
            break
        if line.startswith(pad[0] + "   "):
            items[-1] += f" {line.strip()}"
        else:
            items.append(line.strip())
    return items


SAME_TRIGGER, SAME_TARGET = "Also on this trigger:", "Also drives this output:"


def test_the_other_rules_on_the_trigger_and_on_the_output_are_named() -> None:
    taken = relay(
        pressed(4, 0),
        pressed(5, 3),
        pressed(4, 3),
        pressed(4, 1, disabled=True),
    )
    short = add(on(BUTTON_4), toggle(OUTPUT_3), middle=middle("belowTime", time_s=1))
    text = plan(short, on_=taken).preview
    assert warnings(text, SAME_TRIGGER) == [
        "0xC0DE#0  Button 4 is pressed -> toggle Porch light",
        "0xC0DE#2  Button 4 is pressed -> toggle Hallway relay output 4",
    ]
    # The rule on both the trigger and the output stands above.
    assert warnings(text, SAME_TARGET) == [
        "0xC0DE#1  Button 5 is pressed -> toggle Hallway relay output 4",
    ]


def test_two_changed_rules_name_each_other_once() -> None:
    up = action("rol", "TIME", "OPEN_ABSOLUTELY", ROLLER_0, delay_s=0, roller_time=0)
    rules = add(on(BUTTON_4), toggle(OUTPUT_3)), add(on(BUTTON_4), up)
    text = plan(*rules).preview
    assert text.count(SAME_TRIGGER) == 1
    assert warnings(text.split("Module: Bedroom")[1], SAME_TRIGGER) == [
        "0xC0DE#3  Button 4 is pressed -> toggle Hallway relay output 4"
    ]
    # A disabled rule names the later one, because that one does not name it.
    off = plan(edit(ref(1), disabled=True), add(on(BUTTON_2), toggle(OUTPUT_3)))
    assert off.preview.count(SAME_TRIGGER) == 1
    assert warnings(off.preview, SAME_TRIGGER) == [
        "0xC0DE#3  Button 2 is pressed -> toggle Hallway relay output 4"
    ]


def test_a_new_name_alone_gives_no_warning() -> None:
    taken = relay(pressed(4, 0), pressed(4, 1))
    assert SAME_TRIGGER in plan(edit(ref(0), disabled=True), on_=taken).preview
    assert SAME_TRIGGER not in plan(edit(ref(0), description="Up"), on_=taken).preview


def test_a_rule_that_can_start_itself_shows_its_loop() -> None:
    off = action("bin", "BASIC", "OFF", OUTPUT_1)
    long = add(on(OUTPUT_1), off, middle=middle("aboveTime", time_s=1800))
    assert (
        "        Possible loop: this rule can start itself again.\n"
        in plan(long).preview
    )
    pair = add(on(OUTPUT_0), toggle(OUTPUT_3)), add(on(OUTPUT_3), toggle(OUTPUT_0))
    text = plan(*pair).preview
    assert (
        "        Its output can start:\n"
        "          0xC0DE#4  Hallway relay output 4 is on -> toggle Porch light\n"
        "        Possible loop: this rule can start itself again, through 0xC0DE#4.\n"
    ) in text
    assert text.count("Possible loop") == 2
    assert "Possible loop" not in plan(add(on(BUTTON_4), toggle(OUTPUT_3))).preview


def test_a_loop_through_a_scene_names_the_scene() -> None:
    taken = snapshot(
        integrations=[
            integration(5, 60001, akcja="run_scene", ipAddr="Evening", wartosc=2)
        ],
        scenes=[scene(4, "set/64/turnOn")],
    )
    text = plan(add(on(OUTPUT_0), send(60001)), on_=taken).preview
    assert warnings(text, EVENT_STARTS) == [
        "integration 5  event 60001 is sent -> run_scene: runs the scene Evening",
    ]
    heading = (
        "Possible loop: this rule can start itself again, through integration 5 and "
        "scene 4:"
    )
    assert warnings(text, heading) == ["scene 4  Evening"]


def test_a_timed_rule_with_its_own_output_in_its_link_shows_a_loop() -> None:
    unless_on = {"op": "and", "members": [{"leaf": OUTPUT_3, "negated": True}]}
    timed = action("bin", "TIME", "SET", OUTPUT_3, **TIMED)
    loop = "        Possible loop: this rule can start itself again.\n"
    assert loop in plan(add(on(FLAG_4), timed, link=unless_on)).preview
    turns_on = {**toggle(OUTPUT_3), "sub_function": "ON"}
    assert "loop" not in plan(add(on(FLAG_4), turns_on, link=unless_on)).preview


EVENT_STARTS, FLAG_STARTS = "Its event starts:", "Its flag can start:"
OUTPUT_STARTS = "Its output can start:"


def test_what_the_event_of_a_rule_starts_is_named() -> None:
    taken = with_device(
        BLIND_ROW,
        snapshot(
            integrations=[
                integration(
                    1, 60001, akcja="url_execute", ipAddr="http://door.example"
                ),
                integration(2, 60001, akcja="bash_function", ipAddr="reboot now"),
                integration(3, 60001),
                integration(4, 60002, akcja="bash_function"),
            ]
        ),
        conditions=b64(container(heard(9, b"\x61\xea", SEND_EVENT))),
    )
    text = plan(add(on(BUTTON_4), send(9)), on_=taken).preview
    assert warnings(text, EVENT_STARTS) == [
        "0xB11D#0  event 9 is sent -> send event 60001",
        (
            "integration 1  event 60001 is sent -> url_execute: calls http://door.example, "
            "and this tool cannot tell what it does"
        ),
        (
            "integration 2  event 60001 is sent -> bash_function: runs a shell command on "
            "the M-SERV, and this tool cannot tell what it does"
        ),
        "integration 3  event 60001 is sent -> push",
    ]


@pytest.mark.parametrize(
    ("kind", "mode", "words"),
    [
        ("run_scene", 2, "runs the scene Evening"),
        ("undo_scene", 1, "undoes the scene with the ident Evening"),
        ("off_scene", 0, "turns off every scene with Evening in its name"),
    ],
)
def test_a_scene_integration_names_its_scenes(kind: str, mode: int, words: str) -> None:
    row = integration(5, 60001, akcja=kind, ipAddr="Evening", wartosc=mode)
    text = plan(
        add(on(BUTTON_4), send(60001)),
        on_=snapshot(
            integrations=[row],
            scenes=[{**scene(4, "set/64/turnOn"), "sceneIdent": "Evening"}],
        ),
    ).preview
    assert warnings(text, EVENT_STARTS) == [
        f"integration 5  event 60001 is sent -> {kind}: {words}"
    ]


def test_an_integration_on_the_number_of_a_written_flag_is_named() -> None:
    rows = [
        integration(1, 5, wymuszenie="zbocze_narastajace"),
        integration(2, 6, wymuszenie="zbocze_opadajace"),
    ]
    text = plan(
        add(on(BUTTON_4), toggle(FLAG_5)), on_=snapshot(integrations=rows)
    ).preview
    assert warnings(text, FLAG_STARTS) == [
        "integration 1  flag number 5, counted from 0 or 1, goes on -> push",
        "integration 2  flag number 6, counted from 0 or 1, goes off -> push",
    ]


def fires(leaf_io: int, number: int, **parts: Any) -> ConditionRecord:
    """A relay rule that starts on a flag and sends an event."""
    return stored(
        trigger=RELAY,
        broadcast_type=FLAG_STATES,
        terms=(TermSpec(0, 2 + leaf_io // 8, 1 << leaf_io % 8, 1 << leaf_io % 8),),
        destination=SEND_EVENT,
        action_function=1,
        action_data=number.to_bytes(2, "little"),
        **parts,
    )


CALLS = integration(1, 60001, akcja="url_execute", ipAddr="http://door.example/open")
CALL = (
    "integration 1  event 60001 is sent -> url_execute: calls http://door.example/***, "
    "and this tool cannot tell what it does"
)


def test_what_a_written_flag_starts_is_named_with_the_nearest_first() -> None:
    needs = pressed(5, 6, links=b"\x00")
    rules = [needs, fires(4, 60001), fires(5, 60002), pressed(6, disabled=True)]
    rows = [CALLS, integration(2, 60001), integration(3, 60002)]
    taken = relay(*rules, integrations=rows)
    text = plan(add(on(BUTTON_4), toggle(FLAG_4)), on_=taken).preview
    assert warnings(text, FLAG_STARTS) == [
        (
            "0xC0DE#0  Button 5 is pressed, only when Hallway relay flag 5 is on -> toggle "
            "Hallway relay output 7"
        ),
        "0xC0DE#1  Hallway relay flag 5 is on -> send event 60001",
        CALL,
        "integration 2  event 60001 is sent -> push",
    ]
    assert "60002" not in text and "Through" not in text
    stopped = relay(fires(4, 60001, disabled=True), integrations=rows)
    text = plan(add(on(BUTTON_4), toggle(FLAG_4)), on_=stopped).preview
    assert "can start" not in text


SETS_FLAG_6 = stored(
    trigger=RELAY,
    terms=(TermSpec(0, 5, 8, 8),),
    destination=FLAG_BITS,
    action_data=b"\x01" + (1 << 5).to_bytes(4, "little"),
)


def test_what_a_written_output_starts_leads_on() -> None:
    taken = relay(SETS_FLAG_6, fires(5, 60001), integrations=[CALLS])
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_3)), on_=taken).preview
    assert warnings(text, OUTPUT_STARTS) == [
        "0xC0DE#0  Hallway relay output 4 is on -> Hallway relay flag 6 on",
        "0xC0DE#1  Hallway relay flag 6 is on -> send event 60001",
        CALL,
    ]


def test_a_rule_stands_under_one_heading_only() -> None:
    """The first rule shares the button, the second one the output, and both read the
    output too."""
    link = link_entry(RELAY, IN_OUT_STATES, 5, 3)
    off = stored(trigger=RELAY, terms=(TermSpec(0, 5, 8, 8),), action_data=b"\x00\x08")
    rules = [pressed(4, links=b"\x00"), off, SETS_FLAG_6]
    taken = relay(*rules, relay_links=link)
    text = plan(add(on(BUTTON_4), toggle(OUTPUT_3)), on_=taken).preview
    for heading, rule in (
        (SAME_TRIGGER, "0xC0DE#0"),
        (SAME_TARGET, "0xC0DE#1"),
        (OUTPUT_STARTS, "0xC0DE#2"),
    ):
        (item,) = warnings(text, heading)
        assert item.startswith(f"{rule}  ")
        assert text.count(rule) == 1


def test_what_a_scene_leads_to_shows_with_the_way_to_it() -> None:
    rows = [
        integration(5, 60001, akcja="run_scene", ipAddr="Evening", wartosc=2),
        integration(6, 60002),
    ]
    lit = stored(
        trigger=RELAY,
        terms=(TermSpec(0, 5, 1, 1),),
        destination=SEND_EVENT,
        action_function=1,
        action_data=b"\x62\xea",
    )
    taken = relay(lit, integrations=rows, scenes=[scene(4, "set/64/turnOn")])
    text = plan(add(on(BUTTON_4), send(60001)), on_=taken).preview
    ran = "integration 5  event 60001 is sent -> run_scene: runs the scene Evening"
    assert warnings(text, EVENT_STARTS) == [ran]
    heading = "Through integration 5, scene 4 and 0xC0DE#0 this can also start:"
    assert warnings(text, heading) == [
        "scene 4  Evening",
        "0xC0DE#0  Porch light is on -> send event 60002",
        "integration 6  event 60002 is sent -> push",
    ]


def test_an_integration_that_an_event_starts_shows_once() -> None:
    taken = snapshot(integrations=[CALLS])
    text = plan(add(on(BUTTON_4), send(60001)), on_=taken).preview
    assert text.count("integration 1") == 1
    assert "Through" not in text


def test_a_rule_that_the_plan_leaves_disabled_starts_nothing() -> None:
    rule = add(on(BUTTON_4), send(60001), disabled=True)
    text = plan(rule, on_=snapshot(integrations=[CALLS])).preview
    assert "-> send event 60001 (disabled)\n" in text
    assert "integration" not in text
    behind = relay(fires(5, 60001), integrations=[CALLS])
    text = plan(add(on(BUTTON_4), toggle(FLAG_5), disabled=True), on_=behind).preview
    assert "integration" not in text


SHARED = "Shared name: "


def test_an_equal_rule_on_another_module_is_renamed_too() -> None:
    """The two rules are equal but for the module that sends the event."""
    rule = pressed(5, event=9)
    row = data_row(1, stored_key(rule, b""), created=1, description="Bell")
    taken = with_device(
        BLIND_ROW, relay(rule, data=[row]), conditions=b64(container(rule))
    )
    renames = edit(ref(0), description="Chime")
    text = plan(renames, on_=taken).preview
    assert text.endswith(
        f"{SHARED}these rules equal a changed one, so their names change too:\n"
        "  0xB11D#0  Button 5 is pressed -> send event 9\n"
        '    name: "Bell" -> "Chime"\n'
    )
    assert SHARED not in plan(edit(ref(0), disabled=True), on_=taken).preview
    # The other module is written too, so the name shows with its own rules.
    written = plan(renames, add(on(BUTTON_4), send(8, BLIND)), on_=taken).preview
    assert written.count(SHARED) == 1
    assert (
        "  ~ #0  Button 5 is pressed\n"
        "        -> send event 9\n"
        '        name: "Bell" -> "Chime"\n'
        f"        {SHARED}this rule equals a changed one, so its name changes too.\n"
    ) in written.split("Module: Bedroom")[1]
    # Both rules are named by the change.
    both_named = plan(renames, edit(ref(0, BLIND), description="Chime"), on_=taken)
    assert SHARED not in both_named.preview


def test_an_equal_rule_on_the_same_module_is_renamed_too() -> None:
    twice = relay(RELAY_RULES[0], RELAY_RULES[0])
    text = plan(edit(ref(0), description="Up"), on_=twice).preview
    first, second = text.split("  ~ #1  ")
    assert SHARED not in first
    assert '        name: "Porch by button" -> "Up"\n        Shared name: ' in second


def test_rules_that_hear_a_refresh_are_named_until_they_are_gone() -> None:
    heading = "Connecting can start these rules, because they hear event 254:\n"
    rules = relay(
        heard(254), heard(254, b"\x02\x02"), heard(254, b"\x02\x04"), heard(9)
    )
    stops = delete(ref(0)), edit(ref(1), disabled=True)
    text = plan(*stops, on_=rules).preview
    assert text.endswith(
        f"{heading}"
        "  0xC0DE#0 (deleted here)  event 254 is sent -> toggle Porch light\n"
        "  0xC0DE#0  event 254 is sent -> toggle Hallway light\n"
        "  0xC0DE#1  event 254 is sent -> toggle Night light\n"
    )
    assert heading not in plan(DELETE_0).preview
    stopped = stored(
        trigger=None,
        disabled=True,
        broadcast_type=0,
        function=2,
        terms=(TermSpec(0, 2, 0xFFFF, 254),),
    )
    assert heading not in plan(ADD_TOGGLE, on_=relay(stopped)).preview
    starts = plan(edit(ref(0), disabled=False), on_=relay(stopped)).preview
    assert f"{heading}  0xC0DE#0  event 254 is sent -> toggle Porch light\n" in starts


UNREAD = "Rules that cannot be read: "


# --- what a save starts ---------------------------------------------------------

_CAN_RUN = "  These rules can run then: "


def can_run(text: str) -> list[str]:
    """The rules of a one-module preview that its save can start."""
    assert text.count(SAVING) == 1
    after = text.split(f"{SAVING}\n")[1]
    if not after.startswith(_CAN_RUN):
        assert "can run then" not in text
        return []
    line = re.split(r"\n(?!    )", after.removeprefix(_CAN_RUN))[0]
    return re.sub(r"\s*\n\s*", " ", line).split(", ")


def test_a_save_names_the_rules_that_wait_on_a_state_by_their_new_place() -> None:
    made = plan(
        add(on(OUTPUT_1), {**toggle(OUTPUT_3), "sub_function": "ON"}),
        add(on(FLAG_4), toggle(OUTPUT_2)),
        add(on(OUTPUT_1), {**toggle(OUTPUT_0), "sub_function": "ON"}, disabled=True),
    )
    assert can_run(made.preview) == ["#3", "#4 (toggle)"]
    live = snapshot(relay_conditions=made.modules[0].after.conditions)
    assert can_run(plan(DELETE_0, on_=live).preview) == ["#2", "#3 (toggle)"]
    # The rule runs on the save that enables it, and not on the one that disables it.
    assert can_run(plan(edit(ref(5), disabled=False), on_=live).preview)[2:] == ["#5"]
    assert can_run(plan(edit(ref(3), disabled=True), on_=live).preview) == [
        "#4 (toggle)"
    ]


@pytest.mark.parametrize(
    ("rule", "named"),
    [
        (pressed(4), False),
        (stored(terms=(TermSpec(0, 2, 3, 3),)), False),
        (stored(terms=(TermSpec(0, 2, 3, 1),)), False),
        (stored(function=1, terms=(TermSpec(3, 2, 3, 0),)), False),
        (stored(terms=(TermSpec(0, 2, 1, 0),)), True),
        (stored(terms=(TermSpec(0, 2, 3, 0),)), True),
        (stored(function=1, terms=(TermSpec(3, 2, 3, 1),)), True),
        (stored(terms=(TermSpec(0, 2, 1, 0), TermSpec(0, 5, 1, 1))), True),
        (stored(terms=(TermSpec(3, 2, 3, 1),)), True),
        (stored(terms=(TermSpec(0, 2, 4, 4), TermSpec(3, 2, 3, 1))), False),
        (stored(terms=(TermSpec(3, 2, 3, 0),)), False),
        (stored(terms=(TermSpec(4, 2, 3, 0),)), True),
        (stored(trigger=RELAY), True),
        (pressed(4, links=b"\x00"), False),
        (heard(9), False),
        (heard(9, operator=NOT_EQUAL), True),
        (stored(terms=(TermSpec(0, 5, 1, 1),)), True),
        (stored(terms=(TermSpec(0, 2, 1, 1), TermSpec(0, 5, 1, 1))), True),
        (stored(terms=(TermSpec(0, 2, 0, 0),)), True),
        (stored(terms=()), True),
        (stored(broadcast_type=99), True),
        (stored(trigger=RELAY, broadcast_type=FLAG_STATES), True),
        (stored(extra_types=b"\x24"), True),
    ],
    ids=[
        "a pressed input",
        "two pressed inputs",
        "a pressed and a released input",
        "a pressed input or another one",
        "a released input",
        "two released inputs",
        "a pressed input or a released one",
        "a released input and an output",
        "a mix that is true with no input pressed",
        "a pressed input and that mix",
        "a mix that needs a pressed input",
        "a mix with an operator that has no meaning",
        "an input that the module lacks",
        "an input with a link",
        "an event",
        "every event but one",
        "an output",
        "an input and an output",
        "no leaf",
        "any message",
        "an unknown message",
        "a flag",
        "an input and another message",
    ],
)
def test_a_simple_rule_that_needs_a_pressed_input_or_an_event_is_not_named(
    rule: ConditionRecord, named: bool
) -> None:
    text = plan(DELETE_0, on_=relay(pressed(1), rule)).preview
    assert can_run(text) == (["#0 (toggle)"] if named else [])


_RELEASED = stored(terms=(TermSpec(0, 2, 1, 0),))


@pytest.mark.parametrize(
    ("rule", "named"),
    [
        (stored(), True),
        (_RELEASED, False),
        (stored(terms=(TermSpec(0, 2, 3, 1),)), True),
        (stored(function=1, terms=(TermSpec(3, 2, 3, 1),)), False),
        (stored(terms=(TermSpec(4, 2, 3, 0),)), True),
        (stored(terms=(TermSpec(0, 5, 1, 1),)), True),
        (stored(trigger=RELAY, broadcast_type=FLAG_STATES), True),
        (heard(9), True),
        (heard(9, operator=NOT_EQUAL), True),
    ],
    ids=[
        "a pressed input",
        "a released input",
        "a pressed and a released input",
        "a pressed input or a released one",
        "an operator that has no meaning",
        "an output",
        "a flag",
        "an event",
        "every event but one",
    ],
)
def test_a_rule_with_negation_is_named_unless_its_trigger_is_true_at_rest(
    rule: ConditionRecord, named: bool
) -> None:
    text = plan(DELETE_0, on_=relay(pressed(1), with_middle(rule, NEGATION))).preview
    assert can_run(text) == (["#0 (toggle)"] if named else [])


@pytest.mark.parametrize("function", [0, NEGATION])
@pytest.mark.parametrize("rule", [stored(), _RELEASED])
def test_a_rule_that_copies_its_trigger_is_named_whatever_the_trigger_reads(
    rule: ConditionRecord, function: int
) -> None:
    copies = with_middle(replace(rule, action_data=b"\x03\x01"), function)
    assert can_run(plan(DELETE_0, on_=relay(pressed(1), copies)).preview) == ["#0"]
    waits = replace(heard(9), action_data=b"\x03\x01", flags=0x60, tail=b"")
    assert can_run(plan(DELETE_0, on_=relay(pressed(1), waits)).preview) == []


@pytest.mark.parametrize("function", MIDDLE_TAIL)
def test_a_middle_function_without_a_known_rule_is_named_whatever_the_trigger_reads(
    function: int,
) -> None:
    def named(rule: ConditionRecord) -> bool:
        taken = relay(pressed(1), with_middle(rule, function))
        return bool(can_run(plan(DELETE_0, on_=taken).preview))

    # The simple one, aboveTime, counter, belowTime and aboveTimeLong.
    waits_for_the_trigger = function in {0, 1, 2, 5, 8}
    assert named(stored()) != waits_for_the_trigger
    assert named(_RELEASED) == (function != NEGATION)
    # Designer gives each event trigger the function 6.
    assert named(heard(9)) != (waits_for_the_trigger or function == EVENT_ONLY)
    assert named(heard(9, operator=NOT_EQUAL)) != (function == EVENT_ONLY)


@pytest.mark.parametrize(
    ("kind", "function", "sub_function"), [key for key in ACTIONS if key[2]]
)
def test_an_action_that_a_second_run_undoes_is_marked(
    kind: str, function: str, sub_function: str
) -> None:
    leaves, params, _ = ACTIONS[kind, function, sub_function]
    rule = add(on(FLAG_4), action(kind, function, sub_function, *leaves, **params))
    marked = {"TOGGLE", "OFF_IF_ON", "OFF_SET_ON_TIME", "START_STOP_START"}
    (found,) = can_run(plan(rule, on_=lights()).preview)
    assert found.endswith(" (toggle)") == (sub_function in marked)


def test_a_toggle_without_words_of_its_own_is_marked_too() -> None:
    timed = stored(
        trigger=RELAY,
        broadcast_type=FLAG_STATES,
        action_function=1,
        action_data=b"\x01\x01\x01\x00" + bytes(6),
    )
    text = plan(DELETE_0, on_=relay(pressed(1), timed)).preview
    assert "[bin TIME TOGGLE]" in reads(timed)
    assert can_run(text) == ["#0 (toggle)"]


def test_an_event_is_no_toggle() -> None:
    made = plan(add(on(FLAG_4), send(9)), on_=relay())
    assert can_run(made.preview) == ["#0"]


def test_a_save_of_names_alone_starts_nothing() -> None:
    waits = stored(trigger=RELAY, broadcast_type=FLAG_STATES)
    text = plan(edit(ref(0), description="Up"), on_=relay(waits)).preview
    assert "Memory after saving" in text
    assert "Saving starts" not in text
    assert "can run then" not in text


def test_a_save_of_links_alone_starts_the_rules_too() -> None:
    made = plan(DELETE_0)
    (write,) = made.modules
    links = RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5)
    more = replace(write, after=replace(write.before, links=links))
    graph = document(snapshot(relay_links=links))
    text = render(
        replace(made, modules=(more,)), document(snapshot()), graph, moved={}, asked=()
    )
    assert can_run(text) == []


def test_each_written_module_names_its_own_rules() -> None:
    text = plan(
        add(on(FLAG_4), toggle(OUTPUT_3)),
        add(on(FLAG_4), action("rol", "TIME", "OPEN_ABSOLUTELY", ROLLER_0, **COVER)),
    ).preview
    relay_text, blind_text = text.split("Module: ")[1:]
    assert can_run(relay_text) == ["#3 (toggle)"]
    assert can_run(blind_text) == ["#0"]


@pytest.mark.parametrize("others", range(4))
def test_a_long_list_of_rules_breaks_between_two_rules(others: int) -> None:
    toggles = stored(trigger=RELAY, broadcast_type=FLAG_STATES)
    rules = [replace(toggles, action_data=b"\x01\x01")] * others + [toggles] * 20
    text = plan(ADD_TOGGLE, on_=relay(*rules)).preview
    marks = ["" if n < others else " (toggle)" for n in range(len(rules))]
    assert can_run(text) == [f"#{n}{mark}" for n, mark in enumerate(marks)]
    lines = text.split("\n")
    assert max(map(len, lines)) <= 100
    assert not any(line.lstrip().startswith("(toggle)") for line in lines)
    assert "\xa0" not in text


def test_places_with_unread_rules_are_named_in_one_line() -> None:
    taken = with_device(SENSOR_ROW, protocol=25)
    with_device(PANEL_ROW, taken, conditions=b64(b"\x03\x03\x00\x03\x03\x00"))
    with_device(LIGHTS_ROW, taken, macProd=PANEL)
    # The rules of a module without a readable names field are read.
    with_device(BLIND_ROW, taken, descriptions="?")
    row = {**integration(1, 5), "nrFlagi": "5"}
    taken = replace(taken, flag_conditions={"List": [integration(3, 60001), row]})
    text = " ".join(plan(ADD_TOGGLE, on_=taken).preview.split())
    said = (
        f"{UNREAD}Hallway panel (0xBEEF), Porch sensor (0xFACE), device entry 6 and "
        "integration row 1. The check for paths to the alarm does not cover them."
    )
    assert text.endswith(said)
    flagged = plan(ADD_NIGHT, flags=[new_flag()], on_=taken).preview
    assert " ".join(flagged.split()).endswith(
        f"{said} One of them could already use the new flag."
    )
    assert UNREAD not in plan(ADD_TOGGLE).preview


def test_a_new_flag_shows_its_slot_from_1_and_its_name() -> None:
    names = channel_name(FLAG_NAME, 0, "Taken")
    dusk = add(on({"flag": "dusk"}), toggle(OUTPUT_1))
    text = plan(
        ADD_NIGHT,
        dusk,
        flags=[new_flag(), new_flag("Dusk, late", flag_id="dusk")],
        on_=snapshot(relay_descriptions=names),
    ).preview
    assert '  New flag: slot 2, "Night"\n  New flag: slot 3, "Dusk, late"\n' in text
    assert "  + #3  Night is on\n" in text


def test_new_findings_that_are_no_errors_show_in_the_words_of_the_text() -> None:
    copies = action("bin", "BASIC", "REWRITE", OUTPUT_1)
    text = plan(add(on(BUTTON_4), copies), add(on(BUTTON_4), send(9))).preview
    assert " ".join(text.split()).endswith(
        "New finding on 0xC0DE#1 and 0xC0DE#3: Enabled rules write Hallway light 2 "
        "times, and at least one of these writes copies a state. New finding on "
        "0xC0DE#4: An enabled rule fires event 9, and no rule or integration with an "
        "event trigger hears it."
    )
    quiet = snapshot(
        relay_conditions=container(pressed(4, event=60001)),
        integrations=[integration(7, 60001)],
    )
    text = " ".join(plan(DELETE_0, on_=quiet).preview.split())
    assert "New finding on integration 7: The integration waits for event 60001" in text
    assert "no enabled rule fires it." in text
    # The stored fault is not new, and the row of the old name stays on purpose.
    again = relay(pressed(4, event=9), RELAY_RULES[0])
    assert "New finding" not in plan(edit(ref(1), disabled=True), on_=again).preview


# --- a real capture -------------------------------------------------------------

_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_the_rules_of_a_real_capture_have_sentences() -> None:
    """Prints how many rules have plain words only, and the names of the forms
    that have none."""
    assert _SNAPSHOT is not None and _BUNDLE is not None
    taken = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    graph = decode(taken, catalogue, library="test").document
    plain = 0
    forms: Counter[str] = Counter()
    for condition in graph["conditions"]:
        text = re.sub(r'"(?:\\.|[^"\\])*"', "", sentence(condition, graph))
        assert " -> " in text
        # Each form without its values: up to a comma or a semicolon.
        found = {name.strip() for name in re.findall(r"\[([^\];,]*)", text)}
        plain += not found
        forms.update(re.sub(r"\d+$", "<n>", name) for name in found)
    print(f"\n{len(graph['conditions'])} rules, {plain} in plain words only")
    for form, count in sorted(forms.items()):
        print(f"{count:5} [{form}]")
    assert plain
