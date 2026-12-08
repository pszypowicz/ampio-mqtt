"""The protocol-25 action layouts, against their vectors."""

from __future__ import annotations

import itertools
import os
import random
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ampio_mqtt.logic._actions import Action, ActionDecoder
from ampio_mqtt.logic._actions._decode import REGISTRY, decode_data
from ampio_mqtt.logic._actions._layout import (
    Constant,
    Context,
    Layout,
    Mask,
    Registry,
    Scalar,
    write_layout,
)
from ampio_mqtt.logic._actions._p25 import P25
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._legacy import Names

_MAC = 0x1234
# The layouts name no special-function member.
_NAMES = Names({}, {}, {}, {})


@dataclass(frozen=True)
class _Vector:
    """One vector: the action's head bytes and data, then what it decodes to."""

    kind: str  # the dispatch type
    dst: int  # the special function id
    func: int  # the whole func byte
    data: str  # hex
    key: str | None = None  # None when undecoded
    function_id: int | None = None
    sub_function_id: int | None = None
    targets: tuple[str, ...] = ()
    params: dict[str, int | float] = field(default_factory=dict)
    extra: str = ""  # hex
    reason: str | None = None


# Invented actions of a holder with user mac 0x1234, by dispatch type.
_VECTORS: dict[str, _Vector] = {
    # BinP25
    "bin-p25-1": _Vector(
        "BinP25",
        dst=129,
        func=0x00,
        data="00 03 02 55 56",
        key="BinP25/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_129_0_3",),
    ),
    "bin-p25-2": _Vector(
        "BinP25",
        dst=137,
        func=0x21,
        data="00 00 01 10 27",
        key="BinP25/1",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_137_2_0",),
    ),
    "bin-p25-3": _Vector(
        "BinP25",
        dst=139,
        func=0x00,
        data="00 01 01 55 56 0A 00",
        key="BinP25/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_139_0_1",),
        extra="0A 00",
    ),
    "bin-p25-4": _Vector(
        "BinP25",
        dst=129,
        func=0x00,
        data="00 05",
        reason="data too short for the BinP25/0 layout",
    ),
    "bin-p25-5": _Vector(
        "BinP25",
        dst=129,
        func=0x00,
        data="02 07 00 01 01",
        reason="mask length 2 is a form Designer never writes",
    ),
    "bin-p25-6": _Vector(
        "BinP25",
        dst=129,
        func=0x04,
        data="00 03 02 55 56",
        reason="no BinP25 layout for func 4",
    ),
    "bin-p25-func-2": _Vector(
        "BinP25",
        dst=142,
        func=0x22,
        data="00 01 00 55 56",
        key="BinP25/2",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_142_2_1",),
    ),
    "bin-p25-func-3": _Vector(
        "BinP25",
        dst=139,
        func=0x03,
        data="00 07 01 55 56",
        key="BinP25/3",
        function_id=3,
        sub_function_id=1,
        targets=("leaf_0_1234_139_0_7",),
    ),
    # WorkingMode
    "working-mode-1": _Vector(
        "WorkingMode",
        dst=200,
        func=0x00,
        data="00 00 05 01",
        key="WorkingMode/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_200_0_0",),
        params={"mode": 5, "priority": 1},
    ),
    "working-mode-2": _Vector(
        "WorkingMode",
        dst=200,
        func=0x00,
        data="02 00 FF 0A 01",
        key="WorkingMode/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_200_0_2",),
        params={"mode": 255, "priority": 10},
        extra="01",
    ),
    "working-mode-3": _Vector(
        "WorkingMode",
        dst=200,
        func=0x00,
        data="02 00 05",
        reason="data too short for the WorkingMode/0 layout",
    ),
    "working-mode-4": _Vector(
        "WorkingMode",
        dst=200,
        func=0x10,
        data="00 00 05 01",
        reason="mask length 1 is a form Designer never writes",
    ),
    "working-mode-5": _Vector(
        "WorkingMode",
        dst=200,
        func=0x01,
        data="00 00 05 01",
        reason="no WorkingMode layout for func 1",
    ),
    # BuzzerP25
    "buzzer-p25-1": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x00,
        data="00 01 00 06 32",
        key="BuzzerP25/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_147_0_1",),
        params={"tone_number": 6, "duration_s": 50 / 100},
    ),
    "buzzer-p25-2": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x01,
        data="00 00 00 06 32 00 0C 64 00 05",
        key="BuzzerP25/1",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_147_0_0",),
        params={
            "tone_number": 6,
            "duration_s": 50 / 100,
            "tone_number_2": 12,
            "duration_2_s": 100 / 100,
            "cycle_count": 5,
        },
    ),
    "buzzer-p25-3": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x00,
        data="00 01 00 06 1D",
        key="BuzzerP25/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_147_0_1",),
        params={"tone_number": 6, "duration_s": 29 / 100},
    ),
    "buzzer-p25-4": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x00,
        data="00 01 00 06 32 FF",
        key="BuzzerP25/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_147_0_1",),
        params={"tone_number": 6, "duration_s": 50 / 100},
        extra="FF",
    ),
    "buzzer-p25-5": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x01,
        data="00 00 00 06 32 00",
        reason="data too short for the BuzzerP25/1 layout",
    ),
    "buzzer-p25-6": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x00,
        data="F0 01 00 06 32",
        reason="no BuzzerP25 layout for selector 240",
    ),
    "buzzer-p25-7": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x02,
        data="00 01 00 06 32",
        reason="no BuzzerP25 layout for func 2",
    ),
    "buzzer-p25-fractional-times": _Vector(
        "BuzzerP25",
        dst=147,
        func=0x01,
        data="00 02 00 06 2B 01 0C 0D 02 05",
        key="BuzzerP25/1",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_147_0_2",),
        params={
            "tone_number": 6,
            "duration_s": 299 / 100,
            "tone_number_2": 12,
            "duration_2_s": 525 / 100,
            "cycle_count": 5,
        },
    ),
    # BacklightBAmpioLCD
    "backlight-lcd-1": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x00,
        data="00 00 00 64 32",
        key="BacklightBAmpioLCD/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_150_0_0",),
        params={"button_backlight_percent": 100, "lcd_backlight_percent": 50},
    ),
    "backlight-lcd-2": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x00,
        data="00 03 00 65 65",
        key="BacklightBAmpioLCD/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_150_0_3",),
        params={"button_backlight_percent": 101, "lcd_backlight_percent": 101},
    ),
    "backlight-lcd-3": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x00,
        data="00 00 00 64 32 FF",
        key="BacklightBAmpioLCD/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_150_0_0",),
        params={"button_backlight_percent": 100, "lcd_backlight_percent": 50},
        extra="FF",
    ),
    "backlight-lcd-4": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x00,
        data="00 00 00 64",
        reason="data too short for the BacklightBAmpioLCD/0 layout",
    ),
    "backlight-lcd-5": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x01,
        data="00 00 00 64 32",
        reason="no BacklightBAmpioLCD layout for func 1",
    ),
    "backlight-lcd-6": _Vector(
        "BacklightBAmpioLCD",
        dst=150,
        func=0x00,
        data="01 00 00 64 32",
        reason="mask length 1 is a form Designer never writes",
    ),
    # U8EnumP25
    "u8-enum-p25-1": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x40,
        data="00 00 00 03",
        key="U8EnumP25/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_142_4_0",),
        params={"value": 3},
    ),
    "u8-enum-p25-2": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x41,
        data="00 00 01 00",
        key="U8EnumP25/1",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_142_4_0",),
        params={"value": 0},
    ),
    "u8-enum-p25-3": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x40,
        data="00 00 00 02 09",
        key="U8EnumP25/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_142_4_0",),
        params={"value": 2},
        extra="09",
    ),
    "u8-enum-p25-4": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x40,
        data="00 00 00",
        reason="data too short for the U8EnumP25/0 layout",
    ),
    "u8-enum-p25-5": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x42,
        data="00 00 00 03",
        reason="no U8EnumP25 layout for func 2",
    ),
    "u8-enum-p25-6": _Vector(
        "U8EnumP25",
        dst=142,
        func=0x40,
        data="03 07 00 01 01 05",
        reason="mask length 3 is a form Designer never writes",
    ),
}

# Every layout key of the BinP25, WorkingMode, BuzzerP25, BacklightBAmpioLCD and
# U8EnumP25 tables.
_KEYS = {
    "BinP25/0",
    "BinP25/1",
    "BinP25/2",
    "BinP25/3",
    "WorkingMode/0",
    "BuzzerP25/0",
    "BuzzerP25/1",
    "BacklightBAmpioLCD/0",
    "U8EnumP25/0",
    "U8EnumP25/1",
}


def _decode(vector: _Vector) -> Action:
    context = Context(_MAC, vector.dst, None, _NAMES)
    data = bytes.fromhex(vector.data)
    return decode_data(vector.kind, vector.dst, vector.func, data, context, P25)


def _layouts() -> list[Layout]:
    return [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]


def _check_layout(layout: Layout, registry: Registry) -> None:
    """The static rules every layout keeps."""
    widths = [segment.width for segment in layout.segments]
    rests = [i for i, w in enumerate(widths) if w is None]
    assert len(rests) <= 1, layout.key
    if rests:
        assert all(isinstance(w, int) for w in widths[rests[0] + 1 :]), layout.key
    named = [s.name for s in layout.segments if s.name is not None]
    assert len(named) == len(set(named)), layout.key
    for index, width in enumerate(widths):
        if isinstance(width, str):
            assert width in {s.name for s in layout.segments[:index]}, layout.key
    for source in (layout.function, layout.sub_function):
        if isinstance(source, str):
            assert source in named, layout.key
    for index, segment in enumerate(layout.segments):
        if isinstance(segment, Mask) and segment.io_field is not None:
            earlier = {s.name for s in layout.segments[:index]}
            assert segment.io_field in earlier, layout.key
    assert layout.type in {*registry.selectors, *registry.semantic}, layout.key


@pytest.mark.parametrize("name", list(_VECTORS))
def test_a_vector_decodes_and_round_trips(name: str) -> None:
    vector = _VECTORS[name]
    action = _decode(vector)
    data = bytes.fromhex(vector.data)
    assert action.type == vector.kind
    assert (None if action.layout is None else action.layout.key) == vector.key
    assert action.function_id == vector.function_id
    assert action.sub_function_id == vector.sub_function_id
    assert action.targets == vector.targets
    assert action.params == vector.params
    assert action.arrays == {}
    assert action.reason == vector.reason
    assert action.secret is False
    assert action.func == vector.func
    if action.layout is None:
        assert action.extra == data
        assert action.opaque == frozenset({"data"})
    else:
        assert action.extra == bytes.fromhex(vector.extra)
        assert action.opaque == frozenset()
        assert write_layout(action.layout, action.values, action.extra) == data


def test_the_vectors_reach_every_layout_key() -> None:
    layouts = _layouts()
    assert {layout.key for layout in layouts} == _KEYS
    for layout in layouts:
        assert layout.proven is False, layout.key
        _check_layout(layout, P25)


def test_every_scalar_reads_unsigned() -> None:
    # Every table here reads its scalars as u8 or u16le.
    for name, vector in _VECTORS.items():
        action = _decode(vector)
        if action.layout is None or action.context is None:
            continue
        layout = action.layout
        # The same action with every byte of every scalar set.
        data = b""
        for segment, value in zip(layout.segments, action.values, strict=True):
            raw = segment.write(value)
            data += b"\xff" * len(raw) if isinstance(segment, Scalar) else raw
        again = decode_data(
            vector.kind, vector.dst, vector.func, data, action.context, P25
        )
        assert again.layout == layout, name
        negative = {n for n, v in again.fields.items() if v < 0}
        assert negative == set(), name


# The layout key of each func low nibble, by single-target dispatch type, and
# whether the func high nibble is the target's sub-function. Every other low
# nibble is undecoded.
_FUNCS = {
    "BinP25": ({low: f"BinP25/{low}" for low in range(4)}, True),
    "BuzzerP25": ({0: "BuzzerP25/0", 1: "BuzzerP25/1"}, False),
    "BacklightBAmpioLCD": ({0: "BacklightBAmpioLCD/0"}, False),
    "U8EnumP25": ({0: "U8EnumP25/0", 1: "U8EnumP25/1"}, True),
}


def _decode_bytes(kind: str, func: int, data: bytes) -> Action:
    context = Context(_MAC, 140, None, _NAMES)
    return decode_data(kind, 140, func, data, context, P25)


@pytest.mark.parametrize("kind", list(_FUNCS))
def test_the_func_byte_picks_the_layout_and_the_target_sub_function(
    kind: str,
) -> None:
    keys, sub_from_func = _FUNCS[kind]
    # One target at io 9, sub-function id 7, then zeros.
    data = bytes([0, 9, 7]) + bytes(20)
    for func in range(256):
        low, high = func & 15, func >> 4
        action = _decode_bytes(kind, func, data)
        if low not in keys:
            assert action.reason == f"no {kind} layout for func {low}", func
            # The func reason comes before the first data byte's reason.
            masked = _decode_bytes(kind, func, bytes([0x12]) + data[1:])
            assert masked.reason == action.reason, func
            continue
        assert action.layout is not None, func
        assert action.layout.key == keys[low], func
        assert action.function_id == low, func
        assert action.sub_function_id == 7, func
        sub = high if sub_from_func else 0
        assert action.targets == (f"leaf_0_1234_140_{sub}_9",), func


def test_the_working_mode_func_high_nibble_is_a_mask_length() -> None:
    data = bytes([9, 7, 5, 1])
    for func in range(256):
        low, high = func & 15, func >> 4
        action = _decode_bytes("WorkingMode", func, data)
        if high:
            expected = f"mask length {high} is a form Designer never writes"
            assert action.reason == expected, func
        elif low:
            assert action.reason == f"no WorkingMode layout for func {low}", func
        else:
            assert action.layout is not None, func
            assert action.layout.key == "WorkingMode/0"
            assert action.targets == ("leaf_0_1234_140_0_9",)
            assert action.sub_function_id == 7


@pytest.mark.parametrize("kind", list(_FUNCS))
def test_only_a_first_byte_of_0_is_the_single_target_form(kind: str) -> None:
    for byte in range(256):
        action = _decode_bytes(kind, 0, bytes([byte, 9, 7]) + bytes(20))
        if byte == 0:
            assert action.layout is not None
            assert action.layout.key == f"{kind}/0"
        elif byte & 15:
            expected = f"mask length {byte & 15} is a form Designer never writes"
            assert action.reason == expected, byte
        else:
            assert action.reason == f"no {kind} layout for selector {byte}", byte


def test_the_working_mode_first_byte_is_the_target_io() -> None:
    for byte in range(256):
        action = _decode_bytes("WorkingMode", 0, bytes([byte, 7, 5, 1]))
        assert action.layout is not None, byte
        assert action.targets == (f"leaf_0_1234_140_0_{byte}",), byte


# The width of each func 0 layout, by dispatch type.
_WIDTHS = {
    "BinP25": 5,
    "WorkingMode": 4,
    "BuzzerP25": 5,
    "BacklightBAmpioLCD": 5,
    "U8EnumP25": 4,
}


@pytest.mark.parametrize(("kind", "width"), list(_WIDTHS.items()))
def test_data_shorter_than_the_layout_is_too_short(kind: str, width: int) -> None:
    for length in range(width):
        action = _decode_bytes(kind, 0, bytes(length))
        assert action.reason == f"data too short for the {kind}/0 layout", length
    assert _decode_bytes(kind, 0, bytes(width)).layout is not None


def test_the_p25_registry() -> None:
    assert set(P25.selectors) == {*_FUNCS, "WorkingMode"}
    assert P25.members == ()
    assert P25.semantic == frozenset()


def test_the_dispatch_registry_holds_no_p25_type() -> None:
    assert not set(P25.selectors) & set(REGISTRY.selectors)


# --- the round-trip sweep -------------------------------------------------

_SWEEP_LENGTHS = [*range(25), 63, 64, 255, 256]
_SWEEP_SFS = (129, 137, 139, 142, 147, 150, 200)


@pytest.mark.parametrize("kind", sorted(P25.selectors))
def test_the_sweep_round_trips(kind: str) -> None:
    for func, length in itertools.product(range(256), _SWEEP_LENGTHS):
        rng = random.Random(f"{kind}/{func}/{length}")
        for sample in range(2):
            data = rng.randbytes(length)
            if sample == 0 and data:
                # Random first bytes are rarely the single-target form's 0.
                data = bytes(1) + data[1:]
            sf_id = rng.choice(_SWEEP_SFS)
            context = Context(_MAC, sf_id, None, _NAMES)
            action = decode_data(kind, sf_id, func, data, context, P25)
            if action.layout is None:
                assert action.extra == data
                continue
            layout = action.layout
            _check_layout(layout, P25)
            assert layout.proven is False, layout.key
            for segment, value in zip(layout.segments, action.values, strict=True):
                if isinstance(segment, Constant):
                    assert value == segment.value, layout.key
            # A view that raises fails the sweep.
            assert isinstance(action.targets, tuple)
            assert isinstance(action.params, dict)
            assert isinstance(action.arrays, dict)
            assert isinstance(action.opaque, frozenset)
            assert write_layout(layout, action.values, action.extra) == data


_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(
    _BUNDLE is None, reason="set AMPIO_TEST_BUNDLE to a Designer bundle"
)
def test_the_vector_destinations_carry_their_types_in_a_real_bundle() -> None:
    assert _BUNDLE is not None
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    carried = set()
    for sf_id, function in catalogue.special_functions.items():
        carried.add((sf_id, 0, function.action_type))
        for sub_id, sub in function.sub_functions.items():
            carried.add((sf_id, sub_id, sub.action_type))
    # The WorkingMode vectors use an illustrative special function.
    for name, vector in _VECTORS.items():
        if vector.kind != "WorkingMode":
            assert (vector.dst, vector.func >> 4, vector.kind) in carried, name
    # The decoder refuses a catalogue that lacks an action type.
    ActionDecoder(catalogue, P25)
