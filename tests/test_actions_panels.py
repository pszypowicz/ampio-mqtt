"""The panel backlight, light, screen, icon and key-lock action layouts, against
their vectors."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ampio_mqtt.logic._actions import Action, ActionDecoder, encode_action
from ampio_mqtt.logic._actions._action import action_head
from ampio_mqtt.logic._actions._decode import decode_data
from ampio_mqtt.logic._actions._layout import (
    Context,
    Layout,
    Leaf,
    Mask,
    Registry,
    Scalar,
)
from ampio_mqtt.logic._actions._panels import PANELS
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._legacy import Names

_MAC = 0x1234
# The special-function members the layouts name, at their catalogue numbers.
_NAMES = Names({"LCD_SET_SC_NO": 292, "LCD_SET_MULTIZONE": 293}, {}, {}, {})
# The layout keys that a record on the reference install decodes to.
_PROVEN = {"BackLightRGWB/0", "lightPercentNoLcd/0"}


@dataclass(frozen=True)
class _Vector:
    """One vector: the action's head fields and data, then what it decodes to."""

    kind: str  # the dispatch type
    dst: int
    sf: int  # the special function the destination resolves to
    func: int
    data: str  # hex
    semantic: str | None = None  # the semantic type; None when it is ``kind``
    key: str | None = None  # None when undecoded
    function_id: int | None = None
    sub_function_id: int | None = None
    targets: tuple[str, ...] = ()
    params: dict[str, int | float] = field(default_factory=dict)
    extra: str = ""  # hex
    reason: str | None = None


# Invented actions of a holder with user mac 0x1234, by dispatch type.
_VECTORS: dict[str, _Vector] = {
    # BackLightRGWB
    "backlight-1": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="01 FF 80 00 C8 05 01",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_7_0_0", "leaf_0_1234_7_0_2", "leaf_0_1234_7_0_8"),
        params={"red": 255, "green": 128, "blue": 0, "white": 200},
    ),
    "backlight-2": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="00 00 00 00 00 01",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_7_0_0",),
        params={"red": 0, "green": 0, "blue": 0, "white": 0},
    ),
    "backlight-3": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="03 00 00 FF 10 00 00 80",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_7_0_23",),
        params={"red": 0, "green": 0, "blue": 255, "white": 16},
    ),
    "backlight-4": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="02 10 20 30 40",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=2,
        params={"red": 16, "green": 32, "blue": 48, "white": 64},
    ),
    "backlight-5": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="07 00 00 00 00 00",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=7,
        params={"red": 0, "green": 0, "blue": 0, "white": 0},
    ),
    "backlight-6": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="02 10 20",
        reason="data too short for the BackLightRGWB/0 layout",
    ),
    "backlight-7": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=3,
        data="01 FF 00 00 00 01 00",
        reason="no BackLightRGWB layout for func 3",
    ),
    "backlight-high-values": _Vector(
        "BackLightRGWB",
        dst=80,
        sf=7,
        func=0,
        data="FF 80 80 80 80 80",
        key="BackLightRGWB/0",
        function_id=0,
        sub_function_id=255,
        targets=("leaf_0_1234_7_0_7",),
        params={"red": 128, "green": 128, "blue": 128, "white": 128},
    ),
    # BackLightRgbOld
    "backlight-old-1": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="01 00 FF 00 03",
        key="BackLightRgbOld/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_284_0_0", "leaf_0_1234_284_0_1"),
        params={"red": 0, "green": 255, "blue": 0},
    ),
    "backlight-old-2": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="00 12 34 56 01",
        key="BackLightRgbOld/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_284_0_0",),
        params={"red": 18, "green": 52, "blue": 86},
    ),
    "backlight-old-3": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="02 00 00 00 00 01",
        key="BackLightRgbOld/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_284_0_8",),
        params={"red": 0, "green": 0, "blue": 0},
    ),
    "backlight-old-4": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="03 01 02 03",
        key="BackLightRgbOld/0",
        function_id=0,
        sub_function_id=3,
        params={"red": 1, "green": 2, "blue": 3},
    ),
    "backlight-old-5": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="01 AA",
        reason="data too short for the BackLightRgbOld/0 layout",
    ),
    "backlight-old-6": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=1,
        data="01 00 FF 00 03",
        reason="no BackLightRgbOld layout for func 1",
    ),
    "backlight-old-high-values": _Vector(
        "BackLightRgbOld",
        dst=80,
        sf=284,
        func=0,
        data="81 80 90 A0 00 80",
        key="BackLightRgbOld/0",
        function_id=0,
        sub_function_id=129,
        targets=("leaf_0_1234_284_0_15",),
        params={"red": 128, "green": 144, "blue": 160},
    ),
    # StatusLightRGB
    "status-light-1": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=0,
        data="02 00 00 00 81",
        key="StatusLightRGB/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_8_0_0", "leaf_0_1234_8_0_7"),
        params={"red": 0, "green": 0, "blue": 0},
    ),
    "status-light-2": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=0,
        data="01 FF 00 00 00 02",
        key="StatusLightRGB/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_8_0_9",),
        params={"red": 255, "green": 0, "blue": 0},
    ),
    "status-light-3": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=0,
        data="00 FF 00 00",
        key="StatusLightRGB/0",
        function_id=0,
        sub_function_id=0,
        params={"red": 255, "green": 0, "blue": 0},
    ),
    "status-light-4": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=0,
        data="01 FF 00",
        reason="data too short for the StatusLightRGB/0 layout",
    ),
    "status-light-5": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=2,
        data="02 00 00 00 81",
        reason="no StatusLightRGB layout for func 2",
    ),
    "status-light-high-values": _Vector(
        "StatusLightRGB",
        dst=96,
        sf=8,
        func=0,
        data="C0 00 FF 80 FF",
        key="StatusLightRGB/0",
        function_id=0,
        sub_function_id=192,
        targets=tuple(f"leaf_0_1234_8_0_{io}" for io in range(8)),
        params={"red": 0, "green": 255, "blue": 128},
    ),
    # lightPercent
    "light-percent-1": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=0,
        data="64 32 0A",
        key="lightPercent/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_289_0_0",),
        params={
            "backlight_percent": 100,
            "status_light_percent": 50,
            "lcd_percent": 10,
        },
    ),
    "light-percent-2": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=0,
        data="00 65 FF",
        key="lightPercent/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_289_0_0",),
        params={
            "backlight_percent": 0,
            "status_light_percent": 101,
            "lcd_percent": 255,
        },
    ),
    "light-percent-3": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=0,
        data="64 32 0A FF",
        key="lightPercent/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_289_0_0",),
        params={
            "backlight_percent": 100,
            "status_light_percent": 50,
            "lcd_percent": 10,
        },
        extra="FF",
    ),
    "light-percent-4": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=0,
        data="64 32",
        reason="data too short for the lightPercent/0 layout",
    ),
    "light-percent-5": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=2,
        data="64 32 0A",
        reason="no lightPercent layout for func 2",
    ),
    "light-percent-high-values": _Vector(
        "lightPercent",
        dst=176,
        sf=289,
        func=0,
        data="80 C8 00",
        key="lightPercent/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_289_0_0",),
        params={
            "backlight_percent": 128,
            "status_light_percent": 200,
            "lcd_percent": 0,
        },
    ),
    # lightPercentNoLcd
    "light-percent-no-lcd-1": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=0,
        data="64 00",
        key="lightPercentNoLcd/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_290_0_0",),
        params={"backlight_percent": 100, "status_light_percent": 0},
    ),
    "light-percent-no-lcd-2": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=0,
        data="50 50 50",
        key="lightPercentNoLcd/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_290_0_0",),
        params={"backlight_percent": 80, "status_light_percent": 80},
        extra="50",
    ),
    "light-percent-no-lcd-3": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=0,
        data="50",
        reason="data too short for the lightPercentNoLcd/0 layout",
    ),
    "light-percent-no-lcd-4": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=0,
        data="",
        reason="data too short for the lightPercentNoLcd/0 layout",
    ),
    "light-percent-no-lcd-5": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=1,
        data="64 64",
        reason="no lightPercentNoLcd layout for func 1",
    ),
    "light-percent-no-lcd-high-values": _Vector(
        "lightPercentNoLcd",
        dst=176,
        sf=290,
        func=0,
        data="FF 80",
        key="lightPercentNoLcd/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_290_0_0",),
        params={"backlight_percent": 255, "status_light_percent": 128},
    ),
    # LcdSetScNoAndMultizone
    "lcd-screen-zone-1": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="01 05",
        semantic="LcdSetScNo",
        key="LcdSetScNo/1",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_292_0_0",),
        params={"screen_number": 5},
    ),
    "lcd-screen-zone-2": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=3,
        data="01 02 FF",
        semantic="LcdSetScNo",
        key="LcdSetScNo/1",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_292_0_0",),
        params={"screen_number": 2},
        extra="FF",
    ),
    "lcd-screen-zone-3": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 00 01 07 AA 00 00 00",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 1, "zone_number": 7},
    ),
    "lcd-screen-zone-4": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 01 02 00 05 00 00 80",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/1",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 2, "zone_mask": 0x80000005},
    ),
    "lcd-screen-zone-5": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0A 00 D2 04 00",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/10",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 0, "temperature_c": (1234 - 1000) / 10},
    ),
    "lcd-screen-zone-6": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0C 01 9C FF 05",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/12",
        function_id=0,
        sub_function_id=5,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 1, "lower_limit_c": (-100 - 1000) / 10, "step_c": 5 / 10},
    ),
    "lcd-screen-zone-7": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0B 00",
        reason="data too short for the LcdSetMultizone/0/11 layout",
    ),
    "lcd-screen-zone-8a": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 05 01 03",
        reason="no LcdSetMultizone layout for selector 5",
    ),
    "lcd-screen-zone-8b": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="02 01",
        reason="no LcdSetScNoAndMultizone layout for selector 2",
    ),
    "lcd-screen-zone-empty": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="",
        reason="data too short for the LcdSetScNoAndMultizone layout",
    ),
    "lcd-screen-zone-lone-zero": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00",
        reason="data too short for the LcdSetMultizone/0 layout",
    ),
    "lcd-screen-zone-lone-one": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="01",
        reason="data too short for the LcdSetScNo/1 layout",
    ),
    "lcd-zone-mask-2": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 02 01 00 03 00 00 00",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/2",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 1, "zone_mask": 3},
    ),
    "lcd-zone-upper-limit": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0B 00 E7 04 05",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/11",
        function_id=0,
        sub_function_id=4,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 0, "upper_limit_c": (1255 - 1000) / 10, "step_c": 5 / 10},
    ),
    "lcd-screen-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="01 FF",
        semantic="LcdSetScNo",
        key="LcdSetScNo/1",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_292_0_0",),
        params={"screen_number": 255},
    ),
    "lcd-zone-number-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 00 80 9F 00 00 00 00",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 128, "zone_number": 159},
    ),
    "lcd-zone-mask-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 02 FF 80 FF FF FF FF",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/2",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 255, "zone_mask": 0xFFFFFFFF},
    ),
    "lcd-zone-temperature-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0A 81 00 80 7E",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/10",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_293_0_0",),
        params={"lcd_line": 129, "temperature_c": (-32768 - 1000) / 10},
    ),
    "lcd-zone-upper-limit-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0B 90 FF FF FF",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/11",
        function_id=0,
        sub_function_id=4,
        targets=("leaf_0_1234_293_0_0",),
        params={
            "lcd_line": 144,
            "upper_limit_c": (-1 - 1000) / 10,
            "step_c": 255 / 10,
        },
    ),
    "lcd-zone-lower-limit-high-values": _Vector(
        "LcdSetScNoAndMultizone",
        dst=160,
        sf=291,
        func=0,
        data="00 0C 82 00 80 81",
        semantic="LcdSetMultizone",
        key="LcdSetMultizone/0/12",
        function_id=0,
        sub_function_id=5,
        targets=("leaf_0_1234_293_0_0",),
        params={
            "lcd_line": 130,
            "lower_limit_c": (-32768 - 1000) / 10,
            "step_c": 129 / 10,
        },
    ),
    # LcdIcons
    "lcd-icons-1": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="01 02 05",
        key="LcdIcons/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_63_0_8", "leaf_0_1234_63_0_10"),
        params={"screen_number": 2},
    ),
    "lcd-icons-2": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="03 00 30",
        key="LcdIcons/0",
        function_id=0,
        sub_function_id=3,
        targets=("leaf_0_1234_63_0_4", "leaf_0_1234_63_0_5"),
        params={"screen_number": 0},
    ),
    "lcd-icons-3": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="00 00 11",
        key="LcdIcons/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_63_0_0", "leaf_0_1234_63_0_4"),
        params={"screen_number": 0},
    ),
    "lcd-icons-4": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="01 01 01 EE",
        key="LcdIcons/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_63_0_4",),
        params={"screen_number": 1},
        extra="EE",
    ),
    "lcd-icons-5": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="01 02",
        reason="data too short for the LcdIcons/0 layout",
    ),
    "lcd-icons-6": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=1,
        data="01 02 05",
        reason="no LcdIcons layout for func 1",
    ),
    "lcd-icons-high-values": _Vector(
        "LcdIcons",
        dst=0,
        sf=63,
        func=0,
        data="80 FF 80",
        key="LcdIcons/0",
        function_id=0,
        sub_function_id=128,
        targets=("leaf_0_1234_63_0_1027",),
        params={"screen_number": 255},
    ),
    # KeyLock
    "key-lock-1": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="01 32 00",
        key="KeyLock/0",
        function_id=0,
        sub_function_id=1,
        targets=("leaf_0_1234_47_0_0",),
        params={"duration_s": 50 / 100},
    ),
    "key-lock-2": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="02 1D 00",
        key="KeyLock/0",
        function_id=0,
        sub_function_id=2,
        targets=("leaf_0_1234_47_0_0",),
        params={"duration_s": 29 / 100},
    ),
    "key-lock-3": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="00 FF FF 07",
        key="KeyLock/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_47_0_0",),
        params={"duration_s": 65535 / 100},
        extra="07",
    ),
    "key-lock-4": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="05 00 00",
        key="KeyLock/0",
        function_id=0,
        sub_function_id=5,
        targets=("leaf_0_1234_47_0_0",),
        params={"duration_s": 0 / 100},
    ),
    "key-lock-5": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="01 0A",
        reason="data too short for the KeyLock/0 layout",
    ),
    "key-lock-6": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=2,
        data="01 32 00",
        reason="no KeyLock layout for func 2",
    ),
    "key-lock-high-values": _Vector(
        "KeyLock",
        dst=303,
        sf=47,
        func=0,
        data="FF 00 80",
        key="KeyLock/0",
        function_id=0,
        sub_function_id=255,
        targets=("leaf_0_1234_47_0_0",),
        params={"duration_s": 32768 / 100},
    ),
}

# Every layout key of the BackLightRGWB, BackLightRgbOld, StatusLightRGB,
# lightPercent, lightPercentNoLcd, LcdSetScNoAndMultizone, LcdIcons and KeyLock
# tables.
_KEYS = {
    "BackLightRGWB/0",
    "BackLightRgbOld/0",
    "StatusLightRGB/0",
    "lightPercent/0",
    "lightPercentNoLcd/0",
    "LcdSetScNo/1",
    "LcdSetMultizone/0/0",
    "LcdSetMultizone/0/1",
    "LcdSetMultizone/0/2",
    "LcdSetMultizone/0/10",
    "LcdSetMultizone/0/11",
    "LcdSetMultizone/0/12",
    "LcdIcons/0",
    "KeyLock/0",
}

# The dispatch types whose one layout is func 0, by the special function a
# vector resolves to.
_FUNC_0 = {
    "BackLightRGWB": 7,
    "BackLightRgbOld": 284,
    "StatusLightRGB": 8,
    "lightPercent": 289,
    "lightPercentNoLcd": 290,
    "LcdIcons": 63,
    "KeyLock": 47,
}


def _decode(vector: _Vector) -> Action:
    context = Context(_MAC, vector.sf, None, _NAMES)
    data = bytes.fromhex(vector.data)
    return decode_data(vector.kind, vector.dst, vector.func, data, context, PANELS)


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
    assert action.type == (vector.semantic or vector.kind)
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
    assert encode_action(action, PANELS) == action_head(vector.dst, vector.func) + data


def test_the_vectors_reach_every_layout_key() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    assert {layout.key for layout in layouts} == _KEYS
    for layout in layouts:
        assert layout.proven == (layout.key in _PROVEN), layout.key
        _check_layout(layout, PANELS)


def test_a_width_from_the_data_length_is_a_mask_before_fixed_fields() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    for layout in layouts:
        rests = [s for s in layout.segments if s.width is None]
        assert all(isinstance(s, Mask) for s in rests), layout.key


# The fixed target of each layout that no byte names, by layout key.
_LEAVES = {
    "lightPercent/0": Leaf(None, 0, 0),
    "lightPercentNoLcd/0": Leaf(None, 0, 0),
    "KeyLock/0": Leaf(None, 0, 0),
    "LcdSetScNo/1": Leaf("LCD_SET_SC_NO", 0, 0),
    **{
        f"LcdSetMultizone/0/{code}": Leaf("LCD_SET_MULTIZONE", 0, 0)
        for code in (0, 1, 2, 10, 11, 12)
    },
}


def test_a_fixed_target_is_a_leaf_that_no_byte_names() -> None:
    layouts = [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]
    for layout in layouts:
        leaves = [s for s in layout.segments if isinstance(s, Leaf)]
        expected = [_LEAVES[layout.key]] if layout.key in _LEAVES else []
        assert leaves == expected, layout.key


# The scalars that the tables read as signed (i16le), by layout key. Every other
# scalar, the sub-function id included, reads unsigned.
_SIGNED = {
    "LcdSetMultizone/0/10": {"temperature_c"},
    "LcdSetMultizone/0/11": {"upper_limit_c"},
    "LcdSetMultizone/0/12": {"lower_limit_c"},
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
            vector.kind, vector.dst, vector.func, data, action.context, PANELS
        )
        assert again.layout == layout, name
        negative = {n for n, v in again.fields.items() if v < 0}
        assert negative == _SIGNED.get(layout.key, set()), name


@pytest.mark.parametrize(("kind", "sf"), list(_FUNC_0.items()))
def test_only_func_0_decodes(kind: str, sf: int) -> None:
    context = Context(_MAC, sf, None, _NAMES)
    for func in range(16):
        action = decode_data(kind, 0, func, bytes(20), context, PANELS)
        if func == 0:
            assert action.layout is not None
            assert action.layout.key == f"{kind}/0"
        else:
            assert action.reason == f"no {kind} layout for func {func}"


def test_the_func_nibble_picks_no_screen_or_zone_layout() -> None:
    context = Context(_MAC, 291, None, _NAMES)
    for data in (bytes.fromhex("01 05"), bytes.fromhex("00 0A 00 D2 04 00")):
        keys = set()
        for func in range(16):
            action = decode_data(
                "LcdSetScNoAndMultizone", 160, func, data, context, PANELS
            )
            assert action.layout is not None
            keys.add(action.layout.key)
            assert (action.func, action.function_id) == (func, 0)
            assert encode_action(action, PANELS) == action_head(160, func) + data
        assert len(keys) == 1


def _screen_or_zone(data: bytes) -> str | None:
    """The layout key of a screen-or-zone action, or its reason."""
    context = Context(_MAC, 291, None, _NAMES)
    action = decode_data("LcdSetScNoAndMultizone", 160, 0, data, context, PANELS)
    return action.reason if action.layout is None else action.layout.key


def test_the_first_byte_picks_a_screen_number_or_a_multizone_line() -> None:
    for byte in range(256):
        if byte == 0:
            expected = "LcdSetMultizone/0/0"
        elif byte == 1:
            expected = "LcdSetScNo/1"
        else:
            expected = f"no LcdSetScNoAndMultizone layout for selector {byte}"
        assert _screen_or_zone(bytes([byte]) + bytes(10)) == expected, byte


def test_the_second_byte_picks_the_zone_code_of_a_multizone_line() -> None:
    for byte in range(256):
        if byte in (0, 1, 2, 10, 11, 12):
            expected = f"LcdSetMultizone/0/{byte}"
            alone = f"data too short for the LcdSetMultizone/0/{byte} layout"
        else:
            expected = alone = f"no LcdSetMultizone layout for selector {byte}"
        assert _screen_or_zone(bytes([0, byte]) + bytes(10)) == expected, byte
        # With only the two selector bytes, a known zone code is too short.
        assert _screen_or_zone(bytes([0, byte])) == alone, byte
        # After a 1, the second byte is the screen number.
        assert _screen_or_zone(bytes([1, byte])) == "LcdSetScNo/1", byte


def test_an_icon_bit_names_the_io_four_per_screen_past_it() -> None:
    context = Context(_MAC, 63, None, _NAMES)
    for screen in (0, 1, 2, 63, 255):
        for byte in range(256):
            data = bytes([0, screen, byte])
            action = decode_data("LcdIcons", 0, 0, data, context, PANELS)
            ios = [4 * screen + bit for bit in range(8) if byte >> bit & 1]
            assert action.targets == tuple(f"leaf_0_1234_63_0_{io}" for io in ios)


def test_the_screen_and_zone_special_functions_are_read_by_member_name() -> None:
    names = Names({"LCD_SET_SC_NO": 500, "LCD_SET_MULTIZONE": 501}, {}, {}, {})
    context = Context(_MAC, 291, None, names)
    targets = [
        decode_data(
            "LcdSetScNoAndMultizone", 160, 0, bytes.fromhex(data), context, PANELS
        ).targets
        for data in ("01 05", "00 0A 00 D2 04 00")
    ]
    assert targets == [("leaf_0_1234_500_0_0",), ("leaf_0_1234_501_0_0",)]


def test_the_panels_registry() -> None:
    assert set(PANELS.selectors) == {*_FUNC_0, "LcdSetScNoAndMultizone"}
    assert sorted(PANELS.members) == [
        ("special_function", name) for name in sorted(_NAMES.special_function)
    ]
    assert PANELS.semantic == {"LcdSetScNo", "LcdSetMultizone"}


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
    ActionDecoder(catalogue, PANELS)
