"""The buzzer, roller, thermostat, DALI and group action layouts, against their
vectors."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from ampio_mqtt.logic._actions import (
    Action,
    ActionDecoder,
    ActionError,
    Group,
    encode_action,
)
from ampio_mqtt.logic._actions._action import action_head
from ampio_mqtt.logic._actions._decode import decode_data
from ampio_mqtt.logic._actions._devices import (
    DEVICES,
    DaliAmpioAddress,
    DaliCoreAddress,
    Group12,
)
from ampio_mqtt.logic._actions._layout import (
    Context,
    Layout,
    Leaf,
    Mask,
    Registry,
    Scalar,
    Segment,
    Target,
)
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._legacy import Names

_MAC = 0x1234
# The special-function members the layouts name, at their catalogue numbers.
_NAMES = Names(
    {
        "DALI_DEVICE_CNT": 260,
        "DALI_GROUP_CNT": 261,
        "DALI_BROADCAST_CNT": 262,
    },
    {},
    {},
    {},
)
# The layout keys that a record on the reference install decodes to.
_PROVEN = {"rol/0"}


@dataclass(frozen=True)
class _Vector:
    """One vector: the action's head fields, data and holder type, then what
    it decodes to."""

    kind: str  # the dispatch type, which is also the semantic type here
    dst: int
    sf: int  # the special function the destination resolves to
    func: int
    data: str  # hex
    typ: int | None = None  # the holder's type
    key: str | None = None  # None when undecoded
    function_id: int | None = None
    sub_function_id: int | None = None
    targets: tuple[Target, ...] = ()
    params: dict[str, int | float] = field(default_factory=dict)
    extra: str = ""  # hex
    reason: str | None = None


# Invented actions of a holder with user mac 0x1234, by dispatch type.
_VECTORS: dict[str, _Vector] = {
    # buzzer
    "buzzer-1": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=0,
        data="01 06 32",
        key="buzzer/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_9_0_0",),
        params={"tone_number": 6, "duration_s": 50 / 100},
    ),
    "buzzer-2": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=1,
        data="01 64 00 06 0A 32 00 08 0A 64 00 03",
        key="buzzer/1",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_9_0_0",),
        params={
            "delay_s": 100 / 100,
            "tone_number": 6,
            "speed": 10,
            "duration_s": 50 / 100,
            "tone_number_2": 8,
            "speed_2": 10,
            "duration_2_s": 100 / 100,
            "cycle_count": 3,
        },
    ),
    "buzzer-3": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=0,
        data="01 06 1D",
        key="buzzer/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_9_0_0",),
        params={"tone_number": 6, "duration_s": 29 / 100},
    ),
    "buzzer-4": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=0,
        data="01 06 32 99",
        key="buzzer/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_9_0_0",),
        params={"tone_number": 6, "duration_s": 50 / 100},
        extra="99",
    ),
    "buzzer-5": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=0,
        data="01",
        reason="data too short for the buzzer/0 layout",
    ),
    "buzzer-6": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=2,
        data="01 02 03",
        reason="no buzzer layout for func 2",
    ),
    "buzzer-high-values": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=0,
        data="81 86 FF",
        key="buzzer/0",
        function_id=0,
        sub_function_id=129,
        targets=("leaf_0_1234_9_0_0",),
        params={"tone_number": 134, "duration_s": 255 / 100},
    ),
    "buzzer-high-times": _Vector(
        "buzzer",
        dst=112,
        sf=9,
        func=1,
        data="02 00 80 86 8A 01 80 88 8B FF FF 83",
        key="buzzer/1",
        function_id=1,
        sub_function_id=2,
        targets=("leaf_0_1234_9_0_0",),
        params={
            "delay_s": 32768 / 100,
            "tone_number": 134,
            "speed": 138,
            "duration_s": 32769 / 100,
            "tone_number_2": 136,
            "speed_2": 139,
            "duration_2_s": 65535 / 100,
            "cycle_count": 131,
        },
    ),
    # BuzzerOld
    "buzzerold-1": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=0,
        data="01 06 05",
        key="BuzzerOld/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_283_0_0",),
        params={"tone_number": 6, "duration_s": 5 / 10},
    ),
    "buzzerold-2": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=0,
        data="03 20 FF",
        key="BuzzerOld/0",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_283_0_0",),
        params={"tone_number": 32, "duration_s": 255 / 10},
    ),
    "buzzerold-3": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=0,
        data="01 06 05 AA",
        key="BuzzerOld/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_283_0_0",),
        params={"tone_number": 6, "duration_s": 5 / 10},
        extra="AA",
    ),
    "buzzerold-4": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=0,
        data="01 06",
        reason="data too short for the BuzzerOld/0 layout",
    ),
    "buzzerold-5": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=1,
        data="01 06 05",
        reason="no BuzzerOld layout for func 1",
    ),
    "buzzerold-high-values": _Vector(
        "BuzzerOld",
        dst=112,
        sf=283,
        func=0,
        data="80 90 0F",
        key="BuzzerOld/0",
        function_id=0,
        sub_function_id=128,
        targets=("leaf_0_1234_283_0_0",),
        params={"tone_number": 144, "duration_s": 15 / 10},
    ),
    # rol
    "rol-1": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=0,
        data="02 01 00 00 00 3C",
        key="rol/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_5_0_0",),
        params={"delay_s": 0, "roller_time": 60},
    ),
    "rol-2": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=0,
        data="01 03 96 00 00 1E",
        key="rol/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_5_0_0", "leaf_0_1234_5_0_1"),
        params={"delay_s": 150 / 100, "roller_time": 30},
    ),
    "rol-3": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=1,
        data="00 01 C8 00 32 00 00",
        key="rol/1/set",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_5_0_0",),
        params={
            "delay_s": 200 / 100,
            "roller_position_percent": 50,
            "slat_position_percent": 0,
            "next_roller_delay_s": 0,
        },
    ),
    "rol-4": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=1,
        data="01 01 00 00 0A 05 1D",
        key="rol/1/step",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_5_0_0",),
        params={
            "delay_s": 0,
            "roller_step_percent": 10,
            "slat_step_percent": 5,
            "next_roller_delay_s": 29 / 100,
        },
    ),
    "rol-5": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=0,
        data="08 01 00 00 00 00 00",
        key="rol/0",
        function_id=0,
        sub_function_id=8,
        targets=("leaf_0_1234_5_0_0",),
        params={"delay_s": 0, "roller_time": 0},
    ),
    "rol-6": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=0,
        data="08 01",
        reason="data too short for the rol/0 layout",
    ),
    "rol-7": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=2,
        data="00 01",
        reason="no rol layout for func 2",
    ),
    "rol-high-values": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=0,
        data="8A 81 00 00 80 FF",
        key="rol/0",
        function_id=0,
        sub_function_id=138,
        targets=("leaf_0_1234_5_0_0", "leaf_0_1234_5_0_7"),
        params={"delay_s": 8388608 / 100, "roller_time": 255},
    ),
    "rol-set-high-values": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=1,
        data="00 01 00 80 C8 80 FF",
        key="rol/1/set",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_5_0_0",),
        params={
            "delay_s": 32768 / 100,
            "roller_position_percent": 200,
            "slat_position_percent": 128,
            "next_roller_delay_s": 255 / 100,
        },
    ),
    "rol-step-high-values": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=1,
        data="FF 01 01 80 80 81 80",
        key="rol/1/step",
        function_id=1,
        sub_function_id=255,
        targets=("leaf_0_1234_5_0_0",),
        params={
            "delay_s": 32769 / 100,
            "roller_step_percent": 128,
            "slat_step_percent": 129,
            "next_roller_delay_s": 128 / 100,
        },
    ),
    "rol-no-variant-byte": _Vector(
        "rol",
        dst=0,
        sf=5,
        func=1,
        data="",
        reason="data too short for the rol/1/step layout",
    ),
    # mrt
    "mrt-1": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="07 01 D9 04 E8 03 00 00 00 00",
        typ=19,
        key="mrt/0/typ19-21",
        function_id=0,
        sub_function_id=7,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_c": (1241 - 1000) / 10,
            "temperature_after_delay_c": (1000 - 1000) / 10,
            "delay_min": 0 / 6000,
            "duration_min": 0 / 6000,
        },
    ),
    "mrt-2": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="00 05 00 00 00 E2 04 B0 04 70 17 E0 2E",
        typ=23,
        key="mrt/0/typ23",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_13_0_0", "leaf_0_1234_13_0_2"),
        params={
            "temperature_c": (1250 - 1000) / 10,
            "temperature_after_delay_c": (1200 - 1000) / 10,
            "delay_min": 6000 / 6000,
            "duration_min": 12000 / 6000,
        },
    ),
    "mrt-3": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=1,
        data="02 03 00 E2 04 0A 32",
        typ=22,
        key="mrt/1/typ22",
        function_id=1,
        sub_function_id=2,
        targets=("leaf_0_1234_13_0_0", "leaf_0_1234_13_0_1"),
        params={
            "temperature_limit_c": (1250 - 1000) / 10,
            "step_c": 10 / 10,
            "interval_s": 50 / 100,
        },
    ),
    "mrt-4": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=1,
        data="00 01 00 00 00 F0 00 05 0A",
        typ=24,
        key="mrt/1/other",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_limit_c": 240 / 10,
            "step_c": 5 / 10,
            "interval_s": 10 / 100,
        },
    ),
    "mrt-5": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="07 01 D9 04 E8 03 00 00 00 00",
        key="mrt/0/other",
        function_id=0,
        sub_function_id=7,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_c": 1241 / 10,
            "temperature_after_delay_c": 1000 / 10,
            "delay_min": 0 / 6000,
            "duration_min": 0 / 6000,
        },
    ),
    "mrt-6": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="07 03 00 D9 04 E8 03 00 00 00 00",
        typ=19,
        key="mrt/0/typ19-21",
        function_id=0,
        sub_function_id=7,
        targets=("leaf_0_1234_13_0_0", "leaf_0_1234_13_0_1"),
        params={
            "temperature_c": (1241 - 1000) / 10,
            "temperature_after_delay_c": (1000 - 1000) / 10,
            "delay_min": 0 / 6000,
            "duration_min": 0 / 6000,
        },
    ),
    "mrt-7": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="00 01 D9 04",
        typ=19,
        reason="data too short for the mrt/0/typ19-21 layout",
    ),
    "mrt-8": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=2,
        data="00 01",
        typ=19,
        reason="no mrt layout for func 2",
    ),
    "mrt-limit-typ21": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=1,
        data="01 01 D9 04 05 1D",
        typ=21,
        key="mrt/1/typ19-21",
        function_id=1,
        sub_function_id=1,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_limit_c": (1241 - 1000) / 10,
            "step_c": 5 / 10,
            "interval_s": 29 / 100,
        },
    ),
    "mrt-eco-typ22": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="03 01 00 FF FF 00 00 00 80 FF FF",
        typ=22,
        key="mrt/0/typ22",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_c": (-1 - 1000) / 10,
            "temperature_after_delay_c": (0 - 1000) / 10,
            "delay_min": 32768 / 6000,
            "duration_min": 65535 / 6000,
        },
    ),
    "mrt-limit-typ23": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=1,
        data="03 0F 00 00 00 00 80 80 FF",
        typ=23,
        key="mrt/1/typ23",
        function_id=1,
        sub_function_id=3,
        targets=(
            "leaf_0_1234_13_0_0",
            "leaf_0_1234_13_0_1",
            "leaf_0_1234_13_0_2",
            "leaf_0_1234_13_0_3",
        ),
        params={
            "temperature_limit_c": (-32768 - 1000) / 10,
            "step_c": 128 / 10,
            "interval_s": 255 / 100,
        },
    ),
    "mrt-negative-other": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=0,
        data="07 01 00 00 00 CE FF 00 00 00 00 00 00",
        key="mrt/0/other",
        function_id=0,
        sub_function_id=7,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_c": -50 / 10,
            "temperature_after_delay_c": 0 / 10,
            "delay_min": 0 / 6000,
            "duration_min": 0 / 6000,
        },
    ),
    "mrt-negative-limit-other": _Vector(
        "mrt",
        dst=32,
        sf=13,
        func=1,
        data="00 01 00 80 05 0A",
        typ=4,
        key="mrt/1/other",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_13_0_0",),
        params={
            "temperature_limit_c": -32768 / 10,
            "step_c": 5 / 10,
            "interval_s": 10 / 100,
        },
    ),
    # dali
    "dali-1": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="0A 80 00",
        key="dali/0/dapc",
        function_id=0,
        sub_function_id=1000,
        targets=("leaf_0_1234_260_0_5",),
        params={"level": 128},
    ),
    "dali-2": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="81 00 07",
        key="dali/0/command",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_261_0_0",),
    ),
    "dali-3": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="03 40 00",
        key="dali/0/command",
        function_id=0,
        sub_function_id=64,
        targets=("leaf_0_1234_260_0_1",),
    ),
    "dali-4": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=6,
        data="00 85 FF",
        key="dali/6",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_262_0_0",),
        params={"level": 255},
    ),
    "dali-5": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=8,
        data="45 03 0A",
        key="dali/8",
        function_id=2,
        sub_function_id=3,
        targets=("leaf_0_1234_261_0_5",),
        params={"interval_s": 10 / 10},
    ),
    "dali-6": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=1,
        data="01 02 FF 00 00 80",
        key="dali/1/rgbw",
        function_id=4,
        sub_function_id=1,
        targets=("leaf_0_1234_260_0_2",),
        params={"red": 255, "green": 0, "blue": 0, "white": 128},
    ),
    "dali-7": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=10,
        data="01 41 02 05 EE",
        key="dali/10",
        function_id=3,
        sub_function_id=1,
        targets=("leaf_0_1234_261_0_1",),
        params={"operation_code": 2, "interval_s": 5 / 10},
        extra="EE",
    ),
    "dali-8": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="0A 80",
        reason="data too short for the dali/0/dapc layout",
    ),
    "dali-warmth": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=1,
        data="00 02 6C 07",
        key="dali/1/warmth",
        function_id=4,
        sub_function_id=0,
        targets=("leaf_0_1234_260_0_2",),
        params={"color_temperature_k": 1900},
    ),
    "dali-warmth-high": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=1,
        data="00 3F 00 80",
        key="dali/1/warmth",
        function_id=4,
        sub_function_id=0,
        targets=("leaf_0_1234_260_0_63",),
        params={"color_temperature_k": 32768},
    ),
    "dali-rgbw-high": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=1,
        data="01 C5 80 90 A0 B0",
        key="dali/1/rgbw",
        function_id=4,
        sub_function_id=1,
        targets=("leaf_0_1234_262_0_0",),
        params={"red": 128, "green": 144, "blue": 160, "white": 176},
    ),
    "dali-extended-other": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=1,
        data="02 7F AA BB",
        key="dali/1/other",
        function_id=4,
        sub_function_id=2,
        targets=("leaf_0_1234_261_0_15",),
        extra="AA BB",
    ),
    "dali-core-broadcast": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="FF 05 00",
        key="dali/0/command",
        function_id=0,
        sub_function_id=5,
        targets=("leaf_0_1234_262_0_0",),
    ),
    "dali-core-high-command": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="FD 80 00",
        key="dali/0/command",
        function_id=0,
        sub_function_id=128,
        targets=("leaf_0_1234_261_0_14",),
    ),
    "dali-cyclic-high": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=8,
        data="3F 80 FF",
        key="dali/8",
        function_id=2,
        sub_function_id=128,
        targets=("leaf_0_1234_260_0_63",),
        params={"interval_s": 255 / 10},
    ),
    "dali-inc-dec-high": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=10,
        data="80 C0 80 80",
        key="dali/10",
        function_id=3,
        sub_function_id=128,
        targets=("leaf_0_1234_262_0_0",),
        params={"operation_code": 128, "interval_s": 128 / 10},
    ),
    "dali-func": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=2,
        data="00 00 00",
        reason="no dali layout for func 2",
    ),
    "dali-no-data": _Vector(
        "dali",
        dst=112,
        sf=51,
        func=0,
        data="",
        reason="data too short for the dali/0/dapc layout",
    ),
    # GroupControl
    "group-1": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="00 21 05 00 FF",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=0,
        targets=(Group(517),),
        params={"kind": 1, "attribute": 0, "value": 255},
    ),
    "group-2": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="01 02 FF 00 80",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=1,
        targets=(Group(255),),
        params={"kind": 2, "attribute": 0, "value": 128},
    ),
    "group-3": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="00 F1 FF 00 FF",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=0,
        targets=(Group(4095),),
        params={"kind": 1, "attribute": 0, "value": 255},
    ),
    "group-4": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=3,
        data="00 21 05 00 FF",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=0,
        targets=(Group(517),),
        params={"kind": 1, "attribute": 0, "value": 255},
    ),
    "group-5": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="00 21 05 00 FF AA",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=0,
        targets=(Group(517),),
        params={"kind": 1, "attribute": 0, "value": 255},
        extra="AA",
    ),
    "group-6": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="01 02",
        reason="data too short for the GroupControl/any layout",
    ),
    "group-high-values": _Vector(
        "GroupControl",
        dst=355,
        sf=99,
        func=0,
        data="80 0F 00 80 80",
        key="GroupControl/any",
        function_id=0,
        sub_function_id=128,
        targets=(Group(0),),
        params={"kind": 15, "attribute": 128, "value": 128},
    ),
}

# Every layout key of the buzzer, BuzzerOld, rol, mrt, dali and GroupControl
# tables.
_KEYS = {
    "buzzer/0",
    "buzzer/1",
    "BuzzerOld/0",
    "rol/0",
    "rol/1/set",
    "rol/1/step",
    "mrt/0/typ19-21",
    "mrt/0/typ22",
    "mrt/0/typ23",
    "mrt/0/other",
    "mrt/1/typ19-21",
    "mrt/1/typ22",
    "mrt/1/typ23",
    "mrt/1/other",
    "dali/0/dapc",
    "dali/0/command",
    "dali/6",
    "dali/8",
    "dali/10",
    "dali/1/warmth",
    "dali/1/rgbw",
    "dali/1/other",
    "GroupControl/any",
}


def _decode(vector: _Vector) -> Action:
    context = Context(_MAC, vector.sf, vector.typ, _NAMES)
    data = bytes.fromhex(vector.data)
    return decode_data(vector.kind, vector.dst, vector.func, data, context, DEVICES)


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
    if vector.key is None:
        assert action.extra == data
        assert action.opaque == frozenset({"data"})
    else:
        assert action.extra == bytes.fromhex(vector.extra)
        assert action.opaque == frozenset()
    assert encode_action(action, DEVICES) == action_head(vector.dst, vector.func) + data


def test_the_vectors_reach_every_layout_key() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    assert {layout.key for layout in layouts} == _KEYS
    for layout in layouts:
        assert layout.proven == (layout.key in _PROVEN), layout.key
        _check_layout(layout, DEVICES)


def test_a_width_from_the_data_length_is_a_mask_before_fixed_fields() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    for layout in layouts:
        rests = [s for s in layout.segments if s.width is None]
        assert all(isinstance(s, Mask) for s in rests), layout.key


def test_the_buzzer_target_is_a_leaf_that_no_byte_names() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    buzzers = [lay for lay in layouts if lay.type in ("buzzer", "BuzzerOld")]
    assert buzzers
    for layout in buzzers:
        leaves = [s for s in layout.segments if isinstance(s, Leaf)]
        assert leaves == [Leaf(None, 0, 0)], layout.key


# The scalars that the tables read as signed (i16le), by layout key. Every other
# scalar, the function and sub-function ids included, reads unsigned.
_SIGNED = {
    **{
        f"mrt/0/{suffix}": {"temperature_c", "temperature_after_delay_c"}
        for suffix in ("typ19-21", "typ22", "typ23", "other")
    },
    **{
        f"mrt/1/{suffix}": {"temperature_limit_c"}
        for suffix in ("typ19-21", "typ22", "typ23", "other")
    },
}


def test_every_scalar_reads_with_the_signedness_of_its_table() -> None:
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
            vector.kind, vector.dst, vector.func, data, action.context, DEVICES
        )
        assert again.layout == layout, name
        negative = {n for n, v in again.fields.items() if v < 0}
        assert negative == _SIGNED.get(layout.key, set()), name


@pytest.mark.parametrize(
    ("kind", "sf", "func", "picked", "other"),
    [
        ("rol", 5, 1, {0: "rol/1/set"}, "rol/1/step"),
        ("dali", 51, 1, {0: "dali/1/warmth", 1: "dali/1/rgbw"}, "dali/1/other"),
        (
            "dali",
            51,
            0,
            {n: "dali/0/command" for n in range(1, 256, 2)},
            "dali/0/dapc",
        ),
    ],
    ids=["rol-func-1", "dali-func-1", "dali-func-0"],
)
def test_the_first_byte_picks_the_variant(
    kind: str, sf: int, func: int, picked: dict[int, str], other: str
) -> None:
    context = Context(_MAC, sf, None, _NAMES)
    for byte in range(256):
        data = bytes([byte]) + bytes(20)
        action = decode_data(kind, 0, func, data, context, DEVICES)
        assert action.layout is not None
        assert action.layout.key == picked.get(byte, other), byte


def test_the_holder_type_picks_the_thermostat_class() -> None:
    # A raw temperature of 1000 at the first temperature field of each func.
    data = {
        0: bytes.fromhex("00 01 E8 03 E8 03 00 00 00 00"),
        1: bytes.fromhex("00 01 E8 03 05 0A"),
    }
    name = {0: "temperature_c", 1: "temperature_limit_c"}
    for typ in [None, *range(256)]:
        if typ is not None and 19 <= typ <= 21:
            suffix = "typ19-21"
        elif typ in (22, 23):
            suffix = f"typ{typ}"
        else:
            suffix = "other"
        shown = 100.0 if suffix == "other" else 0.0
        context = Context(_MAC, 13, typ, _NAMES)
        for func in (0, 1):
            action = decode_data("mrt", 32, func, data[func], context, DEVICES)
            assert action.layout is not None
            assert action.layout.key == f"mrt/{func}/{suffix}", typ
            assert action.params[name[func]] == shown, typ


def _dali_key(sf: int, io: int) -> str:
    return f"leaf_0_1234_{sf}_0_{io}"


def test_the_core_address_names_a_device_a_group_or_every_device() -> None:
    context = Context(_MAC, 51, None, _NAMES)
    for byte in range(256):
        if byte >= 0xFE:
            expected = _dali_key(262, 0)
        elif byte >= 0x80:
            expected = _dali_key(261, byte // 2 % 16)
        else:
            expected = _dali_key(260, byte // 2)
        action = decode_data("dali", 112, 0, bytes([byte, 0, 0]), context, DEVICES)
        assert action.targets == (expected,), byte


def test_the_ampio_address_names_a_device_a_group_or_every_device() -> None:
    context = Context(_MAC, 51, None, _NAMES)
    for byte in range(256):
        if byte >= 0x80:
            expected = _dali_key(262, 0)
        elif byte >= 0x40:
            expected = _dali_key(261, byte % 16)
        else:
            expected = _dali_key(260, byte)
        action = decode_data("dali", 112, 6, bytes([0, byte, 0]), context, DEVICES)
        assert action.targets == (expected,), byte


def test_the_s_bit_cannot_change_under_a_decoded_layout() -> None:
    context = Context(_MAC, 51, None, _NAMES)
    action = decode_data("dali", 112, 0, bytes.fromhex("0A 80 00"), context, DEVICES)
    assert action.layout is not None
    bad = replace(action, values=(0x0B, *action.values[1:]))
    with pytest.raises(ActionError, match="do not read back as the dali/0/dapc"):
        encode_action(bad, DEVICES)


def test_the_group_control_func_nibble_picks_nothing() -> None:
    context = Context(_MAC, 99, None, _NAMES)
    data = bytes.fromhex("00 21 05 00 FF")
    for func in range(16):
        action = decode_data("GroupControl", 355, func, data, context, DEVICES)
        assert action.layout is not None
        assert action.layout.key == "GroupControl/any"
        assert (action.func, action.function_id) == (func, 0)
        assert encode_action(action, DEVICES) == action_head(355, func) + data


# A reference to the segment protocol, so a segment that stops conforming fails
# type checking here.
def _segments() -> list[Segment]:
    return [DaliCoreAddress(), DaliAmpioAddress(), Group12("kind")]


def test_the_family_segments_keep_their_raw_bytes() -> None:
    assert [s.width for s in _segments()] == [1, 1, 2]
    assert [s.name for s in _segments()] == [None, None, None]
    for segment, raw in zip(_segments(), (b"\x0b", b"\xc5", b"\x2a\x05"), strict=True):
        assert segment.write(segment.read(raw)) == raw


def test_group12_splits_the_first_byte() -> None:
    segment = Group12("kind")
    context = Context(_MAC, 99, None, _NAMES)
    value = segment.read(b"\xa3\x07")
    view = segment.view(value, context, {})
    assert (view.targets, view.params) == ((Group(0xA07),), {"kind": 3})


@pytest.mark.parametrize(
    ("segment", "value", "top"),
    [
        (DaliCoreAddress(), -1, 255),
        (DaliCoreAddress(), 256, 255),
        (DaliAmpioAddress(), -1, 255),
        (DaliAmpioAddress(), 256, 255),
        (Group12("kind"), -1, 65535),
        (Group12("kind"), 65536, 65535),
    ],
)
def test_a_family_segment_writes_only_what_fits_its_bytes(
    segment: Segment, value: int, top: int
) -> None:
    with pytest.raises(ActionError, match=f"from 0 to {top}, not {value}"):
        segment.write(value)


@pytest.mark.parametrize("value", [b"\x01", None])
@pytest.mark.parametrize("segment", _segments())
def test_a_family_segment_refuses_what_is_not_an_integer(
    segment: Segment, value: bytes | None
) -> None:
    context = Context(_MAC, 51, None, _NAMES)
    with pytest.raises(ActionError, match="needs an integer"):
        segment.write(value)
    with pytest.raises(ActionError, match="needs an integer"):
        segment.view(value, context, {})


def test_the_dali_special_functions_are_read_by_member_name() -> None:
    names = Names(
        {"DALI_DEVICE_CNT": 500, "DALI_GROUP_CNT": 501, "DALI_BROADCAST_CNT": 502},
        {},
        {},
        {},
    )
    context = Context(_MAC, 51, None, names)
    targets = [
        decode_data("dali", 112, 6, bytes([0, byte, 0]), context, DEVICES).targets
        for byte in (0x05, 0x45, 0x85)
    ]
    assert targets == [
        ("leaf_0_1234_500_0_5",),
        ("leaf_0_1234_501_0_5",),
        ("leaf_0_1234_502_0_0",),
    ]


def test_the_devices_registry() -> None:
    assert set(DEVICES.selectors) == {
        "buzzer",
        "BuzzerOld",
        "rol",
        "mrt",
        "dali",
        "GroupControl",
    }
    assert sorted(DEVICES.members) == [
        ("special_function", name) for name in sorted(_NAMES.special_function)
    ]
    assert DEVICES.semantic == frozenset()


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
    ActionDecoder(catalogue, DEVICES)
