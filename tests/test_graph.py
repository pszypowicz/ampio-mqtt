"""The logic graph: the masked forms, and one condition's parts as JSON."""

from __future__ import annotations

import json
from collections.abc import Sequence

import pytest

from ampio_mqtt.logic import (
    EXTRACTOR,
    ActionFallback,
    BroadcastLayout,
    Catalogue,
    FunctionEntry,
    SpecialFunction,
    TableLayout,
)
from ampio_mqtt.logic._actions import Action, ActionDecoder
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
from ampio_mqtt.logic._catalogue import ENUM_NAMES
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    Int32Value,
    LinkTable,
    TermSpec,
    TypeValue,
    build_record,
    decode_record,
)
from ampio_mqtt.logic._graph_conditions import (
    action_json,
    link_json,
    middle_json,
    state_json,
    trigger_json,
    written_mac,
)
from ampio_mqtt.logic._legacy import Device, SupportedFunction
from ampio_mqtt.logic._mask import MASKED, key_hash, masked_items, masked_text
from ampio_mqtt.logic._modulemap import ModuleMap, ModuleMaps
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


def test_a_key_hash_is_the_first_16_hex_of_its_sha256() -> None:
    assert key_hash("") == "sha256:e3b0c44298fc1c14"
    assert key_hash("0|AA==|AQ==") == key_hash("0|AA==|AQ==")
    assert key_hash("0|AA==|AQ==") != key_hash("0|AA==|Ag==")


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
        f"{TOY_TYPE}_2": FunctionEntry(TOY_TYPE, 2, (), "Two", ("zero", "one")),
        f"{TOY_TYPE}_4": FunctionEntry(TOY_TYPE, 4, (), "Four", ("keypad",)),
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
RESOLVER = TriggerResolver(MAPS, CATALOGUE)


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


def event(*terms: TermSpec) -> ConditionRecord:
    """A record whose trigger is an event."""
    return build_record(
        trigger=None,
        broadcast_type=0,
        function=2,
        terms=terms,
        destination=0,
        action_function=0,
    )


def test_an_event_trigger_writes_its_number() -> None:
    same_form(
        resolved(event(term(0, 2, 0xFFFF, 1234))), {"kind": "event", "event": 1234}
    )


def test_an_event_trigger_without_a_number_writes_the_reason() -> None:
    same_form(
        resolved(event(term(1, 2, 0xFFFF, 1234))),
        {
            "kind": "event",
            "event": None,
            "unresolved": True,
            "reason": "the event term is not a single equal on the number",
        },
    )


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
        action_json(decoded(1, (4,))),
        pin("***", "*** (4 chars)", "***", "*** (6 chars)", "*** (0 items)"),
    )


def test_a_revealed_secret_action_is_verbatim() -> None:
    same_form(
        action_json(decoded(1, (4,)), reveal=True), pin(4, "Four", 0, "keypad", [])
    )


def test_a_secret_action_keeps_a_null_name_and_sub_function_id() -> None:
    expected = {
        "dispatch_type": "toy",
        "type": "toy",
        "layout": "toy/barepin",
        "function_id": "***",
        "function": None,
        "sub_function_id": None,
        "sub_function": None,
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
