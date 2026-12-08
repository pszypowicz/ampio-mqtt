"""The layouts of the protocol-25 actions.

BinP25 switches a binary output, WorkingMode sets a working mode, BuzzerP25
sounds a buzzer, BacklightBAmpioLCD sets the button and screen light levels of
a panel, and U8EnumP25 sets an enumerated value. A protocol-25 action's func is
a whole byte, and its low nibble picks the layout. The dispatch registry holds
none of these types, because the decoder reads no protocol-25 record.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial

from ._layout import (
    SUB_FUNCTION_ID,
    Constant,
    Context,
    Index,
    Layout,
    Registry,
    Reserved,
    Scalar,
    Segment,
    Selector,
    by_func,
    keyed_layout,
)

# No record on the reference install decodes to a protocol-25 layout.
_keyed = partial(keyed_layout, proven=frozenset())


def _mask_length(length: int) -> str:
    return f"mask length {length} is a form Designer never writes"


def _single_target(
    kind: str, fields: Mapping[int, tuple[Segment, ...]], *, sub_from_func: bool
) -> Selector:
    """The selector of a type whose func low nibble picks the fields after the
    target and the sub-function id.

    The first data byte holds a mask length in its low nibble, and only the
    byte 0, one target, has a layout. The target's sub-function is the func high
    nibble when ``sub_from_func`` holds, else 0.
    """

    def select(func: int, data: bytes, context: Context) -> Layout | str:
        function = func & 15
        if function not in fields:
            return f"no {kind} layout for func {function}"
        if data and data[0] & 15:
            return _mask_length(data[0] & 15)
        if data and data[0]:
            return f"no {kind} layout for selector {data[0]}"
        target = Index(None, func >> 4 if sub_from_func else 0)
        segments: tuple[Segment, ...] = (
            Constant(0),
            target,
            SUB_FUNCTION_ID,
            *fields[function],
        )
        return _keyed(f"{kind}/{function}", segments, function)

    return select


# The two bytes after the sub-function id are constants that no reader names.
_BIN_P25 = _single_target(
    "BinP25", {function: (Reserved(2),) for function in range(4)}, sub_from_func=True
)

# The buzzer times are in 10 ms ticks.
_BUZZER_P25 = _single_target(
    "BuzzerP25",
    {
        0: (Scalar("tone_number"), Scalar("duration_s", divisor=100)),
        1: (
            Scalar("tone_number"),
            Scalar("duration_s", 2, divisor=100),
            Scalar("tone_number_2"),
            Scalar("duration_2_s", 2, divisor=100),
            Scalar("cycle_count"),
        ),
    },
    sub_from_func=False,
)

# A percent of 101 leaves that light level unchanged.
_BACKLIGHT_B_AMPIO_LCD = _single_target(
    "BacklightBAmpioLCD",
    {0: (Scalar("button_backlight_percent"), Scalar("lcd_backlight_percent"))},
    sub_from_func=False,
)

_U8_ENUM_P25 = _single_target(
    "U8EnumP25",
    {function: (Scalar("value"),) for function in range(2)},
    sub_from_func=True,
)

# The first byte is the target's io and the second the sub-function id. No
# byte holds a mask length.
_WORKING_MODE = by_func(
    "WorkingMode",
    {
        0: _keyed(
            "WorkingMode/0",
            (Index(None, 0), SUB_FUNCTION_ID, Scalar("mode"), Scalar("priority")),
            0,
        )
    },
)


def _working_mode(func: int, data: bytes, context: Context) -> Layout | str:
    """The func high nibble holds a mask length, and only 0, one target, has a
    layout. Then the low nibble picks it."""
    if func >> 4:
        return _mask_length(func >> 4)
    return _WORKING_MODE(func, data, context)


P25 = Registry(
    {
        "BinP25": _BIN_P25,
        "WorkingMode": _working_mode,
        "BuzzerP25": _BUZZER_P25,
        "BacklightBAmpioLCD": _BACKLIGHT_B_AMPIO_LCD,
        "U8EnumP25": _U8_ENUM_P25,
    }
)
