"""The layouts of the panel backlight, light, screen, icon and key-lock actions.

BackLightRGWB, BackLightRgbOld and StatusLightRGB set the color of a panel's
backlight or status light, lightPercent and lightPercentNoLcd set its light
levels, LcdSetScNoAndMultizone sets its screen or a multizone line, LcdIcons
switches its screen icons, and KeyLock locks its keys. A target mask without a
fixed width takes every byte after the fixed fields.
"""

from __future__ import annotations

from functools import partial

from ._layout import (
    SUB_FUNCTION_ID,
    Constant,
    Context,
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

# The special functions of the screen-number and multizone targets. They do
# not depend on the special function the destination resolves to.
LCD_SCREEN = "LCD_SET_SC_NO"
LCD_MULTIZONE = "LCD_SET_MULTIZONE"

# The layout keys that a record on the reference install decodes to.
_PROVEN = frozenset({"BackLightRGWB/0", "lightPercentNoLcd/0"})

# The family's layout builder.
_layout = partial(keyed_layout, proven=_PROVEN)


def _func_0(layout: Layout) -> Selector:
    """The selector of a type whose one layout is func 0."""
    return by_func(layout.type, {0: layout}, "unknown func {func} for {kind}")


# --- BackLightRGWB, BackLightRgbOld, StatusLightRGB -------------------------

_COLOR = (Scalar("red"), Scalar("green"), Scalar("blue"))
_LIGHT_MASK = Mask(None, 0)
_BACKLIGHT_RGBW = _layout(
    "BackLightRGWB/0", (SUB_FUNCTION_ID, *_COLOR, Scalar("white"), _LIGHT_MASK), 0
)
_BACKLIGHT_RGB_OLD = _layout(
    "BackLightRgbOld/0", (SUB_FUNCTION_ID, *_COLOR, _LIGHT_MASK), 0
)
_STATUS_LIGHT = _layout("StatusLightRGB/0", (SUB_FUNCTION_ID, *_COLOR, _LIGHT_MASK), 0)


# --- lightPercent, lightPercentNoLcd, KeyLock -------------------------------

# The one target of an action on the whole panel, which no byte names.
_PANEL = Leaf(None, 0, 0)
_LIGHT_PERCENT = _layout(
    "lightPercent/0",
    (
        Scalar("backlight_percent"),
        Scalar("status_light_percent"),
        Scalar("lcd_percent"),
        _PANEL,
    ),
    0,
    0,
)
_LIGHT_PERCENT_NO_LCD = _layout(
    "lightPercentNoLcd/0",
    (Scalar("backlight_percent"), Scalar("status_light_percent"), _PANEL),
    0,
    0,
)
_KEY_LOCK = _layout(
    "KeyLock/0",
    (SUB_FUNCTION_ID, Scalar("duration_s", 2, divisor=100), _PANEL),
    0,
)


# --- LcdIcons ---------------------------------------------------------------

# Bit b of the mask names the icon at io 4 * screen_number + b. All 8 bits
# count, so bits 4-7 name the next screen's icons.
_LCD_ICONS = _layout(
    "LcdIcons/0",
    (
        SUB_FUNCTION_ID,
        Scalar("screen_number"),
        Mask(None, 0, width=1, io_field="screen_number", io_step=4),
    ),
    0,
)


# --- LcdSetScNoAndMultizone -------------------------------------------------

_SCREEN_NUMBER = _layout(
    "LcdSetScNo/1",
    (Constant(1), Scalar("screen_number"), Leaf(LCD_SCREEN, 0, 0)),
    0,
    0,
)


def _zone_temperature(name: str) -> Scalar:
    """A temperature in tenths of a degree, written 1000 above its value."""
    return Scalar(name, 2, signed=True, divisor=10, offset=-1000)


def _multizone(code: int, sub: int, *fields: Segment) -> Layout:
    """The multizone layout of one zone code, whose sub-function id is
    ``sub``."""
    return _layout(
        f"LcdSetMultizone/0/{code}",
        (
            Constant(0),
            Constant(code),
            Scalar("lcd_line"),
            *fields,
            Leaf(LCD_MULTIZONE, 0, 0),
        ),
        0,
        sub,
    )


_STEP = Scalar("step_c", divisor=10)
# The multizone layouts by zone code.
_MULTIZONE = {
    0: _multizone(0, 0, Scalar("zone_number"), Reserved(4)),
    1: _multizone(1, 1, Reserved(1), Scalar("zone_mask", 4)),
    2: _multizone(2, 2, Reserved(1), Scalar("zone_mask", 4)),
    10: _multizone(10, 3, _zone_temperature("temperature_c"), Reserved(1)),
    11: _multizone(11, 4, _zone_temperature("upper_limit_c"), _STEP),
    12: _multizone(12, 5, _zone_temperature("lower_limit_c"), _STEP),
}


def _screen_or_zone(func: int, data: bytes, context: Context) -> Layout | str:
    """The first data byte picks a screen number (1) or a multizone line (0),
    whose zone code the second byte holds. The func nibble picks nothing."""
    if not data:
        return "data too short for the LcdSetScNoAndMultizone layout"
    if data[0] == 1:
        return _SCREEN_NUMBER
    if data[0] != 0:
        return f"unknown selector {data[0]} for LcdSetScNoAndMultizone"
    if len(data) < 2:
        return "data too short for the LcdSetMultizone/0 layout"
    zone = _MULTIZONE.get(data[1])
    if zone is None:
        return f"unknown selector {data[1]} for LcdSetMultizone"
    return zone


PANELS = Registry(
    {
        "BackLightRGWB": _func_0(_BACKLIGHT_RGBW),
        "BackLightRgbOld": _func_0(_BACKLIGHT_RGB_OLD),
        "StatusLightRGB": _func_0(_STATUS_LIGHT),
        "lightPercent": _func_0(_LIGHT_PERCENT),
        "lightPercentNoLcd": _func_0(_LIGHT_PERCENT_NO_LCD),
        "LcdSetScNoAndMultizone": _screen_or_zone,
        "LcdIcons": _func_0(_LCD_ICONS),
        "KeyLock": _func_0(_KEY_LOCK),
    },
    tuple(("special_function", name) for name in (LCD_SCREEN, LCD_MULTIZONE)),
    frozenset({"LcdSetScNo", "LcdSetMultizone"}),
)
