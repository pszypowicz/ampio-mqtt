"""The action layout engine, the decoder and the encoder, on a toy registry."""

from __future__ import annotations

import base64
import itertools
import os
import random
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import check_layout

from ampio_mqtt.logic import load_snapshot
from ampio_mqtt.logic._actions import (
    Action,
    ActionDecoder,
    ActionError,
    Group,
    _core,
    _devices,
    _gateways,
    _panels,
    encode_action,
    function_entry,
)
from ampio_mqtt.logic._actions._action import action_head
from ampio_mqtt.logic._actions._decode import REGISTRY, decode_data
from ampio_mqtt.logic._actions._layout import (
    Bits,
    Constant,
    Context,
    Data,
    Implied,
    Index,
    Layout,
    Leaf,
    Mask,
    Registry,
    Reserved,
    Scalar,
    Segment,
    fields_of,
    merged,
    read_layout,
    write_layout,
)
from ampio_mqtt.logic._catalogue import (
    ActionFallback,
    Catalogue,
    CatalogueError,
    FunctionEntry,
)
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    build_record,
    decode_record,
    split_container,
)
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._leaves import CAN_GROUP, leaf_key
from ampio_mqtt.logic._legacy import Device, Names
from ampio_mqtt.logic._modulemap import ModuleAction, ModuleMap, build_module_maps

_MINI = (Path(__file__).parent / "data" / "mini_bundle.js").read_bytes()
_MAC = 0x1234
_TOY_SF = 40
_NAMES = Names({"toy_sf": _TOY_SF}, {}, {}, {})
_CONTEXT = Context(_MAC, 9, 19, _NAMES)


def _key(sf: int, sub: int, io: int) -> str:
    return leaf_key(CAN_GROUP, _MAC, sf, sub, io)


# A reference to the segment protocol, so a segment kind that stops conforming
# fails type checking here.
def _segments() -> list[Segment]:
    return [
        Scalar("a"),
        Constant(1),
        Mask(None, 1),
        Index(None, 1),
        Leaf(None, 1, 0),
        Implied("p", 1),
        Data("d"),
        Reserved(1),
    ]


def test_every_segment_kind_has_a_width() -> None:
    assert [s.width for s in _segments()] == [1, 1, None, 1, 0, 0, None, 1]


# --- the segment kinds ---------------------------------------------------


def test_scalar_reads_and_writes_little_endian() -> None:
    scalar = Scalar("n", width=2)
    assert scalar.read(b"\x34\x12") == 0x1234
    assert scalar.write(0x1234) == b"\x34\x12"
    assert scalar.view(0x1234, _CONTEXT, {}).params == {"n": 0x1234}


def test_scalar_big_endian_and_signed() -> None:
    scalar = Scalar("n", width=2, big_endian=True, signed=True)
    assert scalar.read(b"\xff\xfe") == -2
    assert scalar.write(-2) == b"\xff\xfe"


def test_scalar_offset_and_divisor() -> None:
    scalar = Scalar("t", width=2, divisor=10, offset=-1000)
    assert scalar.read((1200).to_bytes(2, "little")) == 1200
    assert scalar.view(1200, _CONTEXT, {}).params == {"t": 20.0}


def test_scalar_divides_exactly() -> None:
    scalar = Scalar("t", width=2, divisor=10, offset=-1000)
    assert scalar.view(1205, _CONTEXT, {}).params == {"t": 20.5}


def test_scalar_without_divisor_adds_the_offset() -> None:
    assert Scalar("t", offset=3).view(4, _CONTEXT, {}).params == {"t": 7}


def test_scalar_opaque_names_itself() -> None:
    view = Scalar("pin", opaque=True).view(5, _CONTEXT, {})
    assert view.opaque == frozenset({"pin"})
    assert Scalar("pin").view(5, _CONTEXT, {}).opaque == frozenset()


def test_scalar_that_is_not_a_param_shows_nothing() -> None:
    view = Scalar("id", param=False).view(5, _CONTEXT, {})
    assert (view.params, view.targets, view.opaque) == ({}, (), frozenset())


@pytest.mark.parametrize("value", [256, -1])
def test_scalar_refuses_a_value_that_does_not_fit(value: int) -> None:
    with pytest.raises(ActionError, match="does not fit"):
        Scalar("n").write(value)


def test_scalar_refuses_a_value_that_is_not_an_integer() -> None:
    with pytest.raises(ActionError, match="needs an integer"):
        Scalar("n").write(b"x")


def test_constant_writes_the_byte_as_read() -> None:
    constant = Constant(7)
    assert constant.read(b"\x09") == 9
    assert constant.write(9) == b"\x09"
    assert constant.view(9, _CONTEXT, {}) == constant.view(7, _CONTEXT, {})
    assert constant.view(9, _CONTEXT, {}).targets == ()


@pytest.mark.parametrize("value", [-1, 256])
def test_constant_and_index_refuse_a_value_that_is_not_a_byte(value: int) -> None:
    with pytest.raises(ActionError, match=f"from 0 to 255, not {value}"):
        Constant(7).write(value)
    with pytest.raises(ActionError, match=f"from 0 to 255, not {value}"):
        Index(None, 1).write(value)


def test_mask_reads_its_bits_and_names_its_leaves() -> None:
    mask = Mask(None, 3, width=2)
    bits = mask.read(b"\x05\x01")
    assert bits == Bits(2, (0, 2, 8))
    assert mask.write(bits) == b"\x05\x01"
    assert mask.view(bits, _CONTEXT, {}).targets == (
        _key(9, 3, 0),
        _key(9, 3, 2),
        _key(9, 3, 8),
    )


def test_mask_io_offset_and_io_field() -> None:
    mask = Mask("toy_sf", 3, io_offset=1, io_field="screen", io_step=4)
    view = mask.view(Bits(1, (0, 1)), _CONTEXT, {"screen": 2})
    assert view.targets == (_key(_TOY_SF, 3, 9), _key(_TOY_SF, 3, 10))


def test_mask_names_a_sub_function_by_member() -> None:
    names = Names({}, {}, {}, {"toy_sub": {"x": 77}})
    context = Context(_MAC, 9, None, names)
    view = Mask(None, ("toy_sub", "x")).view(Bits(1, (1,)), context, {})
    assert view.targets == (_key(9, 77, 1),)


def test_mask_refuses_what_is_not_bits() -> None:
    with pytest.raises(ActionError, match="needs bits"):
        Mask(None, 1).write(3)
    with pytest.raises(ActionError, match="needs bits"):
        Mask(None, 1).view(3, _CONTEXT, {})


def test_bits_refuse_a_bit_past_the_width_and_a_negative_width() -> None:
    with pytest.raises(ActionError, match="do not fit"):
        Bits(1, (8,)).write()
    with pytest.raises(ActionError, match="do not fit"):
        Bits(-1, ()).write()
    assert Bits(0, ()).write() == b""
    assert Bits(2, (3, 3)).write() == b"\x08\x00"


def test_index_names_one_leaf() -> None:
    index = Index(None, 2, io_offset=1)
    assert index.read(b"\x03") == 3
    assert index.write(3) == b"\x03"
    assert index.view(3, _CONTEXT, {}).targets == (_key(9, 2, 4),)


def test_leaf_has_no_bytes_and_one_target() -> None:
    leaf = Leaf("toy_sf", 2, 5)
    assert leaf.read(b"") is None
    assert leaf.write(None) == b""
    assert leaf.view(None, _CONTEXT, {}).targets == (_key(_TOY_SF, 2, 5),)


def test_implied_is_a_param_without_bytes() -> None:
    implied = Implied("memory", 1)
    assert implied.name is None
    assert implied.read(b"") is None
    assert implied.write(None) == b""
    view = implied.view(None, _CONTEXT, {})
    assert (view.params, view.targets, view.opaque) == ({"memory": 1}, (), frozenset())


def test_a_layout_with_an_implied_param_reads_no_bytes_for_it() -> None:
    layout = _layout(Scalar("a"), Implied("memory", 1))
    assert read_layout(layout, b"\x05\x06") == ((5, None), b"\x06")
    assert fields_of(layout, (5, None)) == {"a": 5}
    assert write_layout(layout, (5, None), b"\x06") == b"\x05\x06"


def test_data_is_an_array_param() -> None:
    data = Data("blob")
    assert data.read(b"ab") == b"ab"
    assert data.write(b"ab") == b"ab"
    view = data.view(b"ab", _CONTEXT, {})
    assert view.arrays == {"blob": b"ab"}
    assert view.opaque == frozenset()
    assert Data("blob", opaque=True).view(b"", _CONTEXT, {}).opaque == {"blob"}
    with pytest.raises(ActionError, match="needs bytes"):
        data.write(1)


def test_reserved_keeps_its_bytes_and_shows_nothing() -> None:
    reserved = Reserved(2)
    assert reserved.read(b"\x01\x02") == b"\x01\x02"
    assert reserved.write(b"\x01\x02") == b"\x01\x02"
    assert reserved.view(b"\x01\x02", _CONTEXT, {}).arrays == {}
    with pytest.raises(ActionError, match="needs bytes"):
        reserved.write(0)


def test_a_group_target_is_a_number() -> None:
    assert Group(3).number == 3


# --- read_layout and write_layout ----------------------------------------


def _layout(*segments: Segment) -> Layout:
    return Layout("t/0", "toy", tuple(segments), function=0)


def test_read_layout_reports_too_short_data_as_none() -> None:
    layout = _layout(Scalar("a"), Scalar("b", width=2))
    assert read_layout(layout, b"\x01\x02") is None
    assert read_layout(layout, b"") is None


def test_read_layout_keeps_the_surplus() -> None:
    layout = _layout(Scalar("a"), Scalar("b"))
    assert read_layout(layout, b"\x01\x02\x03\x04") == ((1, 2), b"\x03\x04")


def test_read_layout_sizes_the_rest_segment_from_the_fixed_widths_after_it() -> None:
    layout = _layout(Scalar("a"), Data("d"), Scalar("z", width=2))
    assert read_layout(layout, b"\x01xyz\x05\x00") == ((1, b"xyz", 5), b"")
    assert read_layout(layout, b"\x01\x05\x00") == ((1, b"", 5), b"")
    assert read_layout(layout, b"\x01\x05") is None


def test_read_layout_sizes_a_data_run_from_an_earlier_field() -> None:
    layout = _layout(Scalar("n"), Data("d", width="n"))
    assert read_layout(layout, b"\x02abc") == ((2, b"ab"), b"c")
    assert read_layout(layout, b"\x05abc") is None


def test_read_layout_of_a_leaf_only_layout_reads_no_bytes() -> None:
    layout = _layout(Leaf(None, 1, 0))
    assert read_layout(layout, b"") == ((None,), b"")


def test_fields_of_keeps_named_integers_only() -> None:
    layout = _layout(Scalar("a"), Data("d"), Constant(1), Scalar("b", width=2))
    assert fields_of(layout, (4, b"x", 1, 9)) == {"a": 4, "b": 9}


def test_write_layout_appends_the_extra_tail() -> None:
    layout = _layout(Scalar("a"), Data("d"))
    assert write_layout(layout, (1, b"xy"), b"z") == b"\x01xyz"
    with pytest.raises(ActionError, match="needs 2 values"):
        write_layout(layout, (1,), b"")


def test_merged_unions_the_parts() -> None:
    def pick(func: int, data: bytes, context: Context) -> Layout | str:
        return "x"

    one = Registry({"a": pick}, (("special_function", "m"),), frozenset({"s"}))
    two = Registry({"b": pick}, (("special_function", "n"),))
    both = merged(one, two)
    assert sorted(both.selectors) == ["a", "b"]
    assert both.catalogue_members() == [
        ("action_type", "a"),
        ("action_type", "b"),
        ("action_type", "s"),
        ("special_function", "m"),
        ("special_function", "n"),
    ]
    assert merged().selectors == {}


# --- a toy registry -------------------------------------------------------

_TOY = Layout(
    "toy/0",
    "toy",
    (
        Constant(7),
        Scalar("fn", param=False),
        Scalar("sub", param=False),
        Mask(None, 3),
    ),
    function="fn",
    sub_function="sub",
    proven=True,
)
_TOY_REST = Layout(
    "toy/rest",
    "toy",
    (Scalar("n"), Data("blob", width="n"), Reserved(1), Leaf("toy_sf", 4, 0)),
    function=2,
)
_TOY_EVENT = Layout("event/any", "event", (Scalar("event"),), function=0)
_TOY_ORDERED = Layout("toy/ordered", "toy", (Mask(None, 3, width=2),), function=0)
_TOY_GROWING = Layout(
    "toy/growing", "toy", (Scalar("n"), Data("d", width="n")), function=4
)
_TOY_REST_EXTRA = Layout("toy/restextra", "toy", (Data("d"),), function=0)
_TOY_MID = Layout(
    "toy/mid",
    "toy",
    (Scalar("a"), Constant(3), Data("d"), Scalar("z", width=2)),
    function=6,
)
_TOY_IO_FIELD = Layout(
    "toy/iofield",
    "toy",
    (Scalar("screen"), Mask("toy_sf", 3, width=1, io_field="screen", io_step=4)),
    function=7,
)


def _toy(func: int, data: bytes, context: Context) -> Layout | str:
    if func == 0 and data[:1] != b"\x07":
        return "toy needs its marker byte"
    if func == 6 and data[1:2] != b"\x03":
        return "toy needs its second marker byte"
    return {
        0: _TOY,
        1: "toy reason",
        2: _TOY_REST,
        3: _TOY_ORDERED,
        4: _TOY_GROWING,
        5: _TOY_EVENT,
        6: _TOY_MID,
        7: _TOY_IO_FIELD,
    }.get(func, "toy has no such func")


def _event(func: int, data: bytes, context: Context) -> Layout | str:
    return _TOY_EVENT if func == 0 else "event has no such func"


def _blind(func: int, data: bytes, context: Context) -> Layout | str:
    return _TOY


_TOY_REGISTRY = Registry(
    {"toy": _toy, "event": _event},
    (("special_function", "toy_sf"),),
    frozenset({"event"}),
)
# A selector that skips the marker check, so a constant can differ from its byte.
_BLIND_REGISTRY = Registry(
    {"toy": _blind}, _TOY_REGISTRY.members, _TOY_REGISTRY.semantic
)


def _catalogue() -> Catalogue:
    base = extract_catalogue(_MINI)
    enums = {name: dict(members) for name, members in base.enums.items()}
    enums["action_type"] = {"toy": 5, "other": 6, "event": 7}
    enums["special_function"] = {"toy_sf": _TOY_SF}
    return replace(
        base,
        enums=enums,
        action_fallback={
            32: ActionFallback(40, "toy"),
            64: ActionFallback(41, "other"),
            96: ActionFallback(43, "event"),
        },
        functions={
            "5_2": FunctionEntry(5, 2, (2, 0), "Toy", ("a", "b", "c")),
            "5_4": FunctionEntry(5, 4, (9, 8, 1), "Four", ("p", "q")),
        },
        function_labels={"toy": {2: "LabelTwo", 4: "LabelFour"}},
    )


_DEVICE = Device(1, 22, 0, 0)


def _holder(
    user_mac: int | None = _MAC,
    actions: dict[int, ModuleAction] | None = None,
    device: Device | None = _DEVICE,
) -> ModuleMap:
    return ModuleMap(1, user_mac, None, actions=actions or {}, device=device, index=0)


def _record(destination: int, func: int, data: bytes) -> ConditionRecord:
    return build_record(
        trigger=0x100,
        broadcast_type=1,
        function=0,
        destination=destination,
        action_function=func,
        action_data=data,
    )


def _decoder() -> ActionDecoder:
    return ActionDecoder(_catalogue(), _TOY_REGISTRY)


# --- decode_data ----------------------------------------------------------


def test_decode_data_without_a_selector_is_undecoded() -> None:
    action = decode_data("nope", 32, 0, b"\x01", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is None
    assert action.reason == "no parser for the action type nope"
    assert (action.type, action.extra) == ("nope", b"\x01")


def test_decode_data_gives_the_selectors_own_reason() -> None:
    action = decode_data("toy", 32, 1, b"\x01", _CONTEXT, _TOY_REGISTRY)
    assert (action.layout, action.reason) == (None, "toy reason")
    assert action.extra == b"\x01"


def test_decode_data_too_short() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is None
    assert action.reason == "data too short for the toy/0 layout"
    assert action.extra == b"\x07\x02"


def test_decode_data_decodes() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is _TOY
    assert action.values == (7, 2, 11, Bits(1, (0, 2)))
    assert action.extra == b""
    assert action.reason is None
    assert action.targets == (_key(9, 3, 0), _key(9, 3, 2))
    assert (action.function_id, action.sub_function_id) == (2, 11)


# --- ActionDecoder --------------------------------------------------------


def test_the_action_map_wins_over_the_fallback() -> None:
    holder = _holder(actions={32: ModuleAction(1, 42, "toy")})
    action = _decoder().decode(_record(32, 0, b"\x07\x02\x0b\x01"), holder)
    assert action.context is not None
    assert action.context.sf_id == 42
    assert action.targets == (_key(42, 3, 0),)


def test_the_fallback_decodes_when_the_map_has_no_entry() -> None:
    action = _decoder().decode(_record(32, 0, b"\x07\x02\x0b\x01"), _holder())
    assert action.context == Context(_MAC, 40, 22, _decoder()._names)
    assert action.targets == (_key(40, 3, 0),)


def test_a_destination_no_type_names_is_undecoded() -> None:
    action = _decoder().decode(_record(16, 0, b"\x01"), _holder())
    assert action.layout is None
    assert action.type is None
    assert action.reason == "no action type for destination 16"
    assert action.extra == b"\x01"


def test_a_holder_without_a_user_mac_is_undecoded() -> None:
    action = _decoder().decode(_record(32, 0, b"\x01"), _holder(user_mac=None))
    assert action.layout is None
    assert action.type == "toy"
    assert action.reason == "the holder has no user mac"


def test_a_type_without_a_selector_is_undecoded_with_that_reason() -> None:
    action = _decoder().decode(_record(64, 0, b"\x01"), _holder())
    assert action.reason == "no parser for the action type other"


def test_a_holder_without_a_device_row_gives_no_type() -> None:
    action = _decoder().decode(
        _record(32, 0, b"\x07\x02\x0b\x01"), _holder(device=None)
    )
    assert action.context is not None
    assert action.context.typ is None


@pytest.mark.parametrize(("sub", "name"), [(0, "b"), (2, "a")])
def test_names_from_the_label_table_and_the_number_list(sub: int, name: str) -> None:
    # sub 0 is the direct index of "a", so only the number list gives "b"
    data = bytes([7, 2, sub, 1])
    action = _decoder().decode(_record(32, 0, data), _holder())
    assert (action.function, action.sub_function) == ("LabelTwo", name)


def test_a_sub_name_by_direct_index_when_the_number_list_misses() -> None:
    action = _decoder().decode(_record(32, 0, b"\x07\x02\x01\x01"), _holder())
    assert action.sub_function == "b"


def test_a_sub_name_misses_when_neither_route_names_it() -> None:
    action = _decoder().decode(_record(32, 0, b"\x07\x02\x09\x01"), _holder())
    assert (action.function, action.sub_function) == ("LabelTwo", None)


def test_a_function_without_an_entry_has_no_sub_name_and_no_label() -> None:
    action = _decoder().decode(_record(32, 0, b"\x07\x03\x00\x01"), _holder())
    assert (action.function, action.sub_function) == (None, None)


def test_a_number_list_hit_past_the_names_falls_to_the_direct_index() -> None:
    # sub 1 sits at list position 2 of entry 5_4, past its two names
    action = _decoder().decode(_record(32, 0, b"\x07\x04\x01\x01"), _holder())
    assert (action.function, action.sub_function) == ("LabelFour", "q")


def test_an_unlabeled_function_without_a_sub_function_id_has_no_names() -> None:
    action = _decoder().decode(_record(32, 3, b"\x01\x00"), _holder())
    assert (action.function_id, action.sub_function_id) == (0, None)
    assert (action.function, action.sub_function) == (None, None)


def test_the_function_entry_is_keyed_by_the_type_value_and_the_function_id() -> None:
    catalogue = _catalogue()
    named = _decoder().decode(_record(32, 0, b"\x07\x02\x00\x01"), _holder())
    assert (named.type, named.function_id) == ("toy", 2)
    assert function_entry(catalogue, named) is catalogue.functions["5_2"]
    missing = _decoder().decode(_record(32, 0, b"\x07\x03\x00\x01"), _holder())
    assert function_entry(catalogue, missing) is None


def test_an_undecoded_action_has_no_function_entry() -> None:
    undecoded = _decoder().decode(_record(16, 0, b"\x01"), _holder())
    assert function_entry(_catalogue(), undecoded) is None


def test_a_catalogue_without_the_action_type_is_refused() -> None:
    base = _catalogue()
    enums = {**base.enums, "action_type": {"other": 6}}
    with pytest.raises(CatalogueError, match=r"action_type\.toy"):
        ActionDecoder(replace(base, enums=enums), _TOY_REGISTRY)


def test_a_catalogue_without_the_special_function_member_is_refused() -> None:
    base = _catalogue()
    enums = {**base.enums, "special_function": {}}
    with pytest.raises(CatalogueError, match=r"special_function\.toy_sf"):
        ActionDecoder(replace(base, enums=enums), _TOY_REGISTRY)


# --- the head and the encoder --------------------------------------------


@pytest.mark.parametrize(
    ("destination", "func", "head"),
    [
        (0x00, 0, b"\x00"),
        (0xE0, 15, b"\xef"),
        (32, 3, b"\x23"),
        (256, 0, b"\xf0\x00"),
        (511, 5, b"\xf5\xff"),
    ],
)
def test_action_head(destination: int, func: int, head: bytes) -> None:
    assert action_head(destination, func) == head


@pytest.mark.parametrize(
    ("destination", "func"),
    [(0xF0, 0), (0x08, 0), (512, 0), (-16, 0), (32, 16), (32, -1)],
)
def test_action_head_refuses(destination: int, func: int) -> None:
    with pytest.raises(ActionError, match="no action head"):
        action_head(destination, func)


def test_encode_round_trips_an_undecoded_action() -> None:
    record = _record(16, 4, b"\x01\x02")
    action = _decoder().decode(record, _holder())
    assert (
        encode_action(action, _TOY_REGISTRY) == record.action_head + record.action_data
    )


def test_encode_round_trips_a_decoded_action() -> None:
    record = _record(32, 0, b"\x07\x02\x0b\x05zz")
    action = _decoder().decode(record, _holder())
    assert action.layout is _TOY
    assert (
        encode_action(action, _TOY_REGISTRY) == record.action_head + record.action_data
    )


def test_a_constant_that_differs_from_its_byte_still_round_trips() -> None:
    data = b"\x09\x02\x0b\x05zz"
    action = decode_data("toy", 32, 0, data, _CONTEXT, _BLIND_REGISTRY)
    assert action.layout is _TOY
    assert action.values[0] == 9
    assert encode_action(action, _BLIND_REGISTRY) == b"\x20" + data


def test_encode_refuses_a_value_that_does_not_fit() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    bad = replace(action, values=(7, 300, 11, Bits(1, (0,))))
    with pytest.raises(ActionError, match="does not fit"):
        encode_action(bad, _TOY_REGISTRY)


def test_encode_refuses_a_wrong_value_count() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    with pytest.raises(ActionError, match="needs 4 values"):
        encode_action(replace(action, values=(7,)), _TOY_REGISTRY)


def test_encode_refuses_a_decoded_action_without_its_context() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    with pytest.raises(ActionError, match="dispatch type and context"):
        encode_action(replace(action, context=None), _TOY_REGISTRY)
    with pytest.raises(ActionError, match="dispatch type and context"):
        encode_action(replace(action, dispatch_type=None), _TOY_REGISTRY)


def test_encode_refuses_bits_out_of_order() -> None:
    action = decode_data("toy", 32, 3, b"\x05\x00", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is _TOY_ORDERED
    bad = replace(action, values=(Bits(2, (2, 0)),))
    with pytest.raises(ActionError, match="do not read back"):
        encode_action(bad, _TOY_REGISTRY)


def test_encode_refuses_a_field_sized_width_that_disagrees_with_its_field() -> None:
    action = decode_data("toy", 32, 4, b"\x02ab", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is _TOY_GROWING
    bad = replace(action, values=(1, b"ab"))
    with pytest.raises(ActionError, match="do not read back"):
        encode_action(bad, _TOY_REGISTRY)


def test_encode_refuses_extra_bytes_after_a_rest_segment() -> None:
    def rest(func: int, data: bytes, context: Context) -> Layout | str:
        return _TOY_REST_EXTRA

    registry = Registry({"toy": rest})
    action = decode_data("toy", 32, 0, b"ab", _CONTEXT, registry)
    bad = replace(action, extra=b"zz")
    with pytest.raises(ActionError, match="do not read back"):
        encode_action(bad, registry)


def test_the_default_registry_is_the_module_registry() -> None:
    action = decode_data("toy", 32, 0, b"\x01", _CONTEXT)
    assert action.reason == "no parser for the action type toy"
    assert encode_action(action) == b"\x20\x01"


# --- Action views ---------------------------------------------------------


def test_type_is_the_layout_type_or_the_dispatch_type() -> None:
    decoded = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    assert decoded.type == "toy"
    undecoded = decode_data("toy", 32, 1, b"", _CONTEXT, _TOY_REGISTRY)
    assert undecoded.type == "toy"
    reshaped = decode_data("toy", 32, 5, b"\x01", _CONTEXT, _TOY_REGISTRY)
    assert reshaped.type == "event"


def test_an_undecoded_action_shows_nothing_and_is_opaque_data() -> None:
    action = decode_data("toy", 32, 1, b"\x01", _CONTEXT, _TOY_REGISTRY)
    assert action.opaque == frozenset({"data"})
    assert action.targets == ()
    assert action.params == {}
    assert action.arrays == {}
    assert action.fields == {}
    assert action.function_id is None
    assert action.sub_function_id is None
    assert action.secret is False
    assert action.unverified is True


def test_a_decoded_action_shows_params_arrays_and_opaque_names() -> None:
    layout = Layout(
        "toy/views",
        "toy",
        (Scalar("pin", opaque=True), Data("blob", opaque=True), Scalar("n")),
        function=0,
        secret=True,
    )

    def pick(func: int, data: bytes, context: Context) -> Layout | str:
        return layout

    registry = Registry({"toy": pick})
    action = decode_data("toy", 32, 0, b"\x04\x01", _CONTEXT, registry)
    assert action.layout is layout
    assert action.params == {"pin": 4, "n": 1}
    assert action.arrays == {"blob": b""}
    assert action.opaque == frozenset({"pin", "blob"})
    assert action.secret is True
    assert action.unverified is True


def test_proven_layouts_are_verified() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    assert action.unverified is False


def test_event_is_the_event_number_of_an_event_layout() -> None:
    def pick(func: int, data: bytes, context: Context) -> Layout | str:
        return _TOY_EVENT

    registry = Registry({"event": pick})
    action = decode_data("event", 32, 0, b"\x09", _CONTEXT, registry)
    assert action.event == 9
    assert action.targets == ()


def test_event_is_none_for_an_undecoded_event_action() -> None:
    empty = decode_data("event", 32, 0, b"", _CONTEXT, _TOY_REGISTRY)
    assert empty.reason == "data too short for the event/any layout"
    assert (empty.type, empty.event) == ("event", None)
    action = _decoder().decode(_record(96, 0, b"\x01"), _holder(user_mac=None))
    assert (action.type, action.event) == ("event", None)
    assert action.reason == "the holder has no user mac"


def test_event_is_none_for_a_decoded_action_of_another_type() -> None:
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", _CONTEXT, _TOY_REGISTRY)
    assert action.layout is not None
    assert action.event is None


def test_views_of_an_action_without_a_context_are_empty() -> None:
    action = Action(32, 0, "toy", None, _TOY, (7, 2, 11, Bits(1, (0,))))
    assert action.targets == ()


def test_an_action_hashes_and_its_repr_names_no_catalogue_member() -> None:
    names = Names(
        {"toy_sf": _TOY_SF},
        {"toy_table": 3},
        {"toy_action": 4},
        {"toy_sub_enum": {"toy_sub_member": 5}},
    )
    context = Context(_MAC, 9, 19, names)
    action = decode_data("toy", 32, 0, b"\x07\x02\x0b\x05", context, _TOY_REGISTRY)
    assert action.layout is _TOY
    assert hash(action) == hash(replace(action))
    members = [
        *names.special_function,
        *names.broadcast_table,
        *names.action_id,
        *names.sub_functions,
        *(member for enum in names.sub_functions.values() for member in enum),
    ]
    shown = repr(action)
    assert [member for member in members if member in shown] == []


# --- the round-trip sweep -------------------------------------------------


_LENGTHS = [*range(41), 63, 64, 127, 128, 254, 255, 256, 260]


def _sweep_names(registry: Registry) -> Names:
    members = [m for e, m in registry.catalogue_members() if e == "special_function"]
    return Names({m: 1000 + i for i, m in enumerate(members)}, {}, {}, {})


def _sweep(
    registry: Registry, kind: str, lengths: list[int], prefixes: tuple[bytes, ...] = ()
) -> None:
    """Round-trip random data. The first samples of each case start with the
    given prefixes, for selectors that test marker bytes."""
    names = _sweep_names(registry)
    contexts = sorted(
        itertools.product([0, *names.special_function.values()], [None, 4, 19, 22, 23]),
        key=lambda pair: (pair[0], pair[1] is not None, pair[1] or 0),
    )
    for func, length in itertools.product(range(16), lengths):
        rng = random.Random(f"{kind}/{func}/{length}")
        for sample in range(8):
            data = rng.randbytes(length)
            if sample < len(prefixes):
                data = (prefixes[sample] + data)[:length]
            sf_id, typ = rng.choice(contexts)
            context = Context(_MAC, sf_id, typ, names)
            action = decode_data(kind, 32, func, data, context, registry)
            assert encode_action(action, registry) == bytes([32 | func]) + data
            if action.layout is not None:
                check_layout(action, registry)
                values = zip(action.layout.segments, action.values, strict=True)
                for segment, value in values:
                    if isinstance(segment, Constant):
                        assert value == segment.value, action.layout.key
                # A view that raises fails the sweep.
                assert isinstance(action.targets, tuple)
                assert isinstance(action.params, dict)
                assert isinstance(action.arrays, dict)
                assert isinstance(action.opaque, frozenset)


def test_the_sweep_holds_for_the_toy_registry() -> None:
    lengths = [0, 1, 2, 3, 4, 5, 6, 63, 260]
    _sweep(_TOY_REGISTRY, "toy", lengths, (b"\x07\x03", b"\x01\x03"))
    _sweep(_TOY_REGISTRY, "event", lengths)


def test_a_selector_that_skips_its_marker_fails_the_sweep() -> None:
    with pytest.raises(AssertionError):
        _sweep(_BLIND_REGISTRY, "toy", [0, 1, 4, 63])


# Selector bytes that random data rarely starts with, by dispatch type, so the
# sweep reaches every variant that the first data bytes pick.
_VARIANT_BYTES = tuple(bytes([n]) for n in range(6))
_PREFIXES = {
    **{kind: _VARIANT_BYTES for kind in ("u8", "i16", "WW", "rol", "dali")},
    "LcdSetScNoAndMultizone": (
        b"\x01",
        *(bytes([0, code]) for code in (0, 1, 2, 10, 11, 12)),
    ),
    "modbusCmd": (b"\x00\x00", b"\x00\x01", b"\x01\x00", b"\x01\x01"),
    # Short length bytes, so the frame or payload fits the data.
    **{kind: (b"\x00", b"\x01", b"\x02", b"\x05") for kind in ("Rs232IntSys", "ZWave")},
    # The sweep reads eight prefixes at most, so Satel gets one layout of each
    # shape: a PIN digit, two func 0 zones, and each func 1 pair group.
    "Satel": (
        b"\x05",
        b"\x0b",
        b"\x11",
        b"\x01\x80",
        b"\x00\xa3",
        b"\x01\xa0",
        b"\x01\x88",
        b"\x01\x91",
    ),
    "Jablotron": tuple(bytes([code]) for code in (7, 11, 12, 13, 14)),
    "MampAmp": tuple(bytes([0, code]) for code in range(6)),
    "MampTuner": tuple(bytes([0, code]) for code in range(5)),
    "MP3": tuple(bytes([code]) for code in (1, 2, 3, 22)),
}


@pytest.mark.parametrize("kind", sorted(REGISTRY.selectors))
def test_the_registered_selectors_round_trip(kind: str) -> None:
    _sweep(REGISTRY, kind, _LENGTHS, _PREFIXES.get(kind, ()))


def test_the_registry_holds_exactly_the_registered_dispatch_types() -> None:
    assert set(REGISTRY.selectors) == {
        "bin",
        "BinSimple",
        "u8",
        "i16",
        "rgbw",
        "WW",
        "event",
        "buzzer",
        "BuzzerOld",
        "rol",
        "mrt",
        "dali",
        "GroupControl",
        "BackLightRGWB",
        "BackLightRgbOld",
        "StatusLightRGB",
        "lightPercent",
        "lightPercentNoLcd",
        "LcdSetScNoAndMultizone",
        "LcdIcons",
        "KeyLock",
        "modbusCmd",
        "Rs232IntSys",
        "Satel",
        "Jablotron",
        "ZWave",
        "LoRa",
        "IR",
        "MampAmp",
        "MampTuner",
        "MP3",
        "KNX",
    }


# Action types of the real catalogue that have no parser. Designer's parse
# switch has a case for every action type its action ids and fallbacks name.
_NO_PARSER: frozenset[str] = frozenset()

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

# The layout keys that a record on the reference install decodes to without a
# function label.
_UNLABELED: frozenset[str] = frozenset()

# One invented vector per proven key: dispatch type, destination, special
# function, func nibble and data.
_PROVEN_VECTORS = {
    "bin/0": ("bin", 0, 288, 0, "01 05"),
    "bin/1": ("bin", 128, 3, 1, "00 01 01 00 64 00 00 2C 01 00"),
    "u8/0": ("u8", 0, 67, 0, "00 03 FF 00 F4 01 00 0A 0A E8 03 00"),
    "rgbw/0": (
        "rgbw",
        0,
        30,
        0,
        "00 01 FF 00 00 00 00 00 FF 00 64 00 00 0A 0A F4 01 00",
    ),
    "rgbw/6": ("rgbw", 0, 30, 6, "00 01 01 FF 80 00 FF"),
    "rol/0": ("rol", 0, 5, 0, "02 01 00 00 00 3C"),
    "event/any/u16le": ("event", 144, 12, 1, "2C 01"),
    "JablotronPin/0": ("Jablotron", 112, 296, 0, "07"),
    "JablotronZone/11": ("Jablotron", 112, 296, 0, "0B 00 00 01"),
    "JablotronZone/12": ("Jablotron", 112, 296, 0, "0C 05 00 00 00"),
    "BackLightRGWB/0": ("BackLightRGWB", 80, 7, 0, "01 FF 80 00 C8 05 01"),
    "lightPercentNoLcd/0": ("lightPercentNoLcd", 176, 290, 0, "64 00"),
}


def test_the_families_add_up_to_the_registry() -> None:
    proven = _core._PROVEN | _devices._PROVEN | _panels._PROVEN | _gateways._PROVEN
    assert proven == _PROVEN_KEYS
    # No family's dispatch type shadows another's.
    families = (_core.CORE, _devices.DEVICES, _panels.PANELS, _gateways.GATEWAYS)
    assert sum(len(f.selectors) for f in families) == len(REGISTRY.selectors)


def test_every_proven_layout_key_decodes_from_an_invented_vector() -> None:
    names = Names(
        {
            "IO_VIRTUAL_IN_OUT_BIN": 257,
            "R14_BIN_IN_OUT": 259,
            "IO_TYPE_FLAG_ANALOG_I16": 18,
            "JABLOTRON": 296,
            "LCD_SET_SC_NO": 292,
            "LCD_SET_MULTIZONE": 293,
        },
        {},
        {},
        {},
    )
    assert set(_PROVEN_VECTORS) == _PROVEN_KEYS
    for key, (kind, dst, sf, func, data) in _PROVEN_VECTORS.items():
        context = Context(_MAC, sf, None, names)
        action = decode_data(kind, dst, func, bytes.fromhex(data), context, REGISTRY)
        assert action.layout is not None, key
        assert action.layout.key == key
        assert action.layout.proven, key


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(
    _BUNDLE is None, reason="set AMPIO_TEST_BUNDLE to a Designer bundle"
)
def test_the_registry_covers_the_real_catalogue() -> None:
    assert _BUNDLE is not None
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    ActionDecoder(catalogue)
    types = {entry.action_type for entry in catalogue.action_ids.values()}
    types |= {entry.action_type for entry in catalogue.action_fallback.values()}
    assert types - set(REGISTRY.selectors) == _NO_PARSER


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_a_real_capture_decodes_whole() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    devices = snapshot.device_list["devices"]
    maps = build_module_maps(devices, catalogue)
    decoder = ActionDecoder(catalogue)
    reached: set[str] = set()
    unlabeled: set[str] = set()
    events: set[tuple[int | None, bool, bool]] = set()
    undecoded = unchanged = 0
    for entry, holder in zip(devices, maps.modules, strict=True):
        if entry["protocol"] >= 25:
            continue
        blob = base64.b64decode(entry.get("conditions") or "")
        for raw in split_container(blob).records:
            record = decode_record(raw)
            action = decoder.decode(record, holder)
            if action.layout is None:
                undecoded += 1
                continue
            reached.add(action.layout.key)
            if action.function is None:
                unlabeled.add(action.layout.key)
            if action.type == "event":
                labeled = action.function is not None
                events.add((action.function_id, action.sub_function is None, labeled))
            head = record.action_head + record.action_data
            unchanged += encode_action(action) != head
    assert undecoded == 0
    assert unchanged == 0
    assert reached == _PROVEN_KEYS
    # An event action is function 0, which has a label and no sub-function.
    assert events == {(0, True, True)}
    assert unlabeled == _UNLABELED
