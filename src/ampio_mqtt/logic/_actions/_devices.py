"""The layouts of the buzzer, roller, thermostat, DALI and group actions.

buzzer and BuzzerOld sound the holder's buzzer, rol drives rollers, mrt sets
thermostats, dali drives DALI lights, and GroupControl sets a group. A target
mask without a fixed width takes the bytes that the fixed fields after it
leave.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial

from ._layout import (
    SUB_FUNCTION_ID,
    ActionError,
    Constant,
    Context,
    Group,
    Layout,
    Leaf,
    Mask,
    Registry,
    Reserved,
    Scalar,
    Value,
    Variants,
    View,
    by_func,
    keyed_layout,
    leaf,
)

# The special functions that a DALI address names: one device, one group, or
# every device on the bus.
DALI_DEVICE = "DALI_DEVICE_CNT"
DALI_GROUP = "DALI_GROUP_CNT"
DALI_BROADCAST = "DALI_BROADCAST_CNT"

# The layout keys that a record on the reference install decodes to.
_PROVEN = frozenset({"rol/0"})

# The family's layout builder.
_layout = partial(keyed_layout, proven=_PROVEN)


def _integer(value: Value, what: str) -> int:
    if not isinstance(value, int):
        raise ActionError(f"{what} needs an integer, not {value!r}")
    return value


def _unsigned(value: Value, width: int, what: str) -> bytes:
    """The bytes of an unsigned number, big-endian."""
    number = _integer(value, what)
    top = (1 << 8 * width) - 1
    if not 0 <= number <= top:
        raise ActionError(f"{what} needs a number from 0 to {top}, not {number}")
    return number.to_bytes(width, "big")


# --- the segments of this family --------------------------------------------


def _dali_target(context: Context, member: str, io: int) -> View:
    return View(targets=(leaf(context, member, 0, io),))


@dataclass(frozen=True, slots=True)
class DaliCoreAddress:
    """The address byte of a DALI forward frame: a 7-bit address above the S
    bit. Address 127 is broadcast, an address with bit 6 set is the group in
    its low four bits, and any other address is a device."""

    width: int = 1
    name: None = None

    def read(self, raw: bytes) -> Value:
        return raw[0]

    def write(self, value: Value) -> bytes:
        return _unsigned(value, 1, "a DALI address")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        address = _integer(value, "a DALI address") >> 1
        if address == 127:
            return _dali_target(context, DALI_BROADCAST, 0)
        if address & 64:
            return _dali_target(context, DALI_GROUP, address & 15)
        return _dali_target(context, DALI_DEVICE, address)


@dataclass(frozen=True, slots=True)
class DaliAmpioAddress:
    """An Ampio DALI address byte. Bit 7 is broadcast, bit 6 is the group in
    the low four bits, and any other byte is a device."""

    width: int = 1
    name: None = None

    def read(self, raw: bytes) -> Value:
        return raw[0]

    def write(self, value: Value) -> bytes:
        return _unsigned(value, 1, "a DALI address")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        address = _integer(value, "a DALI address")
        if address & 128:
            return _dali_target(context, DALI_BROADCAST, 0)
        if address & 64:
            return _dali_target(context, DALI_GROUP, address & 15)
        return _dali_target(context, DALI_DEVICE, address)


@dataclass(frozen=True, slots=True)
class Group12:
    """Two bytes that name a group by a 12-bit number: the high nibble of the
    first byte, then the second byte. The low nibble of the first byte is a
    kind, shown as the param named ``kind_param``."""

    kind_param: str
    width: int = 2
    name: None = None

    def read(self, raw: bytes) -> Value:
        return int.from_bytes(raw, "big")

    def write(self, value: Value) -> bytes:
        return _unsigned(value, 2, "a group field")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        number = _integer(value, "a group field")
        group = number >> 12 << 8 | number & 255
        kind = number >> 8 & 15
        return View(targets=(Group(group),), params={self.kind_param: kind})


# --- buzzer, BuzzerOld ------------------------------------------------------

# The one target of a buzzer action, which no byte names.
_BUZZER = Leaf(None, 0, 0)
_BUZZER_LAYOUTS: dict[int, Layout | Variants] = {
    0: _layout(
        "buzzer/0",
        (
            _BUZZER,
            SUB_FUNCTION_ID,
            Scalar("tone_number"),
            Scalar("duration_s", divisor=100),
        ),
        0,
    ),
    1: _layout(
        "buzzer/1",
        (
            _BUZZER,
            SUB_FUNCTION_ID,
            Scalar("delay_s", 2, divisor=100),
            Scalar("tone_number"),
            Scalar("speed"),
            Scalar("duration_s", 2, divisor=100),
            Scalar("tone_number_2"),
            Scalar("speed_2"),
            Scalar("duration_2_s", 2, divisor=100),
            Scalar("cycle_count"),
        ),
        1,
    ),
}
_BUZZER_OLD: dict[int, Layout | Variants] = {
    0: _layout(
        "BuzzerOld/0",
        (
            _BUZZER,
            SUB_FUNCTION_ID,
            Scalar("tone_number"),
            Scalar("duration_s", divisor=10),
        ),
        0,
    ),
}


# --- rol --------------------------------------------------------------------

_ROL_MASK = Mask(None, 0)
_ROL: dict[int, Layout | Variants] = {
    0: _layout(
        "rol/0",
        (
            SUB_FUNCTION_ID,
            _ROL_MASK,
            Scalar("delay_s", 3, divisor=100),
            Scalar("roller_time"),
        ),
        0,
    ),
    1: Variants(
        {
            0: _layout(
                "rol/1/set",
                (
                    Constant(0),
                    _ROL_MASK,
                    Scalar("delay_s", 2, divisor=100),
                    Scalar("roller_position_percent"),
                    Scalar("slat_position_percent"),
                    Scalar("next_roller_delay_s", divisor=100),
                ),
                1,
                0,
            ),
        },
        _layout(
            "rol/1/step",
            (
                SUB_FUNCTION_ID,
                _ROL_MASK,
                Scalar("delay_s", 2, divisor=100),
                Scalar("roller_step_percent"),
                Scalar("slat_step_percent"),
                Scalar("next_roller_delay_s", divisor=100),
            ),
            1,
        ),
    ),
}


# --- mrt --------------------------------------------------------------------

# The thermostat class of a holder type. Any other type, or none, is "other".
_MRT_CLASS: Mapping[int | None, str] = {
    19: "typ19-21",
    20: "typ19-21",
    21: "typ19-21",
    22: "typ22",
    23: "typ23",
}


def _mrt_layouts(suffix: str, offset: int) -> dict[int, Layout | Variants]:
    """The mrt layouts of one class, whose temperatures read ``offset`` from
    the raw value, in tenths of a degree."""

    def temperature(name: str) -> Scalar:
        return Scalar(name, 2, signed=True, divisor=10, offset=offset)

    mask = Mask(None, 0)
    return {
        0: _layout(
            f"mrt/0/{suffix}",
            (
                SUB_FUNCTION_ID,
                mask,
                temperature("temperature_c"),
                temperature("temperature_after_delay_c"),
                Scalar("delay_min", 2, divisor=6000),
                Scalar("duration_min", 2, divisor=6000),
            ),
            0,
        ),
        1: _layout(
            f"mrt/1/{suffix}",
            (
                SUB_FUNCTION_ID,
                mask,
                temperature("temperature_limit_c"),
                Scalar("step_c", divisor=10),
                Scalar("interval_s", divisor=100),
            ),
            1,
        ),
    }


_MRT_BY_CLASS = {
    suffix: by_func("mrt", _mrt_layouts(suffix, offset))
    for suffix, offset in (
        ("typ19-21", -1000),
        ("typ22", -1000),
        ("typ23", -1000),
        ("other", 0),
    )
}


def _mrt(func: int, data: bytes, context: Context) -> Layout | str:
    """The holder's type picks the class, then the func nibble the layout."""
    suffix = _MRT_CLASS.get(context.typ, "other")
    return _MRT_BY_CLASS[suffix](func, data, context)


# --- dali -------------------------------------------------------------------

_DALI_DIRECT = _layout(
    "dali/0/dapc", (DaliCoreAddress(), Scalar("level"), Reserved(1)), 0, 1000
)
_DALI_COMMAND = _layout(
    "dali/0/command", (DaliCoreAddress(), SUB_FUNCTION_ID, Reserved(1)), 0
)
_DALI_INTERVAL = Scalar("interval_s", divisor=10)
_DALI_BY_FUNC = by_func(
    "dali",
    {
        6: _layout("dali/6", (SUB_FUNCTION_ID, DaliAmpioAddress(), Scalar("level")), 1),
        8: _layout("dali/8", (DaliAmpioAddress(), SUB_FUNCTION_ID, _DALI_INTERVAL), 2),
        10: _layout(
            "dali/10",
            (
                SUB_FUNCTION_ID,
                DaliAmpioAddress(),
                Scalar("operation_code"),
                _DALI_INTERVAL,
            ),
            3,
        ),
        1: Variants(
            {
                0: _layout(
                    "dali/1/warmth",
                    (Constant(0), DaliAmpioAddress(), Scalar("color_temperature_k", 2)),
                    4,
                    0,
                ),
                1: _layout(
                    "dali/1/rgbw",
                    (
                        Constant(1),
                        DaliAmpioAddress(),
                        *(Scalar(c) for c in ("red", "green", "blue", "white")),
                    ),
                    4,
                    1,
                ),
            },
            _layout("dali/1/other", (SUB_FUNCTION_ID, DaliAmpioAddress()), 4),
        ),
    },
)


def _dali(func: int, data: bytes, context: Context) -> Layout | str:
    """func 0 picks by the S bit, bit 0 of the address byte: a direct level
    when it is 0 or the byte is missing, else a command."""
    if func == 0:
        return _DALI_COMMAND if data and data[0] & 1 else _DALI_DIRECT
    return _DALI_BY_FUNC(func, data, context)


# --- GroupControl -----------------------------------------------------------

_GROUP_CONTROL = _layout(
    "GroupControl/any",
    (SUB_FUNCTION_ID, Group12("kind"), Scalar("attribute"), Scalar("value")),
    0,
)


def _group_control(func: int, data: bytes, context: Context) -> Layout | str:
    """One layout. The func nibble picks nothing."""
    return _GROUP_CONTROL


DEVICES = Registry(
    {
        "buzzer": by_func("buzzer", _BUZZER_LAYOUTS),
        "BuzzerOld": by_func("BuzzerOld", _BUZZER_OLD),
        "rol": by_func("rol", _ROL),
        "mrt": _mrt,
        "dali": _dali,
        "GroupControl": _group_control,
    },
    tuple(
        ("special_function", name) for name in (DALI_DEVICE, DALI_GROUP, DALI_BROADCAST)
    ),
)
