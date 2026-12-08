"""The checks over a logic graph: each code's rule on graphs decoded from
invented snapshots, the fields the checks validate, and the findings
document."""

from __future__ import annotations

import base64
import copy
import json
import os
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest

from ampio_mqtt.logic import (
    EXTRACTOR,
    BroadcastLayout,
    Catalogue,
    Finding,
    FunctionEntry,
    GraphError,
    LogicGraph,
    LogicSnapshot,
    SnapshotObject,
    SpecialFunction,
    SubFunction,
    check,
    decode,
    dump_findings,
    dump_graph,
    extract_catalogue,
    load_graph,
    load_snapshot,
)
from ampio_mqtt.logic._actions._decode import REGISTRY
from ampio_mqtt.logic._catalogue import ENUM_NAMES, action_fallback, broadcast_set
from ampio_mqtt.logic._checks import _order
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkTable,
    TermSpec,
    TypeValue,
    build_record,
    description_key,
    encode_record,
)
from ampio_mqtt.logic._graph_integrations import masked_url
from ampio_mqtt.logic._legacy import OUT_BIN, VIRTUAL_IN_OUT, module_members
from ampio_mqtt.logic._mask import MASKED, masked_text
from ampio_mqtt.logic._triggers import trigger_members

# --- an invented catalogue --------------------------------------------------------

SOURCE_FACTORY, SOURCE = 0xC0DE, 0x1A2B  # the module that sends the broadcasts
HOLDER_FACTORY, HOLDER = 0xD00D, 0x3C4D  # the module that holds the conditions
OTHER = 0x2B3C  # a user mac that no device entry has
SHARED = 0x5555  # a user mac that two device entries have
KNX_SOURCE = 0x11010203
FLAG, SENDER, DIM, GROUPS, KNX, PANEL, LEVEL, TYPED = 3, 6, 8, 9, 10, 23, 77, 1100
SWITCH, DIMMER, KEYPAD, GROUPED, BUS, FIRE = 32, 48, 64, 80, 96, 0x90  # destinations
FLAG_DESC = 12  # the description type of a flag leaf


def special(
    name: str,
    *,
    trigger: str | None = None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    action: str | None = None,
    destination: int | None = None,
    subs: dict[int, SubFunction] | None = None,
    desc_id: int | None = None,
) -> SpecialFunction:
    return SpecialFunction(
        name=name,
        rw=None,
        visual_type=None,
        trigger_type=trigger,
        action_type=action,
        action_dst_raw=destination,
        fixed=bool(broadcasts),
        generic=False,
        broadcasts=broadcasts or {},
        sub_functions=subs or {},
        desc_id=desc_id,
    )


FUNCTIONS = {
    FLAG: special(
        "FLAG_BITS",
        trigger="bin",
        broadcasts={128: BroadcastLayout(0, 32, "bin")},
        action="bin",
        destination=SWITCH,
        desc_id=FLAG_DESC,
    ),
    SENDER: special("EVENT_SENDER", action="event", destination=FIRE),
    DIM: special("DIMMER_LEVELS", action="u8", destination=DIMMER),
    GROUPS: special("GROUP_CONTROL", action="GroupControl", destination=GROUPED),
    KNX: special("KNX_TYPE", action="KNX", destination=BUS),
    PANEL: special(
        "SATEL_TYPE",
        action="Satel",
        destination=KEYPAD,
        subs={9: SubFunction("PIN_ENTRY", None, None, None)},
    ),
    LEVEL: special("LEVEL_VALUES", trigger="TypeVal"),
    TYPED: special(
        "TYPED_VALUES",
        trigger="TypeVal",
        broadcasts={133: BroadcastLayout(0, 256, "TypeVal")},
    ),
}


def enums() -> dict[str, dict[str, int]]:
    """Every member the decoders check, with invented values, and each
    function by its name."""
    found: dict[str, dict[str, int]] = {name: {} for name in ENUM_NAMES}
    members = (*module_members(), *trigger_members(), *REGISTRY.catalogue_members())
    for number, (enum, member) in enumerate(members, start=5000):
        found[enum].setdefault(member, number)
    found["special_function"].update(
        {sf.name: sf_id for sf_id, sf in FUNCTIONS.items()}
    )
    found["special_function"].update({OUT_BIN: 1, VIRTUAL_IN_OUT: 2})
    return found


ENUMS = enums()
BIN, GROUP_CONTROL, PIN = (
    ENUMS["action_type"][name] for name in ("bin", "GroupControl", "SatelPin")
)
CATALOGUE = Catalogue(
    bundle_sha256="cd" * 32,
    extractor=EXTRACTOR,
    designer_version=None,
    special_functions=FUNCTIONS,
    broadcast_tables={},
    fixed_broadcasts=broadcast_set(FUNCTIONS, lambda sf: sf.fixed),
    generic_broadcasts={},
    action_ids={},
    action_fallback=action_fallback(FUNCTIONS),
    functions={
        f"{BIN}_0": FunctionEntry(BIN, 0, (), "Switch", ("SET", "RESET", "REWRITE")),
        # Function 2 has no sub-name at its own index, so Designer's gate fails
        # although sub-function 0 is REWRITE.
        f"{BIN}_2": FunctionEntry(BIN, 2, (), "Cycle", ("REWRITE",)),
        f"{GROUP_CONTROL}_0": FunctionEntry(
            GROUP_CONTROL, 0, (), "Group", ("SET", "REWRITE")
        ),
        f"{PIN}_4": FunctionEntry(PIN, 4, (), "Four", ("0",) * 5),
    },
    function_labels={},
    enums=ENUMS,
)

# --- an invented snapshot -----------------------------------------------------------


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


ABSENT = object()  # a device field that the entry leaves out


def device(
    factory: object,
    user: object,
    *records: ConditionRecord,
    label: str = "Module",
    links: bytes = b"",
    names: bytes = b"",
    supported: Sequence[int] = (FLAG, 8, DIM, 4),
    **fields: object,
) -> dict[str, object]:
    """A device entry holding ``records``. A field given as ABSENT is left out."""
    row: dict[str, object] = {
        "macProd": factory,
        "macUser": user,
        "typ": 7,
        "pcb": 0,
        "soft": 0,
        "protocol": 24,
        "name": b64(label.encode()),
        "conditions": b64(b"".join(encode_record(r) for r in records)),
        "linkedConditions": b64(links),
        "descriptions": b64(names),
        "supportedFunctions": b64(bytes(supported)),
        "conditionsMemSize": 1024,
        **fields,
    }
    return {key: value for key, value in row.items() if value is not ABSENT}


def snapshot(
    devices: Sequence[object],
    *,
    rows: Sequence[dict[str, object]] = (),
    objects: Sequence[SnapshotObject] = (),
    integrations: Sequence[dict[str, object]] = (),
    scenes: Sequence[dict[str, object]] = (),
) -> LogicSnapshot:
    return LogicSnapshot(
        captured_at=datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        library="0.81.0",
        server_version="4.1.2",
        bundle=None,
        device_list={"devices": list(devices)},
        data={"List": list(rows), "Status": "OK", "Time": 1},
        flag_conditions={"List": list(integrations), "Status": "OK", "Time": 1},
        scenes={"List": list(scenes)},
        objects=tuple(objects),
    )


def holding(
    *records: ConditionRecord, supported: Sequence[int] = (FLAG, 8), **kwargs: Any
) -> LogicSnapshot:
    """The source module, and the holder module with ``records``."""
    return snapshot(
        [
            device(SOURCE_FACTORY, SOURCE, supported=supported),
            device(HOLDER_FACTORY, HOLDER, *records),
        ],
        **kwargs,
    )


def term(op: int, byte: int, mask: int, value: int) -> TermSpec:
    return TermSpec(op, byte, mask, value)


ON = (term(0, 2, 0x01, 1),)  # the source's flag 0 is set
ALSO_ON = (term(0, 2, 0x02, 2),)  # the source's flag 1 is set


def record(
    destination: int,
    data: Sequence[int],
    *,
    func: int = 0,
    trigger: int | None = SOURCE,
    broadcast_type: int = 128,
    function: int = 0,
    terms: Sequence[TermSpec] = ON,
    **fields: Any,
) -> ConditionRecord:
    """A record that acts when its trigger holds, by default the source's
    flag 0 being set."""
    return build_record(
        trigger=trigger,
        broadcast_type=broadcast_type,
        function=function,
        terms=terms,
        destination=destination,
        action_function=func,
        action_data=bytes(data),
        **fields,
    )


def hearing(number: int) -> dict[str, Any]:
    """The fields of a trigger that hears event ``number``."""
    return {"trigger": None, "function": 2, "terms": (term(0, 2, 0xFFFF, number),)}


def switches(
    mask: int, *, sub: int = 0, width: int = 1, **fields: Any
) -> ConditionRecord:
    """A record that writes the holder's flags in ``mask``, with sub-function
    ``sub`` of function 0."""
    return record(SWITCH, (sub, *mask.to_bytes(width, "little")), **fields)


def cycles(mask: int, **fields: Any) -> ConditionRecord:
    """A record that cycles the holder's flags in ``mask``: function 2,
    sub-function 0."""
    return record(SWITCH, (0, mask, *bytes(9)), func=2, **fields)


def fires(number: int, **fields: Any) -> ConditionRecord:
    """A record that fires event ``number``."""
    return record(FIRE, number.to_bytes(2, "little"), **fields)


def repeats(ticks: int, **fields: Any) -> ConditionRecord:
    """A record that steps the holder's level 0 every ``ticks`` hundredths of
    a second."""
    return record(DIMMER, (0, 0x01, 0, 100, 5, ticks), func=10, **fields)


def groups(number: int, *, sub: int = 0, **fields: Any) -> ConditionRecord:
    """A record that sets group ``number`` with sub-function ``sub``."""
    return record(GROUPED, (sub, 0, number, 1, 1), **fields)


def enters(digit: int, **fields: Any) -> ConditionRecord:
    """A record that enters a PIN digit."""
    return record(KEYPAD, (digit,), **fields)


def link_entry(mac: int, byte: int, bit: int) -> bytes:
    """One link table entry: a flag bit of a broadcast of type 128."""
    return bytes(
        [
            mac & 255,
            mac >> 8 & 255,
            mac >> 16 & 255,
            mac >> 24 & 31,
            128,
            bit << 4 | byte,
        ]
    )


def holder_flag(io: int) -> str:
    return f"leaf_0_3c4d_{FLAG}_0_{io}"


def data_row(
    row_id: object, key: str, value: Mapping[str, object] | None
) -> dict[str, object]:
    """A data table row, its value written as base64 JSON."""
    encoded = None if value is None else b64(json.dumps(value).encode())
    return {"id": row_id, "key": key, "type": 0, "value": encoded}


def integration_row(
    row_id: int, number: int, trigger: str, kind: str = "push", text: str = ""
) -> dict[str, object]:
    return {
        "id": row_id,
        "nrFlagi": number,
        "wymuszenie": trigger,
        "akcja": kind,
        "ipAddr": "",
        "wartosc": 0,
        "value1": text,
    }


def scene_row(scene_id: int, name: str, actions: Sequence[str]) -> dict[str, object]:
    return {
        "id": scene_id,
        "parentId": -1,
        "sceneName": name,
        "sceneIdent": "",
        "active": 1,
        "lp": 1,
        "Actions": [{"action": text, "delay": 0} for text in actions],
        "Schedules": [],
    }


def decoded(found: LogicSnapshot, *, reveal: bool = False) -> LogicGraph:
    return decode(found, CATALOGUE, library="0.81.0", reveal=reveal)


def findings(found: LogicSnapshot) -> list[tuple[str, ...]]:
    """Each finding's code and subjects. The masked and the revealed graph
    give the same findings, and so does each graph read back from its text."""
    results: list[tuple[Finding, ...]] = []
    for reveal in (False, True):
        graph = decoded(found, reveal=reveal)
        result = check(graph)
        assert check(load_graph(dump_graph(graph))) == result
        results.append(result)
    assert results[0] == results[1]
    return [(finding.code, *finding.subjects) for finding in results[0]]


def holder(*ordinals: int) -> tuple[str, ...]:
    return tuple(f"0xD00D#{ordinal}" for ordinal in ordinals)


# --- a graph without faults ---------------------------------------------------------


def test_a_graph_without_faults_gives_no_finding() -> None:
    assert (
        findings(holding(switches(0x01), fires(300), switches(0x02, **hearing(300))))
        == []
    )


# --- same-event ---------------------------------------------------------------------

SAME_EVENT = holding(
    fires(300, **hearing(300)),
    fires(301, **hearing(301)),
    fires(302, **hearing(302), disabled=True),
    # It hears 300 and fires 301.
    fires(301, **hearing(300)),
    # Function 4 reads its first value -5 signed, and hears it as 65531.
    fires(65531, trigger=None, function=4, terms=(term(0, 2, 0xFFFF, -5),)),
)


def test_same_event_lists_every_enabled_condition_in_one_finding() -> None:
    assert findings(SAME_EVENT) == [
        ("missing-integration", *holder(4)),
        ("same-event", *holder(0, 1)),
        ("disabled", *holder(2)),
    ]


def test_a_null_on_either_side_never_gives_same_event() -> None:
    # Neither event trigger has a term, so neither has a first value. The
    # first action fires no event, and the second fires 300.
    nulls = holding(
        switches(0x01, trigger=None, function=2, terms=()),
        fires(300, trigger=None, function=2, terms=()),
        # It hears 301, and its action fires no event.
        switches(0x02, **hearing(301)),
    )
    conditions = decoded(nulls).document["conditions"]
    assert [c["trigger"]["first_value"] for c in conditions] == [None, None, 301]
    assert [c["action"]["event"] for c in conditions] == [None, 300, None]
    assert findings(nulls) == [
        ("unfired-event", *holder(2)),
        ("unheard-event", *holder(1)),
        ("unresolved", *holder(0)),
        ("unresolved", *holder(1)),
    ]


# --- infinite-repeat ----------------------------------------------------------------

REPEATS = holding(
    repeats(50, middle_function=2, middle_seconds=1.0, middle_count=3),
    repeats(50, middle_function=3),
    repeats(50, middle_function=5, middle_seconds=1.0),
    repeats(50, middle_function=9),
    repeats(25, **hearing(300)),
    # The interval is 0.
    repeats(0, middle_function=3),
    # Middles that do not restart the action.
    repeats(50, middle_function=1, middle_seconds=1.0),
    repeats(50, middle_function=8, middle_seconds=1.0),
    repeats(50, middle_function=4),
    repeats(50),
    # A disabled condition is skipped.
    repeats(50, middle_function=3, terms=ALSO_ON, disabled=True),
    # Raw middle 7, which the builder refuses.
    replace(repeats(50, terms=ALSO_ON), flags=0x70, tail=bytes(4)),
)


def test_infinite_repeat_needs_an_interval_and_a_restarting_trigger() -> None:
    assert findings(REPEATS) == [
        ("infinite-repeat", *holder(0)),
        ("infinite-repeat", *holder(1)),
        ("infinite-repeat", *holder(2)),
        ("infinite-repeat", *holder(3)),
        ("infinite-repeat", *holder(4)),
        ("disabled", *holder(10)),
        ("unfired-event", *holder(4)),
    ]


def test_infinite_repeat_names_the_interval() -> None:
    (found,) = [
        f
        for f in check(decoded(REPEATS))
        if (f.code, f.subjects) == ("infinite-repeat", holder(4))
    ]
    assert found.message == (
        "The action repeats every 0.25 s and its trigger can start it again, so "
        "it can repeat without end."
    )


def sends(period: int, **fields: Any) -> ConditionRecord:
    """A record that sends a KNX frame every ``period`` seconds."""
    return record(
        BUS, (0, 0x0A, 0x01, 0, 1, 0, 1, *period.to_bytes(2, "big")), **fields
    )


def test_a_knx_send_period_is_not_designers_interval() -> None:
    knx = snapshot(
        [
            device(SOURCE_FACTORY, SOURCE),
            device(
                HOLDER_FACTORY,
                HOLDER,
                sends(60, **hearing(300)),
                sends(60, middle_function=2, middle_seconds=1.0, middle_count=3),
                repeats(50, middle_function=2, middle_seconds=1.0, middle_count=3),
                supported=(DIM, 4, KNX, 1),
            ),
        ]
    )
    params = [c["action"]["params"] for c in decoded(knx).document["conditions"]]
    assert [p.get("send_interval_s") for p in params] == [60, 60, None]
    assert findings(knx) == [
        ("infinite-repeat", *holder(2)),
        ("unfired-event", *holder(0)),
    ]


# --- rewrite-conflict ---------------------------------------------------------------

REWRITES = holding(
    switches(0x01, sub=2),
    switches(0x01),
    # A rewrite alone on a leaf does not flag, and leaves stay apart.
    switches(0x02, sub=2),
    # A disabled rewrite is skipped.
    switches(0x04, sub=2, disabled=True),
    switches(0x04),
    # A rewrite under an event trigger is skipped.
    switches(0x08, sub=2, **hearing(300)),
    switches(0x08),
    # Function 2 fails the gate, although its sub-function 0 is REWRITE.
    cycles(0x10),
    switches(0x10),
    # Every group target shares one key.
    groups(5, sub=1),
    groups(6),
)


def test_rewrite_conflict_follows_designers_gates() -> None:
    assert findings(REWRITES) == [
        ("rewrite-conflict", *holder(0, 1)),
        ("rewrite-conflict", *holder(9, 10)),
        ("disabled", *holder(3)),
        ("unfired-event", *holder(5)),
    ]


def test_rewrite_conflict_counts_the_writes_on_the_target() -> None:
    messages = [
        f.message for f in check(decoded(REWRITES)) if f.code == "rewrite-conflict"
    ]
    assert messages == [
        (
            f"Enabled conditions write the leaf {holder_flag(0)} 2 times, and at least "
            "one of these writes is a rewrite."
        ),
        (
            "Enabled conditions write group targets 2 times, and at least one of these "
            "writes is a rewrite."
        ),
    ]


def test_two_modules_with_one_user_mac_pool_their_leaves() -> None:
    shared = snapshot(
        [
            device(SOURCE_FACTORY, SOURCE),
            device(0xA0, SHARED, switches(0x01, sub=2)),
            device(0xB0, SHARED, switches(0x01)),
        ]
    )
    assert findings(shared) == [
        ("mac-collision", "0xA0", "0xB0"),
        ("rewrite-conflict", "0xA0#0", "0xB0#0"),
    ]


PINS = holding(enters(4), enters(4, terms=ALSO_ON))


def test_a_masked_rewrite_flag_counts_as_false() -> None:
    # Revealed, both PIN digits pass the gate and neither rewrites. Masked,
    # both flags read *** and count as false, so no write is counted.
    actions = {
        reveal: [
            c["action"] for c in decoded(PINS, reveal=reveal).document["conditions"]
        ]
        for reveal in (False, True)
    }
    flags = {
        reveal: [(a["rewrite_gate"], a["rewrite"]) for a in found]
        for reveal, found in actions.items()
    }
    assert flags == {False: [("***", "***")] * 2, True: [(True, False)] * 2}
    assert findings(PINS) == [
        ("unknown-target", "0xD00D#0", "leaf_0_3c4d_23_9_0"),
        ("unknown-target", "0xD00D#1", "leaf_0_3c4d_23_9_0"),
    ]


# --- duplicate ----------------------------------------------------------------------


def test_duplicate_names_each_copy_with_the_first_disabled_ones_included() -> None:
    copies = holding(
        switches(0x01),
        switches(0x01),
        switches(0x01),
        switches(0x02, disabled=True),
        switches(0x02, disabled=True),
        # The disabled bit is part of the key, so these two differ.
        switches(0x04),
        switches(0x04, disabled=True),
    )
    assert findings(copies) == [
        ("duplicate", *holder(1, 0)),
        ("duplicate", *holder(2, 0)),
        ("duplicate", *holder(4, 3)),
        ("disabled", *holder(3)),
        ("disabled", *holder(4)),
        ("disabled", *holder(6)),
    ]


# --- events and integrations ----------------------------------------------------------

EVENTS = holding(
    fires(60002),
    fires(60005),
    fires(60005, terms=ALSO_ON),
    fires(60007, disabled=True),
    fires(60009),
    fires(300),
    switches(0x01, **hearing(300)),
    fires(301),
    switches(0x02, **hearing(302)),
    # A disabled condition fires no unheard event.
    fires(303, disabled=True),
    # A disabled condition still fires and hears.
    switches(0x04, **hearing(304)),
    fires(304, disabled=True),
    fires(305),
    switches(0x08, **hearing(305), disabled=True),
    integrations=[
        integration_row(2, 60002, "zdarzenie"),
        integration_row(7, 60007, "zdarzenie"),
        integration_row(8, 60008, "zdarzenie"),
        integration_row(3, 60003, ""),
        # Only an event integration counts for an event number.
        integration_row(9, 60009, "zbocze_narastajace"),
        # An event integration below 60000 is no orphan.
        integration_row(4, 300, "zdarzenie"),
        integration_row(6, 60006, "co_minute"),
    ],
)


def test_event_numbers_and_integrations_meet() -> None:
    assert findings(EVENTS) == [
        ("missing-integration", *holder(1, 2)),
        ("missing-integration", *holder(4)),
        ("orphan-integration", "integration:7"),
        ("orphan-integration", "integration:8"),
        ("detached-integration", "integration:3"),
        # Digit runs in a subject compare as numbers.
        ("disabled", *holder(3)),
        ("disabled", *holder(9)),
        ("disabled", *holder(11)),
        ("disabled", *holder(13)),
        ("unfired-event", *holder(8)),
        ("unheard-event", *holder(7)),
    ]


def test_event_60000_is_the_first_integration_event() -> None:
    assert findings(holding(fires(60000), fires(59999))) == [
        ("missing-integration", *holder(0)),
        ("unheard-event", *holder(1)),
    ]
    rows = [
        integration_row(1, 60000, "zdarzenie"),
        integration_row(2, 59999, "zdarzenie"),
    ]
    disabled = holding(
        fires(60000, disabled=True), fires(59999, disabled=True), integrations=rows
    )
    assert findings(disabled) == [
        ("orphan-integration", "integration:1"),
        ("disabled", *holder(0)),
        ("disabled", *holder(1)),
    ]


def test_an_event_integration_hears_an_event_below_60000() -> None:
    heard = holding(
        fires(301),
        fires(302),
        fires(303),
        integrations=[
            integration_row(1, 301, "zdarzenie"),
            # Only an event integration hears an event.
            integration_row(2, 302, "zbocze_narastajace"),
        ],
    )
    assert findings(heard) == [
        ("unheard-event", *holder(1)),
        ("unheard-event", *holder(2)),
    ]
    messages = [f.message for f in check(decoded(heard))]
    assert messages[0] == (
        "An enabled condition fires event 302, and no condition or integration "
        "with an event trigger hears it."
    )


# --- structural faults of a condition -------------------------------------------------

STRUCTURE = snapshot(
    [
        device(SOURCE_FACTORY, SOURCE, supported=(FLAG, 1)),
        device(
            HOLDER_FACTORY,
            HOLDER,
            switches(0x01, links=bytes([0, 2])),
            switches(0x02, links=bytes([1, 3, 4])),
            switches(0x04, trigger=OTHER),
            switches(
                0x08,
                trigger=KNX_SOURCE,
                broadcast_type=133,
                function=6,
                terms=(),
                type_value=TypeValue(LEVEL, 2, 1, 0, 20),
            ),
            switches(0x0301, width=2),
            record(0xA0, (1, 2)),
            switches(0x10, trigger=None, function=2, terms=(term(1, 2, 0xFFFF, 9),)),
            # A greater on two bits reads raw, and flag 1 is outside the tree.
            switches(0x20, terms=(term(2, 2, 0x03, 0x01),)),
            switches(0x40, disabled=True),
            links=link_entry(SOURCE, 2, 0) + link_entry(OTHER, 2, 0),
        ),
        # A refused map gives its leaves no tree, which is not a fault.
        device(0xE0, 0x7777, switches(0x01), supportedFunctions=ABSENT),
    ]
)


def test_each_condition_fault_gives_its_own_finding() -> None:
    leaves = decoded(STRUCTURE).document["leaves"]
    assert leaves[f"leaf_0_7777_{FLAG}_0_0"]["in_tree"] is None
    assert findings(STRUCTURE) == [
        ("dangling-link", *holder(0)),
        ("dangling-link", *holder(1)),
        ("unknown-source", *holder(1)),
        ("unknown-source", *holder(2)),
        ("unknown-target", *holder(4), holder_flag(8), holder_flag(9)),
        ("disabled", *holder(8)),
        ("unresolved", *holder(1)),
        ("unresolved", *holder(2)),
        ("unresolved", *holder(3)),
        ("unresolved", *holder(5)),
        ("unresolved", *holder(6)),
        ("unresolved", *holder(7)),
    ]


def test_condition_fault_messages_name_indices_macs_leaves_and_parts() -> None:
    messages = {(f.code, f.subjects[0]): f.message for f in check(decoded(STRUCTURE))}
    assert messages[("dangling-link", "0xD00D#0")] == (
        "The link names index 2 past the end of the module's link table."
    )
    assert messages[("dangling-link", "0xD00D#1")] == (
        "The link names indices 3 and 4 past the end of the module's link table."
    )
    assert messages[("unknown-source", "0xD00D#2")] == (
        "No module in the device list carries the source mac 0x2B3C that the "
        "condition names."
    )
    assert messages[("unknown-target", "0xD00D#4")] == (
        "The action targets 2 leaves that no module's leaf tree holds."
    )
    assert messages[("unresolved", "0xD00D#1")] == (
        "The decoder could not resolve part of the condition's link."
    )
    assert messages[("unresolved", "0xD00D#5")] == (
        "The decoder could not resolve part of the condition's action."
    )


# --- the inventory, the data table and the unsupported entries ----------------------

INVENTORY = snapshot(
    [
        device(SOURCE_FACTORY, SOURCE),
        device(HOLDER_FACTORY, HOLDER),
        device(0xE1, 0x7777, protocol=25),
    ],
    rows=[
        data_row(1, "0|AAAA|BBBB", {"description": "Lost"}),
        data_row(2, "0|CCCC|DDDD", {}),
        data_row("x", "0|q", None),
    ],
    objects=[
        SnapshotObject(64, "Lamp", "przekaznik", holder_flag(0)),
        SnapshotObject(65, "Far", "flaga", f"leaf_0_8888_{FLAG}_0_0"),
        SnapshotObject(66, "Radio", "flaga", f"leaf_2_1a2b_{FLAG}_0_0"),
        SnapshotObject(67, "Knx", "flaga", f"leaf_5_11010203_{LEVEL}_0_2"),
        SnapshotObject(70, "Bad", "flaga", "not a leaf"),
        SnapshotObject(71, "Odd", "flaga", "leaf_0_1a2b_99_0_0"),
    ],
    scenes=[
        scene_row(
            5,
            "Evening",
            [
                "set/64/turnOn",
                "set/193/setRollerPos/30/0",
                "set/83/arm/1234",
                "set/193/turnOff",
                "garage/open",
            ],
        ),
        scene_row(6, "Morning", ["set/64/turnOff"]),
        scene_row(7, "Night", ["set/0099/turnOn"]),
    ],
)


def test_the_inventory_the_rows_and_the_unsupported_entries() -> None:
    assert findings(INVENTORY) == [
        ("scene-unknown-object", "scene:5", "193", "83"),
        ("scene-unknown-object", "scene:7", "99"),
        ("object-without-module", "65", f"leaf_0_8888_{FLAG}_0_0"),
        ("orphan-description",),
        # The object entry, then the data row, then the module.
        ("unsupported-module",),
        ("unsupported-module",),
        ("unsupported-module", "0xE1"),
    ]


def test_inventory_messages_count_and_point_at_the_entry() -> None:
    messages = [(f.code, f.message) for f in check(decoded(INVENTORY))]
    assert messages == [
        (
            "scene-unknown-object",
            (
                "The scene acts on 2 objects outside the object inventory, which "
                "lists only the objects the library admits."
            ),
        ),
        (
            "scene-unknown-object",
            (
                "The scene acts on 1 object outside the object inventory, which "
                "lists only the objects the library admits."
            ),
        ),
        (
            "object-without-module",
            "The object's leaf is a CAN leaf whose mac no module of the graph carries.",
        ),
        (
            "orphan-description",
            (
                "No decoded condition matches 2 description rows of the data table, "
                "and such a row can belong to a record the graph could not decode."
            ),
        ),
        (
            "unsupported-module",
            (
                "Unsupported entry 1 of the graph names a part of the snapshot that "
                "the decoder could not read."
            ),
        ),
        (
            "unsupported-module",
            (
                "Unsupported entry 2 of the graph names a part of the snapshot that "
                "the decoder could not read."
            ),
        ),
        (
            "unsupported-module",
            (
                "Unsupported entry 0 of the graph names a part of the snapshot that "
                "the decoder could not read."
            ),
        ),
    ]


def test_one_orphan_row_is_counted_in_the_singular() -> None:
    (found,) = check(decoded(holding(rows=[data_row(1, "0|AAAA|BBBB", {})])))
    assert found.message.startswith("No decoded condition matches 1 description row ")


# --- mac-collision --------------------------------------------------------------------


def test_mac_collision_groups_the_module_items_by_user_mac() -> None:
    collided = snapshot(
        [
            device(0xA0, SHARED),
            device(0xB0, SHARED),
            device(SOURCE_FACTORY, SOURCE),
            # It repeats a factory mac, so only the next entry with its user
            # mac gives a module item.
            device(0xA0, 0x6666),
            device(0xC0, 0x6666),
        ]
    )
    assert findings(collided) == [
        ("mac-collision", "0xA0", "0xB0"),
        ("mac-collision", "0xC0"),
        ("unsupported-module",),
    ]
    messages = [f.message for f in check(decoded(collided))[:2]]
    assert messages == [
        f"More than one device entry carries the user mac {mac}, so a trigger, a "
        "link or a description key that names it is ambiguous."
        for mac in ("0x5555", "0x6666")
    ]


# --- the remaining messages -----------------------------------------------------------


def test_the_event_messages_name_the_numbers_and_the_ids() -> None:
    messages = [(f.code, f.message) for f in check(decoded(EVENTS))]
    assert messages[:5] == [
        (
            "missing-integration",
            (
                "An enabled condition fires event 60005, and no integration with an "
                "event trigger has that number."
            ),
        ),
        (
            "missing-integration",
            (
                "An enabled condition fires event 60009, and no integration with an "
                "event trigger has that number."
            ),
        ),
        (
            "orphan-integration",
            "The integration waits for event 60007, and no enabled condition fires it.",
        ),
        (
            "orphan-integration",
            "The integration waits for event 60008, and no enabled condition fires it.",
        ),
        (
            "detached-integration",
            (
                "The integration has no trigger, so Designer hides it and can reuse "
                "its id, but its stored fields and their secrets stay on the server."
            ),
        ),
    ]
    assert messages[-2:] == [
        (
            "unfired-event",
            (
                "A condition hears event 302 and no condition fires it, though the "
                "app or /api may fire it."
            ),
        ),
        (
            "unheard-event",
            (
                "An enabled condition fires event 301, and no condition or "
                "integration with an event trigger hears it."
            ),
        ),
    ]


def test_a_duplicate_names_the_first_condition_with_its_key() -> None:
    (found,) = check(decoded(holding(switches(0x01), switches(0x01))))
    assert found.message == (
        "The condition has the same description key as 0xD00D#0, the first such "
        "condition on its module."
    )


def test_an_unknown_source_lists_each_mac_once() -> None:
    found = snapshot(
        [
            device(SOURCE_FACTORY, SOURCE),
            device(
                HOLDER_FACTORY,
                HOLDER,
                switches(0x01, trigger=OTHER, links=bytes([0, 1])),
                links=link_entry(OTHER, 2, 0) + link_entry(SHARED, 2, 0),
            ),
        ]
    )
    assert findings(found) == [
        ("unknown-source", *holder(0)),
        ("unresolved", *holder(0)),
    ]
    messages = {f.code: f.message for f in check(decoded(found))}
    assert messages["unknown-source"] == (
        "No module in the device list carries the source macs 0x2B3C and 0x5555 "
        "that the condition names."
    )
    assert messages["unresolved"] == (
        "The decoder could not resolve part of the condition's trigger and link."
    )


# --- the codes ----------------------------------------------------------------------

FIXTURES = (
    SAME_EVENT,
    REPEATS,
    REWRITES,
    PINS,
    EVENTS,
    STRUCTURE,
    INVENTORY,
    holding(switches(0x01), switches(0x01)),
    snapshot([device(0xA0, SHARED), device(0xB0, SHARED)]),
)


def test_every_code_has_its_severity_and_its_designer_flag() -> None:
    found = {
        (f.code, f.severity, f.designer)
        for fixture in FIXTURES
        for f in check(decoded(fixture))
    }
    assert sorted(found) == [
        ("dangling-link", "error", False),
        ("detached-integration", "info", False),
        ("disabled", "info", False),
        ("duplicate", "warning", True),
        ("infinite-repeat", "error", True),
        ("mac-collision", "error", False),
        ("missing-integration", "error", False),
        ("object-without-module", "info", False),
        ("orphan-description", "info", False),
        ("orphan-integration", "warning", False),
        ("rewrite-conflict", "warning", True),
        ("same-event", "error", True),
        ("scene-unknown-object", "warning", False),
        ("unfired-event", "info", False),
        ("unheard-event", "info", False),
        ("unknown-source", "warning", False),
        ("unknown-target", "warning", False),
        ("unresolved", "info", False),
        ("unsupported-module", "info", False),
    ]


def natural(text: str) -> list[str | int]:
    """``text`` with each ``0x`` run of uppercase hex digits, and each run of
    decimal digits, read as a number."""
    parts = re.split("(0x[0-9A-F]+|[0-9]+)", text)
    return [
        int(part.removeprefix("0x"), 16 if part.startswith("0x") else 10)
        if index % 2
        else part
        for index, part in enumerate(parts)
    ]


def test_findings_sort_by_severity_then_code_then_first_subject() -> None:
    for fixture in FIXTURES:
        found = check(decoded(fixture))
        ranks = [
            (
                ("error", "warning", "info").index(f.severity),
                f.code,
                natural(first := f.subjects[0] if f.subjects else ""),
                first,
            )
            for f in found
        ]
        assert ranks == sorted(ranks)


def test_a_natural_tie_falls_back_to_the_plain_string() -> None:
    subjects = ["0xA#11", "0xA#3", "0xA#03", "0xA#2", "0xB#1", ""]
    found = [
        Finding("disabled", "info", (s,) if s else (), "", False) for s in subjects
    ]
    ordered = sorted(found, key=_order)
    assert [f.subjects for f in ordered] == [
        (),
        ("0xA#2",),
        ("0xA#03",),
        ("0xA#3",),
        ("0xA#11",),
        ("0xB#1",),
    ]


def ordered(*subjects: str) -> list[str]:
    """The subjects in the order their findings sort."""
    found = [Finding("disabled", "info", (s,), "", False) for s in subjects]
    return [f.subjects[0] for f in sorted(found, key=_order)]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("0xB#0", "0xAB#0"),
        ("0xC0E#1", "0xC0DE#9"),
        ("0xFF#0", "0x100#0"),
        ("#2", "#10"),
        ("scene:9", "scene:10"),
        ("0x0A", "0xA"),
    ],
)
def test_a_hex_mac_and_a_decimal_run_sort_by_value(first: str, second: str) -> None:
    assert ordered(second, first) == [first, second]


def test_a_number_with_leading_zeros_ties_and_the_raw_subject_decides() -> None:
    padded, plain = (
        Finding("disabled", "info", (s,), "", False) for s in ("0x0A#07", "0xA#7")
    )
    assert _order(padded)[:3] == _order(plain)[:3]
    assert ordered("0xA#7", "0x0A#07") == ["0x0A#07", "0xA#7"]


def test_a_ref_with_thousands_of_digits_sorts() -> None:
    long = "0xA#" + "9" * 5000
    longer = "0xA#1" + "0" * 5000
    assert ordered(longer, "0xA#2", long) == ["0xA#2", long, longer]


# --- the fields the checks read -------------------------------------------------------

type Change = Callable[[dict[str, Any]], None]


def put(*path: str | int, value: object) -> Change:
    """A change that sets the field at ``path``."""

    def change(document: dict[str, Any]) -> None:
        *head, last = path
        target: Any = document
        for step in head:
            target = target[step]
        target[last] = value

    return change


def drop(*path: str | int) -> Change:
    """A change that removes the field at ``path``."""

    def change(document: dict[str, Any]) -> None:
        *head, last = path
        target: Any = document
        for step in head:
            target = target[step]
        del target[last]

    return change


def changed(found: LogicSnapshot, change: Change) -> LogicGraph:
    """The masked graph of ``found``, changed."""
    document = copy.deepcopy(dict(decoded(found).document))
    change(document)
    return LogicGraph(document)


C0 = ("conditions", 0)


@pytest.mark.parametrize(
    ("found", "change", "message"),
    [
        (STRUCTURE, drop("conditions"), "conditions is not a list"),
        (STRUCTURE, drop("leaves"), "leaves is not an object"),
        (
            STRUCTURE,
            put("orphan_descriptions", value={}),
            "orphan_descriptions is not a list",
        ),
        (STRUCTURE, put("modules", 1, value="0xD00D"), "modules[1] is not an object"),
        (
            STRUCTURE,
            drop("modules", 1, "user_mac_unique"),
            "modules[1].user_mac_unique is not a bool",
        ),
        (
            INVENTORY,
            put("objects", "64", value=[]),
            'objects["64"] is not an object',
        ),
        (
            INVENTORY,
            drop("objects", "64", "leaf"),
            'objects["64"].leaf is not a string',
        ),
        (
            INVENTORY,
            put("leaves", holder_flag(0), "in_tree", value="yes"),
            f'leaves["{holder_flag(0)}"].in_tree is not a bool or null',
        ),
        (
            STRUCTURE,
            put(*C0, "trigger", "predicates", 0, "in_tree", value="yes"),
            "conditions[0].trigger.predicates[0].in_tree is not a bool or null",
        ),
        (
            STRUCTURE,
            put(*C0, "trigger", "kind", value="radio"),
            'conditions[0].trigger.kind is not "broadcast" or "event"',
        ),
        (
            STRUCTURE,
            put("conditions", 6, "trigger", "first_value", value="9"),
            "conditions[6].trigger.first_value is not an integer or null",
        ),
        (
            STRUCTURE,
            put("conditions", 1, "link", "members", 0, "known_source", value=None),
            "conditions[1].link.members[0].known_source is not a bool",
        ),
        (
            STRUCTURE,
            put("conditions", 1, "link", "members", 2, value=2),
            "conditions[1].link.members[2] is not an object",
        ),
        (
            STRUCTURE,
            put("conditions", 4, "action", "targets", 1, "leaf", value=holder_flag(30)),
            "conditions[4].action.targets[1].leaf is not a key of leaves",
        ),
        (
            STRUCTURE,
            put(*C0, "action", "targets", value="none"),
            "conditions[0].action.targets is not a list or null",
        ),
        (
            REWRITES,
            put("conditions", 9, "action", "targets", 0, "group", value="5"),
            "conditions[9].action.targets[0].group is not an integer",
        ),
        (
            REWRITES,
            put(*C0, "action", "rewrite", value=1),
            "conditions[0].action.rewrite is not a bool, *** or null",
        ),
        (
            REPEATS,
            put(*C0, "action", "params", "interval_s", value="0.5"),
            "conditions[0].action.params.interval_s is not a number, *** or null",
        ),
        (
            REPEATS,
            put(*C0, "middle", "function", value=2),
            "conditions[0].middle.function is not a string",
        ),
        (
            EVENTS,
            put("integrations", 0, "trigger", "number", value="60002"),
            "integrations[0].trigger.number is not an integer",
        ),
        (
            INVENTORY,
            put("scenes", 0, "actions", 1, "object", value=193),
            "scenes[0].actions[1].object is not a string or null",
        ),
        (
            INVENTORY,
            put("unsupported", 0, "module", value=225),
            "unsupported[0].module is not a string or null",
        ),
    ],
)
def test_a_field_a_check_reads_must_have_its_form(
    found: LogicSnapshot, change: Change, message: str
) -> None:
    with pytest.raises(GraphError) as caught:
        check(changed(found, change))
    assert str(caught.value) == f"the graph's {message}"


def test_a_graph_error_never_quotes_the_value() -> None:
    change = put(*C0, "trigger", "kind", value="Zorblax secret")
    with pytest.raises(GraphError) as caught:
        check(changed(STRUCTURE, change))
    assert "Zorblax" not in str(caught.value)


def test_an_unknown_key_is_allowed_everywhere() -> None:
    def extend(document: dict[str, Any]) -> None:
        document["extra"] = {"nested": [1, 2]}
        for condition in document["conditions"]:
            condition["extra"] = True
            condition["action"]["extra"] = "x"
            condition["trigger"]["extra"] = None
        for leaf in document["leaves"].values():
            leaf["extra"] = 0

    assert check(changed(STRUCTURE, extend)) == check(decoded(STRUCTURE))


def test_a_masked_interval_passes_and_never_repeats() -> None:
    change = put(*C0, "action", "params", "interval_s", value="***")
    found = [(f.code, *f.subjects) for f in check(changed(REPEATS, change))]
    assert ("infinite-repeat", *holder(0)) not in found
    assert ("infinite-repeat", *holder(1)) in found


# --- the findings document ------------------------------------------------------------


def test_the_findings_document_is_pinned() -> None:
    text = dump_findings(check(decoded(SAME_EVENT)), library="0.81.0", revealed=False)
    assert text == (
        "{\n"
        '  "schema": "ampio-logic-findings/1",\n'
        '  "library": "0.81.0",\n'
        '  "graph": {\n'
        '    "revealed": false\n'
        "  },\n"
        '  "findings": [\n'
        "    {\n"
        '      "code": "missing-integration",\n'
        '      "severity": "error",\n'
        '      "subjects": [\n'
        '        "0xD00D#4"\n'
        "      ],\n"
        '      "message": "An enabled condition fires event 65531, and no '
        'integration with an event trigger has that number.",\n'
        '      "designer": false\n'
        "    },\n"
        "    {\n"
        '      "code": "same-event",\n'
        '      "severity": "error",\n'
        '      "subjects": [\n'
        '        "0xD00D#0",\n'
        '        "0xD00D#1"\n'
        "      ],\n"
        '      "message": "Each listed condition is enabled and fires the event '
        'that its own trigger hears.",\n'
        '      "designer": true\n'
        "    },\n"
        "    {\n"
        '      "code": "disabled",\n'
        '      "severity": "info",\n'
        '      "subjects": [\n'
        '        "0xD00D#2"\n'
        "      ],\n"
        '      "message": "The condition is disabled.",\n'
        '      "designer": false\n'
        "    }\n"
        "  ]\n"
        "}\n"
    )


def test_an_empty_document_writes_its_text_unescaped() -> None:
    text = dump_findings((), library="0.81.0+\u017c", revealed=True)
    assert json.loads(text) == {
        "schema": "ampio-logic-findings/1",
        "library": "0.81.0+\u017c",
        "graph": {"revealed": True},
        "findings": [],
    }
    assert "\u017c" in text
    assert text.endswith("}\n")


# --- messages -------------------------------------------------------------------------

TOKENS = (
    "Zorblax",
    "Quintor",
    "Plimsk",
    "Vardune",
    "Hoxley",
    "Brintel",
    "Mervash",
    "Tolvane",
    "Gribble",
    "Sendrik",
    "Kestrow",
)
DESCRIBED = switches(0x01, id=1, disabled=True)


def described(io: int, text: str) -> bytes:
    """One record of a descriptions field: the CAN name of a flag leaf."""
    body = text.encode()
    head = (len(body) + 10, FLAG_DESC, io, 0, 0)
    return b"".join(value.to_bytes(2, "little") for value in head) + body


NAMED = snapshot(
    [
        device(SOURCE_FACTORY, SOURCE, label="Zorblax", names=described(0, "Kestrow")),
        device(
            HOLDER_FACTORY,
            HOLDER,
            DESCRIBED,
            fires(60010),
            switches(0x0100, width=2),
            label="Quintor",
        ),
        device(0xA0, SHARED, label="Plimsk"),
        device(0xB0, SHARED, label="Plimsk"),
    ],
    rows=[
        data_row(
            1, description_key(DESCRIBED, LinkTable(b"")), {"description": "Vardune"}
        ),
        data_row(2, "conditionGroup_1", {"description": "Hoxley"}),
        data_row(3, "0|AAAA|BBBB", {"description": "Brintel"}),
    ],
    objects=[
        SnapshotObject(65, "Mervash", "flaga", f"leaf_0_8888_{FLAG}_0_0"),
        SnapshotObject(66, "Kestrow", "flaga", f"leaf_0_1a2b_{FLAG}_0_0"),
    ],
    scenes=[scene_row(5, "Tolvane", ["set/193/setText/Gribble"])],
    integrations=[
        integration_row(3, 60003, "", text="Sendrik"),
        integration_row(4, 60004, "zdarzenie", "run_scene"),
    ],
)


def test_no_message_quotes_a_name_a_description_or_a_masked_value() -> None:
    revealed = decoded(NAMED, reveal=True)
    text = dump_graph(revealed)
    assert all(token in text for token in TOKENS)
    for graph in (revealed, decoded(NAMED)):
        found = check(graph)
        assert len({f.code for f in found}) >= 8
        messages = " ".join(f.message for f in found)
        assert not any(token in messages for token in TOKENS)
        assert "***" not in messages


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

_OUTPUT_IDS = re.compile(r"[0-9]+(?:,[0-9]+)*")
_OBJECT_ID = re.compile(r"[0-9]+")
_SONOS_PLAY = {
    "sonos_partymode",
    "sonos_stop",
    "sonos_play",
    "sonos_pause",
    "sonos_next",
    "sonos_previous",
    "sonos_nextRadio",
    "sonos_prevRadio",
    "sonos_prevRadio_no_stop",
    "sonos_nextRadio_no_stop",
}
_RADIO_ONLY = {
    "ipradio_prev",
    "ipradio_pause",
    "ipradio_mute",
    "ipradio_unmute",
    "ipradio_resume",
    "ipradio_next",
}
_TEDEE = {"tedee_lock", "tedee_unlock", "tedee_pull"}
# A field's rule is "kept", "text" (masked_text), "hidden" (the bare mask),
# "url", "outputs" or "object_id".
_RULES: dict[str, dict[str, str]] = {
    "url_execute": {"url": "url"},
    "bash_function": {"command": "text"},
    **{
        kind: {"selector": "kept", "mode": "kept"}
        for kind in ("run_scene", "undo_scene", "off_scene")
    },
    **{
        kind: {"bridge_ip": "text", "device_id": "hidden", "token": "text"}
        for kind in _TEDEE
    },
    **{kind: {"speaker_ip": "text"} for kind in _SONOS_PLAY},
    **{
        kind: {"speaker_ip": "text", "step": "kept"}
        for kind in ("sonos_setVolume", "sonos_volumeUp", "sonos_volumeDown")
    },
    "sonos_playFavorite": {"speaker_ip": "text", "favorite": "text"},
    **{kind: {"radio": "object_id"} for kind in _RADIO_ONLY},
    "ipradio_preset": {"radio": "object_id", "preset": "kept"},
    "ipradio_volumeUp": {"radio": "object_id", "step": "kept"},
    "ipradio_volumeDown": {"radio": "object_id", "step": "kept"},
    "ipradio_volume": {"radio": "object_id", "volume": "kept"},
    "tts": {"outputs": "outputs", "volume": "kept", "text": "text"},
    **{
        kind: {"payload": "text", "legacy": "text"}
        for kind in ("push", "message", "call", "2way_sms")
    },
}


def _expected_mask(rule: str, revealed: object) -> object:
    """The masked form of a revealed field value under a rule."""
    if rule == "kept":
        return revealed
    if rule == "hidden":
        return MASKED
    if not isinstance(revealed, str):
        return MASKED
    if rule == "url":
        return masked_url(revealed)
    if rule == "outputs" and _OUTPUT_IDS.fullmatch(revealed):
        return revealed
    if rule == "object_id" and _OBJECT_ID.fullmatch(revealed):
        return revealed
    return masked_text(revealed)


def _rule_for(kind: str, name: str, revealed: object) -> str:
    """Any kind without an entry masks every field: strings as text and
    numbers as the bare mask."""
    rules = _RULES.get(kind)
    if rules is None:
        return "text" if isinstance(revealed, str) else "hidden"
    return rules[name]


def _masking_violations(masked: LogicGraph, revealed: LogicGraph) -> int:
    """The integration fields that do not read as their rule gives, counted.

    A revealed value that is already equal to its masked form (a bare URL
    with no path, a kept output list or object id) is a legitimate equality,
    so a url, outputs or object_id field is compared with the rule's form and
    not required to differ. A text or hidden field always differs, even when empty, because
    its masked form carries a mask.
    """
    shown = {row["id"]: row for row in revealed.document["integrations"]}
    hidden = {row["id"]: row for row in masked.document["integrations"]}
    bad = int(set(shown) != set(hidden))
    for number in shown.keys() & hidden.keys():
        before, after = shown[number]["fields"], hidden[number]["fields"]
        kind = shown[number]["kind"]
        bad += int(kind != hidden[number]["kind"] or set(before) != set(after))
        for name in before.keys() & after.keys():
            rule = _rule_for(kind, name, before[name])
            bad += int(after[name] != _expected_mask(rule, before[name]))
            if rule in {"text", "hidden"}:
                bad += int(after[name] == before[name])
    return bad


def _url_path_leaks(graph: LogicGraph) -> int:
    """The url_execute fields that keep anything after the authority."""
    leaks = 0
    for row in graph.document["integrations"]:
        if row["kind"] != "url_execute":
            continue
        value = row["fields"]["url"]
        if value.startswith(f"{MASKED} ("):
            continue
        parts = urlsplit(value)
        leaks += int(
            parts.path not in ("", f"/{MASKED}") or bool(parts.query or parts.fragment)
        )
    return leaks


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_a_real_capture_checks_alike_masked_and_revealed() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    masked = decode(snapshot, catalogue, library="0.0.0")
    revealed = decode(snapshot, catalogue, library="0.0.0", reveal=True)
    hidden_findings = check(masked)
    shown_findings = check(revealed)

    # Both documents serialize.
    for found, flag in ((hidden_findings, False), (shown_findings, True)):
        text = dump_findings(found, library="0.0.0", revealed=flag)
        assert json.loads(text)["graph"]["revealed"] is flag

    def keyed(found: Sequence[Finding]) -> set[tuple[str, ...]]:
        return {(f.code, *f.subjects) for f in found if f.code != "rewrite-conflict"}

    # Every code but rewrite-conflict agrees in code and subjects.
    apart = len(keyed(hidden_findings) ^ keyed(shown_findings))
    assert apart == 0, f"{apart} findings differ between masked and revealed"
    # A masked rewrite flag counts as false, so a secret action's write drops
    # out of a masked rewrite-conflict finding, which can then list fewer
    # subjects or vanish. Each masked finding's subjects sit within those of
    # a revealed one.
    revealed_sets = [
        set(f.subjects) for f in shown_findings if f.code == "rewrite-conflict"
    ]
    outside = sum(
        not any(set(f.subjects) <= shown for shown in revealed_sets)
        for f in hidden_findings
        if f.code == "rewrite-conflict"
    )
    assert outside == 0, f"{outside} masked rewrite-conflict findings fit none revealed"

    codes = {f.code for f in shown_findings}
    for code in ("orphan-description", "detached-integration"):
        assert code in codes, f"the {code} finding is missing"

    bad = _masking_violations(masked, revealed)
    assert bad == 0, f"{bad} integration fields are not masked as they must be"
    leaks = _url_path_leaks(masked)
    assert leaks == 0, f"{leaks} masked URLs keep a path"
