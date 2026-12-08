"""The logic graph: the masked forms, one condition's parts as JSON, and the
whole document decoded from a snapshot."""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    EXTRACTOR,
    ActionFallback,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    FunctionEntry,
    GraphError,
    LogicGraph,
    LogicSnapshot,
    SnapshotObject,
    SpecialFunction,
    SubFunction,
    TableLayout,
    _modulemap,
    decode,
    dump_graph,
    extract_catalogue,
    load_graph,
    load_snapshot,
)
from ampio_mqtt.logic._actions import Action, ActionDecoder
from ampio_mqtt.logic._actions._decode import REGISTRY
from ampio_mqtt.logic._actions._devices import Group12
from ampio_mqtt.logic._actions._layout import (
    Context,
    Data,
    Layout,
    Leaf,
    Mask,
    Registry,
    Scalar,
)
from ampio_mqtt.logic._catalogue import ENUM_NAMES, action_fallback, broadcast_set
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    Int32Value,
    LinkTable,
    TermSpec,
    TypeValue,
    build_record,
    decode_record,
    description_key,
    encode_record,
    split_container,
)
from ampio_mqtt.logic._graph_conditions import (
    action_json,
    link_json,
    middle_json,
    rewrite_json,
    state_json,
    trigger_json,
    written_mac,
)
from ampio_mqtt.logic._leaves import leaf_tree
from ampio_mqtt.logic._legacy import (
    OUT_BIN,
    VIRTUAL_IN_OUT,
    Device,
    SupportedFunction,
    module_members,
)
from ampio_mqtt.logic._mask import MASKED, masked_items, masked_text
from ampio_mqtt.logic._modulemap import LeafTrees, ModuleMap, ModuleMaps
from ampio_mqtt.logic._modulemap import build_module_maps as _build_maps
from ampio_mqtt.logic._triggers import (
    NOT_IN_TREE,
    BroadcastTrigger,
    Predicate,
    RawPredicate,
    State,
    TriggerResolver,
    Unresolved,
    Via,
    trigger_members,
)


def same_form(found: object, expected: object) -> None:
    """``found`` is ``expected`` key for key, in order and type, as JSON text."""
    assert json.dumps(found, allow_nan=False) == json.dumps(expected, allow_nan=False)
    assert repr(found) == repr(expected)


# --- the masked forms -------------------------------------------------------


def test_a_masked_string_keeps_only_its_length() -> None:
    assert MASKED == "***"
    assert masked_text("Front door") == "*** (10 chars)"
    assert masked_text("") == "*** (0 chars)"


def test_a_masked_list_keeps_only_its_length() -> None:
    assert masked_items(b"\x01\x02\x03") == "*** (3 items)"
    assert masked_items([]) == "*** (0 items)"


def test_a_mac_is_written_as_upper_case_hex() -> None:
    assert written_mac(0xC0DE) == "0xC0DE"
    assert written_mac(0x1A2B3C4D) == "0x1A2B3C4D"
    assert written_mac(0) == "0x0"


# --- an invented catalogue and device list ----------------------------------

SOURCE = 0x1A2B  # the user mac of the module that sends the broadcasts
OTHER = 0x2B3C  # a user mac that no device entry has
HOLDER = 0x3C4D  # the user mac of the module that holds the actions
FLAG, TEMP, LEVEL, TOY, WIDE, TYPED = 3, 20, 77, 40, 1005, 1100
TOY_TYPE, EVENT_TYPE = 5, 7


def special(
    name: str,
    trigger: str | None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    *,
    visual: str | None = None,
) -> SpecialFunction:
    """A special function with only the fields the resolvers read."""
    return SpecialFunction(
        name=name,
        rw=None,
        visual_type=visual,
        trigger_type=trigger,
        action_type=None,
        action_dst_raw=None,
        fixed=bool(broadcasts),
        generic=False,
        broadcasts=broadcasts or {},
        sub_functions={},
    )


FUNCTIONS = {
    FLAG: special("FLAG_BITS", "bin", {128: BroadcastLayout(0, 32, "bin")}),
    TEMP: special(
        "TEMP_VALUES",
        "temperature",
        {140: BroadcastLayout(0, 3, "temperature")},
        visual="temperature",
    ),
    LEVEL: special("LEVEL_VALUES", "TypeVal"),
    TOY: special("TOY_OUTPUT", None),
    WIDE: special("WIDE_VALUES", "u32", {24: BroadcastLayout(0, 32, "u32")}),
    TYPED: special(
        "TYPED_VALUES", "TypeVal", {133: BroadcastLayout(0, 256, "TypeVal")}
    ),
}


def enums() -> dict[str, dict[str, int]]:
    """Every enum the resolvers and the decoder check, with invented values."""
    found: dict[str, dict[str, int]] = {name: {} for name in ENUM_NAMES}
    for number, (enum, member) in enumerate(trigger_members(), start=900):
        found[enum].setdefault(member, number)
    found["special_function"].update(
        {sf.name: sf_id for sf_id, sf in FUNCTIONS.items()}
    )
    found["action_type"] = {"toy": TOY_TYPE, "event": EVENT_TYPE}
    return found


CATALOGUE = Catalogue(
    bundle_sha256="0" * 64,
    extractor=EXTRACTOR,
    designer_version=None,
    special_functions=FUNCTIONS,
    broadcast_tables={},
    fixed_broadcasts=dict(
        sorted(
            (br_type, TableLayout(sf_id, 0, row.io_offset, row.io_count, row.data_type))
            for sf_id, sf in FUNCTIONS.items()
            for br_type, row in sf.broadcasts.items()
        )
    ),
    generic_broadcasts={},
    action_ids={},
    action_fallback={32: ActionFallback(TOY, "toy")},
    functions={
        f"{TOY_TYPE}_0": FunctionEntry(TOY_TYPE, 0, (), "Zero", ("", "REWRITE")),
        f"{TOY_TYPE}_1": FunctionEntry(TOY_TYPE, 1, (), "One", ("REWRITE", "SET")),
        f"{TOY_TYPE}_2": FunctionEntry(TOY_TYPE, 2, (), "Two", ("zero", "one")),
        f"{TOY_TYPE}_3": FunctionEntry(TOY_TYPE, 3, (), "Three", ()),
        f"{TOY_TYPE}_4": FunctionEntry(TOY_TYPE, 4, (), "Four", ("keypad",)),
        f"{TOY_TYPE}_5": FunctionEntry(TOY_TYPE, 5, (), "Five", ("SET", "REWRITE")),
    },
    function_labels={"toy": {2: "LabelTwo", 4: "Four"}},
    enums=enums(),
)

SOURCE_MODULE = ModuleMap(
    0xC0DE,
    SOURCE,
    None,
    (
        SupportedFunction(FLAG, 8),
        SupportedFunction(TEMP, 3),
        SupportedFunction(LEVEL, 4),
        SupportedFunction(WIDE, 2),
    ),
    index=0,
)
HOLDER_MODULE = ModuleMap(0xD00D, HOLDER, None, device=Device(1, 22, 0, 0), index=1)
MAPS = ModuleMaps(
    (SOURCE_MODULE, HOLDER_MODULE),
    {0xC0DE: SOURCE_MODULE, 0xD00D: HOLDER_MODULE},
    {SOURCE: (SOURCE_MODULE,), HOLDER: (HOLDER_MODULE,)},
)
RESOLVER = TriggerResolver(MAPS, CATALOGUE, LeafTrees(CATALOGUE))


def term(op: int, byte: int, mask: int, value: int) -> TermSpec:
    return TermSpec(op, byte, mask, value)


def broadcast(
    broadcast_type: int,
    *terms: TermSpec,
    function: int = 0,
    source: int = SOURCE,
    extra_types: bytes = b"",
    type_value: TypeValue | None = None,
    int32_value: Int32Value | None = None,
    links: bytes | None = None,
    links_or: bool = False,
) -> ConditionRecord:
    """A record whose trigger is a broadcast from ``source``."""
    return build_record(
        trigger=source,
        broadcast_type=broadcast_type,
        extra_types=extra_types,
        links=links,
        links_or=links_or,
        function=function,
        terms=terms,
        type_value=type_value,
        int32_value=int32_value,
        destination=0,
        action_function=0,
    )


def flag(io: int) -> str:
    """The key of a flag leaf of the source module."""
    return f"leaf_0_1a2b_{FLAG}_0_{io}"


def resolved(record: ConditionRecord) -> object:
    return trigger_json(RESOLVER.trigger(record), record)


# --- states -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (
            Predicate(0, flag(1), "equal", 1, None, Via.FIXED, True, 2, 1),
            {
                "leaf": flag(1),
                "op": "equal",
                "value": 1,
                "unit": None,
                "term": 0,
                "via": "fixed",
                "byte": 2,
                "bit": 1,
            },
        ),
        (
            Predicate(None, flag(2), "less", 2.5, "V", Via.GENERIC, True),
            {
                "leaf": flag(2),
                "op": "less",
                "value": 2.5,
                "unit": "V",
                "term": None,
                "via": "generic",
                "byte": None,
                "bit": None,
            },
        ),
        (
            Predicate(3, flag(12), "equal", 0, None, Via.MODULE, False, 3, 4),
            {
                "leaf": flag(12),
                "unresolved": True,
                "reason": "the leaf is not in the source module's tree",
                "broadcast_type": 140,
                "byte": 3,
                "bit": 4,
                "term": 3,
                "via": "module",
            },
        ),
        (
            RawPredicate(1, (flag(0), flag(1)), "greater", 3, 1, Via.FIXED, True),
            {
                "raw": True,
                "op": "greater",
                "mask": 3,
                "value": 1,
                "leaves": [flag(0), flag(1)],
                "term": 1,
                "via": "fixed",
                "in_tree": True,
            },
        ),
        (
            RawPredicate(
                0, (flag(7), flag(8)), "unknown_7", 0x180, 0, Via.MODULE, False
            ),
            {
                "raw": True,
                "op": "unknown_7",
                "mask": 0x180,
                "value": 0,
                "leaves": [flag(7), flag(8)],
                "term": 0,
                "via": "module",
                "in_tree": False,
            },
        ),
        (
            Unresolved(
                2, "the bit is outside the layout's bytes", 128, 1, 5, Via.FIXED
            ),
            {
                "leaf": None,
                "unresolved": True,
                "reason": "the bit is outside the layout's bytes",
                "broadcast_type": 128,
                "byte": 1,
                "bit": 5,
                "term": 2,
                "via": "fixed",
            },
        ),
        (
            Unresolved(None, "no layout for the broadcast type", 99),
            {
                "leaf": None,
                "unresolved": True,
                "reason": "no layout for the broadcast type",
                "broadcast_type": 99,
                "byte": None,
                "bit": None,
                "term": None,
                "via": None,
            },
        ),
    ],
)
def test_each_state_form(state: State, expected: dict[str, object]) -> None:
    same_form(state_json(state, 140), expected)


def test_an_out_of_tree_predicate_gives_the_shared_reason() -> None:
    state = Predicate(0, flag(9), "equal", 1, None, Via.FIXED, False, 3, 1)
    assert state_json(state, 128)["reason"] == NOT_IN_TREE


# --- triggers -----------------------------------------------------------------


def test_a_broadcast_trigger_writes_its_terms_and_each_state_form() -> None:
    record = broadcast(
        128,
        term(0, 2, 0x05, 0x01),
        term(2, 3, 0x03, 0x01),
        term(0, 3, 0x10, 0x10),
        extra_types=bytes([9]),
    )
    same_form(
        resolved(record),
        {
            "kind": "broadcast",
            "source": "0x1A2B",
            "known_source": True,
            "group": 0,
            "broadcast_type": 128,
            "extra_types": [9],
            "function": "and1byte",
            "combine": "and",
            "terms": [
                {"byte": 2, "mask": 5, "op": "equal", "value": 1},
                {"byte": 3, "mask": 3, "op": "greater", "value": 1},
                {"byte": 3, "mask": 16, "op": "equal", "value": 16},
            ],
            "predicates": [
                {
                    "leaf": flag(0),
                    "op": "equal",
                    "value": 1,
                    "unit": None,
                    "term": 0,
                    "via": "fixed",
                    "byte": 2,
                    "bit": 0,
                },
                {
                    "leaf": flag(2),
                    "op": "equal",
                    "value": 0,
                    "unit": None,
                    "term": 0,
                    "via": "fixed",
                    "byte": 2,
                    "bit": 2,
                },
                {
                    "raw": True,
                    "op": "greater",
                    "mask": 3,
                    "value": 1,
                    "leaves": [flag(8), flag(9)],
                    "term": 1,
                    "via": "fixed",
                    "in_tree": False,
                },
                {
                    "leaf": flag(12),
                    "unresolved": True,
                    "reason": "the leaf is not in the source module's tree",
                    "broadcast_type": 128,
                    "byte": 3,
                    "bit": 4,
                    "term": 2,
                    "via": "fixed",
                },
            ],
        },
    )


def test_an_or_trigger_keeps_a_raw_state_in_the_tree() -> None:
    same_form(
        resolved(broadcast(128, term(2, 2, 0x03, 0x01), function=1)),
        {
            "kind": "broadcast",
            "source": "0x1A2B",
            "known_source": True,
            "group": 0,
            "broadcast_type": 128,
            "extra_types": [],
            "function": "or1byte",
            "combine": "or",
            "terms": [{"byte": 2, "mask": 3, "op": "greater", "value": 1}],
            "predicates": [
                {
                    "raw": True,
                    "op": "greater",
                    "mask": 3,
                    "value": 1,
                    "leaves": [flag(0), flag(1)],
                    "term": 0,
                    "via": "fixed",
                    "in_tree": True,
                }
            ],
        },
    )


def test_a_value_state_writes_its_scaled_value_and_unit() -> None:
    same_form(
        resolved(broadcast(140, term(0, 2, 0xFFFF, 1215), function=2)),
        {
            "kind": "broadcast",
            "source": "0x1A2B",
            "known_source": True,
            "group": 0,
            "broadcast_type": 140,
            "extra_types": [],
            "function": "and2ubyte",
            "combine": "and",
            "terms": [{"byte": 2, "mask": 65535, "op": "equal", "value": 1215}],
            "predicates": [
                {
                    "leaf": f"leaf_0_1a2b_{TEMP}_0_0",
                    "op": "equal",
                    "value": 21.5,
                    "unit": "\u00b0C",
                    "term": 0,
                    "via": "fixed",
                    "byte": 2,
                    "bit": None,
                }
            ],
        },
    )


def test_a_type_value_trigger_writes_its_block_as_its_one_term() -> None:
    record = broadcast(133, function=6, type_value=TypeValue(LEVEL, 2, 1, 5, -300))
    same_form(
        resolved(record),
        {
            "kind": "broadcast",
            "source": "0x1A2B",
            "known_source": True,
            "group": 0,
            "broadcast_type": 133,
            "extra_types": [],
            "function": "typeVal",
            "combine": "and",
            "terms": [
                {
                    "data_type": LEVEL,
                    "data_no": 2,
                    "value_type": 1,
                    "op": "greaterEqual",
                    "value": -300,
                }
            ],
            "predicates": [
                {
                    "leaf": f"leaf_0_1a2b_{LEVEL}_0_2",
                    "op": "greaterEqual",
                    "value": -300,
                    "unit": None,
                    "term": None,
                    "via": "fixed",
                    "byte": None,
                    "bit": None,
                }
            ],
        },
    )


def test_an_int32_trigger_writes_its_block_as_its_one_term() -> None:
    record = broadcast(24, function=7, int32_value=Int32Value(1, 6, 70000))
    same_form(
        resolved(record),
        {
            "kind": "broadcast",
            "source": "0x1A2B",
            "known_source": True,
            "group": 0,
            "broadcast_type": 24,
            "extra_types": [],
            "function": "i32",
            "combine": "and",
            "terms": [{"data_no": 1, "op": "lessEqual", "value": 70000}],
            "predicates": [
                {
                    "leaf": f"leaf_0_1a2b_{WIDE}_0_1",
                    "op": "lessEqual",
                    "value": 70000,
                    "unit": None,
                    "term": None,
                    "via": "fixed",
                    "byte": None,
                    "bit": None,
                }
            ],
        },
    )


def test_a_trigger_writes_the_mac_group_it_is_given() -> None:
    record = broadcast(133, function=6, type_value=TypeValue(LEVEL, 0, 1, 0, 20))
    trigger = BroadcastTrigger(OTHER, False, 5, ())
    same_form(
        trigger_json(trigger, record),
        {
            "kind": "broadcast",
            "source": "0x2B3C",
            "known_source": False,
            "group": 5,
            "broadcast_type": 133,
            "extra_types": [],
            "function": "typeVal",
            "combine": "and",
            "terms": [
                {
                    "data_type": LEVEL,
                    "data_no": 0,
                    "value_type": 1,
                    "op": "equal",
                    "value": 20,
                }
            ],
            "predicates": [],
        },
    )


def unresolved_trigger(
    broadcast_type: int, function: str, reason: str
) -> dict[str, object]:
    """A trigger from the source module with no terms and one unresolved state."""
    return {
        "kind": "broadcast",
        "source": "0x1A2B",
        "known_source": True,
        "group": 0,
        "broadcast_type": broadcast_type,
        "extra_types": [],
        "function": function,
        "combine": "and",
        "terms": [],
        "predicates": [
            {
                "leaf": None,
                "unresolved": True,
                "reason": reason,
                "broadcast_type": broadcast_type,
                "byte": None,
                "bit": None,
                "term": None,
                "via": "fixed",
            }
        ],
    }


# The head of a record whose trigger is a broadcast from SOURCE.
SOURCE_HEAD = (0x00, 0x00, 0x1A, 0x2B)


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (
            broadcast(128, function=8),
            unresolved_trigger(
                128, "unknown_8", "the broadcast function does not match the layout"
            ),
        ),
        (
            # A typeVal block of 2 bytes, not 6.
            decode_record(bytes([12, 11, 0, *SOURCE_HEAD, 133, 6, LEVEL, 2, 0])),
            unresolved_trigger(133, "typeVal", "the block is not 6 bytes"),
        ),
        (
            # Two data bytes, which hold no whole 3-byte term.
            decode_record(bytes([12, 11, 0, *SOURCE_HEAD, 128, 0, 0x82, 1, 0])),
            unresolved_trigger(
                128, "and1byte", "the data is not a whole number of terms"
            ),
        ),
    ],
)
def test_a_record_without_whole_terms_writes_no_terms(
    record: ConditionRecord, expected: dict[str, object]
) -> None:
    same_form(resolved(record), expected)


def test_a_trigger_from_an_unknown_source_without_a_layout() -> None:
    same_form(
        resolved(broadcast(99, term(0, 2, 1, 1), source=OTHER)),
        {
            "kind": "broadcast",
            "source": "0x2B3C",
            "known_source": False,
            "group": 0,
            "broadcast_type": 99,
            "extra_types": [],
            "function": "and1byte",
            "combine": "and",
            "terms": [{"byte": 2, "mask": 1, "op": "equal", "value": 1}],
            "predicates": [
                {
                    "leaf": None,
                    "unresolved": True,
                    "reason": "no layout for the broadcast type",
                    "broadcast_type": 99,
                    "byte": None,
                    "bit": None,
                    "term": None,
                    "via": None,
                }
            ],
        },
    )


def event(
    *terms: TermSpec, function: int = 2, type_value: TypeValue | None = None
) -> ConditionRecord:
    """A record whose trigger is an event."""
    return build_record(
        trigger=None,
        broadcast_type=0,
        function=function,
        terms=terms,
        type_value=type_value,
        destination=0,
        action_function=0,
    )


def unheard(first_value: int | None) -> dict[str, object]:
    """An event trigger without a number."""
    return {
        "kind": "event",
        "event": None,
        "first_value": first_value,
        "unresolved": True,
        "reason": "the event term is not a single equal on the number",
    }


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (
            event(term(0, 2, 0xFFFF, 1234)),
            {"kind": "event", "event": 1234, "first_value": 1234},
        ),
        # A function 4 value is signed, and the number reads it unsigned.
        (
            event(term(0, 2, 0xFFFF, -5), function=4),
            {"kind": "event", "event": 0xFFFB, "first_value": -5},
        ),
        (event(term(1, 2, 0xFFFF, 1234)), unheard(1234)),
        (event(term(0, 2, 0xFF, 7), term(0, 3, 0xFF, 8)), unheard(7)),
        (event(), unheard(None)),
        # A typeVal block is no term.
        (event(function=6, type_value=TypeValue(LEVEL, 2, 1, 0, 20)), unheard(None)),
    ],
)
def test_an_event_trigger_writes_its_number_and_first_value(
    record: ConditionRecord, expected: dict[str, object]
) -> None:
    same_form(resolved(record), expected)


# --- middles ------------------------------------------------------------------


def middle(
    function: int, seconds: float | None = None, count: int | None = None
) -> ConditionRecord:
    return build_record(
        trigger=None,
        broadcast_type=0,
        function=0,
        middle_function=function,
        middle_seconds=seconds,
        middle_count=count,
        destination=0,
        action_function=0,
    )


def test_a_simple_middle_writes_null() -> None:
    assert middle_json(middle(0)) is None


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (
            middle(1, 2.5),
            {
                "function": "aboveTime",
                "raw": [25],
                "time_s": 2.5,
                "count": None,
                "unverified": False,
            },
        ),
        (
            middle(2, 1.5, 3),
            {
                "function": "counter",
                "raw": [15, 3],
                "time_s": 1.5,
                "count": 3,
                "unverified": False,
            },
        ),
        (
            middle(3),
            {
                "function": "differentPrevState",
                "raw": [],
                "time_s": None,
                "count": None,
                "unverified": False,
            },
        ),
        (
            middle(5, 0.4),
            {
                "function": "belowTime",
                "raw": [4],
                "time_s": 0.4,
                "count": None,
                "unverified": False,
            },
        ),
        (
            # Middle function 7 with a 4-byte tail, which the builder refuses.
            decode_record(bytes([11, 10, 0x70, 0x40, 43, 2, 1, 2, 3, 4, 0])),
            {
                "function": "eventCnt",
                "raw": [3, 4],
                "time_s": None,
                "count": None,
                "unverified": True,
            },
        ),
        (
            middle(8, 1000.5),
            {
                "function": "aboveTimeLong",
                "raw": [210, 134, 1],
                "time_s": 1000.5,
                "count": None,
                "unverified": False,
            },
        ),
        (
            middle(9),
            {
                "function": "differentPrev",
                "raw": [1],
                "time_s": None,
                "count": None,
                "unverified": False,
            },
        ),
        (
            middle(10),
            {
                "function": "unknown_10",
                "raw": [],
                "time_s": None,
                "count": None,
                "unverified": False,
            },
        ),
    ],
)
def test_each_middle_function(record: ConditionRecord, expected: object) -> None:
    same_form(middle_json(record), expected)


# --- links --------------------------------------------------------------------


def entry(
    mac: int, broadcast_type: int, byte: int, bit: int, *, negated: bool = False
) -> bytes:
    """One link table entry."""
    top = mac >> 24 & 31 | (0x80 if negated else 0)
    return bytes(
        [
            mac & 255,
            mac >> 8 & 255,
            mac >> 16 & 255,
            top,
            broadcast_type,
            bit << 4 | byte,
        ]
    )


def linked(record: ConditionRecord, table: bytes | None) -> object:
    found = RESOLVER.links(record, None if table is None else LinkTable(table))
    return link_json(found, record)


def test_a_record_without_a_link_byte_writes_no_link() -> None:
    assert linked(broadcast(128, term(0, 2, 1, 1)), entry(SOURCE, 128, 2, 0)) is None


def test_each_link_member_form_keeps_its_entry() -> None:
    table = (
        entry(SOURCE, 128, 3, 1, negated=True)
        + entry(SOURCE, 128, 2, 3)
        + entry(OTHER, 99, 2, 0)
    )
    record = broadcast(128, term(0, 2, 1, 1), links=bytes([1, 0, 2, 5]))
    same_form(
        linked(record, table),
        {
            "op": "and",
            "members": [
                {
                    "index": 1,
                    "source": "0x1A2B",
                    "known_source": True,
                    "negated": False,
                    "leaf": flag(3),
                    "op": "equal",
                    "value": 1,
                    "unit": None,
                    "term": None,
                    "via": "fixed",
                    "byte": 2,
                    "bit": 3,
                },
                {
                    "index": 0,
                    "source": "0x1A2B",
                    "known_source": True,
                    "negated": True,
                    "leaf": flag(9),
                    "unresolved": True,
                    "reason": "the leaf is not in the source module's tree",
                    "broadcast_type": 128,
                    "byte": 3,
                    "bit": 1,
                    "term": None,
                    "via": "fixed",
                },
                {
                    "index": 2,
                    "source": "0x2B3C",
                    "known_source": False,
                    "negated": False,
                    "leaf": None,
                    "unresolved": True,
                    "reason": "no layout for the broadcast type",
                    "broadcast_type": 99,
                    "byte": 2,
                    "bit": 0,
                    "term": None,
                    "via": None,
                },
                {"index": 5, "dangling": True},
            ],
        },
    )


def test_an_or_link_without_a_table_dangles() -> None:
    record = broadcast(128, term(0, 2, 1, 1), links=bytes([0]), links_or=True)
    same_form(
        linked(record, None),
        {"op": "or", "members": [{"index": 0, "dangling": True}]},
    )


def test_a_link_byte_without_indices_writes_an_empty_link() -> None:
    # Flags 5 hold a link byte; its value 0x10 joins by or and names no index.
    raw = bytes([14, 13, 5, *SOURCE_HEAD, 128, 0x10, 0, 0x82, 1, 1, 0])
    same_form(linked(decode_record(raw), None), {"op": "or", "members": []})


# --- actions ------------------------------------------------------------------

TOY_LAYOUT = Layout(
    "toy/0",
    "toy",
    (
        Scalar("fn", param=False),
        Scalar("sub", param=False),
        Mask(None, 3, width=1),
        Group12("kind"),
        Scalar("level", divisor=10),
        Scalar("code", opaque=True),
        Scalar("length"),
        Data("blob", width="length"),
    ),
    function="fn",
    sub_function="sub",
    proven=True,
)
# A PIN digit: the function id is the digit.
PIN = Layout(
    "toy/pin",
    "toy",
    (Leaf(None, 9, 0), Scalar("digit", param=False)),
    function="digit",
    sub_function=0,
    secret=True,
)
BARE_PIN = Layout(
    "toy/barepin",
    "toy",
    (Leaf(None, 9, 0), Scalar("digit", param=False)),
    function="digit",
    secret=True,
)
EVENT = Layout("event/any", "event", (Scalar("event", width=2),), function=0)


def toy(func: int, data: bytes, context: Context) -> Layout | str:
    return {0: TOY_LAYOUT, 1: PIN, 2: BARE_PIN, 3: EVENT}.get(
        func, "toy has no such func"
    )


DECODER = ActionDecoder(CATALOGUE, Registry({"toy": toy}, (), frozenset({"event"})))


def decoded(func: int, data: Sequence[int], destination: int = 32) -> Action:
    """The action of a record that the holder module holds."""
    record = build_record(
        trigger=SOURCE,
        broadcast_type=128,
        function=0,
        destination=destination,
        action_function=func,
        action_data=bytes(data),
    )
    return DECODER.decode(record, HOLDER_MODULE)


# fn 2, sub 1, leaves 0 and 2, group 261 of kind 3, level 2.5, code 77, a
# 2-byte blob, then 2 bytes past the layout.
TOY_DATA = (2, 1, 0x05, 0x13, 0x05, 25, 77, 2, 0x0A, 0x0B, 0xEE, 0xFF)


def toy_action(
    params: dict[str, object], arrays: dict[str, object], extra: object
) -> dict[str, object]:
    return {
        "dispatch_type": "toy",
        "type": "toy",
        "layout": "toy/0",
        "function_id": 2,
        "function": "LabelTwo",
        "sub_function_id": 1,
        "sub_function": "one",
        "targets": [
            {"leaf": f"leaf_0_3c4d_{TOY}_3_0"},
            {"leaf": f"leaf_0_3c4d_{TOY}_3_2"},
            {"group": 261},
        ],
        "params": params,
        "arrays": arrays,
        "extra": extra,
        "event": None,
        "unverified": False,
    }


def test_a_decoded_action_masks_its_opaque_params_arrays_and_extra_by_default() -> None:
    same_form(
        action_json(decoded(0, TOY_DATA)),
        toy_action(
            {"kind": 3, "level": 2.5, "code": "***", "length": 2},
            {"blob": "*** (2 items)"},
            "*** (2 items)",
        ),
    )


def test_a_revealed_decoded_action_is_verbatim() -> None:
    same_form(
        action_json(decoded(0, TOY_DATA), reveal=True),
        toy_action(
            {"kind": 3, "level": 2.5, "code": 77, "length": 2},
            {"blob": [10, 11]},
            [238, 255],
        ),
    )


def test_an_event_action_writes_its_number() -> None:
    expected = {
        "dispatch_type": "toy",
        "type": "event",
        "layout": "event/any",
        "function_id": 0,
        "function": None,
        "sub_function_id": None,
        "sub_function": None,
        "targets": [],
        "params": {"event": 12345},
        "arrays": {},
        "extra": "*** (0 items)",
        "event": 12345,
        "unverified": True,
    }
    same_form(action_json(decoded(3, (0x39, 0x30))), expected)


def pin(
    function_id: object, function: object, sub_id: object, sub: object, extra: object
) -> dict[str, object]:
    return {
        "dispatch_type": "toy",
        "type": "toy",
        "layout": "toy/pin",
        "function_id": function_id,
        "function": function,
        "sub_function_id": sub_id,
        "sub_function": sub,
        "targets": [{"leaf": f"leaf_0_3c4d_{TOY}_9_0"}],
        "params": {},
        "arrays": {},
        "extra": extra,
        "event": None,
        "unverified": True,
    }


def test_a_secret_action_masks_its_ids_and_names() -> None:
    same_form(
        action_json(decoded(1, (4,))), pin("***", "***", "***", "***", "*** (0 items)")
    )


def test_a_revealed_secret_action_is_verbatim() -> None:
    same_form(
        action_json(decoded(1, (4,)), reveal=True), pin(4, "Four", 0, "keypad", [])
    )


def test_a_secret_action_masks_a_null_name_and_keeps_a_layout_null_sub_id() -> None:
    expected = {
        "dispatch_type": "toy",
        "type": "toy",
        "layout": "toy/barepin",
        "function_id": "***",
        "function": "***",
        "sub_function_id": None,
        "sub_function": "***",
        "targets": [{"leaf": f"leaf_0_3c4d_{TOY}_9_0"}],
        "params": {},
        "arrays": {},
        "extra": "*** (0 items)",
        "event": None,
        "unverified": True,
    }
    same_form(action_json(decoded(2, (7,))), expected)


@pytest.mark.parametrize(
    ("reveal", "data"), [(False, "*** (3 items)"), (True, [1, 2, 3])]
)
def test_an_undecoded_action_writes_its_reason_and_data(
    reveal: bool, data: object
) -> None:
    same_form(
        action_json(decoded(9, (1, 2, 3)), reveal=reveal),
        {
            "dispatch_type": "toy",
            "unresolved": True,
            "reason": "toy has no such func",
            "data": data,
        },
    )


def test_an_action_without_a_type_has_no_dispatch_type() -> None:
    same_form(
        action_json(decoded(0, (1,), 64), reveal=True),
        {
            "dispatch_type": None,
            "unresolved": True,
            "reason": "no action type for destination 64",
            "data": [1],
        },
    )


@pytest.mark.parametrize(
    ("function_id", "sub_id", "gate", "rewrite"),
    [
        # The gate holds and the sub-name at the sub-function id is REWRITE.
        (1, 0, True, True),
        (1, 1, True, False),
        # A sub-function id past the end names no sub-name.
        (1, 2, True, False),
        # REWRITE at the sub-function id, but no sub-name at the function id.
        (5, 1, False, False),
        # REWRITE at the sub-function id, but an empty sub-name at the function id.
        (0, 1, False, False),
        # An empty sub-name list.
        (3, 0, False, False),
        # No entry for the function id.
        (6, 0, False, False),
    ],
)
def test_the_rewrite_flags_follow_the_function_table(
    function_id: int, sub_id: int, gate: bool, rewrite: bool
) -> None:
    action = decoded(0, (function_id, sub_id, *TOY_DATA[2:]))
    expected = {"rewrite_gate": gate, "rewrite": rewrite}
    same_form(rewrite_json(action, CATALOGUE), expected)
    same_form(rewrite_json(action, CATALOGUE, reveal=True), expected)


def test_a_layout_without_a_sub_function_never_rewrites() -> None:
    # The bare PIN layout has no sub-function id, and digit 1 passes the gate.
    same_form(
        rewrite_json(decoded(2, (1,)), CATALOGUE, reveal=True),
        {"rewrite_gate": True, "rewrite": False},
    )


@pytest.mark.parametrize(
    ("reveal", "expected"),
    [
        (False, {"rewrite_gate": "***", "rewrite": "***"}),
        (True, {"rewrite_gate": True, "rewrite": True}),
    ],
)
def test_a_secret_action_masks_its_rewrite_flags(
    reveal: bool, expected: dict[str, object]
) -> None:
    # PIN digit 1 is the function id, and its sub-function id is 0.
    same_form(rewrite_json(decoded(1, (1,)), CATALOGUE, reveal=reveal), expected)


def test_an_undecoded_action_has_no_rewrite_flags() -> None:
    assert rewrite_json(decoded(9, (1, 2, 3)), CATALOGUE, reveal=True) == {}


# --- the whole graph: an invented catalogue and snapshot ----------------------

SENDER, PANEL = 6, 23  # the event and PIN-panel special functions
FLAG_DESC = 12  # the description type of a flag leaf
SOURCE_FACTORY, HOLDER_FACTORY = 0xC0DE, 0xD00D
KNX_SOURCE = 0x11010203
SWITCH, FIRE, KEYPAD = 32, 0x90, 64  # the action destinations


def graph_function(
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


GRAPH_FUNCTIONS = {
    FLAG: graph_function(
        "FLAG_BITS",
        trigger="bin",
        broadcasts={128: BroadcastLayout(0, 32, "bin")},
        action="bin",
        destination=SWITCH,
        subs={5: SubFunction("FLAG_EXTRA", None, None, None)},
        desc_id=FLAG_DESC,
    ),
    SENDER: graph_function("EVENT_SENDER", action="event", destination=FIRE),
    PANEL: graph_function(
        "SATEL_TYPE",
        action="Satel",
        destination=KEYPAD,
        subs={9: SubFunction("PIN_ENTRY", None, None, None)},
    ),
    LEVEL: graph_function("LEVEL_VALUES", trigger="TypeVal"),
    TYPED: graph_function(
        "TYPED_VALUES",
        trigger="TypeVal",
        broadcasts={133: BroadcastLayout(0, 256, "TypeVal")},
    ),
}


def graph_enums() -> dict[str, dict[str, int]]:
    """Every member the module maps, the resolvers and the action decoder
    check, with invented values, and each function by its name."""
    found: dict[str, dict[str, int]] = {name: {} for name in ENUM_NAMES}
    members = (*module_members(), *trigger_members(), *REGISTRY.catalogue_members())
    for number, (enum, member) in enumerate(members, start=5000):
        found[enum].setdefault(member, number)
    found["special_function"].update(
        {sf.name: sf_id for sf_id, sf in GRAPH_FUNCTIONS.items()}
    )
    # A stored supported-function id is one byte, so the completion's own
    # functions get byte values.
    found["special_function"].update({OUT_BIN: 1, VIRTUAL_IN_OUT: 2})
    return found


GRAPH_CATALOGUE = Catalogue(
    bundle_sha256="ab" * 32,
    extractor=EXTRACTOR,
    designer_version=None,
    special_functions=GRAPH_FUNCTIONS,
    broadcast_tables={},
    fixed_broadcasts=broadcast_set(GRAPH_FUNCTIONS, lambda sf: sf.fixed),
    generic_broadcasts={},
    action_ids={},
    action_fallback=action_fallback(GRAPH_FUNCTIONS),
    functions={},
    function_labels={"SatelPin": {4: "Four", 7: "Seven"}},
    enums=graph_enums(),
)


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


ABSENT = object()  # a device field that the entry leaves out


def device(
    factory: object,
    user: object,
    *records: ConditionRecord | bytes,
    label: str = "Module",
    links: bytes = b"",
    names: bytes = b"",
    supported: Sequence[int] = (FLAG, 8),
    **fields: object,
) -> dict[str, object]:
    """A device entry holding ``records``. A field given as ABSENT is left out."""
    blob = b"".join(r if isinstance(r, bytes) else encode_record(r) for r in records)
    row: dict[str, object] = {
        "macProd": factory,
        "macUser": user,
        "typ": 7,
        "pcb": 0,
        "soft": 0,
        "protocol": 24,
        "name": b64(label.encode()),
        "conditions": b64(blob),
        "linkedConditions": b64(links),
        "descriptions": b64(names),
        "supportedFunctions": b64(bytes(supported)),
        "conditionsMemSize": 1024,
        **fields,
    }
    return {key: value for key, value in row.items() if value is not ABSENT}


def described(io: int, text: str) -> bytes:
    """One record of a descriptions field: the CAN name of a flag leaf."""
    body = text.encode()
    head = (len(body) + 10, FLAG_DESC, io, 0, 0)
    return b"".join(value.to_bytes(2, "little") for value in head) + body


def data_row(
    row_id: object, key: str, value: Mapping[str, object] | str | None
) -> dict[str, object]:
    """A data table row. A mapping value is written as base64 JSON."""
    if isinstance(value, Mapping):
        value = b64(json.dumps(value).encode())
    return {"id": row_id, "key": key, "type": 0, "value": value}


def logic_snapshot(
    devices: Sequence[object],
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


def record(
    destination: int,
    data: Sequence[int],
    *,
    trigger: int | None = SOURCE,
    broadcast_type: int = 128,
    function: int = 0,
    terms: Sequence[TermSpec] = (TermSpec(0, 2, 0x01, 1),),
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
        action_function=0,
        action_data=bytes(data),
        **fields,
    )


def fires(number: int, **fields: Any) -> ConditionRecord:
    """A record that fires event ``number``."""
    return record(FIRE, number.to_bytes(2, "little"), **fields)


def switches(mask: int, **fields: Any) -> ConditionRecord:
    """A record that switches the holder's flags in ``mask``."""
    return record(SWITCH, (0, mask), **fields)


def enters(digit: int, **fields: Any) -> ConditionRecord:
    """A record that enters a PIN digit."""
    return record(KEYPAD, (digit,), **fields)


def hearing(number: int) -> dict[str, Any]:
    """The fields of a trigger that hears event ``number``."""
    return {"trigger": None, "function": 2, "terms": (term(0, 2, 0xFFFF, number),)}


def key_of(found: ConditionRecord, table: bytes = b"") -> str:
    return description_key(found, LinkTable(table))


def holder_flag(io: int) -> str:
    """The key of a flag leaf of the holder module."""
    return f"leaf_0_3c4d_{FLAG}_0_{io}"


def graph(snapshot: LogicSnapshot, *, reveal: bool = False) -> dict[str, Any]:
    return dict(
        decode(snapshot, GRAPH_CATALOGUE, library="0.81.0", reveal=reveal).document
    )


def gap(
    module: str | None, ordinal: int | None, offset: int | None, reason: str
) -> dict[str, object]:
    """An unsupported entry."""
    return {"module": module, "ordinal": ordinal, "offset": offset, "reason": reason}


# --- the whole graph: a small graph, pinned -----------------------------------

HALL = fires(300, id=1)
LAMP = switches(0x01, **hearing(300))
SMALL = logic_snapshot(
    [
        device(
            SOURCE_FACTORY,
            SOURCE,
            label="Wej\u015bcie",
            names=described(0, "Lamp") + described(1, "."),
            supported=(FLAG, 2),
        ),
        device(HOLDER_FACTORY, HOLDER, HALL, LAMP, label="Holder", supported=(FLAG, 1)),
    ],
    [
        data_row(1, key_of(HALL), {"created": 1767225600000, "description": "Hall"}),
        data_row(2, "conditionGroup_1", {"description": "Ground floor"}),
        data_row(3, "0|AAAA|AAAA", {"created": 1767225600123}),
        data_row(4, "0|BBBB|BBBB", "%%%"),
    ],
    [SnapshotObject(64, "Lamp", "przekaznik", holder_flag(0))],
)


def small_graph() -> dict[str, Any]:
    """The small graph, masked."""
    return {
        "schema": "ampio-logic-graph/1",
        "library": "0.81.0",
        "revealed": False,
        "snapshot": {"captured_at": "*** (20 chars)", "server_version": "4.1.2"},
        "catalogue": {"bundle_sha256": "ab" * 32, "extractor": EXTRACTOR},
        "modules": [
            {
                "mac": "0xC0DE",
                "user_mac": "0x1A2B",
                "name": "Wej\u015bcie",
                "type": 7,
                "protocol": 24,
                "decoded": True,
                "map_refusal": None,
                "user_mac_unique": True,
                "condition_bytes": 0,
                "condition_capacity": 1024,
                "conditions": 0,
                "links": 0,
                "capabilities": {"3": 2},
            },
            {
                "mac": "0xD00D",
                "user_mac": "0x3C4D",
                "name": "Holder",
                "type": 7,
                "protocol": 24,
                "decoded": True,
                "map_refusal": None,
                "user_mac_unique": True,
                "condition_bytes": HALL.length + LAMP.length,
                "condition_capacity": 1024,
                "conditions": 2,
                "links": 0,
                "capabilities": {"3": 1},
            },
        ],
        "objects": {
            "64": {"name": "Lamp", "kind": "przekaznik", "leaf": holder_flag(0)}
        },
        "leaves": {
            flag(0): {
                "module": "0xC0DE",
                "function": "FLAG_BITS",
                "sub_function": None,
                "channel": 0,
                "objects": [],
                "can_name": "Lamp",
                "in_tree": True,
            },
            holder_flag(0): {
                "module": "0xD00D",
                "function": "FLAG_BITS",
                "sub_function": None,
                "channel": 0,
                "objects": ["64"],
                "can_name": None,
                "in_tree": True,
            },
        },
        "groups": [{"id": 1, "name": "Ground floor", "parent": None}],
        "conditions": [
            {
                "ref": "0xD00D#0",
                "module": "0xD00D",
                "ordinal": 0,
                "key": "***",
                "id": 1,
                "group": 1,
                "description": "Hall",
                "created": "*** (24 chars)",
                "disabled": False,
                "trigger": {
                    "kind": "broadcast",
                    "source": "0x1A2B",
                    "known_source": True,
                    "group": 0,
                    "broadcast_type": 128,
                    "extra_types": [],
                    "function": "and1byte",
                    "combine": "and",
                    "terms": [{"byte": 2, "mask": 1, "op": "equal", "value": 1}],
                    "predicates": [
                        {
                            "leaf": flag(0),
                            "op": "equal",
                            "value": 1,
                            "unit": None,
                            "term": 0,
                            "via": "fixed",
                            "byte": 2,
                            "bit": 0,
                        }
                    ],
                },
                "middle": None,
                "link": None,
                "action": {
                    "dispatch_type": "event",
                    "type": "event",
                    "layout": "event/any/u16le",
                    "function_id": 0,
                    "function": None,
                    "sub_function_id": 0,
                    "sub_function": None,
                    "targets": [],
                    "params": {},
                    "arrays": {},
                    "extra": "*** (0 items)",
                    "event": 300,
                    "unverified": False,
                    "rewrite_gate": False,
                    "rewrite": False,
                },
                "duplicate_of": None,
                "record": None,
            },
            {
                "ref": "0xD00D#1",
                "module": "0xD00D",
                "ordinal": 1,
                "key": "***",
                "id": None,
                "group": None,
                "description": None,
                "created": None,
                "disabled": False,
                "trigger": {"kind": "event", "event": 300, "first_value": 300},
                "middle": None,
                "link": None,
                "action": {
                    "dispatch_type": "bin",
                    "type": "bin",
                    "layout": "bin/0",
                    "function_id": 0,
                    "function": None,
                    "sub_function_id": 0,
                    "sub_function": None,
                    "targets": [{"leaf": holder_flag(0)}],
                    "params": {},
                    "arrays": {},
                    "extra": "*** (0 items)",
                    "event": None,
                    "unverified": False,
                    "rewrite_gate": False,
                    "rewrite": False,
                },
                "duplicate_of": None,
                "record": None,
            },
        ],
        "events": {
            "300": {
                "fired_by": ["0xD00D#0"],
                "heard_by": ["0xD00D#1"],
                "integration": None,
            }
        },
        "orphan_descriptions": [
            {
                "key": "***",
                "created": "*** (24 chars)",
                "description": None,
                "shadowed": False,
            }
        ],
        "integrations": [],
        "scenes": [],
        "unsupported": [
            gap(None, None, None, "data row 3: the value is not base64 of UTF-8 text")
        ],
    }


def pinned(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def test_a_small_graph_is_written_whole() -> None:
    found = decode(SMALL, GRAPH_CATALOGUE, library="0.81.0")
    assert dump_graph(found) == pinned(small_graph())


def test_a_revealed_small_graph_keeps_the_keys_times_and_bytes() -> None:
    expected = small_graph()
    expected["revealed"] = True
    expected["snapshot"]["captured_at"] = "2026-12-08T09:30:00Z"
    first, second = expected["conditions"]
    first.update(
        key=key_of(HALL),
        created="2026-01-01T00:00:00.000Z",
        record=b64(encode_record(HALL)),
    )
    first["action"]["extra"] = []
    second.update(key=key_of(LAMP), record=b64(encode_record(LAMP)))
    second["action"]["extra"] = []
    expected["orphan_descriptions"][0].update(
        key="0|AAAA|AAAA", created="2026-01-01T00:00:00.123Z"
    )
    found = decode(SMALL, GRAPH_CATALOGUE, library="0.81.0", reveal=True)
    assert dump_graph(found) == pinned(expected)


def test_the_text_is_indented_unescaped_and_ends_with_a_newline() -> None:
    text = dump_graph(decode(SMALL, GRAPH_CATALOGUE, library="0.81.0"))
    assert text.startswith('{\n  "schema": "ampio-logic-graph/1",\n  "library": ')
    assert '"name": "Wej\u015bcie"' in text
    assert text.endswith("\n}\n")


def test_a_graph_reads_back_from_its_text() -> None:
    for reveal in (False, True):
        found = decode(SMALL, GRAPH_CATALOGUE, library="0.81.0", reveal=reveal)
        assert load_graph(dump_graph(found)) == found


# --- the whole graph: load and dump -------------------------------------------


def test_a_graph_error_is_a_library_error_and_a_value_error() -> None:
    assert issubclass(GraphError, AmpioError)
    assert issubclass(GraphError, ValueError)


def test_load_keeps_a_key_it_does_not_know() -> None:
    text = '{"schema": "ampio-logic-graph/1", "later": [1, 2]}'
    assert load_graph(text).document == {
        "schema": "ampio-logic-graph/1",
        "later": [1, 2],
    }


def test_load_reads_an_escaped_surrogate_pair() -> None:
    text = '{"schema": "ampio-logic-graph/1", "x": "\\ud83d\\ude00"}'
    assert load_graph(text).document["x"] == "\U0001f600"


def test_load_reads_a_finite_float() -> None:
    text = '{"schema": "ampio-logic-graph/1", "x": 2.5}'
    assert load_graph(text).document["x"] == 2.5


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("not json", "the graph is not JSON"),
        ("[" * 200000, "the graph is not JSON"),
        ("[]", "a logic graph is a JSON object"),
        ('"text"', "a logic graph is a JSON object"),
        ("{}", "unknown graph schema None"),
        ('{"schema": "ampio-logic-graph/2"}', "unknown graph schema"),
        ('{"schema": "ampio-logic-graph/1", "x": NaN}', "holds NaN"),
        ('{"schema": "ampio-logic-graph/1", "x": [Infinity]}', "holds Infinity"),
        ('{"schema": "ampio-logic-graph/1", "x": -Infinity}', "holds -Infinity"),
        ('{"schema": "ampio-logic-graph/1", "x": 1e400}', "holds 1e400"),
        ('{"schema": "ampio-logic-graph/1", "x": [-1.5e999]}', "holds -1.5e999"),
        (
            '{"schema": "ampio-logic-graph/1", "modules": [{"mac": "0x1\\ud800"}]}',
            "holds a lone surrogate",
        ),
        (
            '{"schema": "ampio-logic-graph/1", "conditions": [{"ref": "\\udc00#0"}]}',
            "holds a lone surrogate",
        ),
        ('{"schema": "ampio-logic-graph/1", "\\ud800": 1}', "holds a lone surrogate"),
    ],
)
def test_load_refuses_text_that_is_no_graph(text: str, message: str) -> None:
    with pytest.raises(GraphError, match=message):
        load_graph(text)


def test_dump_refuses_a_number_json_lacks() -> None:
    with pytest.raises(ValueError, match="JSON compliant"):
        dump_graph(LogicGraph({"schema": "ampio-logic-graph/1", "x": float("nan")}))


# --- the whole graph: device entries ------------------------------------------


def test_only_an_object_with_a_fresh_integer_factory_mac_gives_a_module() -> None:
    found = graph(
        logic_snapshot(
            [
                "junk",
                device(ABSENT, SOURCE),
                device(SOURCE_FACTORY, SOURCE, names=described(0, "Lamp")),
                device(SOURCE_FACTORY, OTHER, fires(1), names=described(0, "Hidden")),
                device("0xC0DE", 0x7777, names=described(0, "Far")),
            ],
            objects=[
                SnapshotObject(1, "Far", "flaga", f"leaf_0_7777_{FLAG}_0_0"),
                SnapshotObject(2, "Hidden", "flaga", f"leaf_0_2b3c_{FLAG}_0_0"),
            ],
        )
    )
    assert [module["mac"] for module in found["modules"]] == ["0xC0DE"]
    assert found["modules"][0]["user_mac_unique"] is False
    assert found["conditions"] == []
    assert found["unsupported"] == [
        gap(None, None, None, "device entry 0 is not an object"),
        gap(None, None, None, "device entry 1 has no factory mac"),
        gap(None, None, None, "device entry 3 repeats the factory mac 0xC0DE"),
        gap(None, None, None, "device entry 4 has no factory mac"),
    ]
    # A leaf whose user mac names an entry without a module item names no
    # module, and takes no CAN name from that entry.
    for leaf in (f"leaf_0_7777_{FLAG}_0_0", f"leaf_0_2b3c_{FLAG}_0_0"):
        assert found["leaves"][leaf]["module"] is None
        assert found["leaves"][leaf]["can_name"] is None
        assert found["leaves"][leaf]["in_tree"] is False


def test_a_negative_mac_is_no_mac() -> None:
    found = graph(
        logic_snapshot([device(-1, SOURCE), device(HOLDER_FACTORY, -2, fires(1))])
    )
    assert found["unsupported"] == [
        gap(None, None, None, "device entry 0 has no factory mac")
    ]
    (module,) = found["modules"]
    assert (module["mac"], module["user_mac"], module["map_refusal"]) == (
        "0xD00D",
        None,
        "the device field 'macUser' is missing or not a non-negative integer",
    )
    assert module["conditions"] == 1


def test_a_module_reports_each_field_it_cannot_read() -> None:
    p25 = bytes([5, 1, 0, 0, 0])
    found = graph(
        logic_snapshot(
            [
                device(0xA1, 0xB1, p25, protocol=25),
                device(0xA2, 0xB2, conditions="%%"),
                device(0xA3, 0xB3, conditions=ABSENT),
                device(
                    0xA4,
                    0xB4,
                    fires(1),
                    protocol=ABSENT,
                    name="%%",
                    linkedConditions=5,
                    descriptions="%%",
                ),
                device(
                    0xA5,
                    ABSENT,
                    fires(2),
                    supportedFunctions=ABSENT,
                    linkedConditions=ABSENT,
                    descriptions=ABSENT,
                    name=ABSENT,
                    typ=ABSENT,
                    conditionsMemSize=ABSENT,
                ),
            ]
        )
    )
    fields = [
        "mac",
        "user_mac",
        "name",
        "type",
        "protocol",
        "decoded",
        "map_refusal",
        "condition_bytes",
        "condition_capacity",
        "conditions",
        "links",
        "capabilities",
    ]
    rows = [[module[field] for field in fields] for module in found["modules"]]
    no_map = "the module map of protocol 25 and above is not supported"
    no_protocol = "the device field 'protocol' is missing or not an integer"
    no_user = "the device field 'macUser' is missing or not a non-negative integer"
    length = fires(1).length
    assert rows == [
        ["0xA1", "0xB1", "Module", 7, 25, False, no_map, 5, 1024, 0, 0, {}],
        ["0xA2", "0xB2", "Module", 7, 24, False, None, 0, 1024, 0, 0, {"3": 8}],
        ["0xA3", "0xB3", "Module", 7, 24, False, None, 0, 1024, 0, 0, {"3": 8}],
        ["0xA4", "0xB4", None, 7, None, True, no_protocol, length, 1024, 1, None, {}],
        ["0xA5", None, None, None, 24, True, no_user, length, None, 1, 0, {}],
    ]
    assert found["unsupported"] == [
        gap("0xA1", None, None, "protocol 25 condition container"),
        gap("0xA2", None, None, "the conditions field is not base64"),
        gap("0xA3", None, None, "the conditions field is missing"),
        gap("0xA4", None, None, "the linkedConditions field is not base64"),
        gap("0xA4", None, None, "the descriptions field is not base64"),
    ]
    # A module without a user mac reads its own table and decodes no action.
    assert found["modules"][4]["user_mac_unique"] is True
    assert found["conditions"][1]["action"]["reason"] == "the holder has no user mac"


def test_capabilities_are_the_completed_supported_functions() -> None:
    # An output count makes the completion add the virtual in/out entry.
    found = graph(logic_snapshot([device(0xA1, 0xB1, supported=(1, 4))]))
    assert found["modules"][0]["capabilities"] == {"1": 4, "2": 0}


def test_capabilities_ascend_by_function_and_a_later_count_wins() -> None:
    found = graph(logic_snapshot([device(0xA1, 0xB1, supported=(6, 1, FLAG, 8, 6, 2))]))
    assert json.dumps(found["modules"][0]["capabilities"]) == '{"3": 8, "6": 2}'


REFUSED = 0x4E4F  # the user mac of a module whose map is refused


def tree_snapshot() -> LogicSnapshot:
    """Leaves in and out of the source module's tree, on a refused module, and
    without a module."""
    leaves = [
        flag(1),
        flag(2),
        "leaf_0_1a2b_99_0_0",
        f"leaf_0_{REFUSED:x}_{FLAG}_0_0",
        f"leaf_0_7777_{FLAG}_0_0",
        f"leaf_2_1a2b_{FLAG}_0_0",
    ]
    return logic_snapshot(
        [
            device(SOURCE_FACTORY, SOURCE, supported=(FLAG, 2)),
            device(0xA1, REFUSED, protocol=25),
        ],
        objects=[
            SnapshotObject(number, "Object", "flaga", leaf)
            for number, leaf in enumerate(leaves, start=1)
        ],
    )


def test_a_leaf_is_in_its_module_tree_and_null_for_a_refused_map() -> None:
    leaves = graph(tree_snapshot())["leaves"]
    found = {key: (leaf["module"], leaf["in_tree"]) for key, leaf in leaves.items()}
    assert found == {
        flag(1): ("0xC0DE", True),
        # Past the supported count.
        flag(2): ("0xC0DE", False),
        # A function the catalogue lacks.
        "leaf_0_1a2b_99_0_0": ("0xC0DE", False),
        f"leaf_0_{REFUSED:x}_{FLAG}_0_0": ("0xA1", None),
        f"leaf_0_7777_{FLAG}_0_0": (None, False),
        f"leaf_2_1a2b_{FLAG}_0_0": (None, False),
    }


def test_each_module_tree_is_built_once_per_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[int] = []

    def counted(
        user_mac: int, supported: Sequence[SupportedFunction], catalogue: Catalogue
    ) -> frozenset[str]:
        built.append(user_mac)
        return leaf_tree(user_mac, supported, catalogue)

    monkeypatch.setattr(_modulemap, "leaf_tree", counted)
    graph(tree_snapshot())
    assert built == [SOURCE]
    built.clear()
    # Each trigger reads the source's tree, and so does the leaves section.
    past_the_count = (term(0, 2, 0x20, 0x20),)  # the source's flag 5
    found = graph(
        logic_snapshot(
            [
                device(SOURCE_FACTORY, SOURCE, supported=(FLAG, 2)),
                device(
                    HOLDER_FACTORY,
                    HOLDER,
                    switches(0x01),
                    switches(0x02, terms=past_the_count),
                ),
            ]
        )
    )
    states = [c["trigger"]["predicates"][0] for c in found["conditions"]]
    assert [(state["leaf"], "unresolved" in state) for state in states] == [
        (flag(0), False),
        (flag(5), True),
    ]
    assert (
        found["leaves"][flag(0)]["in_tree"],
        found["leaves"][flag(5)]["in_tree"],
    ) == (
        True,
        False,
    )
    assert built == [SOURCE, HOLDER]


# --- the whole graph: records ---------------------------------------------------

SHORT = bytes([2, 1])
PAST_THE_TAIL = bytes([4, 3, 0x10, 0x40])  # a middle tail wider than the trigger
CUT = bytes([5, 4, 0, 0x40, 0xF0])  # an escaped action head without its second byte
HEADLESS = bytes([4, 4, 0, 0x40])  # the action offset is the record's end


def test_a_record_that_does_not_decode_is_reported_and_the_walk_goes_on() -> None:
    valid = encode_record(LAMP)
    blob = SHORT + PAST_THE_TAIL + CUT + HEADLESS + valid
    found = graph(
        logic_snapshot(
            [
                device(HOLDER_FACTORY, HOLDER, blob + bytes([3, 0, 0])),
                device(SOURCE_FACTORY, SOURCE, valid + b"\xff\x00"),
            ]
        )
    )
    assert [c["ref"] for c in found["conditions"]] == ["0xD00D#4", "0xC0DE#0"]
    assert [m["conditions"] for m in found["modules"]] == [1, 1]
    assert found["unsupported"] == [
        gap("0xD00D", 0, 0, "short record: 2 bytes"),
        gap("0xD00D", 1, 2, "trigger past the tail: tail width"),
        gap("0xD00D", 2, 6, "cut action head"),
        gap("0xD00D", 3, 11, "no action head: offset 4 in 4 bytes"),
        gap(
            "0xD00D",
            None,
            len(blob),
            "the condition container stops at an invalid record",
        ),
    ]


def test_a_malformed_link_table_resolves_its_whole_entries() -> None:
    linked = switches(0x01, links=bytes([0, 1]))
    found = graph(
        logic_snapshot(
            [
                device(SOURCE_FACTORY, SOURCE),
                device(
                    HOLDER_FACTORY,
                    HOLDER,
                    linked,
                    links=entry(SOURCE, 128, 2, 1) + b"\x00",
                ),
            ],
            [data_row(1, key_of(linked), {"description": "Without links"})],
        )
    )
    holder = found["modules"][1]
    assert holder["links"] is None
    assert found["unsupported"] == [
        gap("0xD00D", None, None, "the link table is not a whole number of entries")
    ]
    (condition,) = found["conditions"]
    # The key of a malformed table carries no link entries.
    assert condition["description"] == "Without links"
    members = condition["link"]["members"]
    assert [member["index"] for member in members] == [0, 1]
    assert members[0]["leaf"] == flag(1)
    assert members[1] == {"index": 1, "dangling": True}
    assert flag(1) in found["leaves"]


def test_a_malformed_link_table_keys_its_row_without_a_link_suffix() -> None:
    linked = switches(0x01, links=bytes([0, 1]))
    whole = entry(SOURCE, 128, 2, 1)
    # The trigger and action parts alone, as a key without link entries.
    stored = key_of(linked)
    assert stored.count("|") == 2
    assert key_of(linked, whole).startswith(stored + "|")
    found = graph(
        logic_snapshot(
            [device(HOLDER_FACTORY, HOLDER, linked, links=whole + b"\x00")],
            [data_row(1, stored, {"description": "Stored"})],
        ),
        reveal=True,
    )
    (condition,) = found["conditions"]
    assert condition["key"] == stored
    assert condition["description"] == "Stored"
    assert found["orphan_descriptions"] == []


def test_a_shared_user_mac_reads_three_entries_three_ways() -> None:
    shared = 0x5555
    linked = switches(
        0x01, trigger=shared, links=bytes([0]), terms=(term(0, 2, 0x01, 1),)
    )
    first_table = entry(SOURCE, 128, 2, 1)
    found = graph(
        logic_snapshot(
            [
                device(SOURCE_FACTORY, SOURCE),
                device(0xA0, shared, links=first_table, names=described(0, "First")),
                device(
                    0xB0,
                    shared,
                    linked,
                    links=entry(SOURCE, 128, 2, 2),
                    names=described(0, "Second"),
                ),
            ],
            [data_row(1, key_of(linked, first_table), {"description": "First table"})],
        )
    )
    assert [m["user_mac_unique"] for m in found["modules"]] == [True, False, False]
    (condition,) = found["conditions"]
    # The holder's own table gives its link members.
    assert condition["link"]["members"][0]["leaf"] == flag(2)
    # The first entry with the user mac gives the description key's table.
    assert condition["description"] == "First table"
    # The last entry with the user mac is the trigger's source module.
    source_leaf = f"leaf_0_5555_{FLAG}_0_0"
    assert condition["trigger"]["predicates"][0]["leaf"] == source_leaf
    assert found["leaves"][source_leaf]["module"] == "0xB0"
    assert found["leaves"][source_leaf]["can_name"] == "Second"


# --- the whole graph: conditions, rows, groups, leaves and masking -----------

HOLDER_LINKS = entry(SOURCE, 128, 2, 1) + entry(SOURCE, 128, 9, 0)
RICH_RECORDS = (
    fires(300, id=1025),
    switches(0x05, **hearing(300)),
    enters(4, id=3),
    enters(4, id=3),
    enters(7),
    switches(
        0x01,
        terms=(term(2, 2, 0x03, 0x01),),
        middle_function=1,
        middle_seconds=2.5,
    ),
    switches(0x02, broadcast_type=99),
    switches(0x02, links=bytes([0, 1, 2]), disabled=True),
    switches(
        0x04,
        trigger=KNX_SOURCE,
        broadcast_type=133,
        function=6,
        terms=(),
        type_value=TypeValue(LEVEL, 2, 1, 0, 20),
    ),
    fires(301, trigger=None, function=2, terms=(term(1, 2, 0xFFFF, 5),)),
)
KNX_LEAF = f"leaf_5_11010203_{LEVEL}_0_2"
PIN_LEAF = f"leaf_0_3c4d_{PANEL}_9_0"
RICH = logic_snapshot(
    [
        device(SOURCE_FACTORY, SOURCE),
        device(
            HOLDER_FACTORY,
            HOLDER,
            *RICH_RECORDS,
            links=HOLDER_LINKS,
            names=described(0, "Holder lamp") + described(2, "."),
        ),
        device(0xE0, ABSENT, enters(4)),
        device(0xF0, 0x6666, enters(4)),
    ],
    [
        data_row(
            1,
            key_of(RICH_RECORDS[0]),
            {"created": 1767225600000, "description": "Hall"},
        ),
        data_row(2, "conditionGroup_1", {"description": "Ground floor"}),
        data_row(3, "conditionGroup_1025", {"description": "Hall corner"}),
        data_row(4, "conditionGroup_2", {"description": "Spare"}),
        data_row(
            5, key_of(RICH_RECORDS[4]), {"created": 1767225600001, "description": "old"}
        ),
        data_row(6, key_of(enters(9)), {"created": 1767225600002}),
        data_row(7, key_of(RICH_RECORDS[4]), {"description": "new"}),
        data_row(8, key_of(RICH_RECORDS[2]) + "_tmp", {}),
        data_row("x", "0|q", None),
    ],
    [
        SnapshotObject(10, "Lamp B", "przekaznik", holder_flag(0)),
        SnapshotObject(9, "Lamp A", "przekaznik", holder_flag(0)),
        SnapshotObject(70, "Bad", "flaga", "not a leaf"),
        SnapshotObject(71, "Odd", "flaga", "leaf_0_1a2b_99_0_0"),
        SnapshotObject(72, "Far", "flaga", f"leaf_0_7777_{FLAG}_0_0"),
        SnapshotObject(73, "Radio", "flaga", f"leaf_2_1a2b_{FLAG}_0_0"),
    ],
)
MASKED_RICH = graph(RICH)
REVEALED_RICH = graph(RICH, reveal=True)


def conditions_by_ref(document: Mapping[str, Any]) -> dict[str, Any]:
    return {condition["ref"]: condition for condition in document["conditions"]}


def test_conditions_follow_module_order_then_ordinal() -> None:
    refs = [condition["ref"] for condition in MASKED_RICH["conditions"]]
    holder = [f"0xD00D#{ordinal}" for ordinal in range(len(RICH_RECORDS))]
    assert refs == [*holder, "0xE0#0", "0xF0#0"]


def test_every_masked_key_reads_masked() -> None:
    keys = {condition["key"] for condition in MASKED_RICH["conditions"]}
    assert keys == {"***"}
    # Without a user mac a PIN action does not decode, and its key is masked
    # all the same.
    masked = conditions_by_ref(MASKED_RICH)
    assert masked["0xE0#0"]["action"]["reason"] == "the holder has no user mac"
    revealed = conditions_by_ref(REVEALED_RICH)
    assert revealed["0xE0#0"]["key"] == key_of(enters(4))


def test_a_secret_condition_masks_its_key_and_still_finds_its_duplicate() -> None:
    masked = conditions_by_ref(MASKED_RICH)
    revealed = conditions_by_ref(REVEALED_RICH)
    pins = ["0xD00D#2", "0xD00D#3", "0xD00D#4", "0xF0#0"]
    assert [masked[ref]["duplicate_of"] for ref in pins] == [
        None,
        "0xD00D#2",
        None,
        None,
    ]
    assert revealed["0xD00D#3"]["key"] == revealed["0xD00D#2"]["key"]
    assert revealed["0xD00D#4"]["key"] != revealed["0xD00D#2"]["key"]
    assert [revealed[ref]["duplicate_of"] for ref in pins] == [
        None,
        "0xD00D#2",
        None,
        None,
    ]
    action = masked["0xD00D#2"]["action"]
    assert (action["function_id"], action["function"]) == ("***", "***")


def test_each_later_equal_condition_names_the_first() -> None:
    found = graph(logic_snapshot([device(HOLDER_FACTORY, HOLDER, *[fires(5)] * 3)]))
    assert [c["duplicate_of"] for c in found["conditions"]] == [
        None,
        "0xD00D#0",
        "0xD00D#0",
    ]


def test_a_description_row_is_found_by_key_and_the_later_row_wins() -> None:
    masked = conditions_by_ref(MASKED_RICH)
    assert masked["0xD00D#0"]["description"] == "Hall"
    assert masked["0xD00D#0"]["created"] == "*** (24 chars)"
    assert masked["0xD00D#4"]["description"] == "new"
    assert masked["0xD00D#4"]["created"] is None
    assert conditions_by_ref(REVEALED_RICH)["0xD00D#0"]["created"] == (
        "2026-01-01T00:00:00.000Z"
    )


def test_orphan_and_shadowed_rows_follow_the_reply_order() -> None:
    assert MASKED_RICH["orphan_descriptions"] == [
        {
            "key": "***",
            "created": "*** (24 chars)",
            "description": "old",
            "shadowed": True,
        },
        {
            "key": "***",
            "created": "*** (24 chars)",
            "description": None,
            "shadowed": False,
        },
        {"key": "***", "created": None, "description": None, "shadowed": False},
    ]
    revealed = REVEALED_RICH["orphan_descriptions"]
    assert [row["key"] for row in revealed] == [
        key_of(RICH_RECORDS[4]),
        key_of(enters(9)),
        key_of(RICH_RECORDS[2]) + "_tmp",
    ]
    assert revealed[0]["created"] == "2026-01-01T00:00:00.001Z"


def test_groups_list_each_row_and_each_group_a_condition_uses() -> None:
    assert MASKED_RICH["groups"] == [
        {"id": 1, "name": "Ground floor", "parent": None},
        {"id": 2, "name": "Spare", "parent": None},
        {"id": 3, "name": None, "parent": None},
        {"id": 1025, "name": "Hall corner", "parent": 1},
    ]
    masked = conditions_by_ref(MASKED_RICH)
    assert (masked["0xD00D#0"]["id"], masked["0xD00D#0"]["group"]) == (1025, 1)


def test_events_list_the_refs_that_fire_and_hear_each_number() -> None:
    assert MASKED_RICH["events"] == {
        "300": {
            "fired_by": ["0xD00D#0"],
            "heard_by": ["0xD00D#1"],
            "integration": None,
        },
        "301": {"fired_by": ["0xD00D#9"], "heard_by": [], "integration": None},
    }


def test_leaves_gather_every_named_leaf_and_every_object_leaf() -> None:
    assert list(MASKED_RICH["leaves"]) == sorted(
        [
            flag(0),
            flag(1),
            holder_flag(0),
            holder_flag(1),
            holder_flag(2),
            KNX_LEAF,
            PIN_LEAF,
            f"leaf_0_6666_{PANEL}_9_0",
            "leaf_0_1a2b_99_0_0",
            f"leaf_0_7777_{FLAG}_0_0",
            f"leaf_2_1a2b_{FLAG}_0_0",
        ]
    )
    leaves = MASKED_RICH["leaves"]
    assert leaves[holder_flag(0)] == {
        "module": "0xD00D",
        "function": "FLAG_BITS",
        "sub_function": None,
        "channel": 0,
        "objects": ["9", "10"],
        "can_name": "Holder lamp",
        "in_tree": True,
    }
    assert leaves[holder_flag(2)]["can_name"] is None
    assert leaves[PIN_LEAF] == {
        "module": "0xD00D",
        "function": "SATEL_TYPE",
        "sub_function": "PIN_ENTRY",
        "channel": 0,
        "objects": [],
        "can_name": None,
        "in_tree": False,
    }
    assert leaves[KNX_LEAF] == {
        "module": None,
        "function": "LEVEL_VALUES",
        "sub_function": None,
        "channel": 2,
        "objects": [],
        "can_name": None,
        "in_tree": False,
    }
    assert leaves["leaf_0_1a2b_99_0_0"]["function"] is None
    assert leaves["leaf_0_1a2b_99_0_0"]["sub_function"] is None
    assert leaves["leaf_0_1a2b_99_0_0"]["module"] == "0xC0DE"
    assert leaves[f"leaf_0_7777_{FLAG}_0_0"]["module"] is None
    assert leaves[f"leaf_2_1a2b_{FLAG}_0_0"]["module"] is None


def test_an_object_with_a_bad_leaf_stays_masked_and_is_reported() -> None:
    assert list(MASKED_RICH["objects"]) == ["9", "10", "70", "71", "72", "73"]
    assert MASKED_RICH["objects"]["70"] == {
        "name": "Bad",
        "kind": "flaga",
        "leaf": "*** (10 chars)",
    }
    assert REVEALED_RICH["objects"]["70"]["leaf"] == "not a leaf"
    assert MASKED_RICH["unsupported"] == [
        gap(None, None, None, "object 70 has a leaf that is not a leaf key"),
        gap(None, None, None, "data row 8: the id is not an integer"),
    ]


def test_a_knx_source_names_leaves_in_the_knx_group() -> None:
    trigger = conditions_by_ref(MASKED_RICH)["0xD00D#8"]["trigger"]
    assert (trigger["source"], trigger["known_source"], trigger["group"]) == (
        "0x11010203",
        False,
        5,
    )
    assert trigger["predicates"][0]["leaf"] == KNX_LEAF


def test_each_state_and_member_form_reaches_the_graph() -> None:
    masked = conditions_by_ref(MASKED_RICH)
    assert masked["0xD00D#5"]["trigger"]["predicates"][0]["raw"] is True
    assert masked["0xD00D#5"]["middle"]["function"] == "aboveTime"
    assert masked["0xD00D#6"]["trigger"]["predicates"][0]["unresolved"] is True
    linked = masked["0xD00D#7"]
    assert linked["disabled"] is True
    members = linked["link"]["members"]
    assert [member["index"] for member in members] == [0, 1, 2]
    assert members[0]["leaf"] == flag(1)
    assert members[1]["unresolved"] is True
    assert members[2] == {"index": 2, "dangling": True}
    assert masked["0xD00D#9"]["trigger"]["event"] is None


def test_the_rewrite_flags_follow_unverified_and_a_secret_masks_them() -> None:
    kinds = GRAPH_CATALOGUE.enums["action_type"]
    bin_type, pin_type = kinds["bin"], kinds["SatelPin"]
    switching = ("SET", "RESET", "TOGGLE", "REWRITE")
    catalogue = replace(
        GRAPH_CATALOGUE,
        functions={
            f"{bin_type}_0": FunctionEntry(bin_type, 0, (), "Switch", switching),
            f"{pin_type}_4": FunctionEntry(pin_type, 4, (), "Four", ("0",) * 5),
        },
    )
    # Sub-functions 3 and 0 of the switch, then PIN digits 4 and 7.
    records = (record(SWITCH, (3, 0x01)), switches(0x01), enters(4), enters(7))
    snapshot = logic_snapshot([device(HOLDER_FACTORY, HOLDER, *records)])
    for reveal, pins in ((False, ["***"] * 4), (True, [True, False, False, False])):
        found = decode(snapshot, catalogue, library="0.81.0", reveal=reveal)
        actions = [condition["action"] for condition in found.document["conditions"]]
        tails = [list(action)[-3:] for action in actions]
        assert tails == [["unverified", "rewrite_gate", "rewrite"]] * len(records)
        flags = [value for a in actions for value in (a["rewrite_gate"], a["rewrite"])]
        assert flags == [True, True, True, False, *pins]


def test_an_undecoded_action_in_the_graph_has_no_rewrite_flags() -> None:
    action = conditions_by_ref(REVEALED_RICH)["0xE0#0"]["action"]
    assert list(action) == ["dispatch_type", "unresolved", "reason", "data"]


def test_the_masked_graph_holds_no_key_record_bytes_or_time() -> None:
    text = dump_graph(LogicGraph(MASKED_RICH))
    revealed = [*REVEALED_RICH["conditions"], *REVEALED_RICH["orphan_descriptions"]]
    secrets = [
        value
        for item in revealed
        for value in (item["key"], item["created"], item.get("record"))
        if value is not None
    ]
    assert len(secrets) > len(revealed)
    secrets.append(REVEALED_RICH["snapshot"]["captured_at"])
    assert all(secret not in text for secret in secrets)
    assert "0|" not in text
    assert all(c["record"] is None for c in MASKED_RICH["conditions"])


# --- the whole graph: integrations --------------------------------------------


def integration_row(
    row_id: int,
    number: int,
    trigger: str,
    kind: str,
    ip: object = "",
    value: int = 0,
    text: str = "",
) -> dict[str, object]:
    """A row of the integration table."""
    return {
        "id": row_id,
        "nrFlagi": number,
        "wymuszenie": trigger,
        "akcja": kind,
        "ipAddr": ip,
        "wartosc": value,
        "value1": text,
    }


def scene_row(
    scene_id: int,
    name: str,
    actions: Sequence[str],
    *,
    ident: str = "",
    room: int = -1,
    position: object = 1,
    schedules: Sequence[dict[str, object]] = (),
) -> dict[str, object]:
    """A row of the scene table, with a zero delay on each action."""
    return {
        "id": scene_id,
        "parentId": room,
        "sceneName": name,
        "sceneIdent": ident,
        "userName": "owner",
        "active": 1,
        "lp": position,
        "Actions": [{"action": text, "delay": 0} for text in actions],
        "Infos": [],
        "Schedules": list(schedules),
    }


LINKED = logic_snapshot(
    [
        device(SOURCE_FACTORY, SOURCE),
        device(
            HOLDER_FACTORY,
            HOLDER,
            fires(60002),
            fires(300),
            fires(60002, disabled=True),
            switches(0x01, **hearing(300)),
            fires(60002),
        ),
        device(0xE1, 0x7777, protocol=25),
    ],
    [data_row("x", "0|q", None)],
    [SnapshotObject(70, "Bad", "flaga", "not a leaf")],
    [
        integration_row(4, 300, "zbocze_narastajace", "run_scene", "Evening", 2),
        integration_row(8, 60008, "zdarzenie", "ipradio_next", 73),
        integration_row(2, 60002, "zdarzenie", "bash_function", "/opt/gate open"),
        integration_row(
            5, 60002, "zdarzenie", "url_execute", "http://u:p@cam.example.com/x"
        ),
        integration_row(6, 300, "zdarzenie", "tts", "12,15", 60, "Door open"),
        integration_row(3, 60003, "", "url_execute", "http://cam.example.com/y"),
        integration_row(7, 61000, "zdarzenie", "call", text='{"body":"Hi"}'),
    ],
    [
        scene_row(5, "Evening", ["set/193/setRollerPos/30/0", "set/83/arm/8642"]),
        scene_row(6, "Broken", ["set/12/turnOn"], position=None),
        scene_row(
            7,
            "Movie",
            ["set/12/setText/Pin 9753", "garage/open"],
            ident="movie",
            room=3,
            schedules=[{"day": 1, "hour": 20, "minute": 0, "action": 0}],
        ),
    ],
)
FIRING = ["0xD00D#0", "0xD00D#2", "0xD00D#4"]  # every condition that fires 60002


def linked_integrations(*fields: dict[str, object]) -> list[dict[str, object]]:
    """The integrations of LINKED, with each entry's fields."""
    heads: list[tuple[int, str, str, int, list[str]]] = [
        (4, "run_scene", "flag_rising", 300, []),
        (2, "bash_function", "event", 60002, FIRING),
        (5, "url_execute", "event", 60002, FIRING),
        (6, "tts", "event", 300, ["0xD00D#1"]),
        (3, "url_execute", "detached", 60003, []),
        (7, "call", "event", 61000, []),
    ]
    return [
        {
            "id": row_id,
            "kind": kind,
            "trigger": {"kind": trigger, "number": number},
            "fields": found,
            "fired_by": fired_by,
        }
        for (row_id, kind, trigger, number, fired_by), found in zip(
            heads, fields, strict=True
        )
    ]


def test_integrations_list_each_row_masked_by_kind() -> None:
    same_form(
        graph(LINKED)["integrations"],
        linked_integrations(
            {"selector": "Evening", "mode": "exact_name"},
            {"command": "*** (14 chars)"},
            {"url": "http://***@cam.example.com/***"},
            {"outputs": "12,15", "volume": 60, "text": "*** (9 chars)"},
            {"url": "http://cam.example.com/***"},
            {"payload": "*** (13 chars)", "legacy": "*** (0 chars)"},
        ),
    )


def test_revealed_integrations_write_every_field_verbatim() -> None:
    same_form(
        graph(LINKED, reveal=True)["integrations"],
        linked_integrations(
            {"selector": "Evening", "mode": "exact_name"},
            {"command": "/opt/gate open"},
            {"url": "http://u:p@cam.example.com/x"},
            {"outputs": "12,15", "volume": 60, "text": "Door open"},
            {"url": "http://cam.example.com/y"},
            {"payload": '{"body":"Hi"}', "legacy": ""},
        ),
    )


def test_an_event_links_the_first_event_row_with_its_number() -> None:
    expected = {
        "300": {"fired_by": ["0xD00D#1"], "heard_by": ["0xD00D#3"], "integration": 6},
        "60002": {"fired_by": FIRING, "heard_by": [], "integration": 2},
    }
    for reveal in (False, True):
        same_form(graph(LINKED, reveal=reveal)["events"], expected)


def test_integration_rows_and_then_scene_rows_are_reported_last() -> None:
    assert graph(LINKED)["unsupported"] == [
        gap("0xE1", None, None, "protocol 25 condition container"),
        gap(None, None, None, "object 70 has a leaf that is not a leaf key"),
        gap(None, None, None, "data row 0: the id is not an integer"),
        gap(None, None, None, "integration row 1: the ipAddr field is not a string"),
        gap(None, None, None, "scene row 1: the lp field is not an integer"),
    ]


def test_the_masked_graph_holds_no_integration_secret() -> None:
    text = dump_graph(decode(LINKED, GRAPH_CATALOGUE, library="0.81.0"))
    secrets = ("/opt/gate open", "u:p@", "/x", "/y", "Door open", "body")
    assert all(secret not in text for secret in secrets)


# --- the whole graph: scenes --------------------------------------------------


def linked_scenes(
    pin: str, text: str, unparsed: str, schedules: tuple[object, object]
) -> list[dict[str, object]]:
    """The scenes of LINKED, with the arm arg, the setText arg, the unparsed
    action and each scene's schedules as given."""
    return [
        {
            "id": 5,
            "name": "Evening",
            "ident": None,
            "active": True,
            "room": None,
            "position": 1,
            "actions": [
                {
                    "object": "193",
                    "verb": "setRollerPos",
                    "args": [30, 0],
                    "delay": 0,
                },
                {"object": "83", "verb": "arm", "args": [pin], "delay": 0},
            ],
            "schedules": schedules[0],
        },
        {
            "id": 7,
            "name": "Movie",
            "ident": "movie",
            "active": True,
            "room": 3,
            "position": 1,
            "actions": [
                {"object": "12", "verb": "setText", "args": [text], "delay": 0},
                {
                    "unresolved": True,
                    "reason": "the action does not start with set/",
                    "action": unparsed,
                },
            ],
            "schedules": schedules[1],
        },
    ]


def test_scenes_list_each_row_masked() -> None:
    same_form(
        graph(LINKED)["scenes"],
        linked_scenes(
            "***", "*** (8 chars)", "*** (11 chars)", ("*** (0 items)", "*** (1 items)")
        ),
    )


def test_revealed_scenes_write_every_arg_verbatim() -> None:
    same_form(
        graph(LINKED, reveal=True)["scenes"],
        linked_scenes(
            "8642",
            "Pin 9753",
            "garage/open",
            ([], [{"day": 1, "hour": 20, "minute": 0, "action": 0}]),
        ),
    )


def test_a_revealed_schedule_writes_only_its_four_fields() -> None:
    odd = {"minute": 5, "note": float("nan"), "day": 1}
    snapshot = logic_snapshot([], scenes=[scene_row(5, "Evening", [], schedules=[odd])])
    text = dump_graph(decode(snapshot, GRAPH_CATALOGUE, library="0.81.0", reveal=True))
    same_form(
        load_graph(text).document["scenes"][0]["schedules"],
        [{"day": 1, "hour": None, "minute": 5, "action": None}],
    )


def test_the_masked_graph_holds_no_scene_secret() -> None:
    text = dump_graph(decode(LINKED, GRAPH_CATALOGUE, library="0.81.0"))
    secrets = ("8642", "9753", "garage", "owner", "set/1", "set/8", '"hour"')
    assert all(secret not in text for secret in secrets)


def catalogue_without(member: tuple[str, str]) -> Catalogue:
    enums = {
        found: {key: value for key, value in values.items() if (found, key) != member}
        for found, values in GRAPH_CATALOGUE.enums.items()
    }
    return replace(GRAPH_CATALOGUE, enums=enums)


@pytest.mark.parametrize(
    "member",
    [
        min(set(module_members())),
        min(set(trigger_members()) - set(module_members())),
        min(
            set(REGISTRY.catalogue_members())
            - set(module_members())
            - set(trigger_members())
        ),
    ],
)
def test_a_catalogue_without_a_member_the_decoders_use_is_refused(
    member: tuple[str, str],
) -> None:
    with pytest.raises(CatalogueError, match="lacks the members"):
        decode(SMALL, catalogue_without(member), library="0.81.0")


def test_a_group_a_nested_group_sits_in_is_listed_without_a_row() -> None:
    found = graph(logic_snapshot([device(HOLDER_FACTORY, HOLDER, fires(1, id=1026))]))
    assert found["groups"] == [
        {"id": 2, "name": None, "parent": None},
        {"id": 1026, "name": None, "parent": 2},
    ]


SUB_LEAF = f"leaf_0_1a2b_{FLAG}_5_0"


def sub_function_snapshot() -> LogicSnapshot:
    """A function leaf and a sub-function leaf on one io, with one CAN name
    record of the function's description type."""
    return logic_snapshot(
        [device(SOURCE_FACTORY, SOURCE, names=described(0, "Lamp"))],
        objects=[
            SnapshotObject(1, "Lamp", "flaga", flag(0)),
            SnapshotObject(2, "Extra", "flaga", SUB_LEAF),
        ],
    )


def test_a_sub_function_without_a_description_type_has_no_can_name() -> None:
    leaves = graph(sub_function_snapshot())["leaves"]
    assert leaves[flag(0)]["can_name"] == "Lamp"
    assert leaves[SUB_LEAF]["can_name"] is None
    assert (leaves[SUB_LEAF]["function"], leaves[SUB_LEAF]["sub_function"]) == (
        "FLAG_BITS",
        "FLAG_EXTRA",
    )


def test_a_function_the_enum_lacks_names_no_sub_function() -> None:
    catalogue = catalogue_without(("special_function", "FLAG_BITS"))
    found = decode(sub_function_snapshot(), catalogue, library="0.81.0")
    leaf = found.document["leaves"][SUB_LEAF]
    assert (leaf["function"], leaf["sub_function"]) == (None, None)


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

# The layout keys a record on the reference install decodes to.
_PROVEN_KEYS = {
    "bin/0",
    "bin/1",
    "u8/0",
    "rgbw/0",
    "rgbw/6",
    "rol/0",
    "event/any/u16le",
    "JablotronPin/0",
    "JablotronZone/11",
    "JablotronZone/12",
    "BackLightRGWB/0",
    "lightPercentNoLcd/0",
}


def _is_masked_text(value: object) -> bool:
    return isinstance(value, str) and value.startswith("*** (")


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_a_real_capture_decodes_whole_and_masks_what_it_must() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    masked = decode(snapshot, catalogue, library="0.0.0")
    revealed = decode(snapshot, catalogue, library="0.0.0", reveal=True)
    devices = snapshot.device_list["devices"]
    holders = _build_maps(devices, catalogue).modules
    decoder = ActionDecoder(catalogue)
    inventory: list[str] = []
    actions: dict[str, Action] = {}
    for entry, holder in zip(devices, holders, strict=True):
        if entry["protocol"] >= 25:
            continue
        blob = base64.b64decode(entry.get("conditions") or "")
        for ordinal, raw in enumerate(split_container(blob).records):
            ref = f"0x{entry['macProd']:X}#{ordinal}"
            inventory.append(ref)
            actions[ref] = decoder.decode(decode_record(raw), holder)
    shown = revealed.document
    hidden = masked.document
    assert _is_masked_text(hidden["snapshot"]["captured_at"])
    assert [c["ref"] for c in shown["conditions"]] == inventory
    assert [c["ref"] for c in hidden["conditions"]] == inventory
    assert shown["unsupported"] == []
    assert hidden["unsupported"] == []
    layouts = set()
    for condition in shown["conditions"]:
        assert condition["trigger"].get("unresolved") is not True
        assert condition["action"].get("unresolved") is not True
        layouts.add(condition["action"]["layout"])
    assert layouts == _PROVEN_KEYS
    for module in shown["modules"]:
        if module["condition_capacity"] is not None:
            assert module["condition_bytes"] <= module["condition_capacity"]
    named = [leaf for leaf in shown["leaves"].values() if leaf["can_name"] is not None]
    assert named
    assert all(leaf["module"] is not None for leaf in named)
    assert shown["orphan_descriptions"]
    for row in hidden["orphan_descriptions"]:
        assert row["key"] == "***"
        assert row["created"] is None or _is_masked_text(row["created"])
    secrets = 0
    for condition, found in zip(shown["conditions"], hidden["conditions"], strict=True):
        ref = condition["ref"]
        assert found["key"] == "***"
        assert found["record"] is None
        if found["created"] is not None:
            assert found["created"].startswith("*** (")
        action = actions[ref]
        shown_action, hidden_action = condition["action"], found["action"]
        if action.layout is None:
            assert _is_masked_text(hidden_action["data"])
            continue
        assert _is_masked_text(hidden_action["extra"])
        assert all(_is_masked_text(v) for v in hidden_action["arrays"].values())
        assert set(hidden_action["arrays"]) == set(shown_action["arrays"])
        for name in action.opaque & set(shown_action["params"]):
            assert hidden_action["params"][name] == "***"
        flags = ("rewrite_gate", "rewrite")
        assert all(isinstance(shown_action[name], bool) for name in flags)
        if action.secret:
            secrets += 1
            for name in ("function_id", "function", "sub_function", *flags):
                assert hidden_action[name] == "***"
            sub_id = None if shown_action["sub_function_id"] is None else "***"
            assert hidden_action["sub_function_id"] == sub_id
    assert secrets >= 1
    assert len(hidden["scenes"]) == len(snapshot.scenes["List"])
    for scene in hidden["scenes"]:
        assert scene["schedules"].startswith("*** (")
        for step in scene["actions"]:
            assert step.get("unresolved") is not True
            for arg in step["args"]:
                assert isinstance(arg, int) or arg == "***" or _is_masked_text(arg)
    assert "0|" not in json.dumps(hidden)
    for graph in (masked, revealed):
        assert load_graph(dump_graph(graph)).document == graph.document
