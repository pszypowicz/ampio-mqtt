"""The output, value, color and event action layouts, against their vectors."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ampio_mqtt.logic._actions import Action, ActionDecoder, encode_action
from ampio_mqtt.logic._actions._action import action_head
from ampio_mqtt.logic._actions._core import CORE
from ampio_mqtt.logic._actions._decode import decode_data
from ampio_mqtt.logic._actions._layout import Context, Layout, Mask, Registry, Scalar
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._legacy import Names

_MAC = 0x1234
# The special-function members the layouts name, at their catalogue numbers.
_NAMES = Names(
    {
        "IO_VIRTUAL_IN_OUT_BIN": 257,
        "R14_BIN_IN_OUT": 259,
        "IO_TYPE_FLAG_ANALOG_I16": 18,
    },
    {},
    {},
    {},
)
# The layout keys that a record on the reference install decodes to.
_PROVEN = {"bin/0", "bin/1", "u8/0", "rgbw/0", "rgbw/6", "event/any/u16le"}


@dataclass(frozen=True)
class _Vector:
    """One vector: the action's head fields and data, then what it decodes to."""

    kind: str  # the dispatch type, which is also the semantic type here
    dst: int
    sf: int  # the special function the destination resolves to
    func: int
    data: str  # hex
    key: str | None = None  # None when undecoded
    function_id: int | None = None
    sub_function_id: int | None = None
    targets: tuple[str, ...] = ()
    params: dict[str, int | float] = field(default_factory=dict)
    extra: str = ""  # hex
    reason: str | None = None
    event: int | None = None


# Invented actions of a holder with user mac 0x1234, by dispatch type.
_VECTORS: dict[str, _Vector] = {
    # bin, BinSimple
    "bin-1": _Vector(
        "bin",
        dst=0,
        sf=288,
        func=0,
        data="01 05",
        key="bin/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_288_0_0", "leaf_0_1234_288_0_2"),
    ),
    "bin-2": _Vector(
        "bin",
        dst=0,
        sf=257,
        func=0,
        data="02 00 81 00",
        key="bin/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_257_2_8", "leaf_0_1234_257_2_15"),
    ),
    "bin-3": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=1,
        data="00 01 01 00 64 00 00 2C 01 00",
        key="bin/1",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_3_0_0",),
        params={
            "value": 1,
            "value_after": 0,
            "delay_s": 100 / 100,
            "duration_s": 300 / 100,
        },
    ),
    "bin-4": _Vector(
        "bin",
        dst=0,
        sf=288,
        func=0,
        data="03",
        key="bin/0",
        function_id=0,
        sub_function_id=3,
    ),
    "bin-5": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=0,
        data="01 01 00 00 00 00",
        key="bin/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_3_0_0",),
    ),
    "bin-6": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=1,
        data="00 01",
        reason="data too short for the bin/1 layout",
    ),
    "bin-7": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=4,
        data="01 01",
        reason="no bin layout for func 4",
    ),
    "bin-8": _Vector(
        "BinSimple",
        dst=293,
        sf=37,
        func=0,
        data="01 01",
        key="BinSimple/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_37_0_0",),
    ),
    "bin-cycle": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=2,
        data="00 01 01 00 64 00 00 C8 00 00 03",
        key="bin/2",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_3_0_0",),
        params={
            "value": 1,
            "value_after": 0,
            "off_time_s": 100 / 100,
            "on_time_s": 200 / 100,
            "cycle_count": 3,
        },
    ),
    "bin-cascade": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=3,
        data="00 03 01 00 64 00 00 C8 00 00 32 00 00",
        key="bin/3",
        function_id=3,
        sub_function_id=0,
        targets=("leaf_0_1234_3_0_0", "leaf_0_1234_3_0_1"),
        params={
            "value": 1,
            "value_final": 0,
            "delay_s": 100 / 100,
            "on_time_s": 200 / 100,
            "time_between_s": 50 / 100,
        },
    ),
    "bin-r14": _Vector(
        "bin",
        dst=257,
        sf=259,
        func=0,
        data="00 01",
        key="bin/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_259_2_0",),
    ),
    "bin-high-values": _Vector(
        "bin",
        dst=128,
        sf=3,
        func=1,
        data="00 01 80 FF 64 00 00 2C 01 00",
        key="bin/1",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_3_0_0",),
        params={
            "value": 128,
            "value_after": 255,
            "delay_s": 100 / 100,
            "duration_s": 300 / 100,
        },
    ),
    "bin-high-sub-function": _Vector(
        "bin",
        dst=0,
        sf=288,
        func=0,
        data="80 01",
        key="bin/0",
        function_id=0,
        sub_function_id=128,
        targets=("leaf_0_1234_288_0_0",),
    ),
    "binsimple-time": _Vector(
        "BinSimple",
        dst=293,
        sf=37,
        func=1,
        data="01 01 01 00 64 00 00 2C 01 00",
        key="BinSimple/1",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_37_0_0",),
        params={
            "value": 1,
            "value_after": 0,
            "delay_s": 100 / 100,
            "duration_s": 300 / 100,
        },
    ),
    "binsimple-cycle": _Vector(
        "BinSimple",
        dst=293,
        sf=37,
        func=2,
        data="00 01 00 01 32 00 00 32 00 00 0A",
        key="BinSimple/2",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_37_0_0",),
        params={
            "value": 0,
            "value_after": 1,
            "off_time_s": 50 / 100,
            "on_time_s": 50 / 100,
            "cycle_count": 10,
        },
    ),
    "binsimple-cascade": _Vector(
        "BinSimple",
        dst=293,
        sf=37,
        func=3,
        data="00 01 01 01 00 00 00 64 00 00 0A 00 00",
        key="BinSimple/3",
        function_id=3,
        sub_function_id=0,
        targets=("leaf_0_1234_37_0_0",),
        params={
            "value": 1,
            "value_final": 1,
            "delay_s": 0,
            "on_time_s": 100 / 100,
            "time_between_s": 10 / 100,
        },
    ),
    "binsimple-func": _Vector(
        "BinSimple",
        dst=293,
        sf=37,
        func=5,
        data="01 01",
        reason="no BinSimple layout for func 5",
    ),
    # u8
    "u8-1": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=0,
        data="00 03 FF 00 F4 01 00 0A 0A E8 03 00",
        key="u8/0",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_67_0_0", "leaf_0_1234_67_0_1"),
        params={
            "value": 255,
            "value_final": 0,
            "delay_s": 500 / 100,
            "speed_up": 10,
            "speed_down": 10,
            "duration_s": 1000 / 100,
        },
    ),
    "u8-2": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=6,
        data="01 01 80 00 05",
        key="u8/6",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_67_0_0",),
        params={"value": 128, "value_final": 0, "step_size": 5},
    ),
    "u8-3": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=10,
        data="02 01 00 FF 01 0A",
        key="u8/10",
        function_id=4,
        sub_function_id=2,
        targets=("leaf_0_1234_67_0_0",),
        params={"minimum": 0, "maximum": 255, "step_size": 1, "interval_s": 10 / 100},
    ),
    "u8-4": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=11,
        data="00 01 02 05 00 0A 00 01 00 00 00 00 FF 01",
        key="u8/11/0",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_67_0_0",),
        params={
            "source_function": 1,
            "source_data_type": 2,
            "source_value_number": 5,
            "value_offset_type": 0,
            "multiplier": 10,
            "divisor": 1,
            "offset": 0,
            "minimum": 0,
            "maximum": 255,
        },
    ),
    "u8-5": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=11,
        data="01 01 0F",
        key="u8/11/1",
        function_id=5,
        sub_function_id=1,
        targets=(
            "leaf_0_1234_67_0_0",
            "leaf_0_1234_67_0_1",
            "leaf_0_1234_67_0_2",
            "leaf_0_1234_67_0_3",
        ),
        params={"source_value_number": 1},
    ),
    "u8-6": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=11,
        data="02 AA BB",
        key="u8/11/other",
        function_id=5,
        sub_function_id=2,
        extra="AA BB",
    ),
    "u8-7": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=6,
        data="01 01 00 80 00 05",
        key="u8/6",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_67_0_0",),
        params={"value": 128, "value_final": 0, "step_size": 5},
    ),
    "u8-8": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=6,
        data="01 01",
        reason="data too short for the u8/6 layout",
    ),
    "u8-high-shift": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=11,
        data="00 01 02 05 00 0A 00 01 00 00 80 00 FF 01",
        key="u8/11/0",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_67_0_0",),
        params={
            "source_function": 1,
            "source_data_type": 2,
            "source_value_number": 5,
            "value_offset_type": 0,
            "multiplier": 10,
            "divisor": 1,
            "offset": 32768,
            "minimum": 0,
            "maximum": 255,
        },
    ),
    "u8-cycle": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=1,
        data="00 01 FF 00 64 00 00 0A 0A C8 00 00 05",
        key="u8/1",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_67_0_0",),
        params={
            "value": 255,
            "value_final": 0,
            "off_time_s": 100 / 100,
            "speed_up": 10,
            "speed_down": 10,
            "on_time_s": 200 / 100,
            "cycle_count": 5,
        },
    ),
    "u8-cascade": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=2,
        data="00 01 FF 00 64 00 00 0A 0A C8 00 00 32 00 00",
        key="u8/2",
        function_id=3,
        sub_function_id=0,
        targets=("leaf_0_1234_67_0_0",),
        params={
            "value": 255,
            "value_final": 0,
            "delay_s": 100 / 100,
            "speed_up": 10,
            "speed_down": 10,
            "on_time_s": 200 / 100,
            "time_between_s": 50 / 100,
        },
    ),
    "u8-func": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=3,
        data="00 01",
        reason="no u8 layout for func 3",
    ),
    "u8-no-variant-byte": _Vector(
        "u8",
        dst=0,
        sf=67,
        func=11,
        data="",
        reason="data too short for the u8/11/other layout",
    ),
    # i16
    "i16-1": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=6,
        data="00 01 E8 03 18 FC 01 00",
        key="i16/6",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={"value": 1000, "value_final": -1000, "step_size": 1},
    ),
    "i16-2": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=0,
        data="00 01 64 00 00 00 64 00 00 05 00 05 00 C8 00 00",
        key="i16/0",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "value": 100,
            "value_final": 0,
            "delay_s": 100 / 100,
            "speed_up": 5,
            "speed_down": 5,
            "duration_s": 200 / 100,
        },
    ),
    "i16-3": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=0,
        data="00 01 64 00 00 00 64 00 00 05 05 C8 00 00",
        reason="data too short for the i16/0 layout",
    ),
    "i16-4": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=10,
        data="00 01 9C FF 64 00 01 00 0A",
        key="i16/10",
        function_id=4,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "minimum": -100,
            "maximum": 100,
            "step_size": 1,
            "interval_s": 10 / 100,
        },
    ),
    "i16-5": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=11,
        data="01 05 01",
        key="i16/11/1",
        function_id=5,
        sub_function_id=1,
        targets=("leaf_0_1234_18_0_0",),
        params={"source_value_number": 5},
    ),
    "i16-6": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=11,
        data="00 01 02 03 00 0A 00 01 00 9C FF 00 80 FF 7F 01",
        key="i16/11/0",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "source_function": 1,
            "source_data_type": 2,
            "source_value_number": 3,
            "value_offset_type": 0,
            "multiplier": 10,
            "divisor": 1,
            "offset": -100,
            "minimum": -32768,
            "maximum": 32767,
        },
    ),
    "i16-7": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=11,
        data="03 11 22",
        key="i16/11/other",
        function_id=5,
        sub_function_id=3,
        extra="11 22",
    ),
    "i16-8": _Vector(
        "i16",
        dst=274,
        sf=38,
        func=6,
        data="00 01 E8 03 18 FC 01 00",
        reason="no i16 layout for special function 38",
    ),
    "i16-high-speed": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=0,
        data="00 01 64 00 00 00 64 00 00 00 80 05 00 C8 00 00",
        key="i16/0",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "value": 100,
            "value_final": 0,
            "delay_s": 100 / 100,
            "speed_up": 32768,
            "speed_down": 5,
            "duration_s": 200 / 100,
        },
    ),
    "i16-high-source": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=11,
        data="00 01 02 03 00 00 80 FF FF 0A 00 00 80 FF FF 01",
        key="i16/11/0",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "source_function": 1,
            "source_data_type": 2,
            "source_value_number": 3,
            "value_offset_type": 0,
            "multiplier": 32768,
            "divisor": 65535,
            "offset": 10,
            "minimum": -32768,
            "maximum": -1,
        },
    ),
    "i16-negative-step": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=6,
        data="00 01 E8 03 18 FC FF FF",
        key="i16/6",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={"value": 1000, "value_final": -1000, "step_size": -1},
    ),
    "i16-negative-range": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=10,
        data="00 01 18 FC 9C FF F6 FF 0A",
        key="i16/10",
        function_id=4,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "minimum": -1000,
            "maximum": -100,
            "step_size": -10,
            "interval_s": 10 / 100,
        },
    ),
    "i16-cycle": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=1,
        data="00 01 64 00 00 00 64 00 00 05 00 05 00 C8 00 00 03",
        key="i16/1",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "value": 100,
            "value_final": 0,
            "off_time_s": 100 / 100,
            "speed_up": 5,
            "speed_down": 5,
            "on_time_s": 200 / 100,
            "cycle_count": 3,
        },
    ),
    "i16-cascade": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=2,
        data="00 01 64 00 00 00 64 00 00 05 00 05 00 C8 00 00 32 00 00",
        key="i16/2",
        function_id=3,
        sub_function_id=0,
        targets=("leaf_0_1234_18_0_0",),
        params={
            "value": 100,
            "value_final": 0,
            "delay_s": 100 / 100,
            "speed_up": 5,
            "speed_down": 5,
            "on_time_s": 200 / 100,
            "time_between_s": 50 / 100,
        },
    ),
    "i16-func": _Vector(
        "i16",
        dst=274,
        sf=18,
        func=3,
        data="00 01",
        reason="no i16 layout for func 3",
    ),
    # rgbw
    "rgbw-1": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=6,
        data="00 01 01 FF 80 00 FF",
        key="rgbw/6",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={"step_size": 1, "red": 255, "green": 128, "blue": 0, "white": 255},
    ),
    "rgbw-2": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=0,
        data="00 01 FF 00 00 00 00 00 FF 00 64 00 00 0A 0A F4 01 00",
        key="rgbw/0",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={
            "red": 255,
            "green": 0,
            "blue": 0,
            "white": 0,
            "red_final": 0,
            "green_final": 0,
            "blue_final": 255,
            "white_final": 0,
            "delay_s": 100 / 100,
            "step_size": 10,
            "step_size_final": 10,
            "duration_s": 500 / 100,
        },
    ),
    "rgbw-3": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=3,
        data="00 01 10 20 30 40 50 60 70 80 05 0A",
        key="rgbw/3",
        function_id=3,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={
            "red_min": 16,
            "green_min": 32,
            "blue_min": 48,
            "white_min": 64,
            "red_max": 80,
            "green_max": 96,
            "blue_max": 112,
            "white_max": 128,
            "step_size": 5,
            "interval_s": 10 / 100,
        },
    ),
    "rgbw-4": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=11,
        data="00 07 03",
        key="rgbw/11",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0", "leaf_0_1234_30_0_1"),
    ),
    "rgbw-5": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=6,
        data="00 01 01 00 FF 80 00 FF",
        key="rgbw/6",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={"step_size": 1, "red": 255, "green": 128, "blue": 0, "white": 255},
    ),
    "rgbw-6": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=6,
        data="00 01 01",
        reason="data too short for the rgbw/6 layout",
    ),
    "rgbw-7": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=2,
        data="00 01",
        reason="no rgbw layout for func 2",
    ),
    "rgbw-cycle": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=1,
        data="00 01 FF 00 00 00 00 00 FF 00 64 00 00 0A 0A F4 01 00 03",
        key="rgbw/1",
        function_id=2,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={
            "red": 255,
            "green": 0,
            "blue": 0,
            "white": 0,
            "red_final": 0,
            "green_final": 0,
            "blue_final": 255,
            "white_final": 0,
            "delay_s": 100 / 100,
            "step_size": 10,
            "step_size_final": 10,
            "duration_s": 500 / 100,
            "cycle_count": 3,
        },
    ),
    "rgbw-auto": _Vector(
        "rgbw",
        dst=0,
        sf=30,
        func=10,
        data="00 01 10 20 30 40 50 60 70 80 05 0A",
        key="rgbw/10",
        function_id=4,
        sub_function_id=0,
        targets=("leaf_0_1234_30_0_0",),
        params={
            "red_min": 16,
            "green_min": 32,
            "blue_min": 48,
            "white_min": 64,
            "red_max": 80,
            "green_max": 96,
            "blue_max": 112,
            "white_max": 128,
            "step_size": 5,
            "interval_s": 10 / 100,
        },
    ),
    # WW
    "ww-1": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="00 01 80 0A 00",
        key="WW/0/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_81_0_0",),
        params={"power_level": 128, "power_time_s": 10 / 10},
    ),
    "ww-2": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="04 01 FF 00 00",
        key="WW/0/4",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_81_0_0",),
        params={"power_level": 255, "power_time_s": 0, "from_memory": 1},
    ),
    "ww-3": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="02 03 80 0A 00 40 14 00",
        key="WW/0/2",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_81_0_0", "leaf_0_1234_81_0_1"),
        params={
            "power_level": 128,
            "power_time_s": 10 / 10,
            "coldness_level": 64,
            "coldness_time_s": 20 / 10,
        },
    ),
    "ww-4": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="02 01 00 FF 01 0A",
        key="WW/1/min-max",
        function_id=1,
        sub_function_id=2,
        targets=("leaf_0_1234_81_0_0",),
        params={"minimum": 0, "maximum": 255, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-5": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="00 01 80 0A 00 EE",
        key="WW/0/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_81_0_0",),
        params={"power_level": 128, "power_time_s": 10 / 10},
        extra="EE",
    ),
    "ww-6": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="07 01 11 22",
        key="WW/0/other",
        function_id=0,
        sub_function_id=7,
        targets=("leaf_0_1234_81_0_0",),
        extra="11 22",
    ),
    "ww-7": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="00 01 80",
        reason="data too short for the WW/0/0 layout",
    ),
    "ww-8": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=2,
        data="00 01",
        reason="no WW layout for func 2",
    ),
    "ww-high-power-time": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="00 01 80 00 80",
        key="WW/0/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_81_0_0",),
        params={"power_level": 128, "power_time_s": 32768 / 10},
    ),
    "ww-coldness": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="01 01 40 14 00",
        key="WW/0/1",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_81_0_0",),
        params={"coldness_level": 64, "coldness_time_s": 20 / 10},
    ),
    "ww-power": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=0,
        data="03 01 FF 00 00",
        key="WW/0/3",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_81_0_0",),
        params={"power_level": 255, "power_time_s": 0, "from_memory": 0},
    ),
    "ww-max": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="00 01 FF 01 0A",
        key="WW/1/max",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_81_0_0",),
        params={"maximum": 255, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-max-coldness": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="03 01 FF 01 0A",
        key="WW/1/max",
        function_id=1,
        sub_function_id=3,
        targets=("leaf_0_1234_81_0_0",),
        params={"maximum": 255, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-min": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="04 01 00 01 0A",
        key="WW/1/min",
        function_id=1,
        sub_function_id=4,
        targets=("leaf_0_1234_81_0_0",),
        params={"minimum": 0, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-min-power": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="01 01 00 01 0A",
        key="WW/1/min",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_81_0_0",),
        params={"minimum": 0, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-min-max-coldness": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="05 01 00 FF 01 0A",
        key="WW/1/min-max",
        function_id=1,
        sub_function_id=5,
        targets=("leaf_0_1234_81_0_0",),
        params={"minimum": 0, "maximum": 255, "step_size": 1, "interval_s": 10 / 100},
    ),
    "ww-auto-other": _Vector(
        "WW",
        dst=337,
        sf=81,
        func=1,
        data="06 01",
        key="WW/1/other",
        function_id=1,
        sub_function_id=6,
        targets=("leaf_0_1234_81_0_0",),
    ),
    # event
    "event-1": _Vector(
        "event",
        dst=144,
        sf=12,
        func=1,
        data="2C 01",
        key="event/any/u16le",
        function_id=0,
        sub_function_id=0,
        event=300,
    ),
    "event-2": _Vector(
        "event",
        dst=144,
        sf=12,
        func=1,
        data="05 00",
        key="event/any/u16le",
        function_id=0,
        sub_function_id=0,
        event=5,
    ),
    "event-3": _Vector(
        "event",
        dst=144,
        sf=12,
        func=0,
        data="05",
        key="event/any/u8",
        function_id=0,
        sub_function_id=0,
        event=5,
    ),
    "event-4": _Vector(
        "event",
        dst=144,
        sf=12,
        func=0,
        data="05 01",
        key="event/any/u16le",
        function_id=0,
        sub_function_id=0,
        event=261,
    ),
    "event-5": _Vector(
        "event",
        dst=144,
        sf=12,
        func=1,
        data="FF FF 33",
        key="event/any/u16le",
        function_id=0,
        sub_function_id=0,
        extra="33",
        event=65535,
    ),
    "event-high-u8": _Vector(
        "event",
        dst=144,
        sf=12,
        func=0,
        data="C8",
        key="event/any/u8",
        function_id=0,
        sub_function_id=0,
        event=200,
    ),
    "event-6": _Vector(
        "event",
        dst=144,
        sf=12,
        func=0,
        data="",
        reason="data too short for the event/any layout",
    ),
}

# Every layout key of the bin, BinSimple, u8, i16, rgbw, WW and event tables.
_KEYS = {
    "bin/0",
    "bin/1",
    "bin/2",
    "bin/3",
    "BinSimple/0",
    "BinSimple/1",
    "BinSimple/2",
    "BinSimple/3",
    "u8/6",
    "u8/0",
    "u8/1",
    "u8/2",
    "u8/10",
    "u8/11/0",
    "u8/11/1",
    "u8/11/other",
    "i16/6",
    "i16/0",
    "i16/1",
    "i16/2",
    "i16/10",
    "i16/11/0",
    "i16/11/1",
    "i16/11/other",
    "rgbw/6",
    "rgbw/0",
    "rgbw/1",
    "rgbw/3",
    "rgbw/10",
    "rgbw/11",
    "WW/0/0",
    "WW/0/1",
    "WW/0/2",
    "WW/0/3",
    "WW/0/4",
    "WW/0/other",
    "WW/1/max",
    "WW/1/min",
    "WW/1/min-max",
    "WW/1/other",
    "event/any/u8",
    "event/any/u16le",
}


def _decode(vector: _Vector) -> Action:
    context = Context(_MAC, vector.sf, None, _NAMES)
    data = bytes.fromhex(vector.data)
    return decode_data(vector.kind, vector.dst, vector.func, data, context, CORE)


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
    assert action.event == vector.event
    assert action.secret is False
    if vector.key is None:
        assert action.extra == data
        assert action.opaque == frozenset({"data"})
    else:
        assert action.extra == bytes.fromhex(vector.extra)
        assert action.opaque == frozenset()
    assert encode_action(action, CORE) == action_head(vector.dst, vector.func) + data


def test_the_vectors_reach_every_layout_key() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    assert {layout.key for layout in layouts} == _KEYS
    for layout in layouts:
        assert layout.proven == (layout.key in _PROVEN), layout.key
        _check_layout(layout, CORE)


def test_a_width_from_the_data_length_is_a_mask_before_fixed_fields() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    for layout in layouts:
        rests = [s for s in layout.segments if s.width is None]
        assert all(isinstance(s, Mask) for s in rests), layout.key


# The scalars that the tables read as signed (i16le), by layout key. Every other
# scalar, the function and sub-function ids included, reads unsigned.
_SIGNED = {
    "i16/6": {"value", "value_final", "step_size"},
    "i16/0": {"value", "value_final"},
    "i16/1": {"value", "value_final"},
    "i16/2": {"value", "value_final"},
    "i16/10": {"minimum", "maximum", "step_size"},
    "i16/11/0": {"offset", "minimum", "maximum"},
}


# The scalars whose byte picks the layout, by layout key. Only the bytes 0-5
# reach these layouts, so the test keeps them as read. The first-byte walk
# below pins every value of them.
_PICKING = {
    key: {"sub_function_id"} for key in ("WW/1/max", "WW/1/min", "WW/1/min-max")
}


def test_every_scalar_reads_with_the_signedness_of_its_table() -> None:
    for name, vector in _VECTORS.items():
        action = _decode(vector)
        if action.layout is None or action.context is None:
            continue
        layout = action.layout
        picking = _PICKING.get(layout.key, set())
        # The same action with every byte of every other scalar set.
        data = b""
        for segment, value in zip(layout.segments, action.values, strict=True):
            raw = segment.write(value)
            filled = isinstance(segment, Scalar) and segment.name not in picking
            data += b"\xff" * len(raw) if filled else raw
        again = decode_data(
            vector.kind, vector.dst, vector.func, data, action.context, CORE
        )
        assert again.layout == layout, name
        negative = {n for n, v in again.fields.items() if v < 0}
        assert negative == _SIGNED.get(layout.key, set()), name


@pytest.mark.parametrize(
    ("kind", "sf", "func", "picked", "other"),
    [
        (
            "WW",
            81,
            1,
            {
                0: "WW/1/max",
                3: "WW/1/max",
                1: "WW/1/min",
                4: "WW/1/min",
                2: "WW/1/min-max",
                5: "WW/1/min-max",
            },
            "WW/1/other",
        ),
        ("WW", 81, 0, {n: f"WW/0/{n}" for n in range(5)}, "WW/0/other"),
        ("u8", 67, 11, {0: "u8/11/0", 1: "u8/11/1"}, "u8/11/other"),
        ("i16", 18, 11, {0: "i16/11/0", 1: "i16/11/1"}, "i16/11/other"),
    ],
    ids=["WW-func-1", "WW-func-0", "u8-func-11", "i16-func-11"],
)
def test_the_first_byte_picks_the_variant(
    kind: str, sf: int, func: int, picked: dict[int, str], other: str
) -> None:
    context = Context(_MAC, sf, None, _NAMES)
    for byte in range(256):
        data = bytes([byte]) + bytes(20)
        action = decode_data(kind, 0, func, data, context, CORE)
        assert action.layout is not None
        assert action.layout.key == picked.get(byte, other), byte


def test_bin_and_binsimple_read_the_same_bytes_under_their_own_keys() -> None:
    context = Context(_MAC, 257, None, _NAMES)
    data = bytes.fromhex("00 01 01 00 64 00 00 2C 01 00")
    one = decode_data("bin", 0, 1, data, context, CORE)
    two = decode_data("BinSimple", 0, 1, data, context, CORE)
    assert one.layout is not None
    assert two.layout is not None
    assert (one.layout.key, two.layout.key) == ("bin/1", "BinSimple/1")
    assert (one.type, two.type) == ("bin", "BinSimple")
    assert one.layout.segments == two.layout.segments
    assert one.values == two.values
    assert one.targets == two.targets == ("leaf_0_1234_257_2_0",)
    assert one.params == two.params
    assert (one.layout.proven, two.layout.proven) == (True, False)
    reasons = [
        decode_data(kind, 0, func, raw, context, CORE).reason
        for func, raw in ((1, data[:2]), (7, data))
        for kind in ("bin", "BinSimple")
    ]
    assert reasons == [
        "data too short for the bin/1 layout",
        "data too short for the BinSimple/1 layout",
        "no bin layout for func 7",
        "no BinSimple layout for func 7",
    ]


@pytest.mark.parametrize(
    ("sf", "sub"), [(257, 2), (259, 2), (3, 0), (37, 0), (288, 0), (18, 0)]
)
def test_the_bin_mask_sub_function(sf: int, sub: int) -> None:
    for kind in ("bin", "BinSimple"):
        context = Context(_MAC, sf, None, _NAMES)
        action = decode_data(kind, 0, 0, b"\x00\x01", context, CORE)
        assert action.targets == (f"leaf_0_1234_{sf}_{sub}_0",)


def test_the_special_functions_are_read_by_member_name() -> None:
    names = Names(
        {
            "IO_VIRTUAL_IN_OUT_BIN": 500,
            "R14_BIN_IN_OUT": 501,
            "IO_TYPE_FLAG_ANALOG_I16": 502,
        },
        {},
        {},
        {},
    )
    data = bytes.fromhex("00 01 E8 03 18 FC 01 00")
    i16 = decode_data("i16", 274, 6, data, Context(_MAC, 502, None, names), CORE)
    assert i16.layout is not None
    assert i16.layout.key == "i16/6"
    moved = decode_data("i16", 274, 6, data, Context(_MAC, 18, None, names), CORE)
    assert moved.reason == "no i16 layout for special function 18"
    for sf, sub in ((500, 2), (501, 2), (257, 0)):
        context = Context(_MAC, sf, None, names)
        action = decode_data("bin", 0, 0, b"\x00\x01", context, CORE)
        assert action.targets == (f"leaf_0_1234_{sf}_{sub}_0",)


def test_the_core_registry() -> None:
    assert set(CORE.selectors) == {
        "bin",
        "BinSimple",
        "u8",
        "i16",
        "rgbw",
        "WW",
        "event",
    }
    assert sorted(CORE.members) == [
        ("special_function", name) for name in sorted(_NAMES.special_function)
    ]
    assert CORE.semantic == frozenset()


_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(
    _BUNDLE is None, reason="set AMPIO_TEST_BUNDLE to a Designer bundle"
)
def test_the_member_numbers_match_a_real_bundle() -> None:
    assert _BUNDLE is not None
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    enum = catalogue.enums["special_function"]
    assert {name: enum[name] for name in _NAMES.special_function} == dict(
        _NAMES.special_function
    )
    # The decoder refuses a catalogue that lacks a member or an action type.
    ActionDecoder(catalogue, CORE)
