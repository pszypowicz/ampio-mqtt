"""The graph's scenes section, over invented rows."""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from ampio_mqtt.logic._graph_scenes import read_scenes

ABSENT = object()  # a field that the row or the item leaves out


def same_form(found: object, expected: object) -> None:
    """``found`` is ``expected`` key for key, in order and type, as JSON text."""
    assert json.dumps(found, allow_nan=False) == json.dumps(expected, allow_nan=False)
    assert repr(found) == repr(expected)


def step(text: object, delay: object = 0) -> dict[str, object]:
    """An item of a row's Actions. A delay given as ABSENT is left out."""
    found = {"action": text, "delay": delay}
    return {key: item for key, item in found.items() if item is not ABSENT}


def scene(
    actions: object = (),
    *,
    row_id: object = 4,
    room: object = -1,
    name: object = "Evening",
    ident: object = "",
    active: object = 1,
    position: object = 2,
    schedules: object = (),
    user: object = "owner",
    infos: object = (),
) -> dict[str, object]:
    """A scene row. A tuple is stored as a list, and a tuple of ``actions``
    holds strings, each with a zero delay, and Actions items. Any other value
    is stored as given, and a field given as ABSENT is left out."""
    if isinstance(actions, tuple):
        actions = [step(a) if isinstance(a, str) else a for a in actions]
    found = {
        "id": row_id,
        "parentId": room,
        "sceneName": name,
        "sceneIdent": ident,
        "userName": user,
        "active": active,
        "lp": position,
        "Actions": actions,
        "Infos": infos,
        "Schedules": schedules,
    }
    return {
        key: list(item) if isinstance(item, tuple) else item
        for key, item in found.items()
        if item is not ABSENT
    }


def read(
    *rows: Mapping[str, Any], reveal: bool = False
) -> tuple[list[dict[str, Any]], list[str]]:
    """The section of ``rows``, and the reasons it reports."""
    reasons: list[str] = []

    def report(
        module: str | None, ordinal: int | None, offset: int | None, reason: str
    ) -> None:
        assert (module, ordinal, offset) == (None, None, None)
        reasons.append(reason)

    return read_scenes(rows, report, reveal=reveal), reasons


def entry_of(found: Mapping[str, Any], *, reveal: bool = False) -> Any:
    """The one entry ``found`` gives."""
    entries, reasons = read(found, reveal=reveal)
    assert reasons == []
    (entry,) = entries
    return entry


def action_of(text: str, *, reveal: bool = False) -> Any:
    """The one action of a scene whose one action is ``text``."""
    (action,) = entry_of(scene((text,)), reveal=reveal)["actions"]
    return action


# --- the entry ----------------------------------------------------------------

FULL = scene(
    (
        "set/193/setRollerPos/30/0",
        step("set/83/arm/8642", 1500),
        step("set/12/setText/Hi there", None),
        step("open the gate", ABSENT),
    ),
    row_id=9,
    room=3,
    name="Movie night",
    ident="movie-1",
    position=5,
    schedules=[{"day": 127, "hour": 20, "minute": 30, "action": 0}, {"hour": 6}],
    infos=[{"id": 193, "param1": 30, "param2": 0, "param3": -1, "value": 0}],
)


def test_an_entry_is_the_row_in_order_and_masked() -> None:
    same_form(
        entry_of(FULL),
        {
            "id": 9,
            "name": "Movie night",
            "ident": "movie-1",
            "active": True,
            "room": 3,
            "position": 5,
            "actions": [
                {
                    "object": "193",
                    "verb": "setRollerPos",
                    "args": [30, 0],
                    "delay": 0,
                },
                {"object": "83", "verb": "arm", "args": ["***"], "delay": 1500},
                {
                    "object": "12",
                    "verb": "setText",
                    "args": ["*** (8 chars)"],
                    "delay": None,
                },
                {
                    "unresolved": True,
                    "reason": "the action does not start with set/",
                    "action": "*** (13 chars)",
                },
            ],
            "schedules": "*** (2 items)",
        },
    )


def test_a_revealed_entry_writes_every_arg_and_schedule_verbatim() -> None:
    same_form(
        entry_of(FULL, reveal=True),
        {
            "id": 9,
            "name": "Movie night",
            "ident": "movie-1",
            "active": True,
            "room": 3,
            "position": 5,
            "actions": [
                {
                    "object": "193",
                    "verb": "setRollerPos",
                    "args": [30, 0],
                    "delay": 0,
                },
                {"object": "83", "verb": "arm", "args": ["8642"], "delay": 1500},
                {
                    "object": "12",
                    "verb": "setText",
                    "args": ["Hi there"],
                    "delay": None,
                },
                {
                    "unresolved": True,
                    "reason": "the action does not start with set/",
                    "action": "open the gate",
                },
            ],
            "schedules": [
                {"day": 127, "hour": 20, "minute": 30, "action": 0},
                {"day": None, "hour": 6, "minute": None, "action": None},
            ],
        },
    )


def test_a_revealed_schedule_is_a_copy_of_the_row() -> None:
    row = scene(schedules=[{"day": 1}])
    entry = entry_of(row, reveal=True)
    entry["schedules"][0]["day"] = 2
    assert row["Schedules"] == [{"day": 1}]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"ident": ""}, {"ident": None}),
        ({"ident": "0"}, {"ident": "0"}),
        ({"ident": "movie-1"}, {"ident": "movie-1"}),
        ({"room": -1}, {"room": None}),
        ({"room": 0}, {"room": 0}),
        ({"room": 12}, {"room": 12}),
        ({"room": -2}, {"room": -2}),
        ({"active": ABSENT}, {"active": None}),
        ({"active": None}, {"active": None}),
        ({"active": 1}, {"active": True}),
        ({"active": 0}, {"active": False}),
        ({"active": 2}, {"active": True}),
        ({"active": -1}, {"active": True}),
        ({"active": 0.0}, {"active": False}),
        ({"active": 0.5}, {"active": True}),
        ({"active": True}, {"active": True}),
        ({"active": False}, {"active": False}),
        ({"name": ""}, {"name": ""}),
        ({"position": -3}, {"position": -3}),
        ({"row_id": 0}, {"id": 0}),
    ],
)
def test_each_scene_field_reads_its_column(
    fields: dict[str, Any], expected: dict[str, object]
) -> None:
    for reveal in (False, True):
        entry = entry_of(scene(**fields), reveal=reveal)
        same_form({key: entry[key] for key in expected}, expected)


def test_the_user_name_and_infos_are_not_read() -> None:
    for reveal in (False, True):
        odd = scene(("set/12/turnOn",), user=5, infos="spare")
        gone = scene(("set/12/turnOn",), user=ABSENT, infos=ABSENT)
        entry = entry_of(odd, reveal=reveal)
        same_form(entry, entry_of(gone, reveal=reveal))
        assert "owner" not in json.dumps(entry_of(scene(), reveal=reveal))


def test_a_scene_without_actions_or_schedules() -> None:
    same_form(
        entry_of(scene()),
        {
            "id": 4,
            "name": "Evening",
            "ident": None,
            "active": True,
            "room": None,
            "position": 2,
            "actions": [],
            "schedules": "*** (0 items)",
        },
    )
    assert entry_of(scene(), reveal=True)["schedules"] == []


# --- the action grammar ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("set/12/turnOn", ("12", "turnOn", [])),
        ("set/12/setValue/40", ("12", "setValue", [40])),
        ("set/193/setRollerPos/30/0", ("193", "setRollerPos", [30, 0])),
        ("set/12/setValue/200/150", ("12", "setValue", [200, 150])),
        ("set/12/setVirtualTemp/-5", ("12", "setVirtualTemp", [-5])),
        ("set/12/setValue/007", ("12", "setValue", [7])),
        ("set/12/setValue/-0", ("12", "setValue", [0])),
        ("set/007/turnOn", ("7", "turnOn", [])),
        ("set/0/turnOn", ("0", "turnOn", [])),
        ("set/000/turnOn", ("0", "turnOn", [])),
    ],
)
def test_an_action_reads_its_object_verb_and_number_args(
    text: str, parts: tuple[str, str, list[int]]
) -> None:
    obj, verb, args = parts
    for reveal in (False, True):
        same_form(
            action_of(text, reveal=reveal),
            {"object": obj, "verb": verb, "args": args, "delay": 0},
        )


@pytest.mark.parametrize(
    ("delay", "expected"),
    [
        (ABSENT, None),
        (None, None),
        (0, 0),
        (1500, 1500),
        (-1, -1),
        (1.5, 1.5),
        (1000.0, 1000.0),
    ],
)
def test_a_delay_is_the_stored_number_or_null(delay: object, expected: object) -> None:
    for reveal in (False, True):
        entry = entry_of(scene((step("set/12/turnOn", delay),)), reveal=reveal)
        same_form(
            entry["actions"],
            [{"object": "12", "verb": "turnOn", "args": [], "delay": expected}],
        )


@pytest.mark.parametrize(
    ("text", "reason", "masked"),
    [
        ("", "the action does not start with set/", "*** (0 chars)"),
        ("turnOn", "the action does not start with set/", "*** (6 chars)"),
        ("set", "the action does not start with set/", "*** (3 chars)"),
        ("api/set/12/turnOn", "the action does not start with set/", "*** (17 chars)"),
        ("/set/12/turnOn", "the action does not start with set/", "*** (14 chars)"),
        ("SET/12/turnOn", "the action does not start with set/", "*** (13 chars)"),
        ("set/", "the object id is not a decimal integer", "*** (4 chars)"),
        ("set//turnOn", "the object id is not a decimal integer", "*** (11 chars)"),
        ("set/x/turnOn", "the object id is not a decimal integer", "*** (12 chars)"),
        ("set/-1/turnOn", "the object id is not a decimal integer", "*** (13 chars)"),
        ("set/1.5/turnOn", "the object id is not a decimal integer", "*** (14 chars)"),
        ("set/ 12/turnOn", "the object id is not a decimal integer", "*** (14 chars)"),
        (
            "set/\u0661\u0662/turnOn",
            "the object id is not a decimal integer",
            "*** (13 chars)",
        ),
        ("set/12", "the action has no verb", "*** (6 chars)"),
        ("set/12/", "the action has no verb", "*** (7 chars)"),
        ("set/12//5", "the action has no verb", "*** (9 chars)"),
    ],
)
def test_an_action_that_does_not_parse_is_unresolved(
    text: str, reason: str, masked: str
) -> None:
    same_form(
        action_of(text),
        {"unresolved": True, "reason": reason, "action": masked},
    )
    same_form(
        action_of(text, reveal=True),
        {"unresolved": True, "reason": reason, "action": text},
    )


# --- the args, classified by verb ---------------------------------------------

# The verbs whose decimal args are numbers.
NUMERIC_VERBS = (
    "turnOn",
    "turnOff",
    "open",
    "close",
    "stop",
    "switch",
    "setValue",
    "setColor",
    "setColorW",
    "setColors",
    "setColorRF",
    "setRollerPos",
    "setVolume",
    "setInput",
    "setSeek",
    "setVirtualTemp",
    "setVirtualValue",
    "setTemperature",
)


@pytest.mark.parametrize("verb", NUMERIC_VERBS)
def test_a_numeric_verb_keeps_its_decimal_args(verb: str) -> None:
    text = f"set/12/{verb}/-3/40/x"
    assert action_of(text)["args"] == [-3, 40, "*** (1 chars)"]
    assert action_of(text, reveal=True)["args"] == [-3, 40, "x"]


@pytest.mark.parametrize(
    ("text", "masked", "revealed"),
    [
        # A numeric verb's arg that is not a decimal.
        ("set/12/setValue/high", ["*** (4 chars)"], ["high"]),
        ("set/12/setValue/+5", ["*** (2 chars)"], ["+5"]),
        ("set/12/setValue/5.5", ["*** (3 chars)"], ["5.5"]),
        ("set/12/setValue/ 5", ["*** (2 chars)"], [" 5"]),
        ("set/12/setValue/5\n", ["*** (2 chars)"], ["5\n"]),
        ("set/12/setValue/-", ["*** (1 chars)"], ["-"]),
        ("set/12/setValue/--5", ["*** (3 chars)"], ["--5"]),
        ("set/12/setValue/\u0665", ["*** (1 chars)"], ["\u0665"]),
        ("set/12/turnOn/", ["*** (0 chars)"], [""]),
        ("set/12/setRollerPos/30/x", [30, "*** (1 chars)"], [30, "x"]),
        # Text args, whatever their characters.
        ("set/12/setText/1234", ["*** (4 chars)"], ["1234"]),
        ("set/12/setText/0042", ["*** (4 chars)"], ["0042"]),
        ("set/12/setText/-7", ["*** (2 chars)"], ["-7"]),
        (
            "set/12/setText/Hello/World",
            ["*** (5 chars)", "*** (5 chars)"],
            ["Hello", "World"],
        ),
        ("set/12/setHeatingMode/A", ["*** (1 chars)"], ["A"]),
        ("set/12/setHeatingMode/2", ["*** (1 chars)"], ["2"]),
        # An alarm PIN.
        ("set/83/arm/8642", ["***"], ["8642"]),
        ("set/83/disarm/0042", ["***"], ["0042"]),
        ("set/83/arm/86/42", ["***", "***"], ["86", "42"]),
        ("set/83/disarm/code", ["***"], ["code"]),
        ("set/83/arm/", ["***"], [""]),
        # A verb the graph does not know, its case included.
        ("set/12/openGate/1234", ["*** (4 chars)"], ["1234"]),
        ("set/12/setvalue/40", ["*** (2 chars)"], ["40"]),
        ("set/12/Arm/8642", ["*** (4 chars)"], ["8642"]),
        ("set/12/turnOn /1", ["*** (1 chars)"], ["1"]),
    ],
)
def test_each_arg_reads_by_its_verb(
    text: str, masked: list[object], revealed: list[object]
) -> None:
    same_form(action_of(text)["args"], masked)
    same_form(action_of(text, reveal=True)["args"], revealed)


# Every verb the graph writes in the clear.
KNOWN_VERBS = (*NUMERIC_VERBS, "setText", "setHeatingMode", "arm", "disarm")


@pytest.mark.parametrize("verb", KNOWN_VERBS)
def test_a_known_verb_is_written_in_the_clear(verb: str) -> None:
    for reveal in (False, True):
        same_form(
            action_of(f"set/83/{verb}", reveal=reveal),
            {"object": "83", "verb": verb, "args": [], "delay": 0},
        )


@pytest.mark.parametrize(
    ("verb", "masked"),
    [
        ("openGate", "*** (8 chars)"),
        ("setvalue", "*** (8 chars)"),
        ("Arm", "*** (3 chars)"),
        ("turnOn ", "*** (7 chars)"),
        ("hunter2", "*** (7 chars)"),
    ],
)
def test_an_unknown_verb_is_masked_unless_revealed(verb: str, masked: str) -> None:
    same_form(
        action_of(f"set/83/{verb}/1"),
        {"object": "83", "verb": masked, "args": ["*** (1 chars)"], "delay": 0},
    )
    same_form(
        action_of(f"set/83/{verb}/1", reveal=True),
        {"object": "83", "verb": verb, "args": ["1"], "delay": 0},
    )


def test_a_decimal_past_the_digit_limit_stays_a_string() -> None:
    digits = "9" * (sys.get_int_max_str_digits() + 1)
    text = f"set/12/setValue/{digits}/5"
    assert action_of(text)["args"] == [f"*** ({len(digits)} chars)", 5]
    assert action_of(text, reveal=True)["args"] == [digits, 5]


# --- the schedules ------------------------------------------------------------


def schedule(
    day: object = None,
    hour: object = None,
    minute: object = None,
    action: object = None,
) -> dict[str, object]:
    """A schedule as the graph writes it."""
    return {"day": day, "hour": hour, "minute": minute, "action": action}


@pytest.mark.parametrize(
    ("schedules", "masked", "revealed"),
    [
        ([], "*** (0 items)", []),
        (
            [{"day": 1, "hour": 7, "minute": 30, "action": 0}],
            "*** (1 items)",
            [schedule(1, 7, 30, 0)],
        ),
        (
            [
                {"day": None, "hour": 6.5, "note": "spare"},
                {},
                {"action": -1, "minute": 5, "day": 2},
            ],
            "*** (3 items)",
            [schedule(hour=6.5), schedule(), schedule(2, None, 5, -1)],
        ),
    ],
)
def test_the_schedules_are_masked_by_count_and_revealed_by_field(
    schedules: list[dict[str, object]], masked: str, revealed: list[object]
) -> None:
    row = scene(schedules=schedules)
    assert entry_of(row)["schedules"] == masked
    same_form(entry_of(row, reveal=True)["schedules"], revealed)


# --- rows with a field of the wrong type --------------------------------------


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"row_id": "4"}, "the id field is not an integer"),
        ({"row_id": True}, "the id field is not an integer"),
        ({"row_id": 4.0}, "the id field is not an integer"),
        ({"row_id": ABSENT}, "the id field is not an integer"),
        ({"room": None}, "the parentId field is not an integer"),
        ({"room": "-1"}, "the parentId field is not an integer"),
        ({"room": ABSENT}, "the parentId field is not an integer"),
        ({"name": None}, "the sceneName field is not a string"),
        ({"name": ABSENT}, "the sceneName field is not a string"),
        ({"ident": 5}, "the sceneIdent field is not a string"),
        ({"ident": None}, "the sceneIdent field is not a string"),
        ({"active": "1"}, "the active field is not a number or a bool"),
        ({"active": []}, "the active field is not a number or a bool"),
        ({"active": float("nan")}, "the active field is not a number or a bool"),
        ({"active": float("-inf")}, "the active field is not a number or a bool"),
        ({"position": None}, "the lp field is not an integer"),
        ({"position": 2.5}, "the lp field is not an integer"),
        ({"actions": None}, "the Actions field is not a list"),
        ({"actions": {}}, "the Actions field is not a list"),
        ({"actions": ABSENT}, "the Actions field is not a list"),
        ({"actions": ["set/12/turnOn"]}, "Actions item 0 is not an object"),
        (
            {"actions": [step("set/12/turnOn"), step(ABSENT)]},
            "the action field of Actions item 1 is not a string",
        ),
        (
            {"actions": [step(5)]},
            "the action field of Actions item 0 is not a string",
        ),
        (
            {"actions": [step(None)]},
            "the action field of Actions item 0 is not a string",
        ),
        (
            {"actions": [step("set/12/turnOn", "0")]},
            "the delay field of Actions item 0 is not a number",
        ),
        (
            {"actions": [step("set/12/turnOn", False)]},
            "the delay field of Actions item 0 is not a number",
        ),
        (
            {"actions": [step("set/12/turnOn", float("nan"))]},
            "the delay field of Actions item 0 is not a number",
        ),
        (
            {"actions": [step("set/12/turnOn", float("inf"))]},
            "the delay field of Actions item 0 is not a number",
        ),
        ({"schedules": None}, "the Schedules field is not a list"),
        ({"schedules": ABSENT}, "the Schedules field is not a list"),
        ({"schedules": [5]}, "Schedules item 0 is not an object"),
        (
            {"schedules": [{"day": 1}, {"day": "Mon"}]},
            "the day field of Schedules item 1 is not a number",
        ),
        (
            {"schedules": [{"hour": True}]},
            "the hour field of Schedules item 0 is not a number",
        ),
        (
            {"schedules": [{"minute": float("nan")}]},
            "the minute field of Schedules item 0 is not a number",
        ),
        (
            {"schedules": [{"action": float("inf")}]},
            "the action field of Schedules item 0 is not a number",
        ),
        ({"row_id": None, "name": 5}, "the id field is not an integer"),
        (
            {"active": "2", "actions": None},
            "the active field is not a number or a bool",
        ),
        (
            {"actions": [step(5)], "schedules": [5]},
            "the action field of Actions item 0 is not a string",
        ),
    ],
)
def test_a_bad_row_is_reported_and_the_rest_decode(
    fields: dict[str, Any], reason: str
) -> None:
    fields.setdefault("row_id", 5)
    bad = scene(**fields)
    entries, reasons = read(scene(row_id=1), bad, scene(row_id=3))
    assert [entry["id"] for entry in entries] == [1, 3]
    assert reasons == [f"scene row 1: {reason}"]


def test_a_bad_row_is_never_quoted() -> None:
    bad = scene(
        ("set/83/arm/8642",),
        row_id=9,
        name="Secret room",
        ident="hidden-1",
        active="yes",
    )
    entries, reasons = read(bad, reveal=True)
    assert entries == []
    assert reasons == ["scene row 0: the active field is not a number or a bool"]
    assert all(
        part not in reasons[0] for part in ("8642", "Secret", "hidden", "yes", "9")
    )


# --- repeated ids -------------------------------------------------------------


def test_a_repeated_id_is_reported_and_the_first_row_wins() -> None:
    entries, reasons = read(
        scene(row_id=2, name="First"),
        scene(row_id=4, name="Second"),
        scene(row_id=2, name="Third"),
        scene(row_id=4, name="Fourth"),
    )
    assert [(entry["id"], entry["name"]) for entry in entries] == [
        (2, "First"),
        (4, "Second"),
    ]
    assert reasons == [
        "scene row 2: the id repeats an earlier row",
        "scene row 3: the id repeats an earlier row",
    ]


def test_a_refused_row_holds_no_id() -> None:
    entries, reasons = read(
        scene(row_id=2, name="Bad", active="2"),
        scene(row_id=2, name="Good"),
    )
    assert [entry["name"] for entry in entries] == ["Good"]
    assert reasons == ["scene row 0: the active field is not a number or a bool"]


def test_a_section_without_rows_is_empty() -> None:
    assert read() == ([], [])


def test_the_reasons_name_each_row_by_its_position() -> None:
    rows: Sequence[Mapping[str, Any]] = (
        scene(row_id=1, position=None),
        scene(row_id=2),
        scene(row_id=3, name=None),
    )
    entries, reasons = read(*rows)
    assert [entry["id"] for entry in entries] == [2]
    assert reasons == [
        "scene row 0: the lp field is not an integer",
        "scene row 2: the sceneName field is not a string",
    ]
