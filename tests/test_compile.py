"""Rules compiled to condition records, and records changed part by part."""

from __future__ import annotations

import base64
import json
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, Literal

import pytest
from logic_write_kit import (
    ALARM,
    ALARM_INPUT_48,
    BLIND,
    BLIND_FLAG_0,
    BLIND_USER,
    BUTTON_1,
    BUTTON_3,
    BUTTON_4,
    BUTTON_9,
    CATALOGUE,
    CLOCK,
    CLOCK_DAY_NIGHT,
    CLOCK_HOUR,
    CLOCK_MINUTE,
    CLOCK_STATES,
    COLOR_0,
    COLOR_1,
    COLOR_STATES,
    DIMMER_0,
    DIMMER_1,
    DIMMER_LEVEL,
    FIRST_OUTPUT,
    FLAG,
    FLAG_4,
    FLAG_5,
    FLAG_BITS,
    FLAG_STATES,
    IN_BIN,
    IN_OUT,
    IN_OUT_STATES,
    INPUT,
    LIGHTS,
    LUX,
    LUX_STATES,
    MONTH,
    MOTION,
    MOTION_STATES,
    OUT_BIN,
    OUTPUT_0,
    OUTPUT_3,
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
    SERVER,
    ZONE_INPUT_STATES_48,
    flag,
    link_entry,
    output,
    snapshot,
)

from ampio_mqtt.logic import (
    Catalogue,
    decode,
    extract_catalogue,
    load_snapshot,
)
from ampio_mqtt.logic._actions import Action, ActionDecoder
from ampio_mqtt.logic._change import (
    CHANGE_SCHEMA,
    ActionSpec,
    Edit,
    LinkMemberSpec,
    LinkSpec,
    MiddleSpec,
    PredicateSpec,
    RuleSpec,
    TriggerSpec,
    load_change,
)
from ampio_mqtt.logic._codec import (
    MIDDLE_FUNCTION_NAMES,
    ConditionRecord,
    LinkTable,
    TermSpec,
    build_record,
    decode_record,
    encode_record,
    split_container,
)
from ampio_mqtt.logic._compile import RuleCompiler
from ampio_mqtt.logic._graph_conditions import (
    action_json,
    link_json,
    middle_json,
    trigger_json,
)
from ampio_mqtt.logic._leaves import leaf_key
from ampio_mqtt.logic._link_table import CompileError
from ampio_mqtt.logic._modulemap import (
    LeafTrees,
    ModuleAction,
    ModuleMap,
    ModuleMaps,
    build_module_maps,
)
from ampio_mqtt.logic._pack_action import PackedAction, pack_action
from ampio_mqtt.logic._pack_trigger import PackedTrigger, pack_trigger
from ampio_mqtt.logic._triggers import BroadcastTrigger, Predicate, TriggerResolver

type Join = Literal["and", "or"]
type State = tuple[str, str, float]  # leaf, operator, value


def _maps(supported: dict[int, Sequence[tuple[int, int]]] | None = None) -> ModuleMaps:
    """The installation's maps, with other ``(function, count)`` pairs for the
    modules that ``supported`` names by factory mac."""
    devices = snapshot().device_list["devices"]
    for device in devices:
        pairs = (supported or {}).get(device["macProd"])
        if pairs is not None:
            raw = bytes(byte for pair in pairs for byte in pair)
            device["supportedFunctions"] = base64.b64encode(raw).decode()
    return build_module_maps(devices, CATALOGUE)


MAPS = _maps()
TREES = LeafTrees(CATALOGUE)

UNKNOWN_MAC = 0xABCD  # no module of the installation has it

# The operators, as a term stores them.
EQUAL, LESS, GREATER, NOT_EQUAL = 0, 1, 2, 3


# --- pack_trigger -----------------------------------------------------------


def _trigger(combine: Join, *states: tuple[str, float] | State) -> TriggerSpec:
    """A trigger on ``(leaf, value)`` pairs, which test equal, and on
    ``(leaf, operator, value)`` states."""
    whole = [
        state if len(state) == 3 else (state[0], "equal", state[1]) for state in states
    ]
    return TriggerSpec(combine, tuple(PredicateSpec(*state) for state in whole))


def _pack(spec: TriggerSpec, maps: ModuleMaps = MAPS) -> PackedTrigger:
    return pack_trigger(spec, maps, LeafTrees(CATALOGUE), CATALOGUE)


def _read_back(packed: PackedTrigger, maps: ModuleMaps = MAPS) -> TriggerSpec:
    """The trigger that a record with ``packed`` tests."""
    record = packed.record()
    resolver = TriggerResolver(maps, CATALOGUE, LeafTrees(CATALOGUE))
    trigger = resolver.trigger(record)
    assert isinstance(trigger, BroadcastTrigger)
    predicates = []
    for state in trigger.states:
        assert isinstance(state, Predicate) and state.in_tree
        predicates.append(PredicateSpec(state.leaf, state.op, state.value))
    return TriggerSpec(record.combine, tuple(predicates))


def test_and_packs_the_wanted_on_bits_with_equal() -> None:
    packed = _pack(_trigger("and", (BUTTON_3, 1), (BUTTON_4, 0)))
    assert (packed.source, packed.broadcast_type) == (PANEL, IN_OUT_STATES)
    assert packed.function == 0
    assert packed.terms == (TermSpec(EQUAL, 2, mask=0x0C, value=0x04),)


def test_or_packs_the_wanted_off_bits_with_not_equal() -> None:
    packed = _pack(_trigger("or", (BUTTON_3, 1), (BUTTON_4, 1)))
    assert packed.function == 1
    assert packed.terms == (TermSpec(NOT_EQUAL, 2, mask=0x0C, value=0x00),)
    packed = _pack(_trigger("or", (BUTTON_3, 1), (BUTTON_4, 0)))
    assert packed.terms == (TermSpec(NOT_EQUAL, 2, mask=0x0C, value=0x08),)


def test_on_off_leaves_give_one_term_per_byte_in_byte_order() -> None:
    spec = _trigger("and", (BUTTON_9, 1), (BUTTON_4, 0), (BUTTON_1, 1))
    assert _pack(spec).terms == (
        TermSpec(EQUAL, 2, mask=0x09, value=0x01),
        TermSpec(EQUAL, 3, mask=0x01, value=0x01),
    )
    assert _pack(replace(spec, combine="or")).terms == (
        TermSpec(NOT_EQUAL, 2, mask=0x09, value=0x08),
        TermSpec(NOT_EQUAL, 3, mask=0x01, value=0x00),
    )


def test_inputs_and_outputs_of_one_module_share_a_broadcast() -> None:
    maps = _maps({RELAY: ((IN_BIN, 4), (OUT_BIN, 8))})
    spec = _trigger("and", (OUTPUT_3, 1), (leaf_key(0, RELAY, IN_OUT, INPUT, 1), 1))
    packed = _pack(spec, maps)
    assert packed.terms == (
        TermSpec(EQUAL, 2, mask=0x02, value=0x02),
        TermSpec(EQUAL, 5, mask=0x08, value=0x08),
    )


@pytest.mark.parametrize(
    ("leaf", "source", "broadcast_type", "byte", "mask"),
    [
        (BUTTON_1, PANEL, IN_OUT_STATES, 2, 0x01),
        (BUTTON_9, PANEL, IN_OUT_STATES, 3, 0x01),
        (OUTPUT_0, RELAY, IN_OUT_STATES, 5, 0x01),
        (FLAG_4, RELAY, FLAG_STATES, 2, 0x10),
        (BLIND_FLAG_0, BLIND_USER, FLAG_STATES, 2, 0x01),
        (MOTION, SENSOR, MOTION_STATES, 4, 0x01),
        # The one layout of this leaf starts at io 48.
        (ALARM_INPUT_48, ALARM, ZONE_INPUT_STATES_48, 2, 0x01),
    ],
)
def test_an_on_off_leaf_packs_to_its_bit(
    leaf: str, source: int, broadcast_type: int, byte: int, mask: int
) -> None:
    packed = _pack(_trigger("and", (leaf, 1)))
    assert packed == PackedTrigger(
        source, broadcast_type, 0, (TermSpec(EQUAL, byte, mask, mask),)
    )


@pytest.mark.parametrize(
    ("leaf", "value", "byte", "mask", "stored"),
    [
        (CLOCK_HOUR, 22, 6, 0x7F, 22),
        (CLOCK_HOUR, 0, 6, 0x7F, 0),
        (CLOCK_MINUTE, 59, 7, 0xFF, 59),
        (CLOCK_DAY_NIGHT, 1, 6, 0x80, 0x80),
        (CLOCK_DAY_NIGHT, 0, 6, 0x80, 0x00),
    ],
)
def test_a_clock_leaf_packs_to_its_field(
    leaf: str, value: int, byte: int, mask: int, stored: int
) -> None:
    assert _pack(_trigger("and", (leaf, value))) == PackedTrigger(
        SERVER, CLOCK_STATES, 0, (TermSpec(EQUAL, byte, mask, stored),)
    )


def test_clock_leaves_give_one_term_each_in_the_order_of_the_rule() -> None:
    spec = _trigger("and", (CLOCK_HOUR, 22), (CLOCK_MINUTE, 0), (CLOCK_DAY_NIGHT, 1))
    packed = _pack(spec)
    assert packed.terms == (
        TermSpec(EQUAL, 6, 0x7F, 22),
        TermSpec(EQUAL, 7, 0xFF, 0),
        TermSpec(EQUAL, 6, 0x80, 0x80),
    )
    assert _read_back(packed) == spec
    assert _pack(replace(spec, combine="or")).function == 1


def test_color_values_give_one_term_per_byte() -> None:
    colors = [leaf_key(0, LIGHTS, RGBW, 0, io) for io in range(4)]
    spec = _trigger("or", *((leaf, "greater", 12) for leaf in colors))
    packed = _pack(spec)
    assert (packed.source, packed.broadcast_type) == (LIGHTS, COLOR_STATES)
    assert packed.function == 1
    assert packed.terms == tuple(
        TermSpec(GREATER, byte, 0xFF, 12) for byte in (2, 3, 4, 5)
    )
    assert _read_back(packed) == spec


@pytest.mark.parametrize(("op", "stored_op"), [("less", LESS), ("greater", GREATER)])
@pytest.mark.parametrize(
    ("value", "stored"),
    [
        (10, 10100),
        (10.0, 10100),
        (32.3, 10323),
        (0, 10000),
        (-1000, 0),
        (5553.5, 65535),
    ],
)
def test_a_sensor_value_packs_in_tenths(
    op: str, stored_op: int, value: float, stored: int
) -> None:
    spec = _trigger("and", (SENSOR_VALUE, op, value))
    packed = _pack(spec)
    assert packed == PackedTrigger(
        SENSOR, LUX_STATES, 2, (TermSpec(stored_op, 2, 0xFFFF, stored),)
    )
    assert _read_back(packed) == spec


def test_sensor_values_sit_two_bytes_apart() -> None:
    maps = _maps({SENSOR: ((LUX, 3),)})
    values = [leaf_key(0, SENSOR, LUX, 0, io) for io in range(3)]
    spec = _trigger("or", *((leaf, "less", 1) for leaf in values))
    packed = _pack(spec, maps)
    assert packed.function == 3
    assert [term.byte_number for term in packed.terms] == [2, 4, 6]
    assert _read_back(packed, maps) == spec


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (_trigger("and", (BUTTON_1, 2)), "trigger.predicates.0..value"),
        (_trigger("and", (BUTTON_1, 0.5)), "trigger.predicates.0..value"),
        (
            _trigger("and", (BUTTON_3, 1), (BUTTON_1, "notEqual", 1)),
            "trigger.predicates.1..op notEqual",
        ),
        (_trigger("and", (CLOCK_HOUR, 24)), "0 to 23"),
        (_trigger("and", (CLOCK_MINUTE, 60)), "0 to 59"),
        (_trigger("and", (CLOCK_DAY_NIGHT, 2)), "0 to 1"),
        (_trigger("and", (CLOCK_HOUR, "greater", 6)), "op greater"),
        (_trigger("and", (leaf_key(0, SERVER, CLOCK, MONTH, 0), 6)), "sub-function 2"),
        (_trigger("and", (COLOR_0, "less", 5)), "op less"),
        (_trigger("and", (COLOR_0, "greater", 256)), "0 to 255"),
        (_trigger("and", (COLOR_0, "greater", 1.5)), "0 to 255"),
        (_trigger("and", (DIMMER_0, "greater", 5)), "MDIM_CNT"),
        (_trigger("and", (SENSOR_VALUE, 10)), "op equal"),
        (_trigger("and", (SENSOR_VALUE, "less", 10.05)), "steps of 0.1"),
        (_trigger("and", (SENSOR_VALUE, "less", 5553.6)), "-1000.0 to 5553.5"),
        (_trigger("and", (SENSOR_VALUE, "less", 1e308)), "-1000.0 to 5553.5"),
        (_trigger("and", (ROLLER_0, 1)), "IO_TYPE_ROLLER"),
        (_trigger("and", (BUTTON_1, 1), (BUTTON_1, 0)), "twice"),
    ],
)
def test_a_trigger_that_is_not_writable_is_refused(
    spec: TriggerSpec, reason: str
) -> None:
    with pytest.raises(CompileError, match=reason):
        _pack(spec)


@pytest.mark.parametrize(
    ("leaf", "reason"),
    [
        (leaf_key(0, PANEL, IN_OUT, INPUT, 9), "not in the source module's tree"),
        (leaf_key(5, RELAY, FLAG, 0, 4), "not in the source module's tree"),
        (leaf_key(0, UNKNOWN_MAC, FLAG, 0, 0), "no module has the leaf's mac"),
    ],
)
def test_a_leaf_that_no_module_has_starts_no_rule(leaf: str, reason: str) -> None:
    with pytest.raises(CompileError, match=f"^{leaf} cannot start a rule: .*{reason}"):
        _pack(_trigger("and", (leaf, 1)))


@pytest.mark.parametrize(
    "spec",
    [
        _trigger("and", (BUTTON_1, 1), (OUTPUT_0, 1)),  # two modules
        # two functions of one module, with terms of one width and of two
        _trigger("and", (OUTPUT_0, 1), (FLAG_5, 1)),
        _trigger("and", (MOTION, 1), (SENSOR_VALUE, "less", 10)),
        _trigger("and", (SENSOR_VALUE, "less", 10), (MOTION, 1)),
        # two broadcasts of one function
        _trigger("and", (ALARM_INPUT_48, 1), (ALARM_INPUT_48[:-2] + "47", 1)),
    ],
)
def test_leaves_of_two_broadcasts_do_not_share_a_trigger(spec: TriggerSpec) -> None:
    with pytest.raises(CompileError, match="one broadcast of one module") as caught:
        _pack(spec)
    assert "link" in str(caught.value) and "flag" in str(caught.value)


def test_values_of_one_byte_and_of_two_do_not_share_a_trigger() -> None:
    maps = _maps({LIGHTS: ((LUX, 1),)})
    lux = leaf_key(0, LIGHTS, LUX, 0, 0)
    spec = _trigger("and", (COLOR_0, "greater", 5), (lux, "less", 10))
    with pytest.raises(CompileError, match="one broadcast of one module"):
        _pack(spec, maps)


def test_a_function_is_known_by_its_member_name() -> None:
    # A function's display name can differ from the name of its member.
    functions = {
        sf_id: replace(function, name=f"SF_{function.name}", sub_functions={})
        for sf_id, function in CATALOGUE.special_functions.items()
    }
    catalogue = replace(CATALOGUE, special_functions=functions)
    spec = _trigger("and", (SENSOR_VALUE, "less", 10))
    assert pack_trigger(spec, MAPS, TREES, catalogue) == _pack(spec)


def test_another_sensor_function_of_the_same_type_is_refused() -> None:
    functions = dict(CATALOGUE.enums["special_function"])
    functions["CO2"] = functions.pop("LUX_IAQ_PRESSURE")
    catalogue = replace(
        CATALOGUE, enums={**CATALOGUE.enums, "special_function": functions}
    )
    with pytest.raises(CompileError, match="the function CO2, sub-function 0, is not"):
        pack_trigger(
            _trigger("and", (SENSOR_VALUE, "less", 10)), MAPS, TREES, catalogue
        )


def test_a_leaf_that_no_layout_reads_back_starts_no_rule() -> None:
    # The layout holds 24 inputs in bytes 2 to 4, and the tree has more.
    maps = _maps({PANEL: ((IN_BIN, 30),)})
    with pytest.raises(CompileError, match="one broadcast of one module"):
        _pack(_trigger("and", (leaf_key(0, PANEL, IN_OUT, INPUT, 25), 1)), maps)


# --- pack_action ------------------------------------------------------------

HOLDERS = MAPS.by_factory_mac


def _action(
    kind: str, function: str, sub_function: str, *targets: str, **params: float
) -> ActionSpec:
    return ActionSpec(kind, function, sub_function, targets, params, None, None)


def _event(number: int, module: int = RELAY) -> ActionSpec:
    return ActionSpec("event", "SEND", None, (), {}, number, module)


def _run(
    packed: PackedAction, holder: ModuleMap, catalogue: Catalogue = CATALOGUE
) -> Action:
    """The action that a record of ``holder`` with ``packed`` runs."""
    return ActionDecoder(catalogue).decode(packed.record(), holder)


TIMED = {"value": 1, "value_after": 0, "delay_s": 0, "duration_s": 300}
RAMP = {
    "value": 255,
    "value_final": 0,
    "delay_s": 0,
    "speed_up": 255,
    "speed_down": 255,
    "duration_s": 0.5,
}
COLOR = {"red": 9, "green": 8, "blue": 7, "white": 6}
COLORS = {
    **COLOR,
    **{f"{name}_final": 0 for name in COLOR},
    "delay_s": 0,
    "step_size": 1,
    "step_size_final": 2,
    "duration_s": 15,
}
ROLLER_PARAMS = {"delay_s": 0, "roller_time": 0}

# Every writable action with a target: the module, the type, the function, the
# sub-functions, the targets and the params.
ACTIONS = [
    (RELAY, "bin", "BASIC", ("OFF", "ON", "TOGGLE", "REWRITE"), OUTPUT_0, {}),
    (RELAY, "bin", "BASIC", ("OFF", "ON", "TOGGLE", "REWRITE"), FLAG_4, {}),
    (RELAY, "bin", "TIME", ("SET", "OFF_IF_ON"), OUTPUT_3, TIMED),
    (LIGHTS, "u8", "TIME", ("TOGGLE", "OFF_SET_ON_TIME"), DIMMER_1, RAMP),
    (LIGHTS, "rgbw", "BASIC", ("SET", "TOGGLE"), COLOR_1, {**COLOR, "step_size": 1}),
    (LIGHTS, "rgbw", "TIME", ("SET", "TOGGLE"), COLOR_0, COLORS),
    (
        BLIND,
        "rol",
        "TIME",
        (
            "START_STOP_START",
            "OPEN_ON_HOLD",
            "CLOSE_ON_HOLD",
            "CLOSE_ABSOLUTELY",
            "OPEN_ABSOLUTELY",
            "CLOSE_STOP",
            "OPEN_STOP",
        ),
        ROLLER_1,
        ROLLER_PARAMS,
    ),
]


@pytest.mark.parametrize(
    ("module", "spec"),
    [
        (module, _action(kind, function, sub_function, target, **params))
        for module, kind, function, sub_functions, target, params in ACTIONS
        for sub_function in sub_functions
    ],
)
def test_a_writable_action_reads_back_as_asked(module: int, spec: ActionSpec) -> None:
    found = _run(pack_action(spec, HOLDERS[module], CATALOGUE), HOLDERS[module])
    assert (found.type, found.function) == (spec.type, spec.function)
    assert found.sub_function == spec.sub_function
    assert found.targets == spec.targets
    assert found.params == spec.params
    assert found.extra == b""


@pytest.mark.parametrize(
    ("module", "spec", "destination", "function", "data"),
    [
        (
            RELAY,
            _action("bin", "BASIC", "TOGGLE", OUTPUT_3, OUTPUT_0),
            FIRST_OUTPUT,
            0,
            "02 09",
        ),
        (
            RELAY,
            _action("bin", "BASIC", "ON", FLAG_4, FLAG_5),
            FLAG_BITS,
            0,
            "01 30000000",
        ),
        (
            RELAY,
            # The sub-function id is 4, and its name is the third one.
            _action("bin", "TIME", "OFF_IF_ON", OUTPUT_0, **TIMED),
            FIRST_OUTPUT,
            1,
            "04 01 01 00 000000 307500",
        ),
        (
            BLIND,
            _action(
                "rol",
                "TIME",
                "CLOSE_ON_HOLD",
                ROLLER_0,
                ROLLER_1,
                delay_s=1.5,
                roller_time=60,
            ),
            FIRST_OUTPUT,
            0,
            "02 03 960000 3c",
        ),
        (
            LIGHTS,
            _action("u8", "TIME", "TOGGLE", DIMMER_1, **RAMP),
            DIMMER_LEVEL,
            0,
            "01 02 ff 00 000000 ff ff 320000",
        ),
        (
            LIGHTS,
            _action("rgbw", "BASIC", "SET", COLOR_1, step_size=5, **COLOR),
            FIRST_OUTPUT,
            6,
            "00 05 02 09080706",
        ),
        (
            LIGHTS,
            _action("rgbw", "TIME", "TOGGLE", COLOR_0, **COLORS),
            FIRST_OUTPUT,
            0,
            "01 01 09080706 00000000 000000 01 02 dc0500",
        ),
    ],
)
def test_an_action_packs_to_its_bytes(
    module: int, spec: ActionSpec, destination: int, function: int, data: str
) -> None:
    packed = pack_action(spec, HOLDERS[module], CATALOGUE)
    assert packed == PackedAction(destination, function, bytes.fromhex(data))


@pytest.mark.parametrize(
    ("outputs", "width"), [(1, 1), (8, 1), (9, 2), (16, 2), (17, 3), (24, 3)]
)
def test_a_target_mask_covers_every_output_of_the_module(
    outputs: int, width: int
) -> None:
    holder = _maps({RELAY: ((OUT_BIN, outputs),)}).by_factory_mac[RELAY]
    last = output(outputs - 1)
    packed = pack_action(_action("bin", "BASIC", "ON", last), holder, CATALOGUE)
    assert len(packed.data) == 1 + width
    assert _run(packed, holder).targets == (last,)


@pytest.mark.parametrize(
    ("number", "function", "data"),
    [
        (1, 0, b"\x01"),
        (255, 0, b"\xff"),
        (256, 1, b"\x00\x01"),
        (59999, 1, b"\x5f\xea"),
        (65535, 1, b"\xff\xff"),
    ],
)
def test_an_event_packs_to_one_byte_or_two(
    number: int, function: int, data: bytes
) -> None:
    packed = pack_action(_event(number), HOLDERS[RELAY], CATALOGUE)
    assert packed == PackedAction(SEND_EVENT, function, data)
    assert _run(packed, HOLDERS[RELAY]).event == number


@pytest.mark.parametrize("seconds", [0, 0.01, 0.29, 0.57, 1.1, 32.3, 300, 167772.15])
def test_an_action_time_reads_back_as_the_requested_one(seconds: float) -> None:
    spec = _action("bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "duration_s": seconds})
    packed = pack_action(spec, HOLDERS[RELAY], CATALOGUE)
    assert _run(packed, HOLDERS[RELAY]).params["duration_s"] == seconds


def test_the_modules_own_destination_goes_before_the_fallback() -> None:
    own = {0x40: ModuleAction(9, FLAG, "bin")}
    holder = replace(HOLDERS[RELAY], actions=own)
    packed = pack_action(_action("bin", "BASIC", "ON", FLAG_4), holder, CATALOGUE)
    assert packed.destination == 0x40


def test_a_fallback_destination_that_the_module_uses_otherwise_is_not_used() -> None:
    own = {FLAG_BITS: ModuleAction(9, IN_OUT, "bin")}
    holder = replace(HOLDERS[RELAY], actions=own)
    with pytest.raises(CompileError, match="no bin action"):
        pack_action(_action("bin", "BASIC", "ON", FLAG_4), holder, CATALOGUE)
    packed = pack_action(_action("bin", "BASIC", "ON", OUTPUT_0), holder, CATALOGUE)
    assert packed.destination == FLAG_BITS


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (_action("bin", "TIME", "TOGGLE", OUTPUT_0, **TIMED), "bin TIME TOGGLE is not"),
        (_action("bin", "CYCLIC", "SET", OUTPUT_0), "bin CYCLIC SET is not writable"),
        (
            ActionSpec("bin", "BASIC", None, (OUTPUT_0,), {}, None, None),
            "bin BASIC is not writable. .*action.sub_function are: OFF, ON",
        ),
        (
            _action("bin", "TIME", "SET", OUTPUT_0, value=1, value_after=0, delay_s=0),
            "action.params lacks duration_s",
        ),
        (
            _action("bin", "BASIC", "ON", OUTPUT_0, duration_s=5),
            "action.params holds duration_s",
        ),
        (
            _action("bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "value": 2}),
            "action.params.value 2 is not a whole number from 0 to 1",
        ),
        (
            _action("bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "delay_s": 0.005}),
            "action.params.delay_s 0.005 is not .* in steps of 0.01",
        ),
        (
            _action("bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "duration_s": -1}),
            "action.params.duration_s -1 is not a number from 0.0 to 167772.15",
        ),
        (
            _action(
                "bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "duration_s": 167772.16}
            ),
            "action.params.duration_s 167772.16",
        ),
        (_action("bin", "BASIC", "ON", OUTPUT_0, OUTPUT_0), "action.targets .* twice"),
        (_action("bin", "BASIC", "ON", OUTPUT_0, FLAG_4), "more than one function"),
        (
            _action("bin", "BASIC", "ON", output(8)),
            "is not a leaf of the rule's module",
        ),
        (_action("bin", "BASIC", "ON", BUTTON_1), "is not a leaf of the rule's module"),
        (_event(0), "action.event 0 is not a whole number from 1 to 65535"),
        (_event(65536), "action.event 65536"),
        (replace(_event(5), sub_function="EMIT"), "event SEND EMIT is not writable"),
        (replace(_event(5), params={"delay_s": 1}), "action.params holds delay_s"),
    ],
)
def test_an_action_that_is_not_writable_is_refused(
    spec: ActionSpec, reason: str
) -> None:
    with pytest.raises(CompileError, match=reason):
        pack_action(spec, HOLDERS[RELAY], CATALOGUE)


def test_a_refusal_does_not_quote_the_function_of_a_secret_action() -> None:
    # The function of a PIN action names the digit.
    pin = _action("JablotronPin", "PIN_ADD_DIGIT7", "DIGIT_SEVEN", OUTPUT_0)
    raw = encode_record(RELAY_RULES[0])
    for refuse in (
        lambda: pack_action(pin, HOLDERS[RELAY], CATALOGUE),
        lambda: _build(_rule(action=pin)),
        lambda: COMPILER.edit(raw, {"action": pin}, HOLDERS[RELAY], TABLE),
    ):
        with pytest.raises(CompileError) as caught:
            refuse()
        assert str(caught.value) == "action.type JablotronPin is not writable"


def test_the_dimmer_set_form_is_refused() -> None:
    with pytest.raises(CompileError, match="u8 TIME SET is not writable"):
        spec = _action("u8", "TIME", "SET", DIMMER_0, **RAMP)
        pack_action(spec, HOLDERS[LIGHTS], CATALOGUE)


def test_an_input_is_not_a_target() -> None:
    holder = _maps({RELAY: ((IN_BIN, 4), (OUT_BIN, 8))}).by_factory_mac[RELAY]
    leaf = leaf_key(0, RELAY, IN_OUT, INPUT, 1)
    with pytest.raises(CompileError, match=f"no bin action that drives {leaf}"):
        pack_action(_action("bin", "BASIC", "ON", leaf), holder, CATALOGUE)


def test_a_module_without_a_map_runs_no_action() -> None:
    devices = snapshot().device_list["devices"]
    devices[0]["protocol"] = 25
    holder = build_module_maps(devices, CATALOGUE).by_factory_mac[RELAY]
    with pytest.raises(CompileError, match="protocol 25"):
        pack_action(_action("bin", "BASIC", "ON", OUTPUT_0), holder, CATALOGUE)


def test_a_name_that_the_catalogue_lacks_is_refused() -> None:
    other_label = replace(CATALOGUE, function_labels={"bin": {0: "SIMPLE"}})
    no_names = {
        key: replace(entry, sub_names=("OFF",))
        for key, entry in CATALOGUE.functions.items()
    }
    spec = _action("bin", "BASIC", "ON", OUTPUT_0)
    for catalogue in (other_label, replace(CATALOGUE, functions=no_names)):
        with pytest.raises(CompileError, match="the catalogue has no bin BASIC ON"):
            pack_action(spec, HOLDERS[RELAY], catalogue)


# --- RuleCompiler -----------------------------------------------------------

NESTED = 0x1407  # a group inside group 7
COMPILER = RuleCompiler(MAPS, TREES, CATALOGUE, groups={7, NESTED, 0x10007})
TABLE = LinkTable(RELAY_LINKS)  # flag 4
TOGGLE_0 = _action("bin", "BASIC", "TOGGLE", OUTPUT_0)
ON_BUTTON_3 = _trigger("and", (BUTTON_3, 1))


def _rule(
    trigger: TriggerSpec = ON_BUTTON_3,
    middle: MiddleSpec | None = None,
    link: LinkSpec | None = None,
    action: ActionSpec = TOGGLE_0,
    disabled: bool = False,
    group: int | None = None,
) -> RuleSpec:
    return RuleSpec(trigger, middle, link, action, disabled, group)


def _link(op: Join, *members: tuple[str, bool]) -> LinkSpec:
    return LinkSpec(op, tuple(LinkMemberSpec(*member) for member in members))


def _build(rule: RuleSpec, table: LinkTable = TABLE) -> tuple[ConditionRecord, bytes]:
    raw, grown = COMPILER.build(rule, COMPILER.holder(rule.action), table)
    return decode_record(raw), grown.raw


def test_a_whole_rule_compiles_to_its_record() -> None:
    rule = _rule(
        middle=MiddleSpec("aboveTime", 1, None),
        link=_link("or", (FLAG_5, True), (FLAG_4, False)),
        disabled=True,
        group=NESTED,
    )
    record, links = _build(rule)
    assert record == build_record(
        trigger=PANEL,
        disabled=True,
        broadcast_type=IN_OUT_STATES,
        id=NESTED,
        links=bytes([1, 0]),
        links_or=True,
        function=0,
        terms=(TermSpec(EQUAL, 2, 0x04, 0x04),),
        middle_function=1,
        middle_seconds=1,
        destination=FIRST_OUTPUT,
        action_function=0,
        action_data=b"\x02\x01",
    )
    assert links == RELAY_LINKS + link_entry(RELAY, FLAG_STATES, 2, 5, negated=True)


def test_a_rule_with_the_two_required_parts_compiles() -> None:
    record, links = _build(_rule())
    assert encode_record(record) == encode_record(
        build_record(
            trigger=PANEL,
            broadcast_type=IN_OUT_STATES,
            function=0,
            terms=(TermSpec(EQUAL, 2, 0x04, 0x04),),
            destination=FIRST_OUTPUT,
            action_function=0,
            action_data=b"\x02\x01",
        )
    )
    assert links == RELAY_LINKS


# --- the middle function


def _middle(record: ConditionRecord) -> MiddleSpec:
    name = MIDDLE_FUNCTION_NAMES[record.middle_function]
    return MiddleSpec(name, record.middle_seconds, record.middle_count)


@pytest.mark.parametrize(
    ("function", "count"), [("aboveTime", None), ("belowTime", None), ("counter", 2)]
)
def test_every_short_time_reads_back_as_the_requested_one(
    function: str, count: int | None
) -> None:
    for tenths in range(1, 256):
        spec = MiddleSpec(function, float(f"{tenths // 10}.{tenths % 10}"), count)
        record, _ = _build(_rule(middle=spec))
        assert _middle(record) == spec


def test_a_long_time_reads_back_as_the_requested_one() -> None:
    times = [float(f"{tenths // 10}.{tenths % 10}") for tenths in range(256, 3000)]
    for seconds in (*times, 1800, 167772.1):
        record, _ = _build(_rule(middle=MiddleSpec("aboveTime", seconds, None)))
        assert _middle(record) == MiddleSpec("aboveTimeLong", seconds, None)
    assert 32.3 in times
    spec = MiddleSpec("aboveTimeLong", 32.3, None)
    assert _middle(_build(_rule(middle=spec))[0]) == spec


@pytest.mark.parametrize("count", [1, 255])
def test_a_counter_keeps_its_count(count: int) -> None:
    spec = MiddleSpec("counter", 0.5, count)
    assert _middle(_build(_rule(middle=spec))[0]) == spec


def test_the_negation_has_no_value() -> None:
    record, _ = _build(_rule(middle=MiddleSpec("negation", None, None)))
    assert (record.middle_function, record.tail) == (4, b"")


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        (MiddleSpec("aboveTime", 0, None), "middle.time_s 0 is not a number from 0.1"),
        (MiddleSpec("aboveTime", 0.05, None), "in steps of 0.1"),
        (MiddleSpec("aboveTime", 32.34, None), "in steps of 0.1"),
        (MiddleSpec("aboveTime", 167772.2, None), "to 167772.1 in"),
        (MiddleSpec("aboveTimeLong", 25.5, None), "from 25.6 to 167772.1"),
        (MiddleSpec("belowTime", 25.6, None), "from 0.1 to 25.5"),
        (MiddleSpec("belowTime", None, None), "middle lacks time_s"),
        (MiddleSpec("counter", 1, None), "middle lacks count"),
        (MiddleSpec("counter", 25.6, 2), "from 0.1 to 25.5"),
        (MiddleSpec("counter", 1, 0), "middle.count 0 is not a whole number from 1 to"),
        (MiddleSpec("counter", 1, 256), "middle.count 256"),
        (MiddleSpec("belowTime", 1, 2), "middle holds count, which belowTime"),
        (MiddleSpec("negation", 1, None), "middle holds time_s, which negation"),
        (MiddleSpec("differentPrev", None, None), "differentPrev is not writable"),
        (MiddleSpec("simple", None, None), "simple is not writable"),
    ],
)
def test_a_middle_function_that_is_not_writable_is_refused(
    spec: MiddleSpec, reason: str
) -> None:
    with pytest.raises(CompileError, match=reason):
        _build(_rule(middle=spec))


# --- the links


def test_a_rule_names_at_most_15_links() -> None:
    members = [(flag(io), False) for io in range(16)]
    record, _ = _build(_rule(link=_link("and", *members[:15])))
    assert len(record.link_indices) == 15
    with pytest.raises(CompileError, match=r"link.members has 16 leaves"):
        _build(_rule(link=_link("and", *members)))


def test_a_leaf_is_linked_once() -> None:
    with pytest.raises(CompileError, match=r"link.members names .* twice"):
        _build(_rule(link=_link("or", (FLAG_4, False), (FLAG_4, True))))


def test_a_value_is_not_linked() -> None:
    with pytest.raises(CompileError, match="cannot be linked"):
        _build(_rule(link=_link("and", (SENSOR_VALUE, False))))


# --- the group


def _device(module: int, **facts: int) -> ModuleMap:
    """One module's map, with other facts."""
    holder = HOLDERS[module]
    assert holder.device is not None
    return replace(holder, device=replace(holder.device, **facts))


@pytest.mark.parametrize(
    ("holder", "supported"),
    [
        (_device(RELAY), True),
        (_device(RELAY, soft=10500), True),
        (_device(RELAY, soft=10499), False),
        (_device(RELAY, protocol=22), False),
        (_device(ALARM), True),  # type 25, board 7, software 1108
        (_device(ALARM, pcb=6, protocol=18), True),
        (_device(ALARM, pcb=5), False),
        (HOLDERS[BLIND], False),  # software 10417
        (replace(HOLDERS[RELAY], device=None), False),
    ],
)
def test_a_group_needs_a_module_that_supports_it(
    holder: ModuleMap, supported: bool
) -> None:
    raw = encode_record(RELAY_RULES[0])
    if supported:
        after, _ = COMPILER.edit(raw, {"group": NESTED}, holder, TABLE)
        assert decode_record(after).id == NESTED
    else:
        with pytest.raises(CompileError, match="does not support groups"):
            COMPILER.edit(raw, {"group": NESTED}, holder, TABLE)


# 0x10007 is a known id, but no record has room for it.
@pytest.mark.parametrize("group", [8, NESTED & 1023 | 0x800, 0x10007, -1])
def test_a_group_is_a_known_id(group: int) -> None:
    with pytest.raises(CompileError, match=f"group {group} is not the id"):
        _build(_rule(group=group))


# --- the holder


def test_the_targets_name_the_holder() -> None:
    assert COMPILER.holder(TOGGLE_0) is HOLDERS[RELAY]
    # The leaves of this module carry another mac than its factory mac.
    roller = _action("rol", "TIME", "OPEN_STOP", ROLLER_0, ROLLER_1, **ROLLER_PARAMS)
    assert COMPILER.holder(roller) is HOLDERS[BLIND]
    assert COMPILER.holder(_event(5, module=BLIND)) is HOLDERS[BLIND]


def test_targets_on_two_modules_are_refused() -> None:
    action = _action("bin", "BASIC", "ON", OUTPUT_0, BLIND_FLAG_0)
    with pytest.raises(CompileError, match="0xC0DE and 0xB11D"):
        COMPILER.holder(action)


def test_a_module_that_the_installation_lacks_holds_no_rule() -> None:
    with pytest.raises(CompileError, match=r"action\.module 0xABCD"):
        COMPILER.holder(_event(5, module=UNKNOWN_MAC))
    leaf = leaf_key(0, UNKNOWN_MAC, FLAG, 0, 0)
    with pytest.raises(CompileError, match=f"action.targets: no module has .*{leaf}"):
        COMPILER.holder(_action("bin", "BASIC", "ON", leaf))


# --- edit

# A held rule in a nested group, linked to flag 4, with bytes that the compiler
# writes in another way: bit 5 of the head, the middle's padding, the high bits
# of the link byte and a target mask one byte wider than the module needs.
FULL_RECORD = ConditionRecord(
    flags=0x17,
    extra_count=None,
    head=bytes([0x20, 0, 0xBE, 0xEF]),
    broadcast_type=IN_OUT_STATES,
    extra_types=b"",
    id_bytes=NESTED.to_bytes(2, "little"),
    link_byte=0x61,
    link_indices=b"\x00",
    function=0,
    data=b"\x82\x04\x04",
    tail=b"\x55\x0a",
    action_head=b"\x00",
    action_data=b"\x02\x01\x00",
)
# Bit 0 of the flags announces links only together with bit 2.
ODD_RECORD = replace(
    FULL_RECORD,
    flags=0x11,
    head=bytes([0xA0, 0, 0xBE, 0xEF]),
    id_bytes=b"",
    link_byte=None,
    link_indices=b"",
)
EXTRA_RECORD = replace(ODD_RECORD, flags=0x1B, extra_count=3, extra_types=b"\x29\x2a")
RECORDS = {"full": FULL_RECORD, "odd": ODD_RECORD, "extra": EXTRA_RECORD}

# A new value for each part.
CHANGES: dict[str, object] = {
    "trigger": _trigger("or", (FLAG_4, 1), (FLAG_5, 1)),
    "middle": MiddleSpec("belowTime", 1.0, None),
    "action": _action("bin", "BASIC", "ON", FLAG_5),
    "disabled": None,  # the opposite of the stored one
    "group": 7,
    "link": _link("and", (FLAG_5, False)),
}
# The slices that belong to each part.
SLICES = {
    "trigger": {
        "head",
        "broadcast_type",
        "function",
        "data",
        "extra_count",
        "extra_types",
    },
    "middle": {"tail"},
    "action": {"action_head", "action_data"},
    "disabled": {"head"},
    "group": {"id_bytes"},
    "link": {"link_byte", "link_indices"},
}


def _edit(
    record: ConditionRecord, parts: Mapping[str, object], table: LinkTable = TABLE
) -> tuple[ConditionRecord, LinkTable]:
    raw, grown = COMPILER.edit(encode_record(record), parts, HOLDERS[RELAY], table)
    return decode_record(raw), grown


def _assert_only_changes(
    before: ConditionRecord, after: ConditionRecord, part: str
) -> None:
    """``after`` differs from ``before``, and only in the slices and the bits of
    ``part``."""
    changed = {
        field.name
        for field in fields(ConditionRecord)
        if getattr(before, field.name) != getattr(after, field.name)
    }
    assert changed
    assert changed - {"flags"} <= SLICES[part]
    assert after.head[0] & 0x20 == before.head[0] & 0x20
    if part != "disabled":
        assert after.disabled == before.disabled
    kept = {"middle": 0x0F, "trigger": 0xF7, "group": 0xF8, "link": 0xF8}.get(part, 255)
    assert after.flags & kept == before.flags & kept


@pytest.mark.parametrize(
    ("name", "part"),
    # Extra types and links together are refused.
    sorted(
        {(name, part) for name in RECORDS for part in CHANGES} - {("extra", "link")}
    ),
)
def test_an_edit_of_one_part_keeps_the_slices_of_the_others(
    name: str, part: str
) -> None:
    before = RECORDS[name]
    value = not before.disabled if part == "disabled" else CHANGES[part]
    after, table = _edit(before, {part: value})
    _assert_only_changes(before, after, part)
    assert (table == TABLE) is (part != "link")


def test_an_edit_of_the_middle_keeps_the_rest() -> None:
    raw = encode_record(ODD_RECORD)
    parts = {"middle": MiddleSpec("belowTime", 1.0, None)}
    after, table = COMPILER.edit(raw, parts, HOLDERS[RELAY], TABLE)
    assert after == raw[:2] + b"\x51" + raw[3:-6] + b"\x00\x0a" + raw[-4:]
    assert table == TABLE


@pytest.mark.parametrize(
    ("record", "present"),
    [
        (
            FULL_RECORD,
            {
                "trigger": ON_BUTTON_3,
                "middle": MiddleSpec("aboveTime", 1, None),
                "link": _link("and", (FLAG_4, False)),
                "action": TOGGLE_0,
                "disabled": False,
                "group": NESTED,
            },
        ),
        (ODD_RECORD, {"link": None, "disabled": True, "group": None}),
        (EXTRA_RECORD, {"trigger": ON_BUTTON_3, "link": None, "group": None}),
        (
            # One term per leaf, where the compiler packs one per byte.
            replace(ODD_RECORD, data=b"\x02\x04\x04\x82\x08\x00"),
            {"trigger": _trigger("and", (BUTTON_4, 0), (BUTTON_3, 1))},
        ),
        (
            # A time that an editor cut short, 32.29 s.
            replace(FULL_RECORD, flags=0x87, tail=b"\x01\x02\x03\x9d\x0c\x00"),
            {"middle": MiddleSpec("aboveTimeLong", 32.29, None)},
        ),
        (
            # A middle function and an action that no rule can take.
            replace(
                FULL_RECORD,
                flags=0x37,
                tail=b"\x07",
                action_head=b"\x01",
                action_data=bytes.fromhex("01 01 01 00 000000 640000"),
            ),
            {
                "middle": MiddleSpec("differentPrevState", None, None),
                "action": _action(
                    "bin", "TIME", "TOGGLE", OUTPUT_0, **{**TIMED, "duration_s": 1}
                ),
            },
        ),
    ],
)
def test_a_part_set_to_its_present_value_keeps_its_bytes(
    record: ConditionRecord, present: Mapping[str, object]
) -> None:
    raw = encode_record(record)
    for parts in ({name: value} for name, value in present.items()):
        assert COMPILER.edit(raw, parts, HOLDERS[RELAY], TABLE) == (raw, TABLE)
    assert COMPILER.edit(raw, present, HOLDERS[RELAY], TABLE) == (raw, TABLE)


@pytest.mark.parametrize(
    ("record", "present", "other"),
    [
        (
            replace(ODD_RECORD, data=b"\x82\x0c\x0c"),
            _trigger("and", (BUTTON_3, 1), (BUTTON_4, 1)),
            _trigger("or", (BUTTON_3, 1), (BUTTON_4, 1)),
        ),
        (
            ODD_RECORD,
            _trigger("and", (BUTTON_3, 1)),
            _trigger("and", (BUTTON_3, 0)),
        ),
        (FULL_RECORD, _link("and", (FLAG_4, False)), _link("or", (FLAG_4, False))),
        (FULL_RECORD, _link("and", (FLAG_4, False)), _link("and", (FLAG_4, True))),
        (
            replace(
                ODD_RECORD,
                action_head=b"\x01",
                action_data=bytes.fromhex("00 01 01 00 000000 307500"),
            ),
            _action("bin", "TIME", "SET", OUTPUT_0, **TIMED),
            _action("bin", "TIME", "SET", OUTPUT_0, **{**TIMED, "duration_s": 299}),
        ),
        (ODD_RECORD, TOGGLE_0, _action("bin", "BASIC", "ON", OUTPUT_0)),
        (ODD_RECORD, TOGGLE_0, _action("bin", "BASIC", "TOGGLE", OUTPUT_3)),
        (
            replace(ODD_RECORD, action_head=b"\x90", action_data=b"\x05"),
            _event(5),
            _event(6),
        ),
    ],
)
def test_a_part_that_differs_in_one_value_is_replaced(
    record: ConditionRecord,
    present: TriggerSpec | LinkSpec | ActionSpec,
    other: TriggerSpec | LinkSpec | ActionSpec,
) -> None:
    names = {TriggerSpec: "trigger", LinkSpec: "link", ActionSpec: "action"}
    part = names[type(present)]
    assert _edit(record, {part: present}) == (record, TABLE)
    after, table = _edit(record, {part: other})
    assert after != record
    assert _edit(after, {part: other}, table) == (after, table)


def test_a_trigger_with_one_more_test_is_not_the_present_one() -> None:
    # The second term tests that the byte of both buttons is less than 12.
    record = replace(ODD_RECORD, data=b"\x02\x04\x04\x92\x0c\x0c")
    after, _ = _edit(record, {"trigger": ON_BUTTON_3})
    assert after.data == b"\x82\x04\x04"


def test_present_leaves_of_a_module_that_is_gone_keep_their_bytes() -> None:
    gone = leaf_key(0, UNKNOWN_MAC, FLAG, 0, 0)
    record = replace(
        FULL_RECORD,
        head=UNKNOWN_MAC.to_bytes(4, "big"),
        broadcast_type=FLAG_STATES,
        data=b"\x82\x01\x01",
    )
    table = LinkTable(link_entry(UNKNOWN_MAC, FLAG_STATES, 2, 0))
    present = {
        "trigger": _trigger("and", (gone, 1)),
        "link": _link("and", (gone, False)),
    }
    assert _edit(record, present, table) == (record, table)
    with pytest.raises(CompileError, match="no module has the leaf's mac"):
        _edit(record, {"trigger": _trigger("and", (gone, 0))}, table)


def test_a_description_changes_no_byte() -> None:
    raw = encode_record(FULL_RECORD)
    parts = {"description": "Porch"}
    assert COMPILER.edit(raw, parts, HOLDERS[RELAY], TABLE) == (raw, TABLE)


def test_a_removed_part_leaves_no_byte() -> None:
    after, _ = _edit(FULL_RECORD, {"middle": None})
    assert (after.flags, after.tail) == (0x07, b"")
    after, table = _edit(FULL_RECORD, {"link": None})
    assert (after.flags, after.link_byte, after.id) == (0x16, None, NESTED)
    assert table == TABLE
    after, _ = _edit(FULL_RECORD, {"group": None})
    assert (after.flags, after.link_indices, after.id) == (0x15, b"\x00", None)
    after, _ = _edit(FULL_RECORD, {"group": None, "link": None})
    assert after.flags == 0x10


def test_a_group_on_an_odd_flag_byte_does_not_announce_links() -> None:
    after, _ = _edit(ODD_RECORD, {"group": 7})
    assert (after.flags, after.id, after.link_byte) == (0x16, 7, None)


def test_a_new_link_reuses_an_entry_of_the_table() -> None:
    after, table = _edit(ODD_RECORD, {"link": _link("or", (FLAG_4, False))})
    assert (after.flags, after.link_byte, after.link_indices) == (0x15, 0x11, b"\x00")
    assert table == TABLE


@pytest.mark.parametrize("index", [1, 2])
def test_a_link_that_names_no_leaf_is_replaced(index: int) -> None:
    # Entry 1 names a bit of the sensor's value, and the table has no entry 2.
    table = LinkTable(RELAY_LINKS + link_entry(SENSOR, LUX_STATES, 2, 0))
    record = replace(FULL_RECORD, link_byte=1, link_indices=bytes([index]))
    link = _link("and", (FLAG_4, False))
    after, grown = _edit(record, {"link": link}, table)
    assert (after.link_indices, grown) == (b"\x00", table)


def test_the_order_of_the_links_is_no_change() -> None:
    record, grown = _edit(
        ODD_RECORD, {"link": _link("and", (FLAG_4, False), (FLAG_5, True))}
    )
    same = {"link": _link("and", (FLAG_5, True), (FLAG_4, False))}
    assert _edit(record, same, grown) == (record, grown)


def test_extra_types_and_links_are_refused_together() -> None:
    link = _link("and", (FLAG_4, False))
    with pytest.raises(CompileError, match="extra broadcast types and links"):
        _edit(EXTRA_RECORD, {"link": link})
    both = replace(EXTRA_RECORD, flags=0x1D, link_byte=1, link_indices=b"\x00")
    with pytest.raises(CompileError, match="extra broadcast types and links"):
        _edit(both, {"disabled": False})
    # A new trigger has no extra types.
    after, _ = _edit(EXTRA_RECORD, {"link": link, "trigger": CHANGES["trigger"]})
    assert (after.extra_types, after.link_indices) == (b"", b"\x00")
    assert _edit(both, {"link": None})[0].extra_types == b"\x29\x2a"


def test_a_kept_group_needs_no_support() -> None:
    raw = encode_record(FULL_RECORD)
    old = _device(RELAY, soft=10499)
    compiler = RuleCompiler(MAPS, TREES, CATALOGUE, groups=())
    after, _ = compiler.edit(raw, {"middle": None}, old, TABLE)
    assert decode_record(after).id == NESTED


# A rule that starts on event 300. Its middle function goes with the event.
EVENT_RECORD = build_record(
    trigger=None,
    broadcast_type=43,
    function=2,
    terms=(TermSpec(EQUAL, 2, 0xFFFF, 300),),
    middle_function=6,
    destination=FIRST_OUTPUT,
    action_function=0,
    action_data=b"\x02\x01",
)


def test_a_rule_that_starts_on_an_event_keeps_its_middle_function() -> None:
    parts = {part: CHANGES[part] for part in ("action", "link", "group")}
    after, _ = _edit(EVENT_RECORD, {**parts, "disabled": True})
    assert (after.event_number, after.middle_function) == (300, 6)
    assert after.head == b"\xc0"
    for middle in (None, MiddleSpec("belowTime", 1, None)):
        with pytest.raises(CompileError, match=r"middle: .* starts on an event"):
            _edit(EVENT_RECORD, {"middle": middle})
    present = {"middle": MiddleSpec("event", None, None)}
    assert _edit(EVENT_RECORD, present) == (EVENT_RECORD, TABLE)


def test_a_new_trigger_for_an_event_needs_a_new_middle_function() -> None:
    trigger = {"trigger": ON_BUTTON_3}
    stored = {"middle": MiddleSpec("event", None, None)}
    for parts in (trigger, {**trigger, **stored}):
        with pytest.raises(CompileError, match="function event cannot stay"):
            _edit(EVENT_RECORD, parts)
    after, _ = _edit(EVENT_RECORD, {**trigger, "middle": None})
    # The relay's first rule toggles the same output on button 1.
    assert after == replace(RELAY_RULES[0], data=b"\x82\x04\x04")


@pytest.mark.parametrize(
    ("function", "flags", "tail"),
    # differentPrev stores the width of the old trigger's values.
    [("differentPrev", 0x97, b"\x01"), ("differentPrevState", 0x37, b"\x00")],
)
@pytest.mark.parametrize(
    "trigger",
    [_trigger("and", (BUTTON_4, 1)), _trigger("and", (SENSOR_VALUE, "less", 10))],
)
def test_a_middle_function_that_is_not_writable_does_not_take_a_new_trigger(
    trigger: TriggerSpec, function: str, flags: int, tail: bytes
) -> None:
    record = replace(FULL_RECORD, flags=flags, tail=tail)
    stored = {"middle": MiddleSpec(function, None, None)}
    for parts in ({"trigger": trigger}, {"trigger": trigger, **stored}):
        with pytest.raises(CompileError, match=f"function {function} cannot stay"):
            _edit(record, parts)
    assert _edit(record, {"trigger": trigger, "middle": None})[0].tail == b""
    # Without a new trigger, the middle function is no reason to refuse.
    present = {"trigger": ON_BUTTON_3, **stored, "disabled": True}
    after, _ = _edit(record, present)
    assert after == replace(record, head=bytes([0xA0]) + record.head[1:])


def test_an_action_on_another_module_is_refused() -> None:
    action = _action("bin", "BASIC", "ON", BLIND_FLAG_0)
    with pytest.raises(CompileError, match="0xB11D, and the rule is on 0xC0DE"):
        _edit(FULL_RECORD, {"action": action})
    with pytest.raises(CompileError, match="0xB11D, and the rule is on 0xC0DE"):
        _edit(FULL_RECORD, {"action": _event(5, module=BLIND)})


def test_a_record_that_grows_past_254_bytes_is_refused() -> None:
    size = 254 - FULL_RECORD.length
    record = replace(FULL_RECORD, action_data=FULL_RECORD.action_data + bytes(size))
    assert _edit(record, {"disabled": True})[0].length == 254
    with pytest.raises(CompileError, match="at most 254 bytes"):
        _edit(record, {"link": _link("and", (FLAG_4, False), (FLAG_5, False))})


# --- from the graph ---------------------------------------------------------


def _written_trigger(condition: Mapping[str, Any]) -> dict[str, Any] | None:
    """The trigger of a graph condition as a change file writes it, or None for
    an event and for a leaf that the installation lacks."""
    trigger = condition["trigger"]
    keys = ("leaf", "op", "value")
    if trigger["kind"] == "event" or any(
        state.get("unresolved") for state in trigger["predicates"]
    ):
        return None
    return {
        "combine": trigger["combine"],
        "predicates": [
            {key: state[key] for key in keys} for state in trigger["predicates"]
        ],
    }


def _written_action(condition: Mapping[str, Any]) -> dict[str, Any] | None:
    """The action of a graph condition as a change file writes it, or None for
    one that names neither a target nor an event."""
    action = condition["action"]
    written = {key: action[key] for key in ("type", "function", "params")}
    if action["sub_function"] is not None:
        written["sub_function"] = action["sub_function"]
    if action["event"] is not None:
        return {**written, "event": action["event"], "module": condition["module"]}
    return {**written, "targets": action["targets"]} if action["targets"] else None


def _present_parts(condition: Mapping[str, Any]) -> dict[str, Any]:
    """The parts of a graph condition that a change file can name, read from
    the text of one."""
    middle, link = condition["middle"], condition["link"]
    parts = {
        "trigger": _written_trigger(condition),
        "action": _written_action(condition),
    }
    parts = {name: part for name, part in parts.items() if part is not None}
    parts |= {
        "middle": middle
        and {
            key: middle[key]
            for key in ("function", "time_s", "count")
            if middle[key] is not None
        },
        "link": link
        and {
            "op": link["op"],
            "members": [
                {key: member[key] for key in ("leaf", "negated")}
                for member in link["members"]
            ],
        },
        "disabled": condition["disabled"],
        "group": condition["id"],
    }
    operation = {"op": "edit", "ref": condition["ref"], "set": parts}
    text = json.dumps({"schema": CHANGE_SCHEMA, "operations": [operation]})
    (edit,) = load_change(text).operations
    assert isinstance(edit, Edit)
    return dict(edit.parts)


def test_the_rules_of_the_installation_recompile_from_their_graph() -> None:
    document = decode(snapshot(), CATALOGUE, library="test").document
    for condition, record in zip(document["conditions"], RELAY_RULES, strict=False):
        assert _build(RuleSpec(**_present_parts(condition))) == (record, RELAY_LINKS)


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

# The writable values of a trigger, by function member and operator. Every on/off
# leaf is writable too, and its state reads one bit.
_VALUE_FORMS = {
    ("IO_TYPE_SEND_TIME", "equal"),
    ("IO_TYPE_RGBW", "greater"),
    ("LUX_IAQ_PRESSURE", "less"),
    ("LUX_IAQ_PRESSURE", "greater"),
}
_ACTION_FORMS = {
    (kind, function, sub_function)
    for _, kind, function, sub_functions, _, _ in ACTIONS
    for sub_function in sub_functions
} | {("event", "SEND", None)}
_MIDDLE_FORMS = {
    "simple",
    "aboveTime",
    "aboveTimeLong",
    "belowTime",
    "counter",
    "negation",
}


def _without_unread_bits(record: ConditionRecord) -> ConditionRecord:
    """``record`` with every bit cleared that its graph condition does not
    show."""
    has_id, link_byte, values = record.id_bytes, record.link_byte, record.middle_values
    announced = (6 if has_id else 0) | (0 if link_byte is None else 5)
    return replace(
        record,
        flags=record.flags & 0xF8 | announced,
        head=bytes([record.head[0] & 0xDF]) + record.head[1:],
        link_byte=None if link_byte is None else link_byte & 0x1F,
        tail=bytes(len(record.tail) - len(values)) + values,
    )


@dataclass(frozen=True)
class _Stored:
    """One rule of the capture."""

    condition: Mapping[str, Any]
    raw: bytes
    record: ConditionRecord
    holder: ModuleMap
    table: LinkTable
    present: Mapping[str, Any]  # the parts that a change file can name
    form: str  # the kinds of its trigger, middle function and action
    writable: frozenset[str]  # the parts that a new rule can take


@dataclass(frozen=True)
class _Capture:
    """The private capture, and what reads and writes its rules."""

    compiler: RuleCompiler
    resolver: TriggerResolver
    decoder: ActionDecoder
    rules: tuple[_Stored, ...]

    def meaning(
        self, record: ConditionRecord, table: LinkTable, holder: ModuleMap
    ) -> dict[str, Any]:
        """What the graph shows of each part, without the place of a link in the
        table."""
        link = link_json(self.resolver.links(record, table), record)
        for member in link["members"] if link else ():
            del member["index"]
        action = self.decoder.decode(record, holder)
        return {
            "trigger": trigger_json(self.resolver.trigger(record), record),
            "middle": middle_json(record),
            "link": link,
            "action": action_json(action, reveal=True),
            "disabled": record.disabled,
            "group": record.id,
        }


def _stored(
    condition: Mapping[str, Any],
    leaves: Mapping[str, Any],
    maps: ModuleMaps,
    table: LinkTable,
) -> _Stored:
    raw = base64.b64decode(condition["record"])
    record = decode_record(raw)
    present = _present_parts(condition)
    states = condition["trigger"]["predicates"] if "trigger" in present else []
    tested = {(leaves[state["leaf"]]["function"], state["op"]) for state in states}
    on_off = all(state["bit"] is not None for state in states)
    middle = MIDDLE_FUNCTION_NAMES[record.middle_function]
    action = condition["action"]
    words = (action["type"], action["function"], action["sub_function"])
    allowed = {
        "trigger": "trigger" in present and (on_off or tested <= _VALUE_FORMS),
        "middle": middle in _MIDDLE_FORMS,
        "action": words in _ACTION_FORMS,
        "link": True,
        "disabled": True,
        "group": True,
    }
    trigger = "on/off" if on_off else ", ".join(map(" ".join, sorted(tested)))
    return _Stored(
        condition,
        raw,
        record,
        maps.by_factory_mac[int(condition["module"], 16)],
        table,
        present,
        " | ".join((trigger, middle, *filter(None, words))),
        frozenset(part for part, writable in allowed.items() if writable),
    )


@pytest.fixture(scope="module")
def capture() -> _Capture:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    found = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    document = decode(found, catalogue, library="0.0.0", reveal=True).document
    assert document["unsupported"] == []
    devices = found.device_list["devices"]
    maps, trees = build_module_maps(devices, catalogue), LeafTrees(catalogue)
    tables = {
        f"0x{device['macProd']:X}": LinkTable(
            base64.b64decode(device.get("linkedConditions") or "")
        )
        for device in devices
    }
    stored = tuple(
        _stored(condition, document["leaves"], maps, tables[condition["module"]])
        for condition in document["conditions"]
    )
    assert len(stored) == sum(
        len(split_container(base64.b64decode(device.get("conditions") or "")).records)
        for device in devices
    )
    groups = {group["id"] for group in document["groups"]}
    return _Capture(
        RuleCompiler(maps, trees, catalogue, groups=groups),
        TriggerResolver(maps, catalogue, trees),
        ActionDecoder(catalogue),
        stored,
    )


_gated = pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)


def _print_counts(title: str, counts: Counter[str]) -> None:
    print(f"\n{title}")
    for name, number in sorted(counts.items()):
        print(f"{number:5} {name}")


@_gated
def test_the_records_of_a_real_capture_recompile(capture: _Capture) -> None:
    compiler = capture.compiler
    counts: Counter[str] = Counter()
    links = grouped = 0
    for rule in capture.rules:
        record, present, ref = rule.record, rule.present, rule.condition["ref"]
        absent = {"trigger", "action"} - present.keys()
        if absent:
            counts[f"not in a change file: the {min(absent)}"] += 1
            continue
        spec = RuleSpec(**present)
        if len(rule.writable) < len(present):
            with pytest.raises(CompileError, match="is not writable"):
                compiler.build(spec, rule.holder, rule.table)
            kind = rule.condition["action"]["type"]
            counts[f"not writable: {kind}"] += 1
            continue
        assert compiler.holder(spec.action) is rule.holder, ref
        raw, table = compiler.build(spec, rule.holder, rule.table)
        shown = _without_unread_bits(record)
        assert (decode_record(raw), table) == (shown, rule.table), ref
        if shown != record:
            counts["recompiled but for its unread bits"] += 1
            continue
        assert raw == rule.raw, ref
        counts[f"recompiled: {rule.form}"] += 1
        links += record.link_byte is not None
        grouped += record.id is not None
    _print_counts(f"{len(capture.rules)} records", counts)
    print(f"recompiled with links {links}, with a group {grouped}")
    assert links and grouped


@_gated
def test_the_records_of_a_real_capture_keep_their_present_parts(
    capture: _Capture,
) -> None:
    edit = capture.compiler.edit
    counts: Counter[str] = Counter()
    for rule in capture.rules:
        for part, value in rule.present.items():
            edited = edit(rule.raw, {part: value}, rule.holder, rule.table)
            assert edited == (rule.raw, rule.table), (rule.condition["ref"], part)
            counts[part] += 1
        edited = edit(rule.raw, rule.present, rule.holder, rule.table)
        assert edited == (rule.raw, rule.table), rule.condition["ref"]
    _print_counts("edits to the present value", counts)


_DONORS = 8  # the rules that a record takes each part from


@_gated
def test_the_records_of_a_real_capture_take_a_part_of_another_rule(
    capture: _Capture,
) -> None:
    counts: Counter[str] = Counter()
    for index, rule in enumerate(capture.rules):
        others = capture.rules[index + 1 :] + capture.rules[:index]
        own = [other for other in others if other.holder is rule.holder]
        meant = capture.meaning(rule.record, rule.table, rule.holder)
        for part in SLICES:
            # A link names leaves of any module, so any rule can give one.
            linked = [other for other in others if other.holder is not rule.holder]
            donors = [
                donor
                for donor in (*own, *(linked if part == "link" else ()))
                if part in donor.writable
                and donor.present[part] != rule.present.get(part)
            ]
            for donor in donors[:_DONORS]:
                ref = (rule.condition["ref"], donor.condition["ref"], part)
                parts = {part: donor.present[part]}
                if rule.record.is_event and part in ("trigger", "middle"):
                    with pytest.raises(CompileError, match=r"cannot (stay|change)"):
                        capture.compiler.edit(rule.raw, parts, rule.holder, rule.table)
                    counts[f"{part}, refused on an event rule"] += 1
                    continue
                raw, table = capture.compiler.edit(
                    rule.raw, parts, rule.holder, rule.table
                )
                after = decode_record(raw)
                _assert_only_changes(rule.record, after, part)
                given = capture.meaning(donor.record, donor.table, donor.holder)
                expected = {**meant, part: given[part]}
                assert capture.meaning(after, table, rule.holder) == expected, ref
                assert table.raw.startswith(rule.table.raw), ref
                assert part == "link" or table == rule.table, ref
                counts[part] += 1
                counts["link, with a longer table"] += table != rule.table
    _print_counts("parts taken from another rule", counts)
    for part in ("trigger", "middle", "link", "link, with a longer table", "action"):
        assert counts[part], part
