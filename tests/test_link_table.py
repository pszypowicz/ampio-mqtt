"""Link entries from leaves, the soundness of a link table and its growth."""

from __future__ import annotations

import base64
from dataclasses import replace

import pytest
from logic_write_kit import (
    ALARM_INPUT_48,
    ALARM_ZONE_0,
    BLIND_FLAG_0,
    BLIND_USER,
    BUTTON_1,
    BUTTON_2,
    BUTTON_9,
    CATALOGUE,
    CLOCK_DAY_NIGHT,
    CLOCK_HOUR,
    COLOR_0,
    DIMMER_0,
    FLAG,
    FLAG_4,
    FLAG_5,
    FLAG_STATES,
    IN_OUT,
    IN_OUT_STATES,
    INPUT,
    JABLOTRON,
    LUX_STATES,
    MOTION,
    MOTION_BITS,
    MOTION_STATES,
    OUTPUT,
    OUTPUT_0,
    OUTPUT_3,
    PANEL,
    RELAY,
    RELAY_LINKS,
    RELAY_RULES,
    ROLLER_0,
    SENSOR,
    SENSOR_VALUE,
    ZONE_INPUT,
    snapshot,
)
from logic_write_kit import link_entry as stored

from ampio_mqtt.logic import BroadcastLayout, Catalogue
from ampio_mqtt.logic._catalogue import TableLayout
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkEntry,
    LinkTable,
    TermSpec,
    build_record,
    link_table_from_entries,
)
from ampio_mqtt.logic._leaves import leaf_key, parse_leaf_key
from ampio_mqtt.logic._link_table import CompileError, extend, link_entry, unsound
from ampio_mqtt.logic._modulemap import LeafTrees, build_module_maps
from ampio_mqtt.logic._triggers import LinkMember, Predicate, TriggerResolver

MAPS = build_module_maps(snapshot().device_list["devices"], CATALOGUE)
TREES = LeafTrees(CATALOGUE)
RESOLVER = TriggerResolver(MAPS, CATALOGUE, TREES)

UNKNOWN_MAC = 0xABCD  # no module of the installation has it

A = LinkEntry(stored(RELAY, FLAG_STATES, 2, 4))
B = LinkEntry(stored(PANEL, IN_OUT_STATES, 2, 0, negated=True))
C = LinkEntry(stored(RELAY, IN_OUT_STATES, 5, 0))
UNKNOWN = LinkEntry(stored(UNKNOWN_MAC, FLAG_STATES, 2, 0))


def _record(*, links: bytes | None = None) -> ConditionRecord:
    """A rule on button 1 with the given link indices."""
    return build_record(
        trigger=PANEL,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 2, 1, 1),),
        links=links,
        destination=0,
        action_function=0,
        action_data=bytes([1, 1]),
    )


def _entry(
    leaf: str, *, negated: bool = False, catalogue: Catalogue = CATALOGUE
) -> LinkEntry:
    maps = build_module_maps(snapshot().device_list["devices"], catalogue)
    return link_entry(leaf, negated, maps, LeafTrees(catalogue), catalogue)


def _read_back(entry: LinkEntry) -> LinkMember:
    (member,) = RESOLVER.links(_record(links=b"\x00"), LinkTable(entry.raw))
    assert isinstance(member, LinkMember)
    return member


def _with_layouts(sf_id: int, broadcasts: dict[int, BroadcastLayout]) -> Catalogue:
    """The catalogue with other broadcast layouts for one function."""
    functions = dict(CATALOGUE.special_functions)
    functions[sf_id] = replace(functions[sf_id], broadcasts=broadcasts)
    return replace(CATALOGUE, special_functions=functions)


# --- link_entry -------------------------------------------------------------


@pytest.mark.parametrize("negated", [False, True])
@pytest.mark.parametrize(
    ("leaf", "mac", "broadcast_type", "byte", "bit"),
    [
        (BUTTON_1, PANEL, IN_OUT_STATES, 2, 0),
        (BUTTON_9, PANEL, IN_OUT_STATES, 3, 0),
        (OUTPUT_0, RELAY, IN_OUT_STATES, 5, 0),
        (OUTPUT_3, RELAY, IN_OUT_STATES, 5, 3),
        (MOTION, SENSOR, MOTION_STATES, 4, 0),
        (FLAG_4, RELAY, FLAG_STATES, 2, 4),
        (BLIND_FLAG_0, BLIND_USER, FLAG_STATES, 2, 0),
    ],
)
def test_an_entry_reads_back_as_its_leaf(
    leaf: str, mac: int, broadcast_type: int, byte: int, bit: int, negated: bool
) -> None:
    entry = _entry(leaf, negated=negated)
    assert entry.raw == stored(mac, broadcast_type, byte, bit, negated=negated)
    member = _read_back(entry)
    assert member.negated is negated
    assert isinstance(member.state, Predicate)
    assert (member.state.leaf, member.state.in_tree) == (leaf, True)
    assert (member.state.op, member.state.value) == ("equal", 1)


def test_every_leaf_of_the_installation_reads_back_or_is_refused() -> None:
    linked, refused = set(), set()
    for module in MAPS.modules:
        assert module.user_mac is not None
        for leaf in TREES.tree(module, module.user_mac):
            try:
                entry = link_entry(leaf, False, MAPS, TREES, CATALOGUE)
            except CompileError:
                refused.add(leaf)
                continue
            linked.add(leaf)
            state = _read_back(entry).state
            assert isinstance(state, Predicate) and state.leaf == leaf
    on_off = {(IN_OUT, INPUT), (IN_OUT, OUTPUT), (FLAG, 0), (MOTION_BITS, 0)}
    for leaf in linked | refused:
        address = parse_leaf_key(leaf)
        kind = (address.sf_id, address.sub_sf_id)
        zone_input = kind == (JABLOTRON, ZONE_INPUT) and address.io < 48
        assert (leaf in linked) is (kind in on_off or zone_input), leaf


@pytest.mark.parametrize(
    "leaf",
    [
        SENSOR_VALUE,
        CLOCK_DAY_NIGHT,
        CLOCK_HOUR,
        COLOR_0,
        DIMMER_0,
        ROLLER_0,
        ALARM_ZONE_0,
        ALARM_INPUT_48,
    ],
)
def test_a_leaf_that_no_entry_can_name_is_refused(leaf: str) -> None:
    with pytest.raises(CompileError, match=f"^{leaf} cannot be linked") as caught:
        _entry(leaf)
    assert "flag" in str(caught.value)


@pytest.mark.parametrize(
    "leaf",
    [
        leaf_key(0, RELAY, IN_OUT, OUTPUT, 8),  # the relay has 8 outputs
        leaf_key(0, SENSOR, MOTION_BITS, 0, 1),  # in the layout, not in the tree
        leaf_key(5, RELAY, FLAG, 0, 4),  # another mac group
    ],
)
def test_a_leaf_outside_its_modules_tree_is_refused(leaf: str) -> None:
    with pytest.raises(CompileError, match="not in the source module's tree"):
        _entry(leaf)


def test_a_leaf_of_an_unknown_module_is_refused() -> None:
    with pytest.raises(CompileError, match="no module has the leaf's mac"):
        _entry(leaf_key(0, UNKNOWN_MAC, FLAG, 0, 0))


def test_a_leaf_of_a_module_without_a_map_gives_the_modules_refusal() -> None:
    devices = snapshot().device_list["devices"]
    (relay,) = (device for device in devices if device["macProd"] == RELAY)
    relay["protocol"] = 25
    maps = build_module_maps(devices, CATALOGUE)
    refusal = "the module map of protocol 25 and above is not supported"
    with pytest.raises(CompileError) as caught:
        link_entry(FLAG_4, False, maps, LeafTrees(CATALOGUE), CATALOGUE)
    assert str(caught.value) == (
        f"{FLAG_4} cannot be linked: the source module has no map: {refusal}"
    )


def test_an_io_past_the_byte_field_of_an_entry_is_refused() -> None:
    # Io 128 of a layout from byte 4 is in byte 20. The entry has 4 bits for the
    # byte, so the packed value reads as bit 1 of byte 4, which is io 1.
    devices = snapshot().device_list["devices"]
    (sensor,) = (device for device in devices if device["macProd"] == SENSOR)
    supported = base64.b64encode(bytes([MOTION_BITS, 129])).decode()
    sensor["supportedFunctions"] = supported
    maps, trees = build_module_maps(devices, CATALOGUE), LeafTrees(CATALOGUE)
    leaf = leaf_key(0, SENSOR, MOTION_BITS, 0, 128)
    assert leaf in trees.tree(maps.by_factory_mac[SENSOR], SENSOR)
    with pytest.raises(CompileError, match="no on/off broadcast"):
        link_entry(leaf, False, maps, trees, CATALOGUE)


def test_a_layout_with_an_io_offset_is_skipped_for_one_without() -> None:
    layouts = {
        MOTION_STATES: BroadcastLayout(0, 8, "bin", start_byte=4),
        MOTION_STATES - 1: BroadcastLayout(8, 8, "bin"),
    }
    entry = _entry(MOTION, catalogue=_with_layouts(MOTION_BITS, layouts))
    assert entry.raw == stored(SENSOR, MOTION_STATES, 4, 0)


def test_an_in_out_layout_with_an_io_offset_is_refused() -> None:
    layouts = {IN_OUT_STATES: BroadcastLayout(8, 24, "binInOut")}
    with pytest.raises(CompileError, match="cannot be linked"):
        _entry(BUTTON_9, catalogue=_with_layouts(IN_OUT, layouts))


def test_a_leaf_past_the_end_of_its_layout_is_refused() -> None:
    catalogue = _with_layouts(
        IN_OUT, {IN_OUT_STATES: BroadcastLayout(0, 8, "binInOut")}
    )
    assert _entry(BUTTON_2, catalogue=catalogue).bit == 1
    with pytest.raises(CompileError, match="cannot be linked"):
        _entry(BUTTON_9, catalogue=catalogue)


def test_the_fixed_set_goes_before_the_modules_map() -> None:
    table = {FLAG_STATES - 1: TableLayout(FLAG, 0, 0, 32, "bin")}
    catalogue = replace(CATALOGUE, broadcast_tables={9: table})
    devices = snapshot().device_list["devices"]
    (relay,) = (device for device in devices if device["macProd"] == RELAY)
    relay["brTab"] = base64.b64encode(bytes([9])).decode()
    maps = build_module_maps(devices, catalogue)
    assert FLAG_STATES - 1 in maps.by_factory_mac[RELAY].broadcasts
    entry = link_entry(FLAG_4, False, maps, LeafTrees(catalogue), catalogue)
    assert entry.broadcast_type == FLAG_STATES


def test_a_broadcast_that_the_fixed_set_gives_another_function_is_not_used() -> None:
    fixed = {
        **CATALOGUE.fixed_broadcasts,
        MOTION_STATES: TableLayout(FLAG, 0, 0, 32, "bin"),
    }
    with pytest.raises(CompileError, match="cannot be linked"):
        _entry(MOTION, catalogue=replace(CATALOGUE, fixed_broadcasts=fixed))


# --- unsound ----------------------------------------------------------------


def test_the_table_of_the_installation_is_sound() -> None:
    assert unsound(LinkTable(RELAY_LINKS), RELAY_RULES, RESOLVER) is None


def test_an_empty_table_is_sound_until_a_rule_names_an_entry() -> None:
    assert unsound(LinkTable(b""), (_record(),), RESOLVER) is None
    assert unsound(LinkTable(b""), (_record(links=b"\x00"),), RESOLVER) == (
        "a rule names link entry 0, and the table has 0"
    )


def test_unused_entries_that_name_leaves_keep_a_table_sound() -> None:
    table = LinkTable(A.raw + B.raw + A.raw)
    assert unsound(table, (_record(links=b"\x01"),), RESOLVER) is None


def test_a_dangling_index_makes_a_table_unsound() -> None:
    record = _record(links=bytes([1]))
    assert unsound(LinkTable(A.raw), (record,), RESOLVER) == (
        "a rule names link entry 1, and the table has 1"
    )


def test_a_dangling_index_is_found_in_any_place_of_any_rule() -> None:
    rules = (_record(), _record(links=b"\x00\x01"), _record(links=b"\x01\x00\x07"))
    assert unsound(LinkTable(A.raw + B.raw), rules, RESOLVER) == (
        "a rule names link entry 7, and the table has 2"
    )


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (UNKNOWN, "the leaf is not in the source module's tree"),
        (
            LinkEntry(stored(SENSOR, MOTION_STATES, 4, 1)),
            "the leaf is not in the source module's tree",
        ),
        (
            LinkEntry(stored(RELAY, 200, 2, 0)),
            "no layout for the broadcast type",
        ),
        (
            LinkEntry(stored(SENSOR, LUX_STATES, 2, 0)),
            "the link layout is not one bit per io",
        ),
        (
            LinkEntry(stored(SENSOR, MOTION_STATES, 2, 0)),
            "the bit is outside the layout's bytes",
        ),
        (
            LinkEntry(stored(PANEL, IN_OUT_STATES, 1, 0)),
            "the link names no bit of the data bytes",
        ),
    ],
)
@pytest.mark.parametrize("links", [None, b"\x01"])
def test_an_entry_that_names_no_leaf_makes_a_table_unsound(
    entry: LinkEntry, reason: str, links: bytes | None
) -> None:
    table = LinkTable(A.raw + entry.raw + B.raw)
    assert unsound(table, (_record(links=links),), RESOLVER) == (
        f"link entry 1 names no on/off leaf: {reason}"
    )


def test_an_unused_entry_that_names_no_leaf_makes_a_table_unsound() -> None:
    assert unsound(LinkTable(A.raw + UNKNOWN.raw), (), RESOLVER) is not None


@pytest.mark.parametrize("extra", [1, 5])
def test_a_table_that_is_not_whole_is_unsound(extra: int) -> None:
    table = LinkTable(A.raw + B.raw[:extra])
    assert unsound(table, (), RESOLVER) == (
        "the link table is not a whole number of entries"
    )


def test_a_table_of_more_than_256_entries_is_unsound() -> None:
    assert unsound(LinkTable(A.raw * 256), (), RESOLVER) is None
    assert unsound(LinkTable(A.raw * 257), (), RESOLVER) == (
        "the link table has 257 entries, and a rule can name the first 256"
    )


def test_a_table_that_is_not_base64_is_unsound() -> None:
    assert unsound(None, (), RESOLVER) == "the linkedConditions field is not base64"


# --- mixed_up ---------------------------------------------------------------


def _resolver(catalogue: Catalogue) -> TriggerResolver:
    maps = build_module_maps(snapshot().device_list["devices"], catalogue)
    return TriggerResolver(maps, catalogue, LeafTrees(catalogue))


def test_designer_adds_no_offset_of_a_one_bit_layout() -> None:
    motion = LinkEntry(stored(SENSOR, MOTION_STATES, 2, 0))
    layouts = {MOTION_STATES: BroadcastLayout(8, 8, "bin")}
    assert _resolver(_with_layouts(MOTION_BITS, layouts)).link_offset(motion) == 8
    assert RESOLVER.link_offset(motion) == 0
    # The halves of an in/out layout count from io 0 for the library too.
    layouts = {IN_OUT_STATES: BroadcastLayout(8, 24, "binInOut")}
    assert _resolver(_with_layouts(IN_OUT, layouts)).link_offset(B) == 0


# --- extend -----------------------------------------------------------------


def _numbered(count: int) -> tuple[LinkEntry, ...]:
    """``count`` different entries."""
    return tuple(
        LinkEntry(stored(number, FLAG_STATES, 2, 0)) for number in range(count)
    )


def test_extending_never_moves_an_entry() -> None:
    grown, indices = extend(LinkTable(A.raw + B.raw), (C, A))
    assert grown.raw == A.raw + B.raw + C.raw
    assert indices == bytes([2, 0])


def test_extending_keeps_a_repeated_entry_in_place() -> None:
    old = LinkTable(A.raw + A.raw + B.raw)
    grown, indices = extend(old, (B, A, C))
    assert grown.raw == old.raw + C.raw
    assert indices == bytes([2, 0, 3])


def test_a_new_entry_that_is_given_twice_is_added_once() -> None:
    grown, indices = extend(LinkTable(b""), (C, B, C))
    assert grown.raw == C.raw + B.raw
    assert indices == bytes([0, 1, 0])


def test_the_negation_of_an_entry_is_another_entry() -> None:
    plain = _entry(FLAG_5)
    negated = _entry(FLAG_5, negated=True)
    grown, indices = extend(LinkTable(plain.raw), (negated,))
    assert grown.raw == plain.raw + negated.raw
    assert indices == b"\x01"


def test_a_table_without_a_new_entry_keeps_its_bytes() -> None:
    old = LinkTable(A.raw + B.raw)
    assert extend(old, (B,)) == (old, b"\x01")
    assert extend(old, ()) == (old, b"")


def test_a_table_holds_256_entries() -> None:
    *old, last, past = _numbered(257)
    full, indices = extend(link_table_from_entries(old), (last,))
    assert full == link_table_from_entries((*old, last))
    assert indices == b"\xff"
    assert extend(full, (last, old[0])) == (full, b"\xff\x00")
    with pytest.raises(CompileError, match="257 entries"):
        extend(full, (past,))


def test_a_table_that_is_not_whole_is_not_extended() -> None:
    with pytest.raises(CompileError, match="not a whole number of entries"):
        extend(LinkTable(A.raw + b"\x00"), (A,))
