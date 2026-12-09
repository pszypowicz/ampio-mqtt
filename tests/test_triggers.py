"""Leaf keys, each module's leaf tree, and the resolution of a condition's
trigger and link members to leaf states."""

from __future__ import annotations

import base64
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    EXTRACTOR,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    SpecialFunction,
    SubFunction,
    TableLayout,
    extract_catalogue,
    load_snapshot,
)
from ampio_mqtt.logic._catalogue import SUB_FUNCTION_ENUM_NAMES
from ampio_mqtt.logic._codec import (
    OPERATOR_NAMES,
    ConditionRecord,
    Int32Value,
    LinkTable,
    TermSpec,
    TypeValue,
    build_record,
    decode_record,
    split_container,
)
from ampio_mqtt.logic._leaves import (
    LeafAddress,
    LeafKeyError,
    leaf_key,
    leaf_tree,
    parse_leaf_key,
)
from ampio_mqtt.logic._legacy import SupportedFunction
from ampio_mqtt.logic._modulemap import (
    LeafTrees,
    ModuleLayout,
    ModuleMap,
    ModuleMaps,
    build_module_maps,
)
from ampio_mqtt.logic._triggers import (
    BIT_OUTSIDE,
    FUNCTION_MISMATCH,
    KNX_GROUP,
    MASK_OUTSIDE,
    NO_FIELD,
    NO_FUNCTION,
    NO_LAYOUT,
    NO_LINK_BIT,
    NO_SCREEN,
    NO_SUB_FUNCTION,
    NO_TRIGGER_TYPE,
    NO_VALUE,
    NOT_EVENT_TERM,
    NOT_IN_TREE,
    NOT_ONE_BIT,
    NOT_WHOLE_TERMS,
    PROTOCOL_25,
    SHORT_BLOCK,
    WIDTH_MISMATCH,
    BroadcastTrigger,
    DanglingLink,
    EventTrigger,
    Layout,
    LinkMember,
    Predicate,
    RawPredicate,
    TriggerResolver,
    Unresolved,
    Via,
    lookup,
    no_resolver,
    refused_source,
    trigger_members,
)


def members(text: str) -> dict[str, int]:
    """Enum members from ``NAME=value`` words."""
    pairs = (word.split("=") for word in text.split())
    return {name: int(value) for name, value in pairs}


ALARM = members("""
    Input=1 Output=2 Armed=3 Alarmed=4 EntryTime=5 ExitTimeAbove10s=6
    ExitTimeBelove10s=7 Zone=8 PinFunc=9
""")
SUB = {
    "sub_function_in_out": members("in=1 out=2"),
    "sub_function_lcd_type": members("LcdType=0 Multizone=1"),
    "sub_function_thermostat": members("""
        SetTemp=1 MeansTemp=2 DiffTemp=3 Mode=4 OnOff=5 Lock=6 Colling=7 LcdLeaf=8
        LcdMultizone=9
    """),
    "sub_function_time": members(
        "Year=1 Mon=2 MDay=3 WDay=4 Hour=5 Min=6 DayNight=7 HourLcd=8 DateLcd=9"
    ),
    "sub_function_alarm": ALARM,
    "sub_function_satel": ALARM,
    "sub_function_amplifier": members("""
        MAMP_AMP_SRC=1 MAMP_AMP_VOL=2 MAMP_AMP_BASS=3 MAMP_AMP_MID=4
        MAMP_AMP_TREBLE=5 MAMP_AMP_TEMPERATURE=6
    """),
    "sub_function_tuner": members("""
        RDS0_5=1 RDS6_7=2 MAMP_TUNER_FREQ=3 MAMP_TUNER_PROG_NUM=4 MAMP_TUNER_RSSI=5
        MAMP_TUNER_STEREO=6
    """),
    "sub_function_roller": members("DrivePos=0 DriveBin=1 SlatPos=2 LockBin=3"),
    "sub_function_screen": members(
        "Screen=1 BinInput=2 Backlight=3 Brightness=4 Multizone=5 KeyLock=6"
    ),
    "sub_function_screen_mask": members("Screen=1 BinInput=2"),
    "sub_function_remote": members("Short=1 Long=2 RemoteNum=3"),
    "sub_function_warm_white": members("WwPower=1 WwColdness=2"),
}


def layout(
    io_offset: int, io_count: int, data_type: str, start_byte: int | None = None
) -> BroadcastLayout:
    return BroadcastLayout(io_offset, io_count, data_type, start_byte)


def sub(
    visual: str | None = None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    *,
    not_a_leaf: bool = False,
) -> SubFunction:
    return SubFunction(
        None, None, None, broadcasts, visual_type=visual, not_a_leaf=not_a_leaf
    )


def function(
    name: str,
    trigger: str | None = None,
    *,
    visual: str | None = None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    subs: dict[int, SubFunction] | None = None,
    fixed: bool = False,
    generic: bool = False,
    unused: bool = False,
    not_a_leaf: bool = False,
) -> SpecialFunction:
    """A special function with only the fields the resolvers read."""
    return SpecialFunction(
        name=name,
        rw=None,
        visual_type=visual,
        trigger_type=trigger,
        action_type=None,
        action_dst_raw=None,
        fixed=fixed,
        generic=generic,
        broadcasts=broadcasts or {},
        sub_functions=subs or {},
        unused=unused,
        not_a_leaf=not_a_leaf,
    )


def _set(functions: dict[int, SpecialFunction], marked: str) -> dict[int, TableLayout]:
    """The fixed or the generic set, derived as the extractor derives it."""
    found: dict[int, TableLayout] = {}
    for sf_id, sf in functions.items():
        if getattr(sf, marked):
            for br_type, row in sf.broadcasts.items():
                found[br_type] = TableLayout(
                    sf_id, 0, row.io_offset, row.io_count, row.data_type
                )
    return dict(sorted(found.items()))


# The functions the resolvers name for units, by their Designer ids.
UNIT_FUNCTIONS = members("LIGHT=65 DALI_LUX_CNT=77 MRDN_VOLTAGE=96")


def make_catalogue(
    functions: dict[int, SpecialFunction],
    *,
    sub_functions: dict[str, dict[str, int]] | None = None,
) -> Catalogue:
    """A catalogue of the given functions. The special-function enum names
    each function by its ``name``."""
    return Catalogue(
        bundle_sha256="0" * 64,
        extractor=EXTRACTOR,
        designer_version=None,
        special_functions=dict(sorted(functions.items())),
        broadcast_tables={},
        fixed_broadcasts=_set(functions, "fixed"),
        generic_broadcasts=_set(functions, "generic"),
        action_ids={},
        action_fallback={},
        functions={},
        function_labels={},
        enums={
            "special_function": {
                **UNIT_FUNCTIONS,
                **{sf.name: sf_id for sf_id, sf in functions.items()},
            },
            "action_id": {},
            "broadcast_table": {},
            "action_type": {},
            "data_type": {},
            "trigger_type": {},
            **{
                name: (SUB if sub_functions is None else sub_functions).get(name, {})
                for name in SUB_FUNCTION_ENUM_NAMES
            },
        },
    )


def fn(sf_id: int, count: int, *subs: tuple[int, int]) -> SupportedFunction:
    return SupportedFunction(sf_id, count, subs)


def test_a_leaf_key_is_the_group_and_the_mac_in_short_hex_then_decimal_ids() -> None:
    assert leaf_key(0, 0x1A2B, 257, 2, 0) == "leaf_0_1a2b_257_2_0"
    assert leaf_key(0, 0x00C0DE, 3, 0, 31) == "leaf_0_c0de_3_0_31"
    assert leaf_key(5, 0x11010203, 77, 0, 4) == "leaf_5_11010203_77_0_4"


@pytest.mark.parametrize(
    "address",
    [
        LeafAddress(0, 0x1A2B, 257, 2, 0),
        LeafAddress(5, 0x11010203, 77, 0, 4),
        LeafAddress(0, 0, 0, 0, 0),
        LeafAddress(12, 0xABCDEF, 1100, 10, 300),
    ],
)
def test_a_leaf_key_parses_back_to_its_fields(address: LeafAddress) -> None:
    text = leaf_key(
        address.group, address.mac, address.sf_id, address.sub_sf_id, address.io
    )
    assert parse_leaf_key(text) == address


@pytest.mark.parametrize(
    "text",
    [
        "",
        "0_1a2b_257_2_0",
        "leaf_0_1a2b_257_2",
        "leaf_0_1a2b_257_2_0_1",
        "leaf_0__257_2_0",
        "leaf_0_1A2B_257_2_0",
        "leaf_0_01a2b_257_2_0",
        "leaf_0_0x1a2b_257_2_0",
        "leaf_00_1a2b_257_2_0",
        "leaf_0_1a2b_0257_2_0",
        "leaf_0_1a2b_257_02_0",
        "leaf_0_1a2b_257_2_00",
        "leaf_0_1a2b_257_2_-1",
        "leaf_0_1a2b_257_2_+1",
        "leaf_0_1a2b_257_2_1\u0663",
        "leaf_0_1a2b_257_2_0\n",
        " leaf_0_1a2b_257_2_0",
    ],
)
def test_a_string_that_leaf_key_does_not_give_is_refused(text: str) -> None:
    with pytest.raises(LeafKeyError, match="is not a leaf key") as caught:
        parse_leaf_key(text)
    assert isinstance(caught.value, AmpioError)


TREE = make_catalogue(
    {
        1: function("ONE", subs={2: sub(), 3: sub(not_a_leaf=True)}),
        2: function("TWO", not_a_leaf=True, subs={1: sub(), 2: sub()}),
        4: function("FOUR", unused=True, subs={1: sub()}),
    }
)


def keys(*leaves: tuple[int, int, int]) -> frozenset[str]:
    return frozenset(leaf_key(0, 0xAB, sf, sub_id, io) for sf, sub_id, io in leaves)


def test_an_entry_gives_its_count_of_leaves_and_its_sub_counts() -> None:
    tree = leaf_tree(0xAB, [fn(1, 2, (2, 3))], TREE)
    assert tree == keys((1, 0, 0), (1, 0, 1), (1, 2, 0), (1, 2, 1), (1, 2, 2))


def test_an_unknown_or_unused_function_gives_no_leaves() -> None:
    assert leaf_tree(0xAB, [fn(9, 4), fn(4, 2, (1, 2))], TREE) == frozenset()


def test_a_function_not_a_leaf_gives_only_its_sub_function_leaves() -> None:
    assert leaf_tree(0xAB, [fn(2, 4, (1, 1), (2, 2))], TREE) == keys(
        (2, 1, 0), (2, 2, 0), (2, 2, 1)
    )


def test_a_missing_or_leafless_sub_function_gives_no_leaves() -> None:
    assert leaf_tree(0xAB, [fn(1, 0, (3, 4), (7, 4))], TREE) == frozenset()


def test_repeated_entries_add_up_to_the_largest_count() -> None:
    assert leaf_tree(0xAB, [fn(1, 1), fn(1, 3), fn(1, 2)], TREE) == keys(
        (1, 0, 0), (1, 0, 1), (1, 0, 2)
    )


def test_a_sub_function_repeated_across_entries_adds_up_to_its_largest_count() -> None:
    tree = leaf_tree(0xAB, [fn(1, 0, (2, 3)), fn(1, 0, (2, 1))], TREE)
    assert tree == keys((1, 2, 0), (1, 2, 1), (1, 2, 2))


SOURCE = 0x1A2B


def module(
    *,
    user: int = SOURCE,
    factory: int = 0xC0DE,
    index: int = 0,
    supported: Sequence[SupportedFunction] = (),
    broadcasts: dict[int, ModuleLayout] | None = None,
    refusal: str | None = None,
) -> ModuleMap:
    """A device entry's maps with only the fields the resolvers read."""
    return ModuleMap(
        factory,
        user,
        refusal,
        tuple(supported),
        (),
        (),
        broadcasts or {},
        {},
        None,
        index=index,
    )


def module_maps(*modules: ModuleMap) -> ModuleMaps:
    """The mac lookups over ``modules``, as the module map builds them."""
    by_factory: dict[int, ModuleMap] = {}
    by_user: dict[int, list[ModuleMap]] = {}
    for entry in modules:
        if entry.factory_mac is not None:
            by_factory.setdefault(entry.factory_mac, entry)
        if entry.user_mac is not None:
            by_user.setdefault(entry.user_mac, []).append(entry)
    return ModuleMaps(
        modules, by_factory, {mac: tuple(found) for mac, found in by_user.items()}
    )


def resolving(maps: ModuleMaps, catalogue: Catalogue) -> TriggerResolver:
    """A resolver over ``maps`` with a leaf tree cache of its own."""
    return TriggerResolver(maps, catalogue, LeafTrees(catalogue))


def term(op: int, byte: int, mask: int, value: int) -> TermSpec:
    return TermSpec(op, byte, mask, value)


def broadcast(
    broadcast_type: int,
    *terms: TermSpec,
    function: int = 0,
    source: int = SOURCE,
    links: bytes | None = None,
    type_value: TypeValue | None = None,
    int32_value: Int32Value | None = None,
) -> ConditionRecord:
    """A record whose trigger is a broadcast from ``source``."""
    return build_record(
        trigger=source,
        broadcast_type=broadcast_type,
        function=function,
        terms=terms,
        links=links,
        type_value=type_value,
        int32_value=int32_value,
        destination=0,
        action_function=0,
    )


def key(sf_id: int, sub_id: int, io: int, mac: int = SOURCE, group: int = 0) -> str:
    return leaf_key(group, mac, sf_id, sub_id, io)


FLAG, ALARM_BITS, VIRTUAL, MRDN, MASK = 3, 37, 257, 280, 282
EVENT, RGBW, LCD = 12, 30, 1006
BITS = make_catalogue(
    {
        FLAG: function(
            "IO_TYPE_FLAG_BIN",
            "bin",
            fixed=True,
            broadcasts={128: layout(0, 32, "bin")},
        ),
        ALARM_BITS: function(
            "ALARM_BITS", "bin", fixed=True, broadcasts={132: layout(48, 48, "bin")}
        ),
        VIRTUAL: function(
            "IO_VIRTUAL_IN_OUT_BIN",
            "binInOut",
            generic=True,
            not_a_leaf=True,
            broadcasts={15: layout(0, 48, "binInOut")},
            subs={1: sub(), 2: sub()},
        ),
        MRDN: function("MRDN_BINARY", "bin", broadcasts={15: layout(0, 48, "bin")}),
        MASK: function(
            "IO_LCD_SC_MASK_IN_MASK",
            "ScMaskInMask",
            not_a_leaf=True,
            subs={1: sub(), 2: sub()},
        ),
        EVENT: function(
            "IO_TYPE_EVENT", "event", fixed=True, broadcasts={43: layout(0, 1, "event")}
        ),
        RGBW: function(
            "IO_TYPE_RGBW", "u8", fixed=True, broadcasts={73: layout(0, 4, "u8")}
        ),
        LCD: function(
            "GENERIC_BR_LCD", generic=True, broadcasts={45: layout(0, 1, "LcdOldA")}
        ),
        1100: function(
            "FIXED_BR_TYPE_VAL",
            "TypeVal",
            fixed=True,
            broadcasts={133: layout(0, 256, "TypeVal")},
        ),
    }
)
ON_MODULE = ModuleLayout(MRDN, 0, 0, 48, "bin", None, None)
SOURCE_MODULE = module(
    supported=[fn(FLAG, 32), fn(ALARM_BITS, 96), fn(VIRTUAL, 0, (1, 24), (2, 4))]
)


def resolve(
    record: ConditionRecord,
    *modules: ModuleMap,
    catalogue: Catalogue = BITS,
) -> BroadcastTrigger:
    found = resolving(module_maps(*modules), catalogue).trigger(record)
    assert isinstance(found, BroadcastTrigger)
    return found


def states(record: ConditionRecord, *modules: ModuleMap) -> tuple[object, ...]:
    return resolve(record, *(modules or (SOURCE_MODULE,))).states


def test_the_fixed_set_wins_then_the_module_map_then_the_generic_set() -> None:
    remapped = module(broadcasts={15: ON_MODULE, 128: ON_MODULE})
    assert lookup(128, remapped, BITS) == Layout(FLAG, 0, 0, 32, "bin", None, Via.FIXED)
    assert lookup(15, remapped, BITS) == Layout(MRDN, 0, 0, 48, "bin", None, Via.MODULE)
    assert lookup(15, module(), BITS) == Layout(
        VIRTUAL, 0, 0, 48, "binInOut", None, Via.GENERIC
    )
    assert lookup(15, None, BITS) == lookup(15, module(), BITS)
    assert lookup(99, module(), BITS) == NO_LAYOUT


def test_a_refused_source_ends_the_lookup_after_the_fixed_set() -> None:
    refused = module(refusal="the device entry is not an object")
    assert lookup(15, refused, BITS) == refused_source(
        "the device entry is not an object"
    )
    assert lookup(128, refused, BITS) == lookup(128, None, BITS)
    assert refused_source("x") == "the source module has no map: x"


def test_a_protocol_25_type_is_not_supported() -> None:
    assert lookup(0xF3, module(), BITS) == PROTOCOL_25
    assert resolve(broadcast(0xF3, term(0, 2, 1, 1))).states == (
        Unresolved(None, PROTOCOL_25, 0xF3),
    )


def test_a_module_layout_keeps_its_start_byte() -> None:
    mapped = ModuleLayout(MRDN, 2, 24, 24, "bin", 5, None)
    found = lookup(15, module(broadcasts={15: mapped}), BITS)
    assert found == Layout(MRDN, 2, 24, 24, "bin", 5, Via.MODULE)


def event(*terms: TermSpec, function: int = 2) -> object:
    """What a record with an event head hears."""
    return resolving(module_maps(), BITS).trigger(
        build_record(
            trigger=None,
            broadcast_type=43,
            function=function,
            terms=terms,
            destination=0,
            action_function=0,
        )
    )


def test_an_event_trigger_hears_its_one_equal_term_as_unsigned() -> None:
    assert event(term(0, 2, 0xFFFF, 1234)) == EventTrigger(1234, None)
    assert event(term(0, 2, 0xFFFF, 60002), function=3) == EventTrigger(60002, None)
    signed = term(0, 2, 0xFFFF, 60002 - 0x10000)
    assert event(signed, function=4) == EventTrigger(60002, None)
    assert event(term(0, 2, 0xFFFF, -1), function=5) == EventTrigger(0xFFFF, None)


@pytest.mark.parametrize(
    ("terms", "function"),
    [
        ((), 2),
        ((term(2, 2, 0xFFFF, 1234),), 2),
        ((term(0, 2, 0x00FF, 12),), 2),
        ((term(0, 4, 0xFFFF, 1234),), 2),
        ((term(0, 2, 0xFFFF, 1234), term(0, 4, 0xFFFF, 9)), 2),
        ((term(0, 2, 0xFF, 12),), 0),
    ],
)
def test_an_event_record_of_another_shape_hears_no_number(
    terms: tuple[TermSpec, ...], function: int
) -> None:
    assert event(*terms, function=function) == EventTrigger(None, NOT_EVENT_TERM)


def test_the_source_is_known_when_a_device_entry_has_its_user_mac() -> None:
    record = broadcast(15, term(0, 2, 1, 1))
    assert resolve(record, SOURCE_MODULE).known_source
    unknown = resolve(record)
    assert not unknown.known_source
    assert unknown.source == SOURCE
    assert unknown.states == (
        Predicate(0, key(VIRTUAL, 1, 0), "equal", 1, None, Via.GENERIC, False, 2, 0),
    )


@pytest.mark.parametrize(
    ("record", "reason", "via"),
    [
        (broadcast(99, term(0, 2, 1, 1)), NO_LAYOUT, None),
        (broadcast(45, term(0, 2, 1, 1)), NO_TRIGGER_TYPE, Via.GENERIC),
        (
            broadcast(43, term(0, 2, 0xFFFF, 1), function=2),
            no_resolver("event"),
            Via.FIXED,
        ),
        (broadcast(133, term(0, 2, 1, 1)), FUNCTION_MISMATCH, Via.FIXED),
        (
            broadcast(133, function=6, type_value=TypeValue(99, 0, 0, 0, 1)),
            NO_FUNCTION,
            Via.FIXED,
        ),
        (
            broadcast(133, function=6, type_value=TypeValue(FLAG, 0, 0, 0, 1)),
            FUNCTION_MISMATCH,
            Via.FIXED,
        ),
        (
            replace(
                broadcast(133, function=6, type_value=TypeValue(FLAG, 0, 0, 0, 1)),
                data=b"\x01\x02",
            ),
            SHORT_BLOCK,
            Via.FIXED,
        ),
        (
            broadcast(
                133,
                function=6,
                type_value=TypeValue(UNIT_FUNCTIONS["LIGHT"], 0, 0, 0, 1),
            ),
            NO_TRIGGER_TYPE,
            Via.FIXED,
        ),
        (
            replace(broadcast(15, term(0, 2, 1, 1)), data=b"\x82\x01"),
            NOT_WHOLE_TERMS,
            Via.GENERIC,
        ),
        (
            broadcast(15, function=6, type_value=TypeValue(FLAG, 0, 0, 0, 1)),
            FUNCTION_MISMATCH,
            Via.GENERIC,
        ),
        (
            broadcast(15, function=7, int32_value=Int32Value(0, 0, 1)),
            FUNCTION_MISMATCH,
            Via.GENERIC,
        ),
        (broadcast(15, function=8), FUNCTION_MISMATCH, Via.GENERIC),
    ],
)
def test_a_record_the_lookup_or_the_dispatch_cannot_read_is_unresolved(
    record: ConditionRecord, reason: str, via: Via | None
) -> None:
    assert states(record) == (Unresolved(None, reason, record.broadcast_type, via=via),)


def test_a_record_without_terms_tests_nothing_once_its_resolver_is_found() -> None:
    assert states(broadcast(15)) == ()
    assert states(broadcast(99)) == (Unresolved(None, NO_LAYOUT, 99),)
    assert states(broadcast(43)) == (
        Unresolved(None, no_resolver("event"), 43, via=Via.FIXED),
    )


def test_a_term_record_on_a_type_value_layout_does_not_match() -> None:
    record = build_record(
        trigger=SOURCE,
        broadcast_type=133,
        extra_types=bytes([FLAG]),
        function=0,
        terms=[term(0, 3, 0x04, 0x04)],
        destination=0,
        action_function=0,
    )
    assert states(record) == (Unresolved(None, FUNCTION_MISMATCH, 133, via=Via.FIXED),)


def test_a_resolver_needs_the_in_out_names() -> None:
    lacking = make_catalogue(dict(BITS.special_functions), sub_functions={})
    with pytest.raises(CatalogueError, match=r"sub_function_in_out\.in, "):
        resolving(module_maps(), lacking)


def test_an_exact_in_out_term_splits_into_one_state_per_bit() -> None:
    record = broadcast(15, term(0, 2, 0x04, 0x04), term(0, 6, 0x01, 0x00))
    assert states(record) == (
        Predicate(0, key(VIRTUAL, 1, 2), "equal", 1, None, Via.GENERIC, True, 2, 2),
        Predicate(1, key(VIRTUAL, 2, 8), "equal", 0, None, Via.GENERIC, False, 6, 0),
    )


def test_or_with_not_equal_splits_into_flipped_states() -> None:
    record = broadcast(15, term(3, 5, 0x03, 0x01), function=1)
    assert states(record) == (
        Predicate(0, key(VIRTUAL, 2, 0), "equal", 0, None, Via.GENERIC, True, 5, 0),
        Predicate(0, key(VIRTUAL, 2, 1), "equal", 1, None, Via.GENERIC, True, 5, 1),
    )


@pytest.mark.parametrize(
    ("record", "value"),
    [
        (broadcast(15, term(3, 2, 0x04, 0x04)), 0),
        (broadcast(15, term(3, 2, 0x04, 0x00)), 1),
        (broadcast(15, term(0, 2, 0x04, 0x04), function=1), 1),
        (broadcast(15, term(0, 2, 0x04, 0x00), function=1), 0),
    ],
)
def test_a_term_on_one_bit_splits_under_either_combine(
    record: ConditionRecord, value: int
) -> None:
    assert states(record) == (
        Predicate(0, key(VIRTUAL, 1, 2), "equal", value, None, Via.GENERIC, True, 2, 2),
    )


def test_a_two_byte_term_reads_sixteen_bits_across_the_in_out_split() -> None:
    record = broadcast(15, term(0, 4, 0x0180, 0x0100), function=2)
    assert states(record) == (
        Predicate(0, key(VIRTUAL, 1, 23), "equal", 0, None, Via.GENERIC, True, 4, 7),
        Predicate(0, key(VIRTUAL, 2, 0), "equal", 1, None, Via.GENERIC, True, 5, 0),
    )


@pytest.mark.parametrize(
    ("record", "op"),
    [
        (broadcast(15, term(3, 2, 0x03, 0x01)), "notEqual"),
        (broadcast(15, term(0, 2, 0x03, 0x01), function=1), "equal"),
        (broadcast(15, term(2, 2, 0x03, 0x01)), "greater"),
        (broadcast(15, term(0, 2, 0x03, 0x05)), "equal"),
    ],
)
def test_a_term_that_does_not_split_exactly_keeps_its_mask(
    record: ConditionRecord, op: str
) -> None:
    (found,) = states(record)
    assert found == RawPredicate(
        0,
        (key(VIRTUAL, 1, 0), key(VIRTUAL, 1, 1)),
        op,
        0x03,
        record.terms[0].value,
        Via.GENERIC,
        True,
    )


def test_a_raw_term_is_in_the_tree_only_when_every_leaf_is() -> None:
    (found,) = states(broadcast(15, term(2, 5, 0x81, 0)))
    assert isinstance(found, RawPredicate)
    assert found.leaves == (key(VIRTUAL, 2, 0), key(VIRTUAL, 2, 7))
    assert not found.in_tree


def test_a_term_outside_the_data_bytes_is_unresolved_bit_by_bit() -> None:
    assert states(broadcast(15, term(0, 1, 0x01, 1))) == (
        Unresolved(0, BIT_OUTSIDE, 15, 1, 0, Via.GENERIC),
    )
    assert states(broadcast(15, term(2, 7, 0x0101, 0), function=2)) == (
        Unresolved(0, MASK_OUTSIDE, 15, 7, None, Via.GENERIC),
    )
    assert states(broadcast(15, term(0, 7, 0x0101, 0x0101), function=2)) == (
        Predicate(0, key(VIRTUAL, 2, 16), "equal", 1, None, Via.GENERIC, False, 7, 0),
        Unresolved(0, BIT_OUTSIDE, 15, 8, 0, Via.GENERIC),
    )


@pytest.mark.parametrize("op", [0, 2])
def test_a_term_with_an_empty_mask_keeps_its_comparison(op: int) -> None:
    assert states(broadcast(15, term(op, 2, 0, 0))) == (
        RawPredicate(0, (), OPERATOR_NAMES[op], 0, 0, Via.GENERIC, True),
    )


def test_a_binary_term_adds_the_layout_offset() -> None:
    assert states(broadcast(132, term(0, 3, 0x02, 0x02))) == (
        Predicate(0, key(ALARM_BITS, 0, 57), "equal", 1, None, Via.FIXED, True, 3, 1),
    )


def test_a_binary_term_counts_from_the_start_byte() -> None:
    mapped = ModuleLayout(MRDN, 2, 8, 24, "bin", 5, None)
    source = module(broadcasts={15: mapped})
    assert states(broadcast(15, term(0, 6, 0x01, 1)), source) == (
        Predicate(0, key(MRDN, 2, 16), "equal", 1, None, Via.MODULE, False, 6, 0),
    )
    assert states(broadcast(15, term(0, 4, 0x01, 1)), source) == (
        Unresolved(0, BIT_OUTSIDE, 15, 4, 0, Via.MODULE),
    )


def test_the_module_map_decides_a_shared_type() -> None:
    source = module(supported=[fn(MRDN, 9)], broadcasts={15: ON_MODULE})
    assert states(broadcast(15, term(0, 3, 0x01, 1)), source) == (
        Predicate(0, key(MRDN, 0, 8), "equal", 1, None, Via.MODULE, True, 3, 0),
    )


def test_the_screen_mask_reads_inputs_in_bytes_2_to_4_and_screens_after() -> None:
    mapped = ModuleLayout(MASK, 0, 0, 1, "ScMaskInMask", None, None)
    source = module(supported=[fn(MASK, 1, (1, 6), (2, 10))], broadcasts={15: mapped})
    record = broadcast(15, term(0, 3, 0x01, 1), term(0, 5, 0x04, 0x04))
    assert states(record, source) == (
        Predicate(0, key(MASK, 2, 8), "equal", 1, None, Via.MODULE, True, 3, 0),
        Predicate(1, key(MASK, 1, 2), "equal", 1, None, Via.MODULE, True, 5, 2),
    )
    assert states(broadcast(15, term(0, 1, 0x01, 1)), source) == (
        Unresolved(0, BIT_OUTSIDE, 15, 1, 0, Via.MODULE),
    )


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


def links(
    table: bytes | None, *indices: int, modules: Sequence[ModuleMap] = ()
) -> tuple[object, ...]:
    record = broadcast(15, term(0, 2, 1, 1), links=bytes(indices))
    resolver = resolving(module_maps(*(modules or (SOURCE_MODULE,))), BITS)
    return resolver.links(record, None if table is None else LinkTable(table))


def test_a_link_entry_resolves_to_one_bit_with_its_negation() -> None:
    table = entry(SOURCE, 15, 6, 1, negated=True) + entry(SOURCE, 15, 3, 7)
    assert links(table, 1, 0) == (
        LinkMember(
            1,
            False,
            SOURCE,
            True,
            15,
            3,
            7,
            Predicate(
                None, key(VIRTUAL, 1, 15), "equal", 1, None, Via.GENERIC, True, 3, 7
            ),
        ),
        LinkMember(
            0,
            True,
            SOURCE,
            True,
            15,
            6,
            1,
            Predicate(
                None, key(VIRTUAL, 2, 9), "equal", 1, None, Via.GENERIC, False, 6, 1
            ),
        ),
    )


def test_a_binary_link_adds_the_layout_offset() -> None:
    (member,) = links(entry(SOURCE, 132, 2, 3), 0)
    assert isinstance(member, LinkMember)
    assert member.state == Predicate(
        None, key(ALARM_BITS, 0, 51), "equal", 1, None, Via.FIXED, True, 2, 3
    )


@pytest.mark.parametrize(
    ("raw", "reason", "via"),
    [
        (entry(SOURCE, 15, 1, 0), NO_LINK_BIT, None),
        (entry(SOURCE, 15, 8, 0), NO_LINK_BIT, None),
        (entry(SOURCE, 15, 2, 8), NO_LINK_BIT, None),
        (entry(SOURCE, 73, 2, 0), NOT_ONE_BIT, Via.FIXED),
        (entry(SOURCE, 99, 2, 0, negated=True), NO_LAYOUT, None),
    ],
)
def test_a_link_entry_without_a_single_bit_keeps_its_coordinates(
    raw: bytes, reason: str, via: Via | None
) -> None:
    (member,) = links(raw, 0)
    assert isinstance(member, LinkMember)
    assert member.negated == bool(raw[3] & 0x80)
    coordinates = (raw[4], raw[5] & 15, raw[5] >> 4)
    assert (member.broadcast_type, member.byte, member.bit) == coordinates
    assert member.state == Unresolved(None, reason, *coordinates, via)


def test_a_link_bit_before_the_start_byte_is_unresolved() -> None:
    mapped = ModuleLayout(MRDN, 2, 0, 24, "bin", 5, None)
    (member,) = links(
        entry(SOURCE, 15, 4, 0), 0, modules=[module(broadcasts={15: mapped})]
    )
    assert isinstance(member, LinkMember)
    assert member.state == Unresolved(None, BIT_OUTSIDE, 15, 4, 0, Via.MODULE)


def test_a_link_source_follows_the_trigger_lookup() -> None:
    other = 0x2B3C
    (unknown,) = links(entry(other, 15, 2, 0), 0)
    assert isinstance(unknown, LinkMember)
    assert (unknown.source, unknown.known_source) == (other, False)
    assert unknown.state == Predicate(
        None, key(VIRTUAL, 1, 0, other), "equal", 1, None, Via.GENERIC, False, 2, 0
    )
    refused = module(user=other, factory=0x77, index=1, refusal="no maps")
    (member,) = links(entry(other, 15, 2, 0), 0, modules=[SOURCE_MODULE, refused])
    assert isinstance(member, LinkMember)
    assert member.known_source
    assert member.state == Unresolved(None, refused_source("no maps"), 15, 2, 0)


def test_an_index_past_the_table_dangles() -> None:
    whole = entry(SOURCE, 15, 2, 0)
    assert links(whole, 1) == (DanglingLink(1),)
    assert links(None, 0) == (DanglingLink(0),)
    found = links(whole + whole[:5], 0, 1)
    assert isinstance(found[0], LinkMember)
    assert found[1] == DanglingLink(1)


TWO = 50
LAYOUTS = make_catalogue(
    {
        TWO: function(
            "TWO_LAYOUTS",
            "bin",
            fixed=True,
            broadcasts={128: layout(0, 32, "bin"), 129: layout(32, 32, "bin")},
        ),
    }
)


def test_an_io_at_or_past_the_io_count_is_outside_the_layout() -> None:
    assert resolve(
        broadcast(128, term(0, 6, 1, 1)), SOURCE_MODULE, catalogue=LAYOUTS
    ).states == (Unresolved(0, BIT_OUTSIDE, 128, 6, 0, Via.FIXED),)
    assert resolve(
        broadcast(128, term(2, 6, 3, 0)), SOURCE_MODULE, catalogue=LAYOUTS
    ).states == (Unresolved(0, MASK_OUTSIDE, 128, 6, None, Via.FIXED),)
    assert resolve(
        broadcast(129, term(0, 2, 1, 1)), SOURCE_MODULE, catalogue=LAYOUTS
    ).states == (
        Predicate(0, key(TWO, 0, 32), "equal", 1, None, Via.FIXED, False, 2, 0),
    )
    resolver = resolving(module_maps(SOURCE_MODULE), LAYOUTS)
    record = broadcast(128, term(0, 2, 1, 1), links=bytes([0, 1]))
    table = LinkTable(entry(SOURCE, 128, 7, 0) + entry(SOURCE, 128, 6, 7))
    past, last = resolver.links(record, table)
    assert isinstance(past, LinkMember)
    assert past.state == Unresolved(None, BIT_OUTSIDE, 128, 7, 0, Via.FIXED)
    assert isinstance(last, LinkMember)
    assert last.state == Unresolved(None, BIT_OUTSIDE, 128, 6, 7, Via.FIXED)


def test_a_nonzero_term_index_is_kept_on_every_term_state() -> None:
    first = term(0, 2, 1, 1)
    (_, raw) = states(broadcast(15, first, term(2, 5, 0x03, 0)))
    assert isinstance(raw, RawPredicate)
    assert raw.term == 1
    assert states(broadcast(15, first, term(0, 1, 1, 1)))[1] == Unresolved(
        1, BIT_OUTSIDE, 15, 1, 0, Via.GENERIC
    )
    assert states(broadcast(15, term(0, 2, 1, 1), term(2, 7, 0x0101, 0), function=2))[
        1
    ] == Unresolved(1, MASK_OUTSIDE, 15, 7, None, Via.GENERIC)


def test_an_unresolved_split_bit_gives_its_own_byte_and_bit() -> None:
    assert states(broadcast(15, term(0, 1, 0x20, 0x20))) == (
        Unresolved(0, BIT_OUTSIDE, 15, 1, 5, Via.GENERIC),
    )
    assert states(broadcast(15, term(0, 7, 0x0200, 0x0200), function=2)) == (
        Unresolved(0, BIT_OUTSIDE, 15, 8, 1, Via.GENERIC),
    )


def test_a_link_failure_keeps_a_nonzero_bit_and_byte_on_every_path() -> None:
    other = 0x2B3C
    refused = module(user=other, factory=0x77, index=1, refusal="no maps")
    mapped = ModuleLayout(MRDN, 2, 0, 24, "bin", 5, None)
    start = module(broadcasts={15: mapped})
    cases = [
        (entry(SOURCE, 99, 5, 3), [SOURCE_MODULE], NO_LAYOUT, None),
        (
            entry(other, 15, 5, 3),
            [SOURCE_MODULE, refused],
            refused_source("no maps"),
            None,
        ),
        (entry(SOURCE, 73, 5, 3), [SOURCE_MODULE], NOT_ONE_BIT, Via.FIXED),
        (entry(SOURCE, 15, 4, 3), [start], BIT_OUTSIDE, Via.MODULE),
    ]
    for raw, modules, reason, via in cases:
        (member,) = links(raw, 0, modules=modules)
        assert isinstance(member, LinkMember)
        assert member.state == Unresolved(None, reason, raw[4], raw[5] & 15, 3, via)


def test_the_fixed_set_wins_over_the_generic_set() -> None:
    both = make_catalogue(
        {
            60: function(
                "FIXED_ONE", "bin", fixed=True, broadcasts={70: layout(0, 8, "bin")}
            ),
            61: function(
                "GENERIC_ONE", "bin", generic=True, broadcasts={70: layout(8, 8, "bin")}
            ),
        }
    )
    assert lookup(70, None, both) == Layout(60, 0, 0, 8, "bin", None, Via.FIXED)


def test_a_negative_two_byte_value_keeps_its_bits_under_the_width_mask() -> None:
    found = states(broadcast(15, term(0, 2, 0xFFFF, -1), function=4))
    assert len(found) == 16
    assert all(isinstance(state, Predicate) and state.value == 1 for state in found)


def test_an_event_with_data_but_no_terms_hears_no_number() -> None:
    record = replace(
        build_record(
            trigger=None,
            broadcast_type=43,
            function=2,
            terms=(),
            destination=0,
            action_function=0,
        ),
        data=b"\x82\x01",
    )
    assert resolving(module_maps(), BITS).trigger(record) == EventTrigger(
        None, NOT_EVENT_TERM
    )


def test_a_resolver_needs_the_screen_mask_names() -> None:
    lacking = make_catalogue(
        dict(BITS.special_functions),
        sub_functions={k: v for k, v in SUB.items() if k != "sub_function_screen_mask"},
    )
    with pytest.raises(
        CatalogueError,
        match=r"sub_function_screen_mask\.BinInput, sub_function_screen_mask\.Screen",
    ):
        resolving(module_maps(), lacking)


def test_each_module_resolves_through_its_own_leaf_tree() -> None:
    other = 0x2B3C
    second = module(
        user=other, factory=0x77, index=1, supported=[fn(VIRTUAL, 0, (1, 24))]
    )
    resolver = resolving(module_maps(SOURCE_MODULE, second), BITS)
    for source in (SOURCE, other, SOURCE):
        found = resolver.trigger(broadcast(15, term(0, 2, 1, 1), source=source))
        assert isinstance(found, BroadcastTrigger)
        (state,) = found.states
        assert isinstance(state, Predicate)
        assert state.leaf == key(VIRTUAL, 1, 0, source)
        assert state.in_tree


CELSIUS = "\u00b0C"
TEMPERATURE, LUX_IAQ, LIGHT, VOLTAGE, ZERO_TEN = 69, 74, 65, 96, 83
PLUS_10K, HUMIDITY, GENERIC_I16, GENERIC_AU16 = 285, 72, 1004, 1003
TYPE_VALUES, DALI_LUX, VALUE_TEMP, GENERIC_I32 = 1100, 77, 110, 1005
VALUES = make_catalogue(
    {
        RGBW: function(
            "IO_TYPE_RGBW",
            "u8",
            visual="rgbw",
            fixed=True,
            broadcasts={73: layout(2, 4, "u8")},
        ),
        TEMPERATURE: function(
            "TEMPERATURE_CNT",
            "temperature",
            visual="temperature",
            subs={2: sub("temperatureRO")},
        ),
        LUX_IAQ: function("LUX_IAQ_PRESSURE", "ampio16", visual="LuxIaqPressure"),
        LIGHT: function("LIGHT", "u16", visual="valueU16"),
        VOLTAGE: function("MRDN_VOLTAGE", "i16Mul10", visual="valueU16"),
        ZERO_TEN: function("IN_0_10V_CNT", "i16Mul100", visual="valueU16"),
        PLUS_10K: function("IN_0_10V_PLUS_10K_CNT", "u16Mul100Plus10k"),
        HUMIDITY: function("HUMIDITY_PRESSURE", "u16", visual="HumidityPressure"),
        GENERIC_I16: function(
            "GENERIC_BR_I16", "i16", generic=True, broadcasts={70: layout(0, 3, "i16")}
        ),
        GENERIC_AU16: function(
            "GENERIC_BR_AU16",
            "ampio16",
            visual="slider",
            generic=True,
            broadcasts={34: layout(0, 9, "ampio16")},
        ),
        TYPE_VALUES: function(
            "FIXED_BR_TYPE_VAL",
            "TypeVal",
            fixed=True,
            broadcasts={
                133: layout(0, 256, "TypeVal"),
                134: layout(256, 256, "TypeVal"),
            },
        ),
        DALI_LUX: function("DALI_LUX_CNT", "TypeVal", visual="Lux"),
        VALUE_TEMP: function("BR_TYPE_VAL_TEMP", "TypeVal", visual="PreciseTemp"),
        GENERIC_I32: function(
            "GENERIC_BR_I32",
            "u32",
            visual="ValueU32",
            generic=True,
            broadcasts={24: layout(0, 32, "u32")},
        ),
    }
)


def mapped(
    sf_id: int, data_type: str, io_offset: int = 0, sub_sf_id: int = 0
) -> ModuleLayout:
    return ModuleLayout(sf_id, sub_sf_id, io_offset, 3, data_type, None, None)


VALUE_MODULE = module(
    supported=[fn(RGBW, 4), fn(TEMPERATURE, 3), fn(LUX_IAQ, 3), fn(DALI_LUX, 64)],
    broadcasts={
        6: mapped(TEMPERATURE, "temperature"),
        7: mapped(TEMPERATURE, "temperature", sub_sf_id=2),
        8: mapped(TEMPERATURE, "temperature", sub_sf_id=5),
        34: mapped(LUX_IAQ, "ampio16"),
        35: mapped(LUX_IAQ, "ampio16", 1),
        36: mapped(LIGHT, "u16"),
        68: mapped(VOLTAGE, "i16Mul10"),
        69: mapped(ZERO_TEN, "i16Mul100"),
        71: mapped(PLUS_10K, "u16Mul100Plus10k"),
        72: mapped(HUMIDITY, "u16"),
        90: mapped(DALI_LUX, "u8"),
    },
)


def values(record: ConditionRecord) -> tuple[object, ...]:
    return resolve(record, VALUE_MODULE, catalogue=VALUES).states


def test_a_byte_value_counts_from_the_layout_offset() -> None:
    assert values(broadcast(73, term(2, 3, 0xFF, 200), function=1)) == (
        Predicate(0, key(RGBW, 0, 3), "greater", 200, None, Via.FIXED, True, 3),
    )


def test_a_value_term_reads_its_operator_as_written() -> None:
    assert values(broadcast(73, term(4, 2, 0, 0))) == (
        Predicate(0, key(RGBW, 0, 2), "any", 0, None, Via.FIXED, True, 2),
    )
    assert values(broadcast(73, term(0, 2, 0, 0))) == (
        RawPredicate(0, (key(RGBW, 0, 2),), "equal", 0, 0, Via.FIXED, True),
    )
    assert values(broadcast(73, term(0, 2, 0x0F, 5))) == (
        RawPredicate(0, (key(RGBW, 0, 2),), "equal", 0x0F, 5, Via.FIXED, True),
    )


@pytest.mark.parametrize(
    ("record", "reason", "via"),
    [
        (broadcast(73, term(0, 1, 0xFF, 1)), NO_VALUE, Via.FIXED),
        (broadcast(73, term(0, 8, 0xFF, 1)), NO_VALUE, Via.FIXED),
        (broadcast(73, term(0, 2, 0xFFFF, 1), function=2), WIDTH_MISMATCH, Via.FIXED),
        (broadcast(6, term(0, 3, 0xFFFF, 1), function=2), NO_VALUE, Via.MODULE),
        (broadcast(6, term(0, 8, 0xFFFF, 1), function=2), NO_VALUE, Via.MODULE),
        (broadcast(6, term(0, 2, 0xFF, 1)), WIDTH_MISMATCH, Via.MODULE),
    ],
)
def test_a_term_off_the_value_bytes_is_unresolved_at_its_byte(
    record: ConditionRecord, reason: str, via: Via
) -> None:
    byte = record.terms[0].byte_number
    assert values(record) == (
        Unresolved(0, reason, record.broadcast_type, byte, None, via),
    )


@pytest.mark.parametrize(
    ("broadcast_type", "byte", "raw", "leaf", "value", "unit", "in_tree"),
    [
        (6, 4, 1215, (TEMPERATURE, 0, 1), 21.5, CELSIUS, True),
        (7, 2, 980, (TEMPERATURE, 2, 0), -2.0, CELSIUS, False),
        (8, 2, 1000, (TEMPERATURE, 5, 0), 0.0, None, False),
        (34, 2, 10423, (LUX_IAQ, 0, 0), 42.3, "lux", True),
        (34, 4, 10100, (LUX_IAQ, 0, 1), 10.0, "IAQ", True),
        (34, 6, 20132, (LUX_IAQ, 0, 2), 1013.2, "hPa", True),
        (35, 6, 10000, (LUX_IAQ, 0, 3), 0.0, None, False),
        (36, 2, 640, (LIGHT, 0, 0), 640, "lux", False),
        (68, 4, 2305, (VOLTAGE, 0, 1), 230.5, "V", False),
        (69, 2, 750, (ZERO_TEN, 0, 0), 7.5, "V", False),
        (71, 2, 10750, (PLUS_10K, 0, 0), 7.5, None, False),
        (72, 2, 45, (HUMIDITY, 0, 0), 45, "%", False),
        (72, 6, 1013, (HUMIDITY, 0, 2), 1013, "hPa", False),
    ],
)
def test_a_two_byte_value_is_scaled_and_has_the_unit_of_its_leaf(
    broadcast_type: int,
    byte: int,
    raw: int,
    leaf: tuple[int, int, int],
    value: float,
    unit: str | None,
    in_tree: bool,
) -> None:
    function = 4 if broadcast_type in (68, 69) else 2  # signed values, signed terms
    record = broadcast(broadcast_type, term(1, byte, 0xFFFF, raw), function=function)
    assert values(record) == (
        Predicate(0, key(*leaf), "less", value, unit, Via.MODULE, in_tree, byte),
    )


def test_a_generic_value_reads_through_the_generic_set() -> None:
    record = broadcast(34, term(2, 4, 0xFFFF, 10250), function=2)
    assert resolve(record, catalogue=VALUES).states == (
        Predicate(
            0, key(GENERIC_AU16, 0, 1), "greater", 25.0, None, Via.GENERIC, False, 4
        ),
    )


def test_a_signed_value_keeps_its_sign() -> None:
    record = broadcast(70, term(1, 6, 0xFFFF, -5), function=4)
    assert values(record) == (
        Predicate(0, key(GENERIC_I16, 0, 2), "less", -5, None, Via.GENERIC, False, 6),
    )


def test_equality_reads_the_term_bits_in_the_values_signedness() -> None:
    record = broadcast(70, term(0, 6, 0xFFFF, 0xFFFF), function=2)
    assert values(record) == (
        Predicate(0, key(GENERIC_I16, 0, 2), "equal", -1, None, Via.GENERIC, False, 6),
    )


def test_an_ordered_term_across_a_signedness_mismatch_keeps_its_comparison() -> None:
    record = broadcast(70, term(2, 6, 0xFFFF, 5), function=2)
    assert values(record) == (
        RawPredicate(
            0, (key(GENERIC_I16, 0, 2),), "greater", 0xFFFF, 5, Via.GENERIC, False
        ),
    )
    record = broadcast(70, term(2, 6, 0xFFFF, -5), function=4)
    assert values(record) == (
        Predicate(
            0, key(GENERIC_I16, 0, 2), "greater", -5, None, Via.GENERIC, False, 6
        ),
    )


def signed_value(spec: TermSpec) -> Predicate:
    """The state of ``spec`` on the signed 2-byte value at io 2."""
    return Predicate(
        0,
        key(GENERIC_I16, 0, 2),
        OPERATOR_NAMES[spec.operator],
        spec.value,
        None,
        Via.GENERIC,
        False,
        6,
    )


def unsigned_value(op: str, value: int) -> Predicate:
    """A state of the unsigned 2-byte light level at io 0."""
    return Predicate(0, key(LIGHT, 0, 0), op, value, "lux", Via.MODULE, False, 2)


@pytest.mark.parametrize(
    ("record", "state"),
    [
        (
            broadcast(70, term(1, 6, 0xFFFF, -5), function=5),
            signed_value(term(1, 6, 0xFFFF, -5)),
        ),
        (
            broadcast(70, term(5, 6, 0xFFFF, -5), function=4),
            signed_value(term(5, 6, 0xFFFF, -5)),
        ),
        (
            broadcast(70, term(6, 6, 0xFFFF, -5), function=5),
            signed_value(term(6, 6, 0xFFFF, -5)),
        ),
        (
            broadcast(70, term(3, 6, 0xFFFF, 0xFFFF), function=3),
            signed_value(term(3, 6, 0xFFFF, -1)),
        ),
        (
            broadcast(36, term(0, 2, 0xFFFF, -1), function=5),
            unsigned_value("equal", 0xFFFF),
        ),
        (
            broadcast(36, term(3, 2, 0xFFFF, -1), function=4),
            unsigned_value("notEqual", 0xFFFF),
        ),
        (
            broadcast(36, term(5, 2, 0xFFFF, 640), function=2),
            unsigned_value("greaterEqual", 640),
        ),
        (
            broadcast(36, term(6, 2, 0xFFFF, 640), function=3),
            unsigned_value("lessEqual", 640),
        ),
        (
            broadcast(36, term(2, 2, 0xFFFF, -5), function=5),
            RawPredicate(
                0, (key(LIGHT, 0, 0),), "greater", 0xFFFF, -5, Via.MODULE, False
            ),
        ),
        (
            broadcast(36, term(5, 2, 0xFFFF, 640), function=4),
            RawPredicate(
                0, (key(LIGHT, 0, 0),), "greaterEqual", 0xFFFF, 640, Via.MODULE, False
            ),
        ),
        (
            broadcast(70, term(6, 6, 0xFFFF, 5), function=2),
            RawPredicate(
                0, (key(GENERIC_I16, 0, 2),), "lessEqual", 0xFFFF, 5, Via.GENERIC, False
            ),
        ),
    ],
)
def test_the_signedness_rule_holds_for_every_signed_function_and_operator(
    record: ConditionRecord, state: object
) -> None:
    assert values(record) == (state,)


@pytest.mark.parametrize(
    ("record", "leaf", "via", "in_tree"),
    [
        (broadcast(73, term(7, 2, 0xFF, 5)), (RGBW, 0, 2), Via.FIXED, True),
        (
            broadcast(70, term(7, 6, 0xFFFF, 5), function=4),
            (GENERIC_I16, 0, 2),
            Via.GENERIC,
            False,
        ),
    ],
)
def test_a_whole_value_term_with_an_unknown_operator_keeps_its_comparison(
    record: ConditionRecord, leaf: tuple[int, int, int], via: Via, in_tree: bool
) -> None:
    spec = record.terms[0]
    assert values(record) == (
        RawPredicate(
            0, (key(*leaf),), "unknown_7", spec.mask, spec.value, via, in_tree
        ),
    )


def type_value(
    broadcast_type: int, data_type: int, number: int, operator: int, value: int
) -> ConditionRecord:
    return broadcast(
        broadcast_type,
        function=6,
        type_value=TypeValue(data_type, number, 1, operator, value),
    )


def test_a_type_value_names_its_function_and_counts_from_the_layout_offset() -> None:
    assert values(type_value(133, DALI_LUX, 5, 1, 300)) == (
        Predicate(None, key(DALI_LUX, 0, 5), "less", 300, "lux", Via.FIXED, True),
    )
    assert values(type_value(134, DALI_LUX, 5, 0, 300)) == (
        Predicate(None, key(DALI_LUX, 0, 261), "equal", 300, "lux", Via.FIXED, False),
    )
    assert values(type_value(133, VALUE_TEMP, 0, 2, 2150)) == (
        Predicate(None, key(VALUE_TEMP, 0, 0), "greater", 2150, None, Via.FIXED, False),
    )


def test_a_type_value_from_a_knx_source_names_a_knx_leaf() -> None:
    knx = 0x11010203
    record = broadcast(
        133, function=6, source=knx, type_value=TypeValue(DALI_LUX, 7, 1, 0, 20)
    )
    found = resolve(record, VALUE_MODULE, catalogue=VALUES)
    assert not found.known_source
    assert found.group == KNX_GROUP
    assert found.states == (
        Predicate(
            None, key(DALI_LUX, 0, 7, knx, 5), "equal", 20, "lux", Via.FIXED, False
        ),
    )


@pytest.mark.parametrize("source", [0x10000000, 0x01010000, 0x11000000, 0x10010000])
def test_a_source_with_only_some_knx_bits_names_a_can_leaf(source: int) -> None:
    record = broadcast(
        133, function=6, source=source, type_value=TypeValue(DALI_LUX, 7, 1, 0, 20)
    )
    found = resolve(record, VALUE_MODULE, catalogue=VALUES)
    assert found.group == 0
    assert found.states == (
        Predicate(
            None, key(DALI_LUX, 0, 7, source), "equal", 20, "lux", Via.FIXED, False
        ),
    )


def test_only_a_type_value_record_from_a_knx_source_is_in_the_knx_group() -> None:
    knx = 0x11010203
    found = resolve(broadcast(15, term(0, 2, 1, 1), source=knx))
    assert found.group == 0
    assert found.states == (
        Predicate(
            0, key(VIRTUAL, 1, 0, knx), "equal", 1, None, Via.GENERIC, False, 2, 0
        ),
    )
    assert resolve(broadcast(15, term(0, 2, 1, 1))).group == 0


def test_a_type_value_resolver_needs_its_block() -> None:
    assert values(type_value(90, 0, 4, 0, 12)) == (
        Predicate(None, key(DALI_LUX, 0, 4), "equal", 12, "lux", Via.MODULE, True),
    )
    assert values(broadcast(90, term(0, 2, 0xFF, 1))) == (
        Unresolved(None, FUNCTION_MISMATCH, 90, via=Via.MODULE),
    )
    short = replace(type_value(90, 0, 4, 0, 12), data=b"\x00")
    assert values(short) == (Unresolved(None, SHORT_BLOCK, 90, via=Via.MODULE),)


def test_an_int32_block_names_its_number() -> None:
    record = broadcast(24, function=7, int32_value=Int32Value(3, 2, -70000))
    assert values(record) == (
        Predicate(
            None, key(GENERIC_I32, 0, 3), "greater", -70000, None, Via.GENERIC, False
        ),
    )
    assert values(broadcast(24, term(0, 2, 0xFF, 1))) == (
        Unresolved(None, FUNCTION_MISMATCH, 24, via=Via.GENERIC),
    )
    assert values(replace(record, data=b"\x00")) == (
        Unresolved(None, SHORT_BLOCK, 24, via=Via.GENERIC),
    )


@pytest.mark.parametrize(
    ("record", "via"),
    [
        (broadcast(90, function=7, int32_value=Int32Value(4, 0, 12)), Via.MODULE),
        (type_value(24, DALI_LUX, 4, 0, 12), Via.GENERIC),
        (broadcast(24, function=8), Via.GENERIC),
    ],
)
def test_a_block_on_a_layout_of_another_shape_does_not_match(
    record: ConditionRecord, via: Via
) -> None:
    assert values(record) == (
        Unresolved(None, FUNCTION_MISMATCH, record.broadcast_type, via=via),
    )


DIAG, CLOCK, THERMOSTAT, ROLLER, SCREEN = 54, 55, 13, 5, 60
REMOTE, WARM_WHITE, GESTURE, AMPLIFIER, TUNER = 298, 81, 297, 277, 278
DEVICES = make_catalogue(
    {
        DIAG: function(
            "IO_TYPE_DIAG",
            "diag",
            fixed=True,
            not_a_leaf=True,
            broadcasts={79: layout(0, 1, "diag")},
            subs={1: sub("valueU16"), 2: sub("temperature")},
        ),
        CLOCK: function(
            "IO_TYPE_SEND_TIME",
            "time",
            fixed=True,
            broadcasts={16: layout(0, 1, "time")},
            subs={sub_id: sub() for sub_id in range(1, 8)},
        ),
        THERMOSTAT: function(
            "IO_TYPE_MRT",
            "mrt",
            fixed=True,
            broadcasts={
                200: layout(0, 32, "bin"),
                201: layout(0, 1, "mrt"),
                202: layout(1, 1, "mrt"),
            },
            subs={
                1: sub("temperatureRW"),
                2: sub("temperatureRO"),
                3: sub("mrtDiffTemp"),
                4: sub("mrtMode"),
                5: sub("binary"),
                6: sub("binary"),
                7: sub("binary"),
            },
        ),
        ROLLER: function(
            "IO_TYPE_ROLLER",
            "roller",
            visual="blind",
            subs={1: sub("blindBin"), 2: sub("blindSlat"), 3: sub("blindLock")},
        ),
        SCREEN: function(
            "IO_LCD_SC_NO_IN_MASK",
            "scNoInMask",
            not_a_leaf=True,
            subs={1: sub(), 2: sub()},
        ),
        REMOTE: function("RF_REMOTE_BR", "Rke", subs={1: sub(), 2: sub(), 3: sub()}),
        WARM_WHITE: function("LED_WW_CNT", "CCT", subs={1: sub("Val"), 2: sub("Val")}),
        GESTURE: function("GEST_BR", "Gest", visual="Gest"),
        AMPLIFIER: function(
            "MAMP_AMP", "MampAmp", subs={sub_id: sub("Val") for sub_id in range(1, 7)}
        ),
        TUNER: function(
            "MAMP_TUNER",
            "MampTuner",
            subs={sub_id: sub("Val") for sub_id in range(1, 7)},
        ),
    }
)


def on(
    sf_id: int, sub_sf_id: int, io_offset: int, data_type: str, io_count: int = 6
) -> ModuleLayout:
    return ModuleLayout(sf_id, sub_sf_id, io_offset, io_count, data_type, None, None)


DEVICE_MODULE = module(
    supported=[
        fn(DIAG, 1, (1, 1), (2, 1)),
        fn(CLOCK, 1, *((sub_id, 1) for sub_id in range(1, 10))),
        fn(THERMOSTAT, 2, *((sub_id, 2) for sub_id in range(1, 10))),
        fn(ROLLER, 4, (1, 4), (2, 4), (3, 4)),
        fn(SCREEN, 1, (1, 3), (2, 16)),
        fn(REMOTE, 0, (1, 4), (2, 4), (3, 1)),
        fn(WARM_WHITE, 6, (1, 6), (2, 6)),
        fn(GESTURE, 1),
        fn(AMPLIFIER, 1, *((sub_id, 1) for sub_id in range(1, 7))),
        fn(TUNER, 1, *((sub_id, 1) for sub_id in range(1, 7))),
    ],
    broadcasts={
        12: on(ROLLER, 0, 0, "u8"),
        2: on(ROLLER, 1, 0, "rolBin", 24),
        106: on(ROLLER, 3, 0, "rolBin", 24),
        107: on(ROLLER, 4, 0, "rolBin", 24),
        108: on(ROLLER, 2, 0, "u8"),
        109: on(ROLLER, 0, 16, "u8"),
        110: on(ROLLER, 1, 8, "rolBin", 24),
        76: on(GESTURE, 3, 5, "Gest"),
        11: on(SCREEN, 0, 0, "scNoInMask", 1),
        59: on(REMOTE, 0, 0, "Rke", 1),
        98: on(WARM_WHITE, 0, 0, "WW"),
        99: on(WARM_WHITE, 0, 3, "WW"),
        75: on(GESTURE, 0, 0, "Gest"),
        40: on(AMPLIFIER, 0, 0, "MampAmp"),
        210: on(THERMOSTAT, 0, 1, "bin"),
        39: on(TUNER, 2, 0, "RDS6_7_INFO"),
    },
)


def device(record: ConditionRecord) -> tuple[object, ...]:
    return resolve(record, DEVICE_MODULE, catalogue=DEVICES).states


def via_module(
    term: int | None,
    leaf: tuple[int, int, int],
    op: str,
    value: float,
    unit: str | None = None,
    *,
    byte: int,
    bit: int | None = None,
) -> Predicate:
    return Predicate(term, key(*leaf), op, value, unit, Via.MODULE, True, byte, bit)


def via_fixed(
    term: int | None,
    leaf: tuple[int, int, int],
    op: str,
    value: float,
    unit: str | None = None,
    *,
    byte: int,
    bit: int | None = None,
) -> Predicate:
    return Predicate(term, key(*leaf), op, value, unit, Via.FIXED, True, byte, bit)


def test_diagnostics_read_the_voltage_and_the_temperature() -> None:
    record = broadcast(
        79, term(1, 2, 0xFF, 120), term(2, 3, 0xFF, 125), term(0, 4, 0xFF, 1)
    )
    assert device(record) == (
        via_fixed(0, (DIAG, 1, 0), "less", 24.0, "V", byte=2),
        via_fixed(1, (DIAG, 2, 0), "greater", 25, CELSIUS, byte=3),
        Unresolved(2, NO_FIELD, 79, 4, None, Via.FIXED),
    )


def test_the_clock_reads_each_field_by_its_byte_and_mask() -> None:
    record = broadcast(
        16,
        term(0, 6, 0x80, 0x80),
        term(0, 6, 0x7F, 14),
        term(3, 2, 0xFF, 26),
        term(0, 6, 0x3F, 1),
        term(5, 6, 0x7F, 14),
    )
    assert device(record) == (
        via_fixed(0, (CLOCK, 7, 0), "equal", 1, byte=6),
        via_fixed(1, (CLOCK, 5, 0), "equal", 14, byte=6),
        via_fixed(2, (CLOCK, 1, 0), "notEqual", 26, byte=2),
        Unresolved(3, NO_FIELD, 16, 6, None, Via.FIXED),
        RawPredicate(4, (key(CLOCK, 5, 0),), "greaterEqual", 0x7F, 14, Via.FIXED, True),
    )


def test_a_thermostat_reads_its_temperatures_and_its_status_word() -> None:
    record = broadcast(
        202,
        term(1, 2, 0xFFFF, 1215),
        term(2, 4, 0xFFFF, 1180),
        term(0, 6, 0x3000, 0x2000),
        term(0, 6, 0x0200, 0x0200),
        term(0, 6, 0x00FF, 120),
        term(3, 6, 0x4000, 0x4000),
        term(0, 6, 0x0100, 0x0100),
        function=2,
    )
    assert device(record) == (
        via_fixed(0, (THERMOSTAT, 2, 1), "less", 21.5, CELSIUS, byte=2),
        via_fixed(1, (THERMOSTAT, 1, 1), "greater", 18.0, CELSIUS, byte=4),
        via_fixed(2, (THERMOSTAT, 4, 1), "equal", 2, byte=6),
        via_fixed(3, (THERMOSTAT, 5, 1), "equal", 1, byte=6),
        via_fixed(4, (THERMOSTAT, 3, 1), "equal", 2.0, byte=6),
        via_fixed(5, (THERMOSTAT, 6, 1), "notEqual", 1, byte=6),
        Unresolved(6, NO_FIELD, 202, 6, None, Via.FIXED),
    )


@pytest.mark.parametrize(
    ("spec", "sub_sf_id"),
    [
        (term(0, 6, 0x0200, 1), 5),
        (term(2, 6, 0x0200, 1), 5),
        (term(0, 6, 0x3000, 0x1001), 4),
        (term(1, 6, 0x00FF, 120), 3),
    ],
)
def test_a_field_term_a_conversion_would_change_keeps_its_comparison(
    spec: TermSpec, sub_sf_id: int
) -> None:
    assert device(broadcast(202, spec, function=2)) == (
        RawPredicate(
            0,
            (key(THERMOSTAT, sub_sf_id, 1),),
            OPERATOR_NAMES[spec.operator],
            spec.mask,
            spec.value,
            Via.FIXED,
            True,
        ),
    )


def test_the_thermostat_state_bits_are_one_bit_per_thermostat() -> None:
    assert device(broadcast(200, term(0, 2, 0x02, 0x02))) == (
        via_fixed(0, (THERMOSTAT, 0, 1), "equal", 1, byte=2, bit=1),
    )


def test_only_broadcast_type_200_carries_the_state_bits() -> None:
    record = broadcast(210, term(0, 6, 0x0200, 0x0200), function=2)
    assert device(record) == (via_module(0, (THERMOSTAT, 5, 1), "equal", 1, byte=6),)


def test_a_roller_position_is_a_byte_per_io() -> None:
    assert device(broadcast(12, term(2, 3, 0xFF, 50), function=1)) == (
        via_module(0, (ROLLER, 0, 1), "greater", 50, byte=3),
    )


def test_a_roller_movement_splits_into_two_bit_states() -> None:
    assert device(broadcast(2, term(0, 2, 0x0C, 0x08))) == (
        via_module(0, (ROLLER, 1, 1), "equal", 2, byte=2, bit=2),
    )
    assert device(broadcast(2, term(0, 2, 0x0300, 0x0100), function=2)) == (
        Predicate(0, key(ROLLER, 1, 4), "equal", 1, None, Via.MODULE, False, 3, 0),
    )
    assert device(broadcast(2, term(3, 2, 0x0F, 0x05), function=1)) == (
        via_module(0, (ROLLER, 1, 0), "notEqual", 1, byte=2, bit=0),
        via_module(0, (ROLLER, 1, 1), "notEqual", 1, byte=2, bit=2),
    )


@pytest.mark.parametrize(
    ("spec", "function", "op"),
    [(term(3, 2, 0x0C, 0x04), 0, "notEqual"), (term(0, 2, 0x0C, 0x04), 1, "equal")],
)
def test_a_roller_term_on_one_io_splits_under_either_combine(
    spec: TermSpec, function: int, op: str
) -> None:
    assert device(broadcast(2, spec, function=function)) == (
        via_module(0, (ROLLER, 1, 1), op, 1, byte=2, bit=2),
    )


@pytest.mark.parametrize(
    "spec", [term(2, 2, 0x03, 0), term(0, 2, 0x01, 1), term(3, 2, 0x03, 0x05)]
)
def test_a_roller_term_that_does_not_split_exactly_keeps_its_mask(
    spec: TermSpec,
) -> None:
    assert device(broadcast(2, spec)) == (
        RawPredicate(
            0,
            (key(ROLLER, 1, 0),),
            OPERATOR_NAMES[spec.operator],
            spec.mask,
            spec.value,
            Via.MODULE,
            True,
        ),
    )


def test_a_roller_lock_counts_four_ios_per_byte() -> None:
    assert device(broadcast(106, term(0, 7, 0xC0, 0x40))) == (
        Predicate(0, key(ROLLER, 3, 23), "equal", 1, None, Via.MODULE, False, 7, 6),
    )
    assert device(broadcast(106, term(0, 1, 0x0C, 0x04))) == (
        Unresolved(0, BIT_OUTSIDE, 106, 1, 2, Via.MODULE),
    )
    assert device(broadcast(107, term(0, 2, 0x03, 0x01))) == (
        Unresolved(None, NO_SUB_FUNCTION, 107, via=Via.MODULE),
    )


def test_the_screen_number_names_one_screen_leaf() -> None:
    record = broadcast(
        11, term(0, 2, 0xFF, 2), term(3, 2, 0xFF, 1), term(0, 4, 0x01, 1)
    )
    assert device(record) == (
        via_module(0, (SCREEN, 1, 2), "equal", 1, byte=2),
        via_module(1, (SCREEN, 1, 1), "equal", 0, byte=2),
        via_module(2, (SCREEN, 2, 0), "equal", 1, byte=4, bit=0),
    )
    for spec in (term(2, 2, 0xFF, 2), term(0, 2, 0x0F, 2)):
        assert device(broadcast(11, spec)) == (
            Unresolved(0, NO_SCREEN, 11, 2, None, Via.MODULE),
        )
    assert device(broadcast(11, term(0, 3, 0x01, 1))) == (
        Unresolved(0, BIT_OUTSIDE, 11, 3, 0, Via.MODULE),
    )


def test_a_remote_reads_its_buttons_and_its_number() -> None:
    record = broadcast(
        59, term(0, 2, 0x02, 0x02), term(0, 3, 0x01, 0x01), term(0, 4, 0xFF, 7)
    )
    assert device(record) == (
        via_module(0, (REMOTE, 1, 1), "equal", 1, byte=2, bit=1),
        via_module(1, (REMOTE, 2, 0), "equal", 1, byte=3, bit=0),
        via_module(2, (REMOTE, 3, 0), "equal", 7, byte=4),
    )
    assert device(broadcast(59, term(0, 5, 0x01, 1))) == (
        Unresolved(0, BIT_OUTSIDE, 59, 5, 0, Via.MODULE),
    )


def test_warm_white_pairs_power_and_coldness_from_the_layout_offset() -> None:
    record = broadcast(99, term(0, 3, 0xFF, 40), term(1, 6, 0xFF, 80))
    assert device(record) == (
        via_module(0, (WARM_WHITE, 2, 3), "equal", 40, byte=3),
        via_module(1, (WARM_WHITE, 1, 5), "less", 80, byte=6),
    )
    assert device(broadcast(98, term(0, 1, 0xFF, 1))) == (
        Unresolved(0, NO_FIELD, 98, 1, None, Via.MODULE),
    )


def test_a_gesture_is_the_code_in_byte_2() -> None:
    assert device(broadcast(75, term(0, 2, 0xFF, 4), term(0, 3, 0xFF, 1))) == (
        via_module(0, (GESTURE, 0, 0), "equal", 4, byte=2),
        Unresolved(1, NO_FIELD, 75, 3, None, Via.MODULE),
    )


def test_the_amplifier_and_the_tuner_read_one_field_per_byte() -> None:
    record = broadcast(
        40, term(0, 2, 0xFF, 3), term(2, 4, 0xFF, 110), term(0, 1, 0xFF, 1)
    )
    assert device(record) == (
        via_module(0, (AMPLIFIER, 1, 0), "equal", 3, byte=2),
        via_module(1, (AMPLIFIER, 3, 0), "greater", 10, byte=4),
        Unresolved(2, NO_FIELD, 40, 1, None, Via.MODULE),
    )
    record = broadcast(39, term(0, 4, 0xFF, 125), term(0, 2, 0xFF, 65))
    assert device(record) == (
        via_module(0, (TUNER, 3, 0), "equal", 100.0, byte=4),
        Unresolved(1, NO_FIELD, 39, 2, None, Via.MODULE),
    )


def test_the_device_sub_functions_come_from_the_catalogue() -> None:
    moved = make_catalogue(
        dict(DEVICES.special_functions),
        sub_functions={
            **SUB,
            "sub_function_warm_white": members("WwPower=1 WwColdness=7"),
        },
    )
    record = broadcast(99, term(0, 3, 0xFF, 40))
    assert resolve(record, DEVICE_MODULE, catalogue=moved).states == (
        Predicate(0, key(WARM_WHITE, 7, 3), "equal", 40, None, Via.MODULE, False, 3),
    )


@pytest.mark.parametrize(
    ("group", "name"), sorted(set(trigger_members())), ids=lambda part: str(part)
)
def test_the_resolver_names_check_covers_every_member_it_uses(
    group: str, name: str
) -> None:
    kept = {
        member: value
        for member, value in DEVICES.enums[group].items()
        if member != name
    }
    lacking = replace(DEVICES, enums={**DEVICES.enums, group: kept})
    with pytest.raises(CatalogueError, match=rf"{group}\.{name}$"):
        resolving(module_maps(), lacking)


def test_the_resolvers_check_every_device_member_they_name() -> None:
    expected = {
        *(
            ("sub_function_time", name)
            for name in members_of("Year Mon MDay WDay DayNight Hour Min")
        ),
        *(
            ("sub_function_thermostat", name)
            for name in members_of("MeansTemp SetTemp DiffTemp Mode OnOff Lock Colling")
        ),
        *(
            ("sub_function_amplifier", f"MAMP_AMP_{name}")
            for name in members_of("SRC VOL BASS MID TREBLE TEMPERATURE")
        ),
        *(
            ("sub_function_tuner", f"MAMP_TUNER_{name}")
            for name in members_of("FREQ PROG_NUM RSSI STEREO")
        ),
        *(
            ("sub_function_roller", name)
            for name in members_of("DrivePos DriveBin SlatPos LockBin")
        ),
        ("sub_function_screen", "Screen"),
        ("sub_function_screen", "BinInput"),
        *(("sub_function_remote", name) for name in members_of("Short Long RemoteNum")),
        *(
            ("sub_function_warm_white", name)
            for name in members_of("WwPower WwColdness")
        ),
    }
    assert expected <= set(trigger_members())


def members_of(text: str) -> list[str]:
    return text.split()


def moved(group: str, text: str) -> Catalogue:
    return make_catalogue(
        dict(DEVICES.special_functions), sub_functions={**SUB, group: members(text)}
    )


MOVED_ROLLER_MODULE = module(
    supported=[fn(ROLLER, 4, (1, 4), (2, 4), (3, 4))],
    broadcasts={
        12: on(ROLLER, 5, 0, "u8"),
        2: on(ROLLER, 6, 0, "rolBin"),
        108: on(ROLLER, 7, 0, "u8"),
        106: on(ROLLER, 8, 0, "rolBin", 24),
    },
)


def test_the_roller_reads_its_sub_functions_from_the_catalogue() -> None:
    catalogue = moved(
        "sub_function_roller", "DrivePos=5 DriveBin=6 SlatPos=7 LockBin=8"
    )

    def roller(record: ConditionRecord) -> tuple[object, ...]:
        return resolve(record, MOVED_ROLLER_MODULE, catalogue=catalogue).states

    assert roller(broadcast(12, term(2, 3, 0xFF, 50), function=1)) == (
        Predicate(0, key(ROLLER, 5, 1), "greater", 50, None, Via.MODULE, False, 3),
    )
    assert roller(broadcast(2, term(0, 2, 0x0C, 0x08))) == (
        Predicate(0, key(ROLLER, 6, 1), "equal", 2, None, Via.MODULE, False, 2, 2),
    )
    assert roller(broadcast(108, term(2, 3, 0xFF, 50), function=1)) == (
        Predicate(0, key(ROLLER, 7, 1), "greater", 50, None, Via.MODULE, False, 3),
    )
    assert roller(broadcast(106, term(0, 7, 0xC0, 0x40))) == (
        Predicate(0, key(ROLLER, 8, 23), "equal", 1, None, Via.MODULE, False, 7, 6),
    )


def test_a_slat_layout_resolves_to_its_slat_leaf() -> None:
    assert device(broadcast(108, term(2, 3, 0xFF, 50), function=1)) == (
        via_module(0, (ROLLER, 2, 1), "greater", 50, byte=3),
    )


def test_a_roller_layout_counts_from_its_io_offset() -> None:
    assert device(broadcast(109, term(0, 3, 0xFF, 5), function=1)) == (
        Predicate(0, key(ROLLER, 0, 17), "equal", 5, None, Via.MODULE, False, 3),
    )
    assert device(broadcast(110, term(0, 3, 0x03, 0x01))) == (
        Predicate(0, key(ROLLER, 1, 12), "equal", 1, None, Via.MODULE, False, 3, 0),
    )


def test_a_term_past_the_last_data_byte_is_outside_a_two_bit_or_one_bit_layout() -> (
    None
):
    assert device(broadcast(106, term(0, 7, 0x0300, 0x0100), function=2)) == (
        Unresolved(0, BIT_OUTSIDE, 106, 8, 0, Via.MODULE),
    )
    assert device(broadcast(11, term(0, 7, 0x0100, 0x0100), function=2)) == (
        Unresolved(0, BIT_OUTSIDE, 11, 8, 0, Via.MODULE),
    )


def test_the_screen_inputs_count_from_byte_4() -> None:
    assert device(broadcast(11, term(0, 5, 0x01, 1))) == (
        via_module(0, (SCREEN, 2, 8), "equal", 1, byte=5, bit=0),
    )
    assert device(broadcast(11, term(0, 7, 0x01, 1))) == (
        Predicate(0, key(SCREEN, 2, 24), "equal", 1, None, Via.MODULE, False, 7, 0),
    )


def test_a_screen_number_outside_its_mask_tests_no_single_screen() -> None:
    for spec, function in ((term(0, 2, 0xFF, 0x0102), 2), (term(0, 2, 0xFF, -1), 4)):
        assert device(broadcast(11, spec, function=function)) == (
            Unresolved(0, NO_SCREEN, 11, 2, None, Via.MODULE),
        )


def test_the_screen_and_the_remote_read_their_sub_functions_from_the_catalogue() -> (
    None
):
    screens = moved("sub_function_screen", "Screen=5 BinInput=6")
    record = broadcast(11, term(0, 2, 0xFF, 2), term(0, 4, 0x01, 1))
    assert resolve(record, DEVICE_MODULE, catalogue=screens).states == (
        Predicate(0, key(SCREEN, 5, 2), "equal", 1, None, Via.MODULE, False, 2),
        Predicate(1, key(SCREEN, 6, 0), "equal", 1, None, Via.MODULE, False, 4, 0),
    )
    remote = moved("sub_function_remote", "Short=5 Long=6 RemoteNum=7")
    record = broadcast(
        59, term(0, 2, 0x02, 0x02), term(0, 3, 0x01, 0x01), term(0, 4, 0xFF, 7)
    )
    assert resolve(record, DEVICE_MODULE, catalogue=remote).states == (
        Predicate(0, key(REMOTE, 5, 1), "equal", 1, None, Via.MODULE, False, 2, 1),
        Predicate(1, key(REMOTE, 6, 0), "equal", 1, None, Via.MODULE, False, 3, 0),
        Predicate(2, key(REMOTE, 7, 0), "equal", 7, None, Via.MODULE, False, 4),
    )


def test_warm_white_reads_its_power_sub_function_from_the_catalogue() -> None:
    catalogue = moved("sub_function_warm_white", "WwPower=5 WwColdness=6")
    record = broadcast(99, term(0, 2, 0xFF, 40))
    assert resolve(record, DEVICE_MODULE, catalogue=catalogue).states == (
        Predicate(0, key(WARM_WHITE, 5, 3), "equal", 40, None, Via.MODULE, False, 2),
    )


def test_warm_white_ends_at_the_last_data_byte() -> None:
    assert device(broadcast(98, term(0, 7, 0xFF, 5), term(0, 8, 0xFF, 5))) == (
        via_module(0, (WARM_WHITE, 2, 2), "equal", 5, byte=7),
        Unresolved(1, NO_FIELD, 98, 8, None, Via.MODULE),
    )
    assert device(broadcast(98, term(0, 2, 0xFF, 5))) == (
        via_module(0, (WARM_WHITE, 1, 0), "equal", 5, byte=2),
    )


def test_a_gesture_layout_keeps_its_sub_function_and_io_offset() -> None:
    assert device(broadcast(76, term(0, 2, 0xFF, 4))) == (
        Predicate(0, key(GESTURE, 3, 5), "equal", 4, None, Via.MODULE, False, 2),
    )


def test_the_clock_reads_every_field() -> None:
    record = broadcast(
        16,
        term(0, 3, 0xFF, 6),
        term(0, 4, 0xFF, 7),
        term(0, 5, 0xFF, 3),
        term(0, 7, 0xFF, 30),
    )
    assert device(record) == (
        via_fixed(0, (CLOCK, 2, 0), "equal", 6, byte=3),
        via_fixed(1, (CLOCK, 3, 0), "equal", 7, byte=4),
        via_fixed(2, (CLOCK, 4, 0), "equal", 3, byte=5),
        via_fixed(3, (CLOCK, 6, 0), "equal", 30, byte=7),
    )


def test_a_thermostat_cooling_flag_is_the_top_status_bit() -> None:
    assert device(broadcast(202, term(0, 6, 0x8000, 0x8000), function=2)) == (
        via_fixed(0, (THERMOSTAT, 7, 1), "equal", 1, byte=6),
    )


def test_a_signed_term_on_a_status_field_reads_its_bits() -> None:
    record = broadcast(202, term(0, 6, 0x8000, -32768), function=4)
    assert device(record) == (via_fixed(0, (THERMOSTAT, 7, 1), "equal", 1, byte=6),)


def test_a_signed_term_on_an_unsigned_value_reads_the_unsigned_bits() -> None:
    record = broadcast(202, term(0, 2, 0xFFFF, -1), function=4)
    assert device(record) == (
        via_fixed(0, (THERMOSTAT, 2, 1), "equal", 6453.5, CELSIUS, byte=2),
    )
    record = broadcast(202, term(2, 2, 0xFFFF, -1), function=4)
    assert device(record) == (
        RawPredicate(
            0, (key(THERMOSTAT, 2, 1),), "greater", 0xFFFF, -1, Via.FIXED, True
        ),
    )


def test_the_amplifier_and_the_tuner_read_every_byte() -> None:
    record = broadcast(
        40, term(0, 5, 0xFF, 105), term(0, 6, 0xFF, 95), term(0, 7, 0xFF, 120)
    )
    assert device(record) == (
        via_module(0, (AMPLIFIER, 4, 0), "equal", 5, byte=5),
        via_module(1, (AMPLIFIER, 5, 0), "equal", -5, byte=6),
        via_module(2, (AMPLIFIER, 6, 0), "equal", 20, byte=7),
    )
    record = broadcast(
        39, term(0, 5, 0xFF, 9), term(0, 6, 0xFF, 50), term(0, 7, 0xFF, 1)
    )
    assert device(record) == (
        via_module(0, (TUNER, 4, 0), "equal", 9, byte=5),
        via_module(1, (TUNER, 5, 0), "equal", 50, byte=6),
        via_module(2, (TUNER, 6, 0), "equal", 1, byte=7),
    )


def on_150(
    layout: ModuleLayout,
    *terms: TermSpec,
    function: int = 0,
    catalogue: Catalogue = DEVICES,
) -> tuple[object, ...]:
    """The states of ``terms`` on broadcast type 150, which the source module
    maps to ``layout``."""
    record = broadcast(150, *terms, function=function)
    return resolve(record, module(broadcasts={150: layout}), catalogue=catalogue).states


def on_map(
    term: int | None,
    leaf: tuple[int, int, int],
    op: str,
    value: float,
    byte: int,
    bit: int | None = None,
    unit: str | None = None,
) -> Predicate:
    """A state of type 150, whose leaf is outside the empty tree."""
    return Predicate(term, key(*leaf), op, value, unit, Via.MODULE, False, byte, bit)


def outside(reason: str, byte: int, bit: int | None = None) -> Unresolved:
    return Unresolved(0, reason, 150, byte, bit, Via.MODULE)


def layout_of(
    sf_id: int, sub_sf_id: int, io_offset: int, io_count: int, data_type: str
) -> ModuleLayout:
    return ModuleLayout(sf_id, sub_sf_id, io_offset, io_count, data_type, None, None)


U8_END_5 = layout_of(RGBW, 0, 2, 3, "u8")
WORD_END_3 = layout_of(TEMPERATURE, 0, 1, 2, "temperature")
PAIRS_END_7 = layout_of(ROLLER, 1, 2, 5, "rolBin")
WW_END_3 = layout_of(WARM_WHITE, 0, 1, 2, "WW")
IN_OUT_END_8 = layout_of(VIRTUAL, 0, 0, 8, "binInOut")


@pytest.mark.parametrize(
    ("layout", "spec", "function", "catalogue", "state"),
    [
        (
            U8_END_5,
            term(0, 4, 0xFF, 9),
            0,
            VALUES,
            on_map(0, (RGBW, 0, 4), "equal", 9, 4),
        ),
        (U8_END_5, term(0, 5, 0xFF, 9), 0, VALUES, outside(NO_VALUE, 5)),
        (
            WORD_END_3,
            term(0, 4, 0xFFFF, 1215),
            2,
            VALUES,
            on_map(0, (TEMPERATURE, 0, 2), "equal", 21.5, 4, unit=CELSIUS),
        ),
        (WORD_END_3, term(0, 6, 0xFFFF, 1215), 2, VALUES, outside(NO_VALUE, 6)),
        (
            PAIRS_END_7,
            term(0, 3, 0x03, 0x01),
            0,
            DEVICES,
            on_map(0, (ROLLER, 1, 6), "equal", 1, 3, 0),
        ),
        (PAIRS_END_7, term(0, 3, 0x0C, 0x04), 0, DEVICES, outside(BIT_OUTSIDE, 3, 2)),
        (
            PAIRS_END_7,
            term(2, 3, 0x03, 0x01),
            0,
            DEVICES,
            RawPredicate(0, (key(ROLLER, 1, 6),), "greater", 3, 1, Via.MODULE, False),
        ),
        (PAIRS_END_7, term(2, 3, 0x0F, 0x04), 0, DEVICES, outside(MASK_OUTSIDE, 3)),
        (
            WW_END_3,
            term(0, 5, 0xFF, 9),
            0,
            DEVICES,
            on_map(0, (WARM_WHITE, 2, 2), "equal", 9, 5),
        ),
        (WW_END_3, term(0, 6, 0xFF, 9), 0, DEVICES, outside(NO_VALUE, 6)),
        (
            IN_OUT_END_8,
            term(0, 2, 0x80, 0x80),
            0,
            BITS,
            on_map(0, (VIRTUAL, 1, 7), "equal", 1, 2, 7),
        ),
        (IN_OUT_END_8, term(0, 3, 0x01, 0x01), 0, BITS, outside(BIT_OUTSIDE, 3, 0)),
        (
            IN_OUT_END_8,
            term(0, 5, 0x80, 0x80),
            0,
            BITS,
            on_map(0, (VIRTUAL, 2, 7), "equal", 1, 5, 7),
        ),
        (IN_OUT_END_8, term(0, 6, 0x01, 0x01), 0, BITS, outside(BIT_OUTSIDE, 6, 0)),
        (
            layout_of(REMOTE, 0, 0, 1, "Rke"),
            term(0, 4, 0xFF, 7),
            0,
            DEVICES,
            on_map(0, (REMOTE, 3, 0), "equal", 7, 4),
        ),
        (
            layout_of(REMOTE, 0, 0, 0, "Rke"),
            term(0, 4, 0xFF, 7),
            0,
            DEVICES,
            outside(NO_VALUE, 4),
        ),
        (
            layout_of(GESTURE, 0, 0, 0, "Gest"),
            term(0, 2, 0xFF, 4),
            0,
            DEVICES,
            outside(NO_VALUE, 2),
        ),
        (
            layout_of(THERMOSTAT, 0, 1, 1, "mrt"),
            term(0, 6, 0x0200, 0x0200),
            2,
            DEVICES,
            on_map(0, (THERMOSTAT, 5, 1), "equal", 1, 6),
        ),
        (
            layout_of(THERMOSTAT, 0, 1, 0, "mrt"),
            term(0, 6, 0x0200, 0x0200),
            2,
            DEVICES,
            outside(NO_VALUE, 6),
        ),
    ],
)
def test_every_geometry_places_its_last_io_and_bounds_the_next(
    layout: ModuleLayout,
    spec: TermSpec,
    function: int,
    catalogue: Catalogue,
    state: object,
) -> None:
    assert on_150(layout, spec, function=function, catalogue=catalogue) == (state,)


@pytest.mark.parametrize(
    ("layout", "spec", "catalogue", "state"),
    [
        (
            layout_of(SCREEN, 0, 0, 1, "scNoInMask"),
            term(0, 2, 0xFF, 3),
            DEVICES,
            on_map(0, (SCREEN, 1, 3), "equal", 1, 2),
        ),
        (
            layout_of(SCREEN, 0, 0, 1, "scNoInMask"),
            term(0, 4, 0x08, 0x08),
            DEVICES,
            on_map(0, (SCREEN, 2, 3), "equal", 1, 4, 3),
        ),
        (
            layout_of(MASK, 0, 0, 1, "ScMaskInMask"),
            term(0, 3, 0x01, 0x01),
            BITS,
            on_map(0, (MASK, 2, 8), "equal", 1, 3, 0),
        ),
        (
            layout_of(MASK, 0, 0, 1, "ScMaskInMask"),
            term(0, 5, 0x04, 0x04),
            BITS,
            on_map(0, (MASK, 1, 2), "equal", 1, 5, 2),
        ),
        (
            layout_of(REMOTE, 0, 0, 1, "Rke"),
            term(0, 2, 0x04, 0x04),
            DEVICES,
            on_map(0, (REMOTE, 1, 2), "equal", 1, 2, 2),
        ),
        (
            layout_of(REMOTE, 0, 0, 1, "Rke"),
            term(0, 3, 0x04, 0x04),
            DEVICES,
            on_map(0, (REMOTE, 2, 2), "equal", 1, 3, 2),
        ),
    ],
)
def test_screen_screen_mask_and_remote_ios_pass_an_io_count_of_1(
    layout: ModuleLayout, spec: TermSpec, catalogue: Catalogue, state: object
) -> None:
    assert on_150(layout, spec, catalogue=catalogue) == (state,)


def test_a_link_on_an_in_out_layout_is_bounded_by_its_end() -> None:
    resolver = resolving(module_maps(module(broadcasts={150: IN_OUT_END_8})), BITS)
    record = broadcast(15, term(0, 2, 1, 1), links=bytes([0, 1]))
    table = LinkTable(entry(SOURCE, 150, 2, 7) + entry(SOURCE, 150, 3, 0))
    last, past = resolver.links(record, table)
    assert isinstance(last, LinkMember)
    assert last.state == on_map(None, (VIRTUAL, 1, 7), "equal", 1, 2, 7)
    assert isinstance(past, LinkMember)
    assert past.state == Unresolved(None, BIT_OUTSIDE, 150, 3, 0, Via.MODULE)


def test_the_remote_buttons_and_the_screen_count_from_the_layout_offset() -> None:
    remote = layout_of(REMOTE, 0, 2, 1, "Rke")
    record = (term(0, 2, 0x02, 0x02), term(0, 3, 0x01, 0x01), term(0, 4, 0xFF, 7))
    assert on_150(remote, *record) == (
        on_map(0, (REMOTE, 1, 3), "equal", 1, 2, 1),
        on_map(1, (REMOTE, 2, 2), "equal", 1, 3, 0),
        on_map(2, (REMOTE, 3, 2), "equal", 7, 4),
    )
    screen = layout_of(SCREEN, 0, 1, 1, "scNoInMask")
    assert on_150(screen, term(0, 2, 0xFF, 2), term(0, 4, 0x01, 0x01)) == (
        on_map(0, (SCREEN, 1, 3), "equal", 1, 2),
        on_map(1, (SCREEN, 2, 1), "equal", 1, 4, 0),
    )


CO2, OW, OW_OLD, MIC = 120, 121, 122, 123
UNITS = make_catalogue(
    {
        CO2: function("CO2", "ampio16", visual="CO2"),
        OW: function("IO_TYPE_OW", "temperature", visual="ow"),
        OW_OLD: function("IO_TYPE_OW_OLD", "temperature", visual="owOld"),
        MIC: function("HUMIDITY_PRESSURE_MIC", "ampio16", visual="HumidityPressureMic"),
        LIGHT: function(
            "LIGHT",
            "u16",
            visual="valueU16",
            subs={1: sub("blind"), 2: sub("temperatureRW")},
        ),
    }
)
UNIT_MODULE = module(
    broadcasts={
        160: mapped(CO2, "ampio16"),
        161: mapped(OW, "temperature"),
        162: mapped(OW_OLD, "temperature"),
        163: mapped(MIC, "ampio16"),
        164: mapped(LIGHT, "u16", sub_sf_id=1),
        165: mapped(LIGHT, "u16", sub_sf_id=2),
    }
)


@pytest.mark.parametrize(
    ("broadcast_type", "byte", "raw", "leaf", "value", "unit"),
    [
        (160, 2, 10450, (CO2, 0, 0), 45.0, "ppm"),
        (161, 2, 1215, (OW, 0, 0), 21.5, CELSIUS),
        (162, 2, 1215, (OW_OLD, 0, 0), 21.5, CELSIUS),
        (163, 2, 10450, (MIC, 0, 0), 45.0, "%"),
        (163, 4, 20132, (MIC, 0, 1), 1013.2, "hPa"),
        (163, 6, 10100, (MIC, 0, 2), 10.0, None),
        (164, 2, 640, (LIGHT, 1, 0), 640, None),
        (165, 2, 640, (LIGHT, 2, 0), 640, CELSIUS),
    ],
)
def test_a_leaf_visual_type_gives_its_unit_before_the_function_does(
    broadcast_type: int,
    byte: int,
    raw: int,
    leaf: tuple[int, int, int],
    value: float,
    unit: str | None,
) -> None:
    record = broadcast(broadcast_type, term(1, byte, 0xFFFF, raw), function=2)
    assert resolve(record, UNIT_MODULE, catalogue=UNITS).states == (
        Predicate(0, key(*leaf), "less", value, unit, Via.MODULE, False, byte),
    )


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_triggers_and_links_resolve_over_a_real_capture() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    devices = snapshot.device_list["devices"]
    resolver = resolving(build_module_maps(devices, catalogue), catalogue)
    objects = {item.leaf for item in snapshot.objects}
    via: Counter[Via] = Counter()
    unresolved: Counter[str] = Counter()
    in_tree = known = matched = 0
    for entry in devices:
        if entry["protocol"] >= 25:
            continue
        blob = base64.b64decode(entry.get("conditions") or "")
        table = LinkTable(base64.b64decode(entry.get("linkedConditions") or ""))
        for raw in split_container(blob).records:
            record = decode_record(raw)
            found = resolver.trigger(record)
            states: list[object] = []
            if isinstance(found, BroadcastTrigger):
                states += found.states
                indices = {state.term for state in found.states}
                whole_record = len(found.states) == 1 and found.states[0].term is None
                assert whole_record or indices >= set(range(len(record.terms)))
                known += found.known_source
            for member in resolver.links(record, table):
                if isinstance(member, LinkMember):
                    states.append(member.state)
            for state in states:
                if isinstance(state, Unresolved):
                    unresolved[state.reason] += 1
                    continue
                assert isinstance(state, Predicate | RawPredicate)
                via[state.via] += 1
                if state.in_tree:
                    in_tree += 1
                else:
                    unresolved[NOT_IN_TREE] += 1
                leaves = (state.leaf,) if isinstance(state, Predicate) else state.leaves
                matched += sum(leaf in objects for leaf in leaves)
    assert via[Via.MODULE] > 0
    assert in_tree > sum(unresolved.values())
    assert known > 0
    assert matched > 0
