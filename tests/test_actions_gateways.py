"""The gateway, alarm, radio and audio action layouts, against their vectors."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from ampio_mqtt.logic._actions import Action, ActionDecoder, encode_action
from ampio_mqtt.logic._actions._action import action_head
from ampio_mqtt.logic._actions._decode import decode_data
from ampio_mqtt.logic._actions._gateways import GATEWAYS
from ampio_mqtt.logic._actions._layout import (
    Constant,
    Context,
    Data,
    Layout,
    Leaf,
    Mask,
    Registry,
    Scalar,
)
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._legacy import Names

_MAC = 0x1234
# The special-function members the layouts name, at their catalogue numbers.
_NAMES = Names(
    {
        "MODBUS1_ORDERS": 274,
        "MODBUS1_REG": 275,
        "RS232_INT_SYS": 71,
        "SATEL_TYPE": 79,
        "JABLOTRON": 296,
        "ZWAVE_TYPE": 92,
        "IO_TYPE_LORA": 17,
        "IO_TYPE_IR": 16,
        "MAMP_AMP": 277,
        "MAMP_TUNER": 278,
        "MP3": 295,
        "KNX_TYPE": 91,
    },
    {},
    {},
    {},
)
# The layout keys that a record on the reference install decodes to.
_PROVEN = {"JablotronPin/0", "JablotronZone/11", "JablotronZone/12"}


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
    arrays: dict[str, str] = field(default_factory=dict)  # hex
    opaque: frozenset[str] = frozenset()  # of a decoded action
    secret: bool = False
    extra: str = ""  # hex
    reason: str | None = None


_ORDERS = ("leaf_0_1234_274_0_0",)
_REGISTER = ("leaf_0_1234_275_0_0",)
_AMPLIFIER = ("leaf_0_1234_277_0_0",)
_TUNER = ("leaf_0_1234_278_0_0",)
_PLAYER = ("leaf_0_1234_295_0_0",)
_PAYLOAD = frozenset({"payload"})


# Invented actions of a holder with user mac 0x1234, by dispatch type.
_VECTORS: dict[str, _Vector] = {
    # modbusCmd
    "modbus-1": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=0,
        data="05",
        semantic="ModbusOrders",
        key="ModbusOrders/0",
        function_id=0,
        sub_function_id=0,
        targets=_ORDERS,
        params={"command_number": 5},
    ),
    "modbus-2": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=0,
        data="05 06 07",
        semantic="ModbusOrders",
        key="ModbusOrders/0",
        function_id=0,
        sub_function_id=0,
        targets=_ORDERS,
        params={"command_number": 5},
        extra="06 07",
    ),
    "modbus-3": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="01 01 0A 03 C8 00",
        semantic="ModbusReg",
        key="ModbusReg/1/rewrite",
        function_id=1,
        sub_function_id=1,
        targets=_REGISTER,
        params={"value_source": 10, "slave_address": 3, "register": 200},
    ),
    "modbus-4": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="00 00 AA BB FF CC 02 00 01 00 00 00 00 00 FF FF 07 10 00",
        semantic="ModbusReg",
        key="ModbusReg/1/advanced",
        function_id=0,
        sub_function_id=0,
        targets=_REGISTER,
        params={
            "value_source": 255,
            "multiplier": 2,
            "divisor": 1,
            "offset": 0,
            "minimum": 0,
            "maximum": 65535,
            "slave_address": 7,
            "register": 16,
        },
    ),
    "modbus-5": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="01 00 00 00 03",
        reason="data too short for the ModbusReg/1/advanced layout",
    ),
    "modbus-6": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="10 01 02 03 04 00",
        reason="no ModbusReg layout for selector 16",
    ),
    "modbus-7": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=2,
        data="05",
        reason="no modbusCmd layout for func 2",
    ),
    "modbus-orders-high-values": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=0,
        data="C8",
        semantic="ModbusOrders",
        key="ModbusOrders/0",
        function_id=0,
        sub_function_id=0,
        targets=_ORDERS,
        params={"command_number": 200},
    ),
    "modbus-orders-empty": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=0,
        data="",
        reason="data too short for the ModbusOrders/0 layout",
    ),
    "modbus-rewrite-high-values": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="00 01 80 FF 34 92",
        semantic="ModbusReg",
        key="ModbusReg/1/rewrite",
        function_id=0,
        sub_function_id=1,
        targets=_REGISTER,
        params={"value_source": 128, "slave_address": 255, "register": 0x9234},
    ),
    "modbus-rewrite-short": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="01 01 0A 03 C8",
        reason="data too short for the ModbusReg/1/rewrite layout",
    ),
    "modbus-advanced-high-values": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="01 00 11 22 82 33 34 92 56 A1 78 B3 9A C5 BC D7 E1 DE F0",
        semantic="ModbusReg",
        key="ModbusReg/1/advanced",
        function_id=1,
        sub_function_id=0,
        targets=_REGISTER,
        params={
            "value_source": 0x82,
            "multiplier": 0x9234,
            "divisor": 0xA156,
            "offset": 0xB378,
            "minimum": 0xC59A,
            "maximum": 0xD7BC,
            "slave_address": 0xE1,
            "register": 0xF0DE,
        },
    ),
    "modbus-unknown-variant": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="00 02 00 00",
        reason="no ModbusReg layout for selector 2",
    ),
    "modbus-write-empty": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="",
        reason="data too short for the ModbusReg/1 layout",
    ),
    "modbus-lone-write-function": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="01",
        reason="data too short for the ModbusReg/1 layout",
    ),
    "modbus-lone-unknown-write-function": _Vector(
        "modbusCmd",
        dst=112,
        sf=70,
        func=1,
        data="05",
        reason="no ModbusReg layout for selector 5",
    ),
    # Rs232IntSys
    "rs232-1": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=0,
        data="03 41 42 43",
        key="Rs232IntSys/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_71_0_0",),
        params={"frame_length": 3},
        arrays={"frame": "41 42 43"},
        opaque=frozenset({"frame"}),
    ),
    "rs232-2": _Vector(
        "Rs232IntSys",
        dst=270,
        sf=71,
        func=0,
        data="02 0D 0A 99",
        key="Rs232IntSys/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_71_0_0",),
        params={"frame_length": 2},
        arrays={"frame": "0D 0A"},
        opaque=frozenset({"frame"}),
        extra="99",
    ),
    "rs232-3": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=0,
        data="05 41 42",
        reason="data too short for the Rs232IntSys/0 layout",
    ),
    "rs232-4": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=0,
        data="",
        reason="data too short for the Rs232IntSys/0 layout",
    ),
    "rs232-5": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=1,
        data="03 41 42 43",
        reason="no Rs232IntSys layout for func 1",
    ),
    "rs232-empty-frame": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=0,
        data="00",
        key="Rs232IntSys/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_71_0_0",),
        params={"frame_length": 0},
        arrays={"frame": ""},
        opaque=frozenset({"frame"}),
    ),
    "rs232-high-values": _Vector(
        "Rs232IntSys",
        dst=112,
        sf=71,
        func=0,
        data="80 " + "41 " * 128,
        key="Rs232IntSys/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_71_0_0",),
        params={"frame_length": 128},
        arrays={"frame": "41 " * 128},
        opaque=frozenset({"frame"}),
    ),
    # Satel
    "satel-1": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="05",
        semantic="SatelPin",
        key="SatelPin/0",
        function_id=5,
        targets=("leaf_0_1234_79_9_0",),
        secret=True,
    ),
    "satel-2": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0C 03 00 00 00",
        semantic="SatelZone",
        key="SatelZone/0/12",  # betterleaks:allow
        function_id=1,
        targets=("leaf_0_1234_79_8_0", "leaf_0_1234_79_8_1"),
    ),
    "satel-3": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 A2 04 00 01 00 00 EE",
        semantic="SatelZone",
        key="SatelZone/1/1-162",
        function_id=17,
        targets=("leaf_0_1234_79_8_8",),
        extra="EE",
    ),
    "satel-4": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 89 02 00 80",
        semantic="SatelOutput",
        key="SatelOutput/1/1-137",
        function_id=1,
        targets=("leaf_0_1234_79_2_15",),
        params={"mask_length": 2},
    ),
    "satel-5": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0C 03",
        reason="data too short for the SatelZone/0/12 layout",
    ),
    "satel-6": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="12 01 00 00 00",
        reason="no Satel layout for selector 18",
    ),
    "satel-7": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="00 80 04 01 00 00 00",
        reason="no Satel layout for selector 0-128",
    ),
    "satel-8": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=2,
        data="00",
        reason="no Satel layout for func 2",
    ),
    "satel-pin-clear": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0A EE",
        semantic="SatelPin",
        key="SatelPin/0",
        function_id=10,
        targets=("leaf_0_1234_79_9_0",),
        secret=True,
        extra="EE",
    ),
    "satel-zone-0-11": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0B 01 00 00 00",
        semantic="SatelZone",
        key="SatelZone/0/11",
        function_id=0,
        targets=("leaf_0_1234_79_8_0",),
    ),
    "satel-zone-0-13": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0D 00 01 00 00",
        semantic="SatelZone",
        key="SatelZone/0/13",  # betterleaks:allow
        function_id=2,
        targets=("leaf_0_1234_79_8_8",),
    ),
    "satel-zone-0-14": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0E 00 00 01 00",
        semantic="SatelZone",
        key="SatelZone/0/14",  # betterleaks:allow
        function_id=3,
        targets=("leaf_0_1234_79_8_16",),
    ),
    "satel-zone-0-15": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="0F 00 00 00 80",
        semantic="SatelZone",
        key="SatelZone/0/15",  # betterleaks:allow
        function_id=4,
        targets=("leaf_0_1234_79_8_31",),
    ),
    "satel-zone-0-16": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="10 FF 00 00 00",
        semantic="SatelZone",
        key="SatelZone/0/16",  # betterleaks:allow
        function_id=5,
        targets=tuple(f"leaf_0_1234_79_8_{io}" for io in range(8)),
    ),
    "satel-zone-0-17": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="11 00 00 00 00 77",
        semantic="SatelZone",
        key="SatelZone/0/17",  # betterleaks:allow
        function_id=6,
        extra="77",
    ),
    "satel-zone-1-1-128": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 80 04 01 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/1-128",
        function_id=7,
        targets=("leaf_0_1234_79_8_0",),
    ),
    "satel-zone-1-1-129": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 81 04 02 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/1-129",
        function_id=8,
        targets=("leaf_0_1234_79_8_1",),
    ),
    "satel-zone-1-1-130": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 82 04 04 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/1-130",
        function_id=9,
        targets=("leaf_0_1234_79_8_2",),
    ),
    "satel-zone-1-1-131": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 83 04 08 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/1-131",
        function_id=10,
        targets=("leaf_0_1234_79_8_3",),
    ),
    "satel-zone-1-0-160": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="00 A0 04 10 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/0-160",
        function_id=11,
        targets=("leaf_0_1234_79_8_4",),
    ),
    "satel-zone-1-0-161": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="00 A1 04 20 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/0-161",
        function_id=12,
        targets=("leaf_0_1234_79_8_5",),
    ),
    "satel-zone-1-0-162": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="00 A2 04 40 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/0-162",
        function_id=13,
        targets=("leaf_0_1234_79_8_6",),
    ),
    "satel-zone-1-0-163": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="00 A3 04 80 00 00 00",
        semantic="SatelZone",
        key="SatelZone/1/0-163",
        function_id=14,
        targets=("leaf_0_1234_79_8_7",),
    ),
    "satel-zone-1-1-160": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 A0 04 00 00 00 01",
        semantic="SatelZone",
        key="SatelZone/1/1-160",
        function_id=15,
        targets=("leaf_0_1234_79_8_24",),
    ),
    "satel-zone-1-1-161": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 A1 04 00 00 00 02",
        semantic="SatelZone",
        key="SatelZone/1/1-161",
        function_id=16,
        targets=("leaf_0_1234_79_8_25",),
    ),
    "satel-zone-1-1-163": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 A3 04 00 00 00 04",
        semantic="SatelZone",
        key="SatelZone/1/1-163",
        function_id=18,
        targets=("leaf_0_1234_79_8_26",),
    ),
    "satel-zone-1-short": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 80 04 01 00 00",
        reason="data too short for the SatelZone/1/1-128 layout",
    ),
    "satel-output-1-136": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 88 01 05",
        semantic="SatelOutput",
        key="SatelOutput/1/1-136",
        function_id=0,
        targets=("leaf_0_1234_79_2_0", "leaf_0_1234_79_2_2"),
        params={"mask_length": 1},
    ),
    "satel-output-1-145": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 91 00",
        semantic="SatelOutput",
        key="SatelOutput/1/1-145",
        function_id=2,
        params={"mask_length": 0},
    ),
    "satel-output-high-values": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 91 80 " + "00 " * 127 + "80",
        semantic="SatelOutput",
        key="SatelOutput/1/1-145",
        function_id=2,
        targets=("leaf_0_1234_79_2_1023",),
        params={"mask_length": 128},
    ),
    "satel-output-short": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01 88 03 00 00",
        reason="data too short for the SatelOutput/1/1-136 layout",
    ),
    "satel-empty": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=0,
        data="",
        reason="data too short for the Satel/0 layout",
    ),
    "satel-lone-pair-byte": _Vector(
        "Satel",
        dst=112,
        sf=79,
        func=1,
        data="01",
        reason="data too short for the Satel/1 layout",
    ),
    # Jablotron
    "jablotron-1": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="07",
        semantic="JablotronPin",
        key="JablotronPin/0",  # betterleaks:allow
        function_id=7,
        sub_function_id=0,
        targets=("leaf_0_1234_296_5_0",),
        secret=True,
    ),
    "jablotron-2": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0C 05 00 00 00",
        semantic="JablotronZone",
        key="JablotronZone/12",  # betterleaks:allow
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_296_6_0", "leaf_0_1234_296_6_2"),
    ),
    "jablotron-3": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0B 00 00 01",
        semantic="JablotronZone",
        key="JablotronZone/11",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_296_6_16",),
    ),
    "jablotron-4": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0C",
        semantic="JablotronZone",
        key="JablotronZone/12",  # betterleaks:allow
        function_id=1,
        sub_function_id=0,
    ),
    "jablotron-5": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0E 05 AA",
        semantic="JablotronOutput",
        key="JablotronOutput/14",
        function_id=1,
        sub_function_id=0,
        targets=("leaf_0_1234_296_7_5",),
        extra="AA",
    ),
    "jablotron-6": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0D",
        reason="data too short for the JablotronOutput/13 layout",
    ),
    "jablotron-7": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0F",
        reason="no Jablotron layout for selector 15",
    ),
    "jablotron-8": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=3,
        data="07",
        reason="no Jablotron layout for func 3",
    ),
    "jablotron-star": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0A 55",
        semantic="JablotronPin",
        key="JablotronPin/0",  # betterleaks:allow
        function_id=10,
        sub_function_id=0,
        targets=("leaf_0_1234_296_5_0",),
        secret=True,
        extra="55",
    ),
    "jablotron-output-13": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="0D FF",
        semantic="JablotronOutput",
        key="JablotronOutput/13",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_296_7_255",),
    ),
    "jablotron-empty": _Vector(
        "Jablotron",
        dst=112,
        sf=296,
        func=0,
        data="",
        reason="data too short for the Jablotron/0 layout",
    ),
    # ZWave
    "zwave-1": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="04 03 05 00 FF",
        key="ZWave/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_92_0_0",),
        params={"payload_length": 4},
        arrays={"payload": "03 05 00 FF"},
        opaque=_PAYLOAD,
    ),
    "zwave-2": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="02 03 05 77",
        key="ZWave/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_92_0_0",),
        params={"payload_length": 2},
        arrays={"payload": "03 05"},
        opaque=_PAYLOAD,
        extra="77",
    ),
    "zwave-3": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="00",
        key="ZWave/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_92_0_0",),
        params={"payload_length": 0},
        arrays={"payload": ""},
        opaque=_PAYLOAD,
    ),
    "zwave-4": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="09 03 05",
        reason="data too short for the ZWave/0 layout",
    ),
    "zwave-5": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=1,
        data="04 03 05 00 FF",
        reason="no ZWave layout for func 1",
    ),
    "zwave-empty": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="",
        reason="data too short for the ZWave/0 layout",
    ),
    "zwave-high-values": _Vector(
        "ZWave",
        dst=112,
        sf=92,
        func=0,
        data="80 " + "03 " * 128,
        key="ZWave/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_92_0_0",),
        params={"payload_length": 128},
        arrays={"payload": "03 " * 128},
        opaque=_PAYLOAD,
    ),
    # LoRa
    "lora-1": _Vector(
        "LoRa",
        dst=16,
        sf=17,
        func=0,
        data="05 01 01",
        key="LoRa/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_17_0_0",),
        arrays={"payload": "05 01 01"},
        opaque=_PAYLOAD,
    ),
    "lora-2": _Vector(
        "LoRa",
        dst=16,
        sf=17,
        func=7,
        data="",
        key="LoRa/7",
        function_id=7,
        sub_function_id=0,
        targets=("leaf_0_1234_17_0_0",),
        arrays={"payload": ""},
        opaque=_PAYLOAD,
    ),
    "lora-3": _Vector(
        "LoRa",
        dst=16,
        sf=17,
        func=15,
        data="FF",
        key="LoRa/15",
        function_id=15,
        sub_function_id=0,
        targets=("leaf_0_1234_17_0_0",),
        arrays={"payload": "FF"},
        opaque=_PAYLOAD,
    ),
    **{
        f"lora-func-{func}": _Vector(
            "LoRa",
            dst=16,
            sf=17,
            func=func,
            data="0A 02",
            key=f"LoRa/{func}",
            function_id=func,
            sub_function_id=0,
            targets=("leaf_0_1234_17_0_0",),
            arrays={"payload": "0A 02"},
            opaque=_PAYLOAD,
        )
        for func in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14)
    },
    # IR
    "ir-1": _Vector(
        "IR",
        dst=112,
        sf=16,
        func=0,
        data="03",
        key="IR/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_16_0_0",),
        params={"ir_code": 3},
    ),
    "ir-2": _Vector(
        "IR",
        dst=112,
        sf=16,
        func=5,
        data="03 04",
        key="IR/5",
        function_id=5,
        sub_function_id=0,
        targets=("leaf_0_1234_16_0_0",),
        params={"ir_code": 3},
        extra="04",
    ),
    "ir-3": _Vector(
        "IR",
        dst=112,
        sf=16,
        func=0,
        data="FF",
        key="IR/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_16_0_0",),
        params={"ir_code": 255},
    ),
    "ir-4": _Vector(
        "IR",
        dst=112,
        sf=16,
        func=0,
        data="",
        reason="data too short for the IR/0 layout",
    ),
    **{
        f"ir-func-{func}": _Vector(
            "IR",
            dst=112,
            sf=16,
            func=func,
            data="2A",
            key=f"IR/{func}",
            function_id=func,
            sub_function_id=0,
            targets=("leaf_0_1234_16_0_0",),
            params={"ir_code": 42},
        )
        for func in (1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15)
    },
    # MampAmp
    "mamp-amp-1": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 01 14",
        key="MampAmp/0/1",
        function_id=0,
        sub_function_id=1,
        targets=_AMPLIFIER,
        params={"volume": 20},
    ),
    "mamp-amp-2": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="07 04 AA",
        key="MampAmp/0/4",
        function_id=0,
        sub_function_id=4,
        targets=_AMPLIFIER,
        extra="AA",
    ),
    "mamp-amp-3": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=4,
        data="01 01 00 37 05 1D",
        key="MampAmp/4",
        function_id=1,
        sub_function_id=1,
        targets=_AMPLIFIER,
        params={"limit_volume": 55, "volume_step": 5, "interval_s": 29 / 100},
    ),
    "mamp-amp-4": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 01",
        reason="data too short for the MampAmp/0/1 layout",
    ),
    "mamp-amp-5": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=4,
        data="00 02 00 37 05 0A",
        reason="no MampAmp layout for selector 2",
    ),
    "mamp-amp-6": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 09 01",
        reason="no MampAmp layout for selector 9",
    ),
    "mamp-amp-7": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=2,
        data="00 01 14",
        reason="no MampAmp layout for func 2",
    ),
    "mamp-amp-input": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 00 02",
        key="MampAmp/0/0",
        function_id=0,
        sub_function_id=0,
        targets=_AMPLIFIER,
        params={"input": 2},
    ),
    "mamp-amp-volume-toggle": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 02 1E",
        key="MampAmp/0/2",
        function_id=0,
        sub_function_id=2,
        targets=_AMPLIFIER,
        params={"volume": 30},
    ),
    "mamp-amp-volume-toggle-memory": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 03 28",
        key="MampAmp/0/3",
        function_id=0,
        sub_function_id=3,
        targets=_AMPLIFIER,
        params={"volume": 40},
    ),
    "mamp-amp-input-down": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00 05",
        key="MampAmp/0/5",
        function_id=0,
        sub_function_id=5,
        targets=_AMPLIFIER,
    ),
    "mamp-amp-input-high-values": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="FF 00 80",
        key="MampAmp/0/0",
        function_id=0,
        sub_function_id=0,
        targets=_AMPLIFIER,
        params={"input": 128},
    ),
    "mamp-amp-volume-high-values": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="80 01 FF",
        key="MampAmp/0/1",
        function_id=0,
        sub_function_id=1,
        targets=_AMPLIFIER,
        params={"volume": 255},
    ),
    "mamp-amp-step-high-values": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=4,
        data="81 01 FF C8 80 FF",
        key="MampAmp/4",
        function_id=1,
        sub_function_id=129,
        targets=_AMPLIFIER,
        params={"limit_volume": 200, "volume_step": 128, "interval_s": 255 / 100},
    ),
    "mamp-amp-step-short": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=4,
        data="00 01 00 37 05",
        reason="data too short for the MampAmp/4 layout",
    ),
    "mamp-amp-lone-byte": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=0,
        data="00",
        reason="data too short for the MampAmp/0 layout",
    ),
    "mamp-amp-step-lone-byte": _Vector(
        "MampAmp",
        dst=96,
        sf=277,
        func=4,
        data="00",
        reason="data too short for the MampAmp/4 layout",
    ),
    # MampTuner
    "mamp-tuner-1": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 00 03",
        key="MampTuner/0/0",
        function_id=0,
        sub_function_id=0,
        targets=_TUNER,
        params={"station": 3},
    ),
    "mamp-tuner-2": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="05 01",
        key="MampTuner/0/1",
        function_id=0,
        sub_function_id=1,
        targets=_TUNER,
    ),
    "mamp-tuner-3": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 03 09",
        key="MampTuner/0/3",
        function_id=0,
        sub_function_id=3,
        targets=_TUNER,
        extra="09",
    ),
    "mamp-tuner-4": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 00",
        reason="data too short for the MampTuner/0/0 layout",
    ),
    "mamp-tuner-5": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 07",
        reason="no MampTuner layout for selector 7",
    ),
    "mamp-tuner-6": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=1,
        data="00 01",
        reason="no MampTuner layout for func 1",
    ),
    "mamp-tuner-decrease": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 02",
        key="MampTuner/0/2",
        function_id=0,
        sub_function_id=2,
        targets=_TUNER,
    ),
    "mamp-tuner-seek-down": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00 04",
        key="MampTuner/0/4",
        function_id=0,
        sub_function_id=4,
        targets=_TUNER,
    ),
    "mamp-tuner-high-values": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="FF 00 FF",
        key="MampTuner/0/0",
        function_id=0,
        sub_function_id=0,
        targets=_TUNER,
        params={"station": 255},
    ),
    "mamp-tuner-lone-byte": _Vector(
        "MampTuner",
        dst=112,
        sf=278,
        func=0,
        data="00",
        reason="data too short for the MampTuner/0 layout",
    ),
    # MP3
    "mp3-1": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="03 01 2C",
        key="MP3/0/3",
        function_id=2,
        sub_function_id=0,
        targets=_PLAYER,
        params={"track": 300},
    ),
    "mp3-2": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="16 00 00",
        key="MP3/0/22",
        function_id=17,
        sub_function_id=0,
        targets=_PLAYER,
    ),
    "mp3-3": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="01 AA BB CC",
        key="MP3/0/1",
        function_id=0,
        sub_function_id=0,
        targets=_PLAYER,
        extra="CC",
    ),
    "mp3-4": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="01",
        reason="data too short for the MP3/0/1 layout",
    ),
    "mp3-5": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="04 00 00",
        reason="no MP3 layout for selector 4",
    ),
    "mp3-6": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=5,
        data="02 00 00",
        reason="no MP3 layout for func 5",
    ),
    "mp3-previous": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="02 00 00",
        key="MP3/0/2",
        function_id=1,
        sub_function_id=0,
        targets=_PLAYER,
    ),
    "mp3-high-values": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="03 80 01",
        key="MP3/0/3",
        function_id=2,
        sub_function_id=0,
        targets=_PLAYER,
        params={"track": 0x8001},
    ),
    "mp3-empty": _Vector(
        "MP3",
        dst=80,
        sf=295,
        func=0,
        data="",
        reason="data too short for the MP3/0 layout",
    ),
    # KNX
    "knx-1": _Vector(
        "KNX",
        dst=347,
        sf=91,
        func=0,
        data="00 0A 01 00 01 00 01 00 3C",
        key="KNX/0",
        function_id=0,
        sub_function_id=0,
        targets=("leaf_0_1234_91_0_0",),
        params={
            "group_address": 2561,
            "datapoint_main": 1,
            "datapoint_sub": 1,
            "interval_s": 60,
        },
    ),
    "knx-2": _Vector(
        "KNX",
        dst=347,
        sf=91,
        func=0,
        data="05 0A 01 80 00 00 01 00 00 EE",
        key="KNX/0",
        function_id=0,
        sub_function_id=5,
        targets=("leaf_0_1234_91_0_0",),
        params={
            "group_address": 2561,
            "datapoint_main": 32768,
            "datapoint_sub": 1,
            "interval_s": 0,
        },
        extra="EE",
    ),
    "knx-3": _Vector(
        "KNX",
        dst=347,
        sf=91,
        func=0,
        data="00 0A 01",
        reason="data too short for the KNX/0 layout",
    ),
    "knx-4": _Vector(
        "KNX",
        dst=347,
        sf=91,
        func=1,
        data="00 0A 01 00 01 00 01 00 3C",
        reason="no KNX layout for func 1",
    ),
    "knx-high-values": _Vector(
        "KNX",
        dst=347,
        sf=91,
        func=0,
        data="FF 8A 01 80 02 90 03 FF FE",
        key="KNX/0",
        function_id=0,
        sub_function_id=255,
        targets=("leaf_0_1234_91_0_0",),
        params={
            "group_address": 0x8A01,
            "datapoint_main": 0x8002,
            "datapoint_sub": 0x9003,
            "interval_s": 0xFFFE,
        },
    ),
}

# Every layout key of the modbusCmd, Rs232IntSys, Satel, Jablotron, ZWave,
# LoRa, IR, MampAmp, MampTuner, MP3 and KNX tables.
_KEYS = {
    "ModbusOrders/0",
    "ModbusReg/1/advanced",
    "ModbusReg/1/rewrite",
    "Rs232IntSys/0",
    "SatelPin/0",
    "SatelZone/0/11",
    "SatelZone/0/12",
    "SatelZone/0/13",
    "SatelZone/0/14",
    "SatelZone/0/15",
    "SatelZone/0/16",
    "SatelZone/0/17",
    "SatelZone/1/1-128",
    "SatelZone/1/1-129",
    "SatelZone/1/1-130",
    "SatelZone/1/1-131",
    "SatelZone/1/0-160",
    "SatelZone/1/0-161",
    "SatelZone/1/0-162",
    "SatelZone/1/0-163",
    "SatelZone/1/1-160",
    "SatelZone/1/1-161",
    "SatelZone/1/1-162",
    "SatelZone/1/1-163",
    "SatelOutput/1/1-136",
    "SatelOutput/1/1-137",
    "SatelOutput/1/1-145",
    "JablotronPin/0",
    "JablotronZone/11",
    "JablotronZone/12",
    "JablotronOutput/13",
    "JablotronOutput/14",
    "ZWave/0",
    *(f"LoRa/{func}" for func in range(16)),
    *(f"IR/{func}" for func in range(16)),
    "MampAmp/0/0",
    "MampAmp/0/1",
    "MampAmp/0/2",
    "MampAmp/0/3",
    "MampAmp/0/4",
    "MampAmp/0/5",
    "MampAmp/4",
    "MampTuner/0/0",
    "MampTuner/0/1",
    "MampTuner/0/2",
    "MampTuner/0/3",
    "MampTuner/0/4",
    "MP3/0/1",
    "MP3/0/2",
    "MP3/0/3",
    "MP3/0/22",
    "KNX/0",
}

# The special function each dispatch type resolves to in the vectors.
_SF = {
    "modbusCmd": 70,
    "Rs232IntSys": 71,
    "Satel": 79,
    "Jablotron": 296,
    "ZWave": 92,
    "LoRa": 17,
    "IR": 16,
    "MampAmp": 277,
    "MampTuner": 278,
    "MP3": 295,
    "KNX": 91,
}


def _decode(vector: _Vector) -> Action:
    context = Context(_MAC, vector.sf, None, _NAMES)
    data = bytes.fromhex(vector.data)
    return decode_data(vector.kind, vector.dst, vector.func, data, context, GATEWAYS)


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


def _layouts() -> list[Layout]:
    return [a.layout for a in map(_decode, _VECTORS.values()) if a.layout]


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
    arrays = {name: bytes.fromhex(raw) for name, raw in vector.arrays.items()}
    assert action.arrays == arrays
    assert action.reason == vector.reason
    assert action.secret is vector.secret
    if vector.key is None:
        assert action.extra == data
        assert action.opaque == frozenset({"data"})
    else:
        assert action.extra == bytes.fromhex(vector.extra)
        assert action.opaque == vector.opaque
    head = action_head(vector.dst, vector.func)
    assert encode_action(action, GATEWAYS) == head + data


def test_the_vectors_reach_every_layout_key() -> None:
    layouts = _layouts()
    assert {layout.key for layout in layouts} == _KEYS
    for layout in layouts:
        assert layout.proven == (layout.key in _PROVEN), layout.key
        _check_layout(layout, GATEWAYS)


def test_every_constant_reads_its_value() -> None:
    for name, vector in _VECTORS.items():
        action = _decode(vector)
        if action.layout is None:
            continue
        pairs = zip(action.layout.segments, action.values, strict=True)
        for segment, value in pairs:
            if isinstance(segment, Constant):
                assert value == segment.value, name


def test_only_the_pin_layouts_are_secret() -> None:
    secret = {layout.key for layout in _layouts() if layout.secret}
    assert secret == {"SatelPin/0", "JablotronPin/0"}


@pytest.mark.parametrize(
    ("kind", "sf", "key", "target"),
    [
        ("Satel", 79, "SatelPin/0", "leaf_0_1234_79_9_0"),
        ("Jablotron", 296, "JablotronPin/0", "leaf_0_1234_296_5_0"),
    ],
    ids=["Satel", "Jablotron"],
)
def test_a_pin_digit_is_the_secret_function_id_alone(
    kind: str, sf: int, key: str, target: str
) -> None:
    context = Context(_MAC, sf, None, _NAMES)
    for digit in range(11):
        action = decode_data(kind, 112, 0, bytes([digit]), context, GATEWAYS)
        assert action.layout is not None
        assert action.layout.key == key
        assert action.secret is True
        assert action.function_id == digit
        assert action.targets == (target,)
        assert (action.params, action.arrays, action.opaque) == ({}, {}, frozenset())


# The opaque fields of each layout, by layout key. No other layout has one.
_OPAQUE = {
    "Rs232IntSys/0": {"frame"},
    "ZWave/0": {"payload"},
    **{f"LoRa/{func}": {"payload"} for func in range(16)},
}


def test_the_frames_and_radio_payloads_are_the_opaque_fields() -> None:
    for layout in _layouts():
        opaque = {
            s.name for s in layout.segments if isinstance(s, Scalar | Data) and s.opaque
        }
        assert opaque == _OPAQUE.get(layout.key, set()), layout.key


# The segments whose width an earlier length field holds, by layout key.
_SIZED = {
    "Rs232IntSys/0": [("frame", "frame_length")],
    "ZWave/0": [("payload", "payload_length")],
    **{
        f"SatelOutput/1/1-{code}": [("mask", "mask_length")] for code in (136, 137, 145)
    },
}


def test_a_width_from_a_field_is_a_mask_or_an_array_after_its_length() -> None:
    for layout in _layouts():
        sized = []
        for segment in layout.segments:
            width = segment.width
            if isinstance(width, str):
                assert isinstance(segment, Mask | Data), layout.key
                kind = "mask" if isinstance(segment, Mask) else segment.name
                sized.append((kind, width))
        assert sized == _SIZED.get(layout.key, []), layout.key


def test_a_width_from_the_data_length_is_the_last_segment() -> None:
    for layout in _layouts():
        for index, segment in enumerate(layout.segments):
            if segment.width is None:
                assert isinstance(segment, Mask | Data), layout.key
                assert index == len(layout.segments) - 1, layout.key


# The fixed target of each layout that no byte names, by layout key.
_LEAVES = {
    "ModbusOrders/0": Leaf("MODBUS1_ORDERS", 0, 0),
    "ModbusReg/1/advanced": Leaf("MODBUS1_REG", 0, 0),
    "ModbusReg/1/rewrite": Leaf("MODBUS1_REG", 0, 0),
    "Rs232IntSys/0": Leaf("RS232_INT_SYS", 0, 0),
    "SatelPin/0": Leaf("SATEL_TYPE", 9, 0),
    "JablotronPin/0": Leaf("JABLOTRON", 5, 0),
    "ZWave/0": Leaf("ZWAVE_TYPE", 0, 0),
    **{f"LoRa/{func}": Leaf("IO_TYPE_LORA", 0, 0) for func in range(16)},
    **{f"IR/{func}": Leaf("IO_TYPE_IR", 0, 0) for func in range(16)},
    **{f"MampAmp/0/{code}": Leaf("MAMP_AMP", 0, 0) for code in range(6)},
    "MampAmp/4": Leaf("MAMP_AMP", 0, 0),
    **{f"MampTuner/0/{code}": Leaf("MAMP_TUNER", 0, 0) for code in range(5)},
    **{f"MP3/0/{code}": Leaf("MP3", 0, 0) for code in (1, 2, 3, 22)},
    "KNX/0": Leaf("KNX_TYPE", 0, 0),
}


def test_a_fixed_target_is_a_leaf_that_no_byte_names() -> None:
    for layout in _layouts():
        leaves = [s for s in layout.segments if isinstance(s, Leaf)]
        expected = [_LEAVES[layout.key]] if layout.key in _LEAVES else []
        assert leaves == expected, layout.key


# The scalars whose byte the selector checks, by layout key. They keep their
# bytes in the test below, and the byte walks pin every value of them.
_PICKING = {
    "ModbusReg/1/advanced": {"function_id"},
    "ModbusReg/1/rewrite": {"function_id"},
    "SatelPin/0": {"function_id"},
    "JablotronPin/0": {"function_id"},
}


def test_every_scalar_reads_unsigned() -> None:
    # Every table here reads its scalars as u8, u16le or u16be.
    for name, vector in _VECTORS.items():
        action = _decode(vector)
        if action.layout is None or action.context is None:
            continue
        layout = action.layout
        picking = _PICKING.get(layout.key, set())
        # The same action with every byte of every other scalar set, and each
        # run whose width such a scalar holds grown to match.
        data = b""
        filled: dict[str, int] = {}
        for segment, value in zip(layout.segments, action.values, strict=True):
            raw = segment.write(value)
            width = segment.width
            if isinstance(segment, Scalar) and segment.name not in picking:
                raw = b"\xff" * len(raw)
                filled[segment.name] = int.from_bytes(raw)
            elif isinstance(width, str) and width in filled:
                raw = bytes(filled[width])
            data += raw
        again = decode_data(
            vector.kind, vector.dst, vector.func, data, action.context, GATEWAYS
        )
        assert again.layout == layout, name
        negative = {n for n, v in again.fields.items() if v < 0}
        assert negative == set(), name


# The layout key each func nibble picks for one data sample, by dispatch type.
# Every other func is undecoded.
_FUNCS = {
    "modbusCmd": (
        "01 01 0A 03 C8 00",
        {0: "ModbusOrders/0", 1: "ModbusReg/1/rewrite"},
    ),
    "Rs232IntSys": ("00", {0: "Rs232IntSys/0"}),
    "Satel": ("01 88 01 05", {0: "SatelPin/0", 1: "SatelOutput/1/1-136"}),
    "Jablotron": ("0C 05", {0: "JablotronZone/12"}),
    "ZWave": ("00", {0: "ZWave/0"}),
    "LoRa": ("05 01", {func: f"LoRa/{func}" for func in range(16)}),
    "IR": ("03", {func: f"IR/{func}" for func in range(16)}),
    "MampAmp": ("01 01 00 37 05 1D", {0: "MampAmp/0/1", 4: "MampAmp/4"}),
    "MampTuner": ("00 03", {0: "MampTuner/0/3"}),
    "MP3": ("03 01 2C", {0: "MP3/0/3"}),
    "KNX": ("00 0A 01 00 01 00 01 00 3C", {0: "KNX/0"}),
}


@pytest.mark.parametrize("kind", list(_FUNCS))
def test_the_func_nibble_picks_the_layout(kind: str) -> None:
    data, picked = _FUNCS[kind]
    context = Context(_MAC, _SF[kind], None, _NAMES)
    for func in range(16):
        action = decode_data(kind, 112, func, bytes.fromhex(data), context, GATEWAYS)
        if func in picked:
            assert action.layout is not None, func
            assert action.layout.key == picked[func], func
        else:
            assert action.reason == f"no {kind} layout for func {func}", func


def _key_or_reason(kind: str, func: int, data: bytes) -> str | None:
    context = Context(_MAC, _SF[kind], None, _NAMES)
    action = decode_data(kind, 112, func, data, context, GATEWAYS)
    return action.reason if action.layout is None else action.layout.key


_ADVANCED, _REWRITE = "ModbusReg/1/advanced", "ModbusReg/1/rewrite"


@pytest.mark.parametrize(
    ("kind", "func", "before", "picked", "family"),
    [
        ("modbusCmd", 1, b"\x00", {0: _ADVANCED, 1: _REWRITE}, "ModbusReg"),
        ("modbusCmd", 1, b"\x01", {0: _ADVANCED, 1: _REWRITE}, "ModbusReg"),
        (
            "Satel",
            0,
            b"",
            {
                **dict.fromkeys(range(11), "SatelPin/0"),
                **{code: f"SatelZone/0/{code}" for code in range(11, 18)},
            },
            "Satel",
        ),
        (
            "Jablotron",
            0,
            b"",
            {
                **dict.fromkeys(range(11), "JablotronPin/0"),
                11: "JablotronZone/11",
                12: "JablotronZone/12",
                13: "JablotronOutput/13",
                14: "JablotronOutput/14",
            },
            "Jablotron",
        ),
        ("MampAmp", 0, b"\x00", {n: f"MampAmp/0/{n}" for n in range(6)}, "MampAmp"),
        ("MampAmp", 0, b"\xff", {n: f"MampAmp/0/{n}" for n in range(6)}, "MampAmp"),
        ("MampAmp", 4, b"\x00", {1: "MampAmp/4"}, "MampAmp"),
        ("MampAmp", 4, b"\xff", {1: "MampAmp/4"}, "MampAmp"),
        (
            "MampTuner",
            0,
            b"\x00",
            {n: f"MampTuner/0/{n}" for n in range(5)},
            "MampTuner",
        ),
        (
            "MampTuner",
            0,
            b"\xff",
            {n: f"MampTuner/0/{n}" for n in range(5)},
            "MampTuner",
        ),
        ("MP3", 0, b"", {n: f"MP3/0/{n}" for n in (1, 2, 3, 22)}, "MP3"),
    ],
    ids=[
        "modbus-variant-0",
        "modbus-variant-1",
        "satel-func-0",
        "jablotron",
        "mamp-amp-func-0-0",
        "mamp-amp-func-0-ff",
        "mamp-amp-func-4-0",
        "mamp-amp-func-4-ff",
        "mamp-tuner-0",
        "mamp-tuner-ff",
        "mp3",
    ],
)
def test_a_selector_byte_picks_the_layout(
    kind: str, func: int, before: bytes, picked: dict[int, str], family: str
) -> None:
    for byte in range(256):
        data = before + bytes([byte]) + bytes(30)
        expected = picked.get(byte, f"no {family} layout for selector {byte}")
        assert _key_or_reason(kind, func, data) == expected, byte


@pytest.mark.parametrize(("variant", "key"), [(0, _ADVANCED), (1, _REWRITE)])
def test_the_modbus_write_function_is_0_or_1(variant: int, key: str) -> None:
    for byte in range(256):
        data = bytes([byte, variant]) + bytes(30)
        expected = key if byte < 2 else f"no ModbusReg layout for selector {byte}"
        assert _key_or_reason("modbusCmd", 1, data) == expected, byte


# The func 1 Satel layouts by their first two data bytes.
_SATEL_PAIRS = {
    **{(1, code): f"SatelZone/1/1-{code}" for code in range(128, 132)},
    **{(0, code): f"SatelZone/1/0-{code}" for code in range(160, 164)},
    **{(1, code): f"SatelZone/1/1-{code}" for code in range(160, 164)},
    **{(1, code): f"SatelOutput/1/1-{code}" for code in (136, 137, 145)},
}


def test_the_first_two_bytes_pick_a_satel_zone_or_output() -> None:
    for first in range(256):
        for second in range(256):
            data = bytes([first, second, 0, 0, 0, 0, 0])
            expected = _SATEL_PAIRS.get(
                (first, second), f"no Satel layout for selector {first}-{second}"
            )
            assert _key_or_reason("Satel", 1, data) == expected, (first, second)


def test_the_targets_are_read_by_member_name() -> None:
    # Every member at a new number. The context keeps its special function.
    moved = {number: 500 + number for number in _NAMES.special_function.values()}
    names = Names(
        {member: moved[n] for member, n in _NAMES.special_function.items()},
        {},
        {},
        {},
    )
    for name, vector in _VECTORS.items():
        context = Context(_MAC, vector.sf, None, names)
        data = bytes.fromhex(vector.data)
        action = decode_data(
            vector.kind, vector.dst, vector.func, data, context, GATEWAYS
        )
        expected = []
        for target in vector.targets:
            holder, sf, sub, io = target.rsplit("_", 3)
            expected.append(f"{holder}_{moved[int(sf)]}_{sub}_{io}")
        assert action.targets == tuple(expected), name


def test_the_gateways_registry() -> None:
    assert set(GATEWAYS.selectors) == set(_SF)
    assert sorted(GATEWAYS.members) == [
        ("special_function", name) for name in sorted(_NAMES.special_function)
    ]
    assert GATEWAYS.semantic == {
        "ModbusOrders",
        "ModbusReg",
        "SatelPin",
        "SatelZone",
        "SatelOutput",
        "JablotronPin",
        "JablotronZone",
        "JablotronOutput",
    }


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
    ActionDecoder(catalogue, GATEWAYS)
