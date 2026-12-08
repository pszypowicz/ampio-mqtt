"""The layouts of the gateway, alarm, radio and audio actions.

modbusCmd sends a Modbus command or writes a register, Rs232IntSys sends an
RS-232 frame, Satel and Jablotron enter PIN digits and set alarm zones and
outputs, ZWave and LoRa send radio payloads, IR sends an IR code, MampAmp and
MampTuner set an amplifier and its tuner, MP3 drives a player, and KNX sends a
KNX frame. Frames and radio payloads are opaque, and a PIN digit layout is
secret. The Jablotron zone mask takes every byte after its selector. Every
other mask has a fixed width or a width field.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial

from ._layout import (
    SUB_FUNCTION_ID,
    Constant,
    Context,
    Data,
    Index,
    Layout,
    Leaf,
    Mask,
    Registry,
    Reserved,
    Scalar,
    Segment,
    Selector,
    by_func,
    keyed_layout,
)

# The special functions of the targets. They do not depend on the special
# function the destination resolves to.
MODBUS_ORDERS = "MODBUS1_ORDERS"
MODBUS_REGISTER = "MODBUS1_REG"
RS232_PORT = "RS232_INT_SYS"
SATEL_PANEL = "SATEL_TYPE"
JABLOTRON_PANEL = "JABLOTRON"
ZWAVE_RADIO = "ZWAVE_TYPE"
LORA_RADIO = "IO_TYPE_LORA"
IR_SENDER = "IO_TYPE_IR"
AMPLIFIER = "MAMP_AMP"
TUNER = "MAMP_TUNER"
MP3_PLAYER = "MP3"
KNX_BUS = "KNX_TYPE"

# The layout keys that a record on the reference install decodes to.
_PROVEN = frozenset({"JablotronPin/0", "JablotronZone/11", "JablotronZone/12"})

# The family's layout builder.
_keyed = partial(keyed_layout, proven=_PROVEN)

# The byte that a layout reports as its function id.
_FUNCTION_ID = Scalar("function_id", param=False)


def _picked(
    data: bytes, at: int, family: str, kind: str, layouts: Mapping[int, Layout]
) -> Layout | str:
    """The layout that the data byte at ``at`` picks. Data that ends before
    that byte is too short for the ``family`` layout."""
    if len(data) <= at:
        return f"data too short for the {family} layout"
    layout = layouts.get(data[at])
    return f"no {kind} layout for selector {data[at]}" if layout is None else layout


def _by_byte(
    kind: str, table: Mapping[int, tuple[int, Mapping[int, Layout]]]
) -> Selector:
    """A selector that picks by the func nibble, then by the data byte at the
    position that the func's entry names."""

    def select(func: int, data: bytes, context: Context) -> Layout | str:
        entry = table.get(func)
        if entry is None:
            return f"no {kind} layout for func {func}"
        at, layouts = entry
        return _picked(data, at, f"{kind}/{func}", kind, layouts)

    return select


# --- modbusCmd --------------------------------------------------------------

_MODBUS_ORDERS = _keyed(
    "ModbusOrders/0", (Leaf(MODBUS_ORDERS, 0, 0), Scalar("command_number")), 0, 0
)
_REGISTER = Leaf(MODBUS_REGISTER, 0, 0)
# The register writes by their variant, the second data byte.
_MODBUS_WRITES = {
    0: _keyed(
        "ModbusReg/1/advanced",
        (
            _REGISTER,
            _FUNCTION_ID,
            Constant(0),
            Reserved(2),
            Scalar("value_source"),
            Reserved(1),
            Scalar("multiplier", 2),
            Scalar("divisor", 2),
            Scalar("offset", 2),
            Scalar("minimum", 2),
            Scalar("maximum", 2),
            Scalar("slave_address"),
            Scalar("register", 2),
        ),
        _FUNCTION_ID.name,
        0,
    ),
    1: _keyed(
        "ModbusReg/1/rewrite",
        (
            _REGISTER,
            _FUNCTION_ID,
            Constant(1),
            Scalar("value_source"),
            Scalar("slave_address"),
            Scalar("register", 2),
        ),
        _FUNCTION_ID.name,
        1,
    ),
}
# The write functions of the first data byte: one register (0) or several (1).
_MODBUS_WRITE_FUNCTIONS = (0, 1)
_MODBUS_BY_FUNC = by_func("modbusCmd", {0: _MODBUS_ORDERS})


def _modbus(func: int, data: bytes, context: Context) -> Layout | str:
    """func 0 sends a command of the holder's command table. func 1 writes a
    register: the first data byte is the write function, and the second byte
    picks the variant."""
    if func != 1:
        return _MODBUS_BY_FUNC(func, data, context)
    if data and data[0] not in _MODBUS_WRITE_FUNCTIONS:
        return f"no ModbusReg layout for selector {data[0]}"
    return _picked(data, 1, "ModbusReg/1", "ModbusReg", _MODBUS_WRITES)


# --- Rs232IntSys, ZWave -----------------------------------------------------

_RS232 = _keyed(
    "Rs232IntSys/0",
    (
        Leaf(RS232_PORT, 0, 0),
        Scalar("frame_length"),
        Data("frame", "frame_length", opaque=True),
    ),
    0,
    0,
)
_ZWAVE = _keyed(
    "ZWave/0",
    (
        Leaf(ZWAVE_RADIO, 0, 0),
        Scalar("payload_length"),
        Data("payload", "payload_length", opaque=True),
    ),
    0,
    0,
)


# --- Satel ------------------------------------------------------------------

_SATEL_ZONES = Mask(SATEL_PANEL, 8, width=4)
# The PIN digit is the function id: 0-9, or 10 to clear every digit.
_SATEL_PIN = _keyed(
    "SatelPin/0",
    (Leaf(SATEL_PANEL, 9, 0), _FUNCTION_ID),
    _FUNCTION_ID.name,
    None,
    secret=True,
)
# The func 0 layouts by the first data byte.
_SATEL_BY_CODE = {
    **dict.fromkeys(range(11), _SATEL_PIN),
    **{
        code: _keyed(
            f"SatelZone/0/{code}", (Constant(code), _SATEL_ZONES), code - 11, None
        )
        for code in range(11, 18)
    },
}


def _satel_zone(first: int, second: int, function: int) -> Layout:
    return _keyed(
        f"SatelZone/1/{first}-{second}",
        (Constant(first), Constant(second), Reserved(1), _SATEL_ZONES),
        function,
        None,
    )


def _satel_output(second: int, function: int) -> Layout:
    return _keyed(
        f"SatelOutput/1/1-{second}",
        (
            Constant(1),
            Constant(second),
            Scalar("mask_length"),
            Mask(SATEL_PANEL, 2, width="mask_length"),
        ),
        function,
        None,
    )


# The func 1 layouts by the first two data bytes.
_SATEL_BY_PAIR = {
    **{(1, code): _satel_zone(1, code, code - 121) for code in range(128, 132)},
    **{(0, code): _satel_zone(0, code, code - 149) for code in range(160, 164)},
    **{(1, code): _satel_zone(1, code, code - 145) for code in range(160, 164)},
    (1, 136): _satel_output(136, 0),
    (1, 137): _satel_output(137, 1),
    (1, 145): _satel_output(145, 2),
}
_SATEL_BY_FUNC = _by_byte("Satel", {0: (0, _SATEL_BY_CODE)})


def _satel(func: int, data: bytes, context: Context) -> Layout | str:
    """func 0 picks by the first data byte: a PIN digit (0-10) or a zone
    command (11-17). func 1 picks a zone or output command by the first two
    bytes."""
    if func != 1:
        return _SATEL_BY_FUNC(func, data, context)
    if len(data) < 2:
        return "data too short for the Satel/1 layout"
    layout = _SATEL_BY_PAIR.get((data[0], data[1]))
    if layout is None:
        return f"no Satel layout for selector {data[0]}-{data[1]}"
    return layout


# --- Jablotron --------------------------------------------------------------

# The PIN digit is the function id: 0-9, or 10 for the star key.
_JABLOTRON_PIN = _keyed(
    "JablotronPin/0",
    (Leaf(JABLOTRON_PANEL, 5, 0), _FUNCTION_ID),
    _FUNCTION_ID.name,
    0,
    secret=True,
)
_JABLOTRON_ZONES = Mask(JABLOTRON_PANEL, 6)
_JABLOTRON_OUTPUT = Index(JABLOTRON_PANEL, 7)
# The func 0 layouts by the first data byte.
_JABLOTRON_BY_CODE = {
    **dict.fromkeys(range(11), _JABLOTRON_PIN),
    11: _keyed("JablotronZone/11", (Constant(11), _JABLOTRON_ZONES), 0, 0),
    12: _keyed("JablotronZone/12", (Constant(12), _JABLOTRON_ZONES), 1, 0),
    13: _keyed("JablotronOutput/13", (Constant(13), _JABLOTRON_OUTPUT), 0, 0),
    14: _keyed("JablotronOutput/14", (Constant(14), _JABLOTRON_OUTPUT), 1, 0),
}


# --- LoRa, IR ---------------------------------------------------------------

# The function id of a LoRa or IR action is its func nibble.
_LORA = {
    func: _keyed(
        f"LoRa/{func}",
        (Leaf(LORA_RADIO, 0, 0), Data("payload", opaque=True)),
        func,
        0,
    )
    for func in range(16)
}
_IR = {
    func: _keyed(f"IR/{func}", (Leaf(IR_SENDER, 0, 0), Scalar("ir_code")), func, 0)
    for func in range(16)
}


# --- MampAmp, MampTuner -----------------------------------------------------


def _amplifier(code: int, *fields: Segment) -> Layout:
    """The func 0 amplifier layout of the command ``code``, the second data
    byte, which is also the sub-function id."""
    return _keyed(
        f"MampAmp/0/{code}",
        (Leaf(AMPLIFIER, 0, 0), Reserved(1), Constant(code), *fields),
        0,
        code,
    )


_AMPLIFIER_COMMANDS = {
    0: _amplifier(0, Scalar("input")),
    **{code: _amplifier(code, Scalar("volume")) for code in (1, 2, 3)},
    **{code: _amplifier(code) for code in (4, 5)},
}
# The volume step. Its second data byte is the output type, which must be 1.
_AMPLIFIER_STEP = _keyed(
    "MampAmp/4",
    (
        Leaf(AMPLIFIER, 0, 0),
        SUB_FUNCTION_ID,
        Constant(1),
        Reserved(1),
        Scalar("limit_volume"),
        Scalar("volume_step"),
        Scalar("interval_s", divisor=100),
    ),
    1,
)


def _tuner(code: int, *fields: Segment) -> Layout:
    """The tuner layout of the command ``code``, the second data byte, which
    is also the sub-function id."""
    return _keyed(
        f"MampTuner/0/{code}",
        (Leaf(TUNER, 0, 0), Reserved(1), Constant(code), *fields),
        0,
        code,
    )


_TUNER_COMMANDS = {
    0: _tuner(0, Scalar("station")),
    **{code: _tuner(code) for code in range(1, 5)},
}


# --- MP3 --------------------------------------------------------------------

_PLAYER = Leaf(MP3_PLAYER, 0, 0)
# The player layouts by their command, the first data byte. Every layout is
# three bytes long.
_PLAYER_COMMANDS = {
    1: _keyed("MP3/0/1", (_PLAYER, Constant(1), Reserved(2)), 0, 0),
    2: _keyed("MP3/0/2", (_PLAYER, Constant(2), Reserved(2)), 1, 0),
    3: _keyed(
        "MP3/0/3",
        (_PLAYER, Constant(3), Scalar("track", 2, big_endian=True)),
        2,
        0,
    ),
    22: _keyed("MP3/0/22", (_PLAYER, Constant(22), Reserved(2)), 17, 0),
}


# --- KNX --------------------------------------------------------------------


def _big_endian(name: str) -> Scalar:
    return Scalar(name, 2, big_endian=True)


_KNX = _keyed(
    "KNX/0",
    (
        Leaf(KNX_BUS, 0, 0),
        SUB_FUNCTION_ID,
        _big_endian("group_address"),
        _big_endian("datapoint_main"),
        _big_endian("datapoint_sub"),
        _big_endian("send_interval_s"),
    ),
    0,
)


GATEWAYS = Registry(
    {
        "modbusCmd": _modbus,
        "Rs232IntSys": by_func("Rs232IntSys", {0: _RS232}),
        "Satel": _satel,
        "Jablotron": _by_byte("Jablotron", {0: (0, _JABLOTRON_BY_CODE)}),
        "ZWave": by_func("ZWave", {0: _ZWAVE}),
        "LoRa": by_func("LoRa", _LORA),
        "IR": by_func("IR", _IR),
        "MampAmp": _by_byte(
            "MampAmp", {0: (1, _AMPLIFIER_COMMANDS), 4: (1, {1: _AMPLIFIER_STEP})}
        ),
        "MampTuner": _by_byte("MampTuner", {0: (1, _TUNER_COMMANDS)}),
        "MP3": _by_byte("MP3", {0: (0, _PLAYER_COMMANDS)}),
        "KNX": by_func("KNX", {0: _KNX}),
    },
    tuple(
        ("special_function", name)
        for name in (
            MODBUS_ORDERS,
            MODBUS_REGISTER,
            RS232_PORT,
            SATEL_PANEL,
            JABLOTRON_PANEL,
            ZWAVE_RADIO,
            LORA_RADIO,
            IR_SENDER,
            AMPLIFIER,
            TUNER,
            MP3_PLAYER,
            KNX_BUS,
        )
    ),
    frozenset(
        {
            "ModbusOrders",
            "ModbusReg",
            "SatelPin",
            "SatelZone",
            "SatelOutput",
            "JablotronPin",
            "JablotronZone",
            "JablotronOutput",
        }
    ),
)
