"""Leaf keys, each module's leaf tree, and the resolution of a condition's
trigger and link members to leaf states."""

from __future__ import annotations

from ampio_mqtt.logic import (
    EXTRACTOR,
    BroadcastLayout,
    Catalogue,
    SpecialFunction,
    SubFunction,
    TableLayout,
)
from ampio_mqtt.logic._catalogue import SUB_FUNCTION_ENUM_NAMES
from ampio_mqtt.logic._leaves import leaf_key, leaf_tree
from ampio_mqtt.logic._legacy import SupportedFunction


def members(text: str) -> dict[str, int]:
    """Enum members from ``NAME=value`` words."""
    pairs = (word.split("=") for word in text.split())
    return {name: int(value) for name, value in pairs}


ALARM = members("""
    Input=1 Output=2 Armed=3 Alarmed=4 EntryTime=5 ExitTimeAbove10s=6
    ExitTimeBelove10s=7 Zone=8 PinFunc=9
""")
SUB = {
    "sub_function_in_out": members("in=1 out=2"),
    "sub_function_lcd_type": members("LcdType=0 Multizone=1"),
    "sub_function_thermostat": members("""
        SetTemp=1 MeansTemp=2 DiffTemp=3 Mode=4 OnOff=5 Lock=6 Colling=7 LcdLeaf=8
        LcdMultizone=9
    """),
    "sub_function_time": members(
        "Year=1 Mon=2 MDay=3 WDay=4 Hour=5 Min=6 DayNight=7 HourLcd=8 DateLcd=9"
    ),
    "sub_function_alarm": ALARM,
    "sub_function_satel": ALARM,
    "sub_function_amplifier": members("""
        MAMP_AMP_SRC=1 MAMP_AMP_VOL=2 MAMP_AMP_BASS=3 MAMP_AMP_MID=4
        MAMP_AMP_TREBLE=5 MAMP_AMP_TEMPERATURE=6
    """),
    "sub_function_tuner": members("""
        RDS0_5=1 RDS6_7=2 MAMP_TUNER_FREQ=3 MAMP_TUNER_PROG_NUM=4 MAMP_TUNER_RSSI=5
        MAMP_TUNER_STEREO=6
    """),
    "sub_function_roller": members("DrivePos=0 DriveBin=1 SlatPos=2 LockBin=3"),
    "sub_function_screen": members(
        "Screen=1 BinInput=2 Backlight=3 Brightness=4 Multizone=5 KeyLock=6"
    ),
    "sub_function_screen_mask": members("Screen=1 BinInput=2"),
    "sub_function_remote": members("Short=1 Long=2 RemoteNum=3"),
    "sub_function_warm_white": members("WwPower=1 WwColdness=2"),
}


def layout(
    io_offset: int, io_count: int, data_type: str, start_byte: int | None = None
) -> BroadcastLayout:
    return BroadcastLayout(io_offset, io_count, data_type, start_byte)


def sub(
    visual: str | None = None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    *,
    not_a_leaf: bool = False,
) -> SubFunction:
    return SubFunction(
        None, None, None, broadcasts, visual_type=visual, not_a_leaf=not_a_leaf
    )


def function(
    name: str,
    trigger: str | None = None,
    *,
    visual: str | None = None,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    subs: dict[int, SubFunction] | None = None,
    fixed: bool = False,
    generic: bool = False,
    unused: bool = False,
    not_a_leaf: bool = False,
) -> SpecialFunction:
    """A special function with only the fields the resolvers read."""
    return SpecialFunction(
        name=name,
        rw=None,
        visual_type=visual,
        trigger_type=trigger,
        action_type=None,
        action_dst_raw=None,
        fixed=fixed,
        generic=generic,
        broadcasts=broadcasts or {},
        sub_functions=subs or {},
        unused=unused,
        not_a_leaf=not_a_leaf,
    )


def _set(functions: dict[int, SpecialFunction], marked: str) -> dict[int, TableLayout]:
    """The fixed or the generic set, derived as the extractor derives it."""
    found: dict[int, TableLayout] = {}
    for sf_id, sf in functions.items():
        if getattr(sf, marked):
            for br_type, row in sf.broadcasts.items():
                found[br_type] = TableLayout(
                    sf_id, 0, row.io_offset, row.io_count, row.data_type
                )
    return dict(sorted(found.items()))


# The functions the resolvers name for units, by their Designer ids.
UNIT_FUNCTIONS = members("LIGHT=65 DALI_LUX_CNT=77 MRDN_VOLTAGE=96")


def make_catalogue(
    functions: dict[int, SpecialFunction],
    *,
    sub_functions: dict[str, dict[str, int]] | None = None,
) -> Catalogue:
    """A catalogue of the given functions. The special-function enum names
    each function by its ``name``."""
    return Catalogue(
        bundle_sha256="0" * 64,
        extractor=EXTRACTOR,
        designer_version=None,
        special_functions=dict(sorted(functions.items())),
        broadcast_tables={},
        fixed_broadcasts=_set(functions, "fixed"),
        generic_broadcasts=_set(functions, "generic"),
        action_ids={},
        action_fallback={},
        functions={},
        enums={
            "special_function": {
                **UNIT_FUNCTIONS,
                **{sf.name: sf_id for sf_id, sf in functions.items()},
            },
            "action_id": {},
            "broadcast_table": {},
            "action_type": {},
            "data_type": {},
            "trigger_type": {},
            **{
                name: (SUB if sub_functions is None else sub_functions).get(name, {})
                for name in SUB_FUNCTION_ENUM_NAMES
            },
        },
    )


def fn(sf_id: int, count: int, *subs: tuple[int, int]) -> SupportedFunction:
    return SupportedFunction(sf_id, count, subs)


def test_a_leaf_key_is_the_group_and_the_mac_in_short_hex_then_decimal_ids() -> None:
    assert leaf_key(0, 0x1A2B, 257, 2, 0) == "leaf_0_1a2b_257_2_0"
    assert leaf_key(0, 0x00C0DE, 3, 0, 31) == "leaf_0_c0de_3_0_31"
    assert leaf_key(5, 0x11010203, 77, 0, 4) == "leaf_5_11010203_77_0_4"


TREE = make_catalogue(
    {
        1: function("ONE", subs={2: sub(), 3: sub(not_a_leaf=True)}),
        2: function("TWO", not_a_leaf=True, subs={1: sub(), 2: sub()}),
        4: function("FOUR", unused=True, subs={1: sub()}),
    }
)


def keys(*leaves: tuple[int, int, int]) -> frozenset[str]:
    return frozenset(leaf_key(0, 0xAB, sf, sub_id, io) for sf, sub_id, io in leaves)


def test_an_entry_gives_its_count_of_leaves_and_its_sub_counts() -> None:
    tree = leaf_tree(0xAB, [fn(1, 2, (2, 3))], TREE)
    assert tree == keys((1, 0, 0), (1, 0, 1), (1, 2, 0), (1, 2, 1), (1, 2, 2))


def test_an_unknown_or_unused_function_gives_no_leaves() -> None:
    assert leaf_tree(0xAB, [fn(9, 4), fn(4, 2, (1, 2))], TREE) == frozenset()


def test_a_function_not_a_leaf_gives_only_its_sub_function_leaves() -> None:
    assert leaf_tree(0xAB, [fn(2, 4, (1, 1), (2, 2))], TREE) == keys(
        (2, 1, 0), (2, 2, 0), (2, 2, 1)
    )


def test_a_missing_or_leafless_sub_function_gives_no_leaves() -> None:
    assert leaf_tree(0xAB, [fn(1, 0, (3, 4), (7, 4))], TREE) == frozenset()


def test_repeated_entries_add_up_to_the_largest_count() -> None:
    assert leaf_tree(0xAB, [fn(1, 1), fn(1, 3), fn(1, 2)], TREE) == keys(
        (1, 0, 0), (1, 0, 1), (1, 0, 2)
    )
