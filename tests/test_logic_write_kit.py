"""The invented installation of the logic write tests decodes in full."""

from __future__ import annotations

import pytest
from logic_write_kit import (
    ALARM,
    ALARM_INPUT_48,
    ALARM_PANEL,
    ALARM_ZONE_0,
    BLIND,
    BLIND_FLAG_0,
    BUTTON_1,
    BUTTON_2,
    BUTTON_3,
    BUTTON_4,
    BUTTON_9,
    CATALOGUE,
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
    FLAG_4,
    FLAG_5,
    FLAG_BITS,
    FLAG_STATES,
    IN_OUT_STATES,
    LIGHTS,
    LUX_STATES,
    MOTION,
    MOTION_STATES,
    OUTPUT_0,
    OUTPUT_1,
    OUTPUT_2,
    OUTPUT_3,
    PANEL,
    RELAY,
    ROLLER_0,
    ROLLER_1,
    SEND_EVENT,
    SENSOR,
    SENSOR_VALUE,
    SERVER,
    ZONE_INPUT_STATES_48,
    container,
    snapshot,
)

from ampio_mqtt.logic import check, decode, dump_catalogue, load_catalogue
from ampio_mqtt.logic._actions import ActionDecoder
from ampio_mqtt.logic._codec import TermSpec, build_record
from ampio_mqtt.logic._leaves import parse_leaf_key
from ampio_mqtt.logic._modulemap import LeafTrees, build_module_maps

MAPS = build_module_maps(snapshot().device_list["devices"], CATALOGUE)


def test_every_rule_decodes_and_resolves() -> None:
    document = decode(snapshot(), CATALOGUE, library="test").document
    assert document["unsupported"] == []
    assert document["orphan_descriptions"] == []
    assert all(leaf["in_tree"] for leaf in document["leaves"].values())
    *relay_rules, alarm_rule = document["conditions"]
    found = [
        (
            rule["ref"],
            rule["description"],
            [state["leaf"] for state in rule["trigger"]["predicates"]],
            rule["action"]["function"],
            rule["action"]["sub_function"],
            [target["leaf"] for target in rule["action"]["targets"]],
        )
        for rule in relay_rules
    ]
    assert found == [
        ("0xC0DE#0", "Porch by button", [BUTTON_1], "BASIC", "TOGGLE", [OUTPUT_0]),
        ("0xC0DE#1", "Hallway by button", [BUTTON_2], "BASIC", "TOGGLE", [OUTPUT_1]),
        ("0xC0DE#2", None, [BUTTON_3], "BASIC", "ON", [OUTPUT_2]),
    ]
    links = [rule["link"] for rule in relay_rules]
    assert links[:2] == [None, None]
    assert [member["leaf"] for member in links[2]["members"]] == [FLAG_4]
    assert alarm_rule["ref"] == "0xA1A1#0"
    assert alarm_rule["trigger"]["event"] == 77
    assert alarm_rule["action"]["type"] == "JablotronZone"
    assert alarm_rule["action"]["targets"] == [{"leaf": ALARM_ZONE_0}]


def test_the_installation_has_no_error_finding() -> None:
    findings = check(decode(snapshot(), CATALOGUE, library="test"))
    assert [found.code for found in findings if found.severity == "error"] == []


def test_the_catalogue_reads_back_from_its_text() -> None:
    assert load_catalogue(dump_catalogue(CATALOGUE)) == CATALOGUE


@pytest.mark.parametrize(
    "leaf",
    [
        BUTTON_4,
        BUTTON_9,
        OUTPUT_3,
        FLAG_5,
        CLOCK_DAY_NIGHT,
        CLOCK_HOUR,
        CLOCK_MINUTE,
        SENSOR_VALUE,
        MOTION,
        ROLLER_0,
        ROLLER_1,
        BLIND_FLAG_0,
        COLOR_0,
        COLOR_1,
        DIMMER_0,
        DIMMER_1,
        ALARM_ZONE_0,
        ALARM_INPUT_48,
    ],
)
def test_each_leaf_is_in_the_tree_of_its_module(leaf: str) -> None:
    module = MAPS.source(mac := parse_leaf_key(leaf).mac)
    assert module is not None
    assert leaf in LeafTrees(CATALOGUE).tree(module, mac)


@pytest.mark.parametrize(
    ("source", "broadcast_type", "function", "term", "leaf", "value"),
    [
        (PANEL, IN_OUT_STATES, 0, TermSpec(0, 3, 1, 1), BUTTON_9, 1),
        (RELAY, IN_OUT_STATES, 0, TermSpec(0, 5, 8, 8), OUTPUT_3, 1),
        (RELAY, FLAG_STATES, 0, TermSpec(0, 2, 32, 32), FLAG_5, 1),
        (SENSOR, MOTION_STATES, 0, TermSpec(0, 4, 1, 1), MOTION, 1),
        (ALARM, ZONE_INPUT_STATES_48, 0, TermSpec(0, 2, 1, 1), ALARM_INPUT_48, 1),
        (SERVER, CLOCK_STATES, 0, TermSpec(0, 6, 0x80, 0x80), CLOCK_DAY_NIGHT, 1),
        (SERVER, CLOCK_STATES, 0, TermSpec(0, 6, 0x7F, 21), CLOCK_HOUR, 21),
        (SERVER, CLOCK_STATES, 0, TermSpec(0, 7, 0xFF, 45), CLOCK_MINUTE, 45),
        (LIGHTS, COLOR_STATES, 0, TermSpec(2, 3, 0xFF, 9), COLOR_1, 9),
        (SENSOR, LUX_STATES, 2, TermSpec(1, 2, 0xFFFF, 10405), SENSOR_VALUE, 40.5),
    ],
)
def test_a_trigger_on_each_broadcast_resolves(
    source: int,
    broadcast_type: int,
    function: int,
    term: TermSpec,
    leaf: str,
    value: float,
) -> None:
    rule = build_record(
        trigger=source,
        broadcast_type=broadcast_type,
        function=function,
        terms=(term,),
        destination=FLAG_BITS,
        action_function=0,
        action_data=bytes([1, 1, 0, 0, 0]),
    )
    found = snapshot(relay_conditions=container(rule), relay_links=b"")
    document = decode(found, CATALOGUE, library="test").document
    (state,) = document["conditions"][0]["trigger"]["predicates"]
    assert (state["leaf"], state["value"]) == (leaf, value)


@pytest.mark.parametrize(
    ("holder", "destination", "func", "data", "expected"),
    [
        (RELAY, FIRST_OUTPUT, 1, [4, 1, *bytes(8)], ("bin", "TIME", "OFF_IF_ON")),
        (RELAY, FLAG_BITS, 0, [3, 1, 0, 0, 0], ("bin", "BASIC", "REWRITE")),
        (RELAY, SEND_EVENT, 0, [77], ("event", "SEND", None)),
        (
            BLIND,
            FIRST_OUTPUT,
            0,
            [0, 1, 0, 0, 0, 0],
            ("rol", "TIME", "START_STOP_START"),
        ),
        (LIGHTS, FIRST_OUTPUT, 6, [1, 0, 1, *bytes(4)], ("rgbw", "BASIC", "TOGGLE")),
        (LIGHTS, FIRST_OUTPUT, 0, [0, 1, *bytes(16)], ("rgbw", "TIME", "SET")),
        (
            LIGHTS,
            DIMMER_LEVEL,
            0,
            [2, 1, *bytes(10)],
            ("u8", "TIME", "OFF_SET_ON_TIME"),
        ),
        (ALARM, ALARM_PANEL, 0, [12, 1, 0], ("JablotronZone", "DISARM", None)),
    ],
)
def test_an_action_of_each_type_decodes(
    holder: int,
    destination: int,
    func: int,
    data: list[int],
    expected: tuple[str, str, str | None],
) -> None:
    module = MAPS.by_factory_mac[holder]
    rule = build_record(
        trigger=PANEL,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 2, 1, 1),),
        destination=destination,
        action_function=func,
        action_data=bytes(data),
    )
    action = ActionDecoder(CATALOGUE).decode(rule, module)
    assert (action.type, action.function, action.sub_function) == expected
    assert (destination in module.actions) == (
        destination not in (FLAG_BITS, SEND_EVENT)
    )
