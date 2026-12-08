"""The layouts of the output, value, color and event actions.

bin and BinSimple switch outputs, u8 and i16 set values, rgbw and WW set
colors, and event sends an event number. A target mask without a fixed width
takes the bytes that the fixed fields after it leave.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .._legacy import VIRTUAL_IN_OUT
from ._layout import (
    Constant,
    Context,
    Implied,
    Layout,
    Mask,
    Registry,
    Reserved,
    Scalar,
    Segment,
    Selector,
)

# A bin mask names the outputs of this special function and of VIRTUAL_IN_OUT
# under sub-function 2.
R14_IN_OUT = "R14_BIN_IN_OUT"
# The one special function that i16 actions decode for.
ANALOG_I16 = "IO_TYPE_FLAG_ANALOG_I16"

# The layout keys that a record on the reference install decodes to.
_PROVEN = frozenset({"bin/0", "bin/1", "u8/0", "rgbw/0", "rgbw/6", "event/any/u16le"})

_SUB = Scalar("sub_function_id", param=False)


def _layout(
    key: str,
    segments: tuple[Segment, ...],
    function: int,
    sub_function: int | str = "sub_function_id",
) -> Layout:
    """A layout whose semantic type is the first part of its key."""
    kind = key.split("/", 1)[0]
    return Layout(key, kind, segments, function, sub_function, proven=key in _PROVEN)


def _seconds(name: str, width: int = 3, divisor: int = 100) -> Scalar:
    return Scalar(name, width, divisor=divisor)


_INTERVAL = _seconds("interval_s", 1)


@dataclass(frozen=True, slots=True)
class _Variants:
    """Layouts picked by the first data byte, and the layout for any other
    byte or no byte."""

    layouts: Mapping[int, Layout]
    other: Layout

    def pick(self, data: bytes) -> Layout:
        return self.layouts.get(data[0], self.other) if data else self.other


def _by_func(kind: str, table: Mapping[int, Layout | _Variants]) -> Selector:
    """A selector that picks by the func nibble, then by a variant byte."""

    def select(func: int, data: bytes, context: Context) -> Layout | str:
        choice = table.get(func)
        if choice is None:
            return f"no {kind} layout for func {func}"
        return choice.pick(data) if isinstance(choice, _Variants) else choice

    return select


# --- bin, BinSimple ---------------------------------------------------------


def _bin_layouts(kind: str, sub: int) -> dict[int, Layout]:
    """The bin or BinSimple layouts by func, with the mask under ``sub``."""
    value = (Scalar("value"), Scalar("value_after"))
    tails: dict[int, tuple[Segment, ...]] = {
        0: (),
        1: (*value, _seconds("delay_s"), _seconds("duration_s")),
        2: (
            *value,
            _seconds("off_time_s"),
            _seconds("on_time_s"),
            Scalar("cycle_count"),
        ),
        3: (
            Scalar("value"),
            Scalar("value_final"),
            _seconds("delay_s"),
            _seconds("on_time_s"),
            _seconds("time_between_s"),
        ),
    }
    head = (_SUB, Mask(None, sub))
    return {
        func: _layout(f"{kind}/{func}", (*head, *tail), func)
        for func, tail in tails.items()
    }


def _bin_selector(kind: str) -> Selector:
    """The selector of bin or BinSimple, which share their segments."""
    by_sub = {sub: _by_func(kind, _bin_layouts(kind, sub)) for sub in (0, 2)}

    def select(func: int, data: bytes, context: Context) -> Layout | str:
        names = context.names.special_function
        paired = context.sf_id in (names[VIRTUAL_IN_OUT], names[R14_IN_OUT])
        return by_sub[2 if paired else 0](func, data, context)

    return select


# --- u8, i16 ----------------------------------------------------------------


def _value_table(kind: str, width: int, signed: bool) -> dict[int, Layout | _Variants]:
    """The u8 or i16 layouts by func, for values of ``width`` bytes."""

    def level(name: str) -> Scalar:
        return Scalar(name, width, signed=signed)

    def speed(name: str) -> Scalar:
        return Scalar(name, width)

    mask = Mask(None, 0)
    head = (_SUB, mask, level("value"), level("value_final"))
    ramp = (speed("speed_up"), speed("speed_down"))
    source = (
        Scalar("source_function"),
        Scalar("source_data_type"),
        Scalar("source_value_number"),
        Scalar("value_offset_type"),
        Scalar("multiplier", 2),
        Scalar("divider", 2),
        Scalar("shift", 2, signed=signed),
        level("minimum"),
        level("maximum"),
    )
    return {
        6: _layout(f"{kind}/6", (*head, level("step_size")), 0),
        0: _layout(
            f"{kind}/0",
            (*head, _seconds("delay_s"), *ramp, _seconds("duration_s")),
            1,
        ),
        1: _layout(
            f"{kind}/1",
            (
                *head,
                _seconds("off_time_s"),
                *ramp,
                _seconds("on_time_s"),
                Scalar("cycle_count"),
            ),
            2,
        ),
        2: _layout(
            f"{kind}/2",
            (
                *head,
                _seconds("delay_s"),
                *ramp,
                _seconds("on_time_s"),
                _seconds("time_between_s"),
            ),
            3,
        ),
        10: _layout(
            f"{kind}/10",
            (
                _SUB,
                mask,
                level("minimum"),
                level("maximum"),
                level("step_size"),
                _INTERVAL,
            ),
            4,
        ),
        11: _Variants(
            {
                0: _layout(f"{kind}/11/0", (Constant(0), *source, mask), 5, 0),
                1: _layout(
                    f"{kind}/11/1",
                    (Constant(1), Scalar("source_value_number"), mask),
                    5,
                    1,
                ),
            },
            _layout(f"{kind}/11/other", (_SUB,), 5),
        ),
    }


_I16_BY_FUNC = _by_func("i16", _value_table("i16", 2, signed=True))


def _i16(func: int, data: bytes, context: Context) -> Layout | str:
    """i16 decodes for its one special function only."""
    if context.sf_id != context.names.special_function[ANALOG_I16]:
        return f"no i16 layout for special function {context.sf_id}"
    return _I16_BY_FUNC(func, data, context)


# --- rgbw -------------------------------------------------------------------


def _channels(suffix: str) -> tuple[Scalar, ...]:
    return tuple(Scalar(f"{c}{suffix}") for c in ("red", "green", "blue", "white"))


_RGBW_MASK = Mask(None, 0)
_RGBW_TIME: tuple[Segment, ...] = (
    _SUB,
    _RGBW_MASK,
    *_channels(""),
    *_channels("_final"),
    _seconds("delay_s"),
    Scalar("step_size"),
    Scalar("step_size_final"),
    _seconds("duration_s"),
)
_RGBW_RANGE: tuple[Segment, ...] = (
    _SUB,
    _RGBW_MASK,
    *_channels("_min"),
    *_channels("_max"),
    Scalar("step_size"),
    _INTERVAL,
)
_RGBW: dict[int, Layout | _Variants] = {
    6: _layout("rgbw/6", (_SUB, Scalar("step_size"), _RGBW_MASK, *_channels("")), 0),
    0: _layout("rgbw/0", _RGBW_TIME, 1),
    1: _layout("rgbw/1", (*_RGBW_TIME, Scalar("cycle_count")), 2),
    3: _layout("rgbw/3", _RGBW_RANGE, 3),
    10: _layout("rgbw/10", _RGBW_RANGE, 4),
    11: _layout("rgbw/11", (_SUB, Reserved(1), _RGBW_MASK), 5),
}


# --- WW ---------------------------------------------------------------------

_WW_MASK = Mask(None, 0, width=1)
_POWER = (Scalar("power_level"), _seconds("power_time_s", 2, 10))
_COLDNESS = (Scalar("coldness_level"), _seconds("coldness_time_s", 2, 10))
_WW_MAX = _layout(
    "WW/1/max", (_SUB, _WW_MASK, Scalar("maximum"), Scalar("step_size"), _INTERVAL), 1
)
_WW_MIN = _layout(
    "WW/1/min", (_SUB, _WW_MASK, Scalar("minimum"), Scalar("step_size"), _INTERVAL), 1
)
_WW_MIN_MAX = _layout(
    "WW/1/min-max",
    (
        _SUB,
        _WW_MASK,
        Scalar("minimum"),
        Scalar("maximum"),
        Scalar("step_size"),
        _INTERVAL,
    ),
    1,
)
_WW: dict[int, Layout | _Variants] = {
    0: _Variants(
        {
            0: _layout("WW/0/0", (Constant(0), _WW_MASK, *_POWER), 0, 0),
            1: _layout("WW/0/1", (Constant(1), _WW_MASK, *_COLDNESS), 0, 1),
            2: _layout("WW/0/2", (Constant(2), _WW_MASK, *_POWER, *_COLDNESS), 0, 2),
            3: _layout(
                "WW/0/3",
                (Constant(3), _WW_MASK, *_POWER, Implied("from_memory", 0)),
                0,
                3,
            ),
            4: _layout(
                "WW/0/4",
                (Constant(4), _WW_MASK, *_POWER, Implied("from_memory", 1)),
                0,
                3,
            ),
        },
        _layout("WW/0/other", (_SUB, _WW_MASK), 0),
    ),
    1: _Variants(
        {
            0: _WW_MAX,
            3: _WW_MAX,
            1: _WW_MIN,
            4: _WW_MIN,
            2: _WW_MIN_MAX,
            5: _WW_MIN_MAX,
        },
        _layout("WW/1/other", (_SUB, _WW_MASK), 1),
    ),
}


# --- event ------------------------------------------------------------------

_EVENT_U8 = _layout("event/any/u8", (Scalar("event", param=False),), 0, 0)
_EVENT_U16 = _layout("event/any/u16le", (Scalar("event", 2, param=False),), 0, 0)


def _event(func: int, data: bytes, context: Context) -> Layout | str:
    """The event number is one byte or two, by the data length. The func
    nibble picks nothing."""
    if not data:
        return "data too short for the event layout"
    return _EVENT_U8 if len(data) == 1 else _EVENT_U16


CORE = Registry(
    {
        "bin": _bin_selector("bin"),
        "BinSimple": _bin_selector("BinSimple"),
        "u8": _by_func("u8", _value_table("u8", 1, signed=False)),
        "i16": _i16,
        "rgbw": _by_func("rgbw", _RGBW),
        "WW": _by_func("WW", _WW),
        "event": _event,
    },
    tuple(
        ("special_function", name) for name in (VIRTUAL_IN_OUT, R14_IN_OUT, ANALOG_I16)
    ),
)
