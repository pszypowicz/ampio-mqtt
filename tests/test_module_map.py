"""The legacy steps that complete a module's function lists, and each module's
broadcast map and action map."""

from __future__ import annotations

import base64
import os
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    EXTRACTOR,
    ActionId,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    SpecialFunction,
    SubFunction,
    TableLayout,
    extract_catalogue,
    load_snapshot,
)
from ampio_mqtt.logic._catalogue import SUB_FUNCTION_ENUM_NAMES
from ampio_mqtt.logic._legacy import (
    CASES,
    PREAMBLE,
    RENAMES,
    ActionTab,
    Add,
    Append,
    BrTab,
    Condition,
    Device,
    FunctionLists,
    Pcb,
    PcbIn,
    Protocol,
    Rekey,
    Remove,
    SoftMod100,
    Step,
    SupportedFunction,
    When,
    check_module_names,
    check_names,
    complete_lists,
    js_remainder,
    legacy_members,
    legacy_steps,
    module_members,
    run_steps,
    step_members,
)
from ampio_mqtt.logic._modulemap import (
    MapError,
    ModuleAction,
    ModuleLayout,
    ModuleMap,
    action_map,
    broadcast_map,
    build_module_maps,
    decode_supported_functions,
)


def make_catalogue(
    special_function: dict[str, int],
    *,
    action_id: dict[str, int] | None = None,
    broadcast_table: dict[str, int] | None = None,
    special_functions: dict[int, SpecialFunction] | None = None,
    broadcast_tables: dict[int, dict[int, TableLayout]] | None = None,
    action_ids: dict[int, ActionId] | None = None,
    sub_functions: dict[str, dict[str, int]] | None = None,
) -> Catalogue:
    """A catalogue with the given enums and entries, and nothing else."""
    return Catalogue(
        bundle_sha256="0" * 64,
        extractor=EXTRACTOR,
        designer_version=None,
        special_functions=special_functions or {},
        broadcast_tables=broadcast_tables or {},
        fixed_broadcasts={},
        generic_broadcasts={},
        action_ids=action_ids or {},
        action_fallback={},
        functions={},
        function_labels={},
        enums={
            "special_function": special_function,
            "action_id": action_id or {},
            "broadcast_table": broadcast_table or {},
            "action_type": {},
            "data_type": {},
            "trigger_type": {},
            **{
                name: (sub_functions or {}).get(name, {})
                for name in SUB_FUNCTION_ENUM_NAMES
            },
        },
    )


MINI = make_catalogue(
    {"ALPHA": 1, "BETA": 2, "GAMMA": 3},
    action_id={"ACT_ONE": 7},
    broadcast_table={"TABLE_ONE": 10},
)
MINI_NAMES = check_names(MINI, [])


def fn(sf_id: int, count: int, *subs: tuple[int, int]) -> SupportedFunction:
    return SupportedFunction(sf_id, count, subs)


def run_mini(
    steps: Sequence[Step],
    *,
    pcb: int = 0,
    supported: Sequence[SupportedFunction] = (),
) -> FunctionLists:
    lists = FunctionLists(list(supported), [], [])
    run_steps(steps, Device(22, 0, pcb, 0), lists, MINI_NAMES)
    return lists


def test_add_appends_a_missing_function_and_keeps_a_stored_count() -> None:
    lists = run_mini((Add("ALPHA", 4), Add("BETA", 9)), supported=[fn(2, 5)])
    assert lists.supported == [fn(2, 5), fn(1, 4)]


def test_remove_deletes_the_first_match_only() -> None:
    entries = [fn(1, 1), fn(2, 2), fn(1, 3)]
    assert run_mini((Remove("ALPHA"),), supported=entries).supported == entries[1:]
    assert run_mini((Remove("GAMMA"),), supported=entries).supported == entries


def test_rekey_renames_the_first_match_in_place() -> None:
    entries = [fn(2, 2), fn(1, 5, (1, 3)), fn(1, 6)]
    lists = run_mini((Rekey("ALPHA", "GAMMA"),), supported=entries)
    assert lists.supported == [fn(2, 2), fn(3, 5, (1, 3)), fn(1, 6)]
    assert run_mini((Rekey("GAMMA", "BETA"),), supported=entries).supported == entries


def test_append_adds_whatever_the_list_holds() -> None:
    lists = run_mini((Append("ALPHA", 0, ((1, 4), (2, 4))),), supported=[fn(1, 1)])
    assert lists.supported == [fn(1, 1), fn(1, 0, (1, 4), (2, 4))]


def test_table_and_action_steps_append_repeats() -> None:
    steps: tuple[Step, ...] = (
        BrTab("TABLE_ONE"),
        ActionTab("ACT_ONE"),
        BrTab("TABLE_ONE"),
        ActionTab("ACT_ONE"),
    )
    lists = run_mini(steps)
    assert (lists.tables, lists.actions) == ([10, 10], [7, 7])


def test_when_runs_one_branch() -> None:
    step = When(
        Pcb("==", 3),
        (Add("ALPHA", 1),),
        (When(Pcb("==", 4), (Add("BETA", 1),)),),
    )
    assert run_mini((step,), pcb=3).supported == [fn(1, 1)]
    assert run_mini((step,), pcb=4).supported == [fn(2, 1)]
    assert run_mini((step,), pcb=5).supported == []


@pytest.mark.parametrize(
    ("condition", "device", "holds"),
    [
        (Pcb("==", 3), Device(22, 0, 3, 0), True),
        (Pcb("==", 3), Device(22, 0, 4, 0), False),
        (Pcb("<=", 3), Device(22, 0, 3, 0), True),
        (Pcb("<=", 3), Device(22, 0, 4, 0), False),
        (Pcb("<", 3), Device(22, 0, 2, 0), True),
        (Pcb("<", 3), Device(22, 0, 3, 0), False),
        (PcbIn((2, 4)), Device(22, 0, 4, 0), True),
        (PcbIn((2, 4)), Device(22, 0, 3, 0), False),
        (SoftMod100(7), Device(22, 0, 0, 307), True),
        (SoftMod100(7), Device(22, 0, 0, -193), False),
        (SoftMod100(-93), Device(22, 0, 0, -193), True),
        (Protocol(23), Device(23, 0, 0, 0), True),
        (Protocol(23), Device(22, 0, 0, 0), False),
    ],
)
def test_conditions_read_the_device(
    condition: Condition, device: Device, holds: bool
) -> None:
    assert condition.holds(device) is holds


def test_the_remainder_keeps_the_sign_of_the_value() -> None:
    assert (js_remainder(207, 100), js_remainder(-207, 100)) == (7, -7)
    assert js_remainder(-200, 100) == 0


def test_step_members_walk_both_branches() -> None:
    step = When(
        Pcb("==", 1),
        (Add("ALPHA", 1), Rekey("BETA", "GAMMA")),
        (BrTab("TABLE_ONE"), ActionTab("ACT_ONE"), Remove("ALPHA"), Append("BETA", 0)),
    )
    assert list(step_members((step,))) == [
        ("special_function", "ALPHA"),
        ("special_function", "BETA"),
        ("special_function", "GAMMA"),
        ("broadcast_table", "TABLE_ONE"),
        ("action_id", "ACT_ONE"),
        ("special_function", "ALPHA"),
        ("special_function", "BETA"),
    ]


def test_check_names_lists_every_missing_member() -> None:
    wanted = [
        ("special_function", "ALPHA"),
        ("special_function", "DELTA"),
        ("action_id", "GONE"),
        ("special_function", "DELTA"),
    ]
    with pytest.raises(CatalogueError) as caught:
        check_names(MINI, wanted)
    assert str(caught.value) == (
        "the catalogue lacks the members action_id.GONE, special_function.DELTA"
    )
    assert isinstance(caught.value, AmpioError)
    names = check_names(MINI, wanted[:1])
    assert (names.special_function["ALPHA"], names.action_id["ACT_ONE"]) == (1, 7)
    assert names.broadcast_table["TABLE_ONE"] == 10


def test_check_names_sorts_the_members_within_one_enum() -> None:
    with pytest.raises(CatalogueError) as caught:
        check_names(MINI, [("special_function", "ZETA"), ("special_function", "DELTA")])
    assert str(caught.value) == (
        "the catalogue lacks the members special_function.DELTA, special_function.ZETA"
    )


def members(text: str) -> dict[str, int]:
    """Enum members from ``NAME=value`` words."""
    pairs = (word.split("=") for word in text.split())
    return {name: int(value) for name, value in pairs}


SF = members("""
    IO_TYPE_OUT_BIN=1 IO_TYPE_FLAG_BIN=3 IO_TYPE_ROLLER=5 IO_TYPE_BACKLIGHT_RGBW=7
    IO_TYPE_STATUSLIGHT_RGB=8 IO_TYPE_BUZZER=9 IO_TYPE_EVENT=12 IO_TYPE_MRT=13
    IO_TYPE_IR=16 IO_TYPE_LORA=17 IO_TYPE_IN_BIN=19 IO_TYPE_IN_ANALOG_U8=20
    IO_TYPE_IN_BIN_EXT=26 IO_TYPE_OUT_BIN_EXT=27 IO_TYPE_RGBW=30 IO_TYPE_LCD_TYPE=43
    IO_TYPE_SCREN_CNT=44 IO_TYPE_KEY_LOCK=47 IO_TYPE_LCD_LIC_MASK=49 IO_TYPE_DALI=51
    IO_TYPE_DIAG=54 IO_TYPE_SEND_TIME=55 IO_TYPE_MLED=59 IO_LCD_SC_NO_IN_MASK=60
    LED_S_CNT=62 ICON_CNT=63 LIGHT=65 CURVE_CNT=66 OC_U8_CNT=67 MDIM_CNT=68
    TEMPERATURE_CNT=69 MODBUS1_TYPE=70 RS232_INT_SYS=71 HUMIDITY_PRESSURE=72
    HUMIDITY_PRESSURE_MIC=73 LUX_IAQ_PRESSURE=74 CO2=75 TEMPERATURE_INTERNAL_CNT=76
    DALI_LUX_CNT=77 TYPE_CHANGE=78 SATEL_TYPE=79 LED_WW_CNT=81 LED_U8_CNT=82
    IN_0_10V_CNT=83 CON_KEY_PIN_TYPE=89 CON_KEY_CARD_TYPE=90 ZWAVE_TYPE=92
    MRDN_VOLTAGE=96 IO_VIRTUAL_IN_OUT_BIN=257 IN_OUT_BIN_STATE=258 R14_BIN_IN_OUT=259
    DALI_DEVICE_CNT=260 DALI_GROUP_CNT=261 DALI_BROADCAST_CNT=262 DALI_DEVICE_BIN=263
    DALI_MOTION_CNT=264 DALI_PRESENCE_CNT=265 DALI_GROUP_BIN_CNT=267
    MODBUS1_QUERY_TAB=269 MODBUS1_CMD_TAB=270 MODBUS1_ORDERS=274 MODBUS1_REG=275
    MAMP_AMP=277 MAMP_TUNER=278 MRDN_BINARY=280 TEXT_STATIC=281
    IO_LCD_SC_MASK_IN_MASK=282 BUZZER_OLD=283 BACKLIGHT_RGB_OLD=284
    IN_0_10V_PLUS_10K_CNT=285 ICON_BIN_IN_CNT=286 MALARM=287 OC_BIN_CNT=288
    LIGHT_PERCENT=289 LIGHT_PERCENT_NO_LCD=290 LCD_SET_SC_NO=292 LCD_SET_MULTIZONE=293
    MP3=295 JABLOTRON=296 GEST_BR=297 RF_REMOTE_BR=298 MULTITOUCH=299
    GENERIC_BR_TEMPERATURE=1001 GENERIC_BR_U8=1002 GENERIC_BR_AU16=1003
    GENERIC_BR_I32=1005 GENERIC_BR_LCD=1006
""")
ACTION = members("""
    OUT_BIN_00=1 BACKLIGHT_P_50=13 BACKLIGHT_S_60=14 BUZZER_70=15 RGBW_00=20 SATEL_70=22
    MLED_00=27 MODBUS_70=32 RS232_INT_SYS_70=33 MROL_00=34 MDIM_00=35 LORA_10=36
    IR_70=37 OUT_0_10V_00=38 MAMP_AMP_60=39 MAMP_TUNER_70=40 LED_U8_00=41 MP3_50=42
    JABLOTRON_70=43 ZWAVE_70=44 R14_OUT_BIN_101=45 BACKLIGHT_P_OLD_50=46
""")
TABLE = members("ROLLER_ANALOG=10 LAMEL_ANALOG=11 MLED_ANALOG_0C=34")
SF_NAME = {value: name for name, value in SF.items()}
ACTION_NAME = {value: name for name, value in ACTION.items()}
TABLE_NAME = {value: name for name, value in TABLE.items()}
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
}
FULL = make_catalogue(SF, action_id=ACTION, broadcast_table=TABLE, sub_functions=SUB)
NAMES = check_names(FULL, [])


def stored(text: str) -> list[SupportedFunction]:
    """Supported functions from ``NAME:count`` words."""
    pairs = (word.split(":") for word in text.split())
    return [SupportedFunction(SF[name], int(count)) for name, count in pairs]


def render_functions(supported: Sequence[SupportedFunction]) -> str:
    """``NAME:count`` words, with ``[id=count,...]`` after an entry with sub-counts."""
    words = []
    for entry in supported:
        word = f"{SF_NAME[entry.sf_id]}:{entry.count}"
        if entry.sub_counts:
            word += "[" + ",".join(f"{i}={n}" for i, n in entry.sub_counts) + "]"
        words.append(word)
    return " ".join(words)


def render(lists: FunctionLists) -> tuple[str, str, str]:
    return (
        render_functions(lists.supported),
        " ".join(TABLE_NAME[table] for table in lists.tables),
        " ".join(ACTION_NAME[action] for action in lists.actions),
    )


def run_legacy(
    typ: int, pcb: int, soft: int, *, protocol: int = 22, functions: str = ""
) -> FunctionLists:
    lists = FunctionLists(stored(functions), [], [])
    run_steps(legacy_steps(typ), Device(protocol, typ, pcb, soft), lists, NAMES)
    return lists


# typ, pcb, soft -> functions, tables and action ids after the legacy steps,
# from an empty stored list at protocol 22.
CASE_RESULTS: list[tuple[int, int, int, str, str, str]] = [
    (3, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_ROLLER:4", "ROLLER_ANALOG", "MROL_00"),
    (4, 7, 0, "IO_TYPE_FLAG_BIN:32", "", "OUT_BIN_00"),
    (4, 8, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (5, 2, 0, "IO_TYPE_FLAG_BIN:32 MDIM_CNT:8 IO_TYPE_OUT_BIN:8", "", "MDIM_00"),
    (5, 1, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        6,
        1,
        0,
        "IO_TYPE_FLAG_BIN:32 MAMP_AMP:1 MAMP_TUNER:1 GENERIC_BR_LCD:1",
        "",
        "OUT_BIN_00 MAMP_AMP_60 MAMP_TUNER_70",
    ),
    (
        6,
        3,
        0,
        "IO_TYPE_FLAG_BIN:32 MAMP_AMP:1 MAMP_TUNER:1 GENERIC_BR_LCD:1",
        "",
        "OUT_BIN_00 MAMP_AMP_60 MAMP_TUNER_70",
    ),
    (
        6,
        5,
        0,
        "IO_TYPE_FLAG_BIN:32 MAMP_AMP:1 MAMP_TUNER:1 GENERIC_BR_LCD:1",
        "",
        "OUT_BIN_00 MAMP_AMP_60 MAMP_TUNER_70",
    ),
    (6, 2, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        8,
        3,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:4 IO_TYPE_STATUSLIGHT_RGB:4",
        "",
        "OUT_BIN_00 BACKLIGHT_S_60 BACKLIGHT_P_OLD_50",
    ),
    (8, 4, 0, "IO_TYPE_FLAG_BIN:32 LIGHT_PERCENT_NO_LCD:1 MULTITOUCH:1", "", ""),
    (8, 5, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        9,
        4,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:18",
        "",
        "OUT_BIN_00 BACKLIGHT_S_60",
    ),
    (9, 5, 0, "IO_TYPE_FLAG_BIN:32 LIGHT_PERCENT_NO_LCD:1 MULTITOUCH:1", "", ""),
    (9, 6, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (10, 6, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_SEND_TIME:1", "", "LORA_10"),
    (10, 7, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        11,
        11,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:9 IO_TYPE_STATUSLIGHT_RGB:9",
        "",
        "OUT_BIN_00 BACKLIGHT_P_OLD_50 BACKLIGHT_S_60",
    ),
    (11, 12, 0, "IO_TYPE_FLAG_BIN:32 LIGHT_PERCENT_NO_LCD:1 MULTITOUCH:1", "", ""),
    (11, 13, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (12, 10, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_RGBW:4", "", "RGBW_00"),
    (12, 11, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_RGBW:4", "", "RGBW_00"),
    (12, 14, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_RGBW:4", "", "RGBW_00"),
    (12, 9, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_RGBW:4", "", ""),
    (14, 0, 0, "IO_TYPE_FLAG_BIN:32 OC_U8_CNT:8", "", ""),
    (15, 0, 0, "IO_TYPE_FLAG_BIN:32 LED_U8_CNT:8 IO_TYPE_OUT_BIN:8", "", "LED_U8_00"),
    (17, 7, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MLED:16", "MLED_ANALOG_0C", "MLED_00"),
    (17, 8, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (18, 0, 0, "IO_TYPE_FLAG_BIN:32 MDIM_CNT:1", "", "MDIM_00"),
    (19, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:1 IO_TYPE_SEND_TIME:1", "", ""),
    (20, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:4 IO_TYPE_SEND_TIME:1", "", ""),
    (21, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:8 IO_TYPE_SEND_TIME:1", "", ""),
    (22, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:16 IO_TYPE_SEND_TIME:1", "", ""),
    (23, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:32 IO_TYPE_SEND_TIME:1", "", ""),
    (25, 2, 101, "IO_TYPE_FLAG_BIN:32 SATEL_TYPE:1", "", "SATEL_70"),
    (25, 4, 3, "IO_TYPE_FLAG_BIN:32 RS232_INT_SYS:1", "", "RS232_INT_SYS_70"),
    (25, 6, -199, "IO_TYPE_FLAG_BIN:32", "", ""),
    (25, 3, 7, "IO_TYPE_FLAG_BIN:32 MODBUS1_TYPE:1", "", "MODBUS_70"),
    (25, 5, 8, "IO_TYPE_FLAG_BIN:32 JABLOTRON:1", "", "JABLOTRON_70"),
    (25, 7, -193, "IO_TYPE_FLAG_BIN:32", "", ""),
    (25, 1, 1, "IO_TYPE_FLAG_BIN:32", "", ""),
    (26, 14, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_OUT_BIN:4 OC_U8_CNT:4", "", ""),
    (26, 15, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        27,
        3,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:15 IO_TYPE_STATUSLIGHT_RGB:15",
        "",
        "OUT_BIN_00 BACKLIGHT_S_60",
    ),
    (27, 2, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (29, 2, 0, "IO_TYPE_FLAG_BIN:32 IN_0_10V_PLUS_10K_CNT:8", "", ""),
    (29, 1, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (30, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_IR:1", "", "IR_70"),
    (
        31,
        0,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_TYPE_ROLLER:1 TYPE_CHANGE:1",
        "ROLLER_ANALOG LAMEL_ANALOG",
        "MROL_00",
    ),
    (
        32,
        6,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:6 IO_TYPE_STATUSLIGHT_RGB:6",
        "",
        "OUT_BIN_00 BACKLIGHT_S_60",
    ),
    (32, 7, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (
        33,
        4,
        0,
        "IO_TYPE_FLAG_BIN:32 BUZZER_OLD:1 BACKLIGHT_RGB_OLD:2 IO_TYPE_STATUSLIGHT_RGB:2",
        "",
        "OUT_BIN_00 BACKLIGHT_P_OLD_50 BACKLIGHT_S_60",
    ),
    (33, 5, 0, "IO_TYPE_FLAG_BIN:32 LIGHT_PERCENT_NO_LCD:1 MULTITOUCH:1", "", ""),
    (33, 6, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (36, 0, 0, "IO_TYPE_FLAG_BIN:32 GEST_BR:1", "", ""),
    (37, 0, 0, "IO_TYPE_FLAG_BIN:32 ZWAVE_TYPE:1", "", "ZWAVE_70"),
    (38, 0, 0, "IO_TYPE_FLAG_BIN:32 MRDN_VOLTAGE:7 MRDN_BINARY:9", "", ""),
    (
        39,
        2,
        0,
        "IO_TYPE_FLAG_BIN:32 CURVE_CNT:4 IN_0_10V_PLUS_10K_CNT:4",
        "",
        "OUT_0_10V_00",
    ),
    (39, 1, 0, "IO_TYPE_FLAG_BIN:32 CURVE_CNT:4", "", "OUT_0_10V_00"),
    (40, 0, 0, "IO_TYPE_FLAG_BIN:32", "", "OUT_BIN_00"),
    (41, 0, 0, "IO_TYPE_FLAG_BIN:32 OC_BIN_CNT:32", "", ""),
    (44, 1, 0, "TEMPERATURE_INTERNAL_CNT:1 HUMIDITY_PRESSURE:3", "", ""),
    (
        44,
        3,
        0,
        "IO_TYPE_FLAG_BIN:32 TEMPERATURE_INTERNAL_CNT:3 HUMIDITY_PRESSURE_MIC:3 LUX_IAQ_PRESSURE:3 CO2:1 IO_TYPE_IR:1",
        "",
        "IR_70",
    ),
    (
        44,
        4,
        0,
        "IO_TYPE_FLAG_BIN:32 TEMPERATURE_INTERNAL_CNT:1 HUMIDITY_PRESSURE:3",
        "",
        "",
    ),
    (
        44,
        5,
        0,
        "IO_TYPE_FLAG_BIN:32 TEMPERATURE_INTERNAL_CNT:3 HUMIDITY_PRESSURE_MIC:3 LUX_IAQ_PRESSURE:3 CO2:1 IO_TYPE_IR:1",
        "",
        "IR_70",
    ),
    (44, 6, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (49, 0, 0, "IO_TYPE_FLAG_BIN:32 RF_REMOTE_BR:0[1=4,2=4,3=1]", "", ""),
    (
        51,
        6,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_LCD_SC_MASK_IN_MASK:1[1=10,2=6] BUZZER_OLD:1 BACKLIGHT_RGB_OLD:6",
        "",
        "",
    ),
    (
        51,
        8,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_TYPE_KEY_LOCK:1 MULTITOUCH:1 IO_TYPE_BACKLIGHT_RGBW:6 IO_TYPE_STATUSLIGHT_RGB:6 LIGHT_PERCENT:1 TEXT_STATIC:1 LCD_SET_SC_NO:1 LCD_SET_MULTIZONE:1",
        "",
        "",
    ),
    (51, 9, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (54, 0, 0, "IO_TYPE_FLAG_BIN:32 TEMPERATURE_CNT:3", "", ""),
    (56, 0, 0, "IO_TYPE_FLAG_BIN:32 MP3:1", "", "MP3_50"),
    (61, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_SEND_TIME:1", "", ""),
    (
        64,
        7,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_LCD_SC_MASK_IN_MASK:1[1=2,2=6] BUZZER_OLD:1 BACKLIGHT_RGB_OLD:6",
        "",
        "",
    ),
    (64, 6, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (66, 0, 0, "IO_TYPE_FLAG_BIN:32 MALARM:1", "", ""),
    (67, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_LORA:1", "", "LORA_10"),
    (
        68,
        1,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_TYPE_KEY_LOCK:1 IO_TYPE_BACKLIGHT_RGBW:18 IO_TYPE_STATUSLIGHT_RGB:18 IO_TYPE_LCD_LIC_MASK:63 TEXT_STATIC:1 ICON_BIN_IN_CNT:48 LCD_SET_SC_NO:1 LCD_SET_MULTIZONE:1 LIGHT_PERCENT:1 CON_KEY_PIN_TYPE:1 MULTITOUCH:1",
        "",
        "",
    ),
    (68, 2, 0, "IO_TYPE_FLAG_BIN:32", "", ""),
    (69, 0, 0, "IO_TYPE_FLAG_BIN:32 IO_TYPE_OUT_BIN:2", "", "MDIM_00"),
    (70, 0, 0, "IO_TYPE_FLAG_BIN:32 LIGHT:1", "", ""),
    (
        73,
        0,
        0,
        "IO_TYPE_FLAG_BIN:32 IO_TYPE_BUZZER:1 IO_TYPE_BACKLIGHT_RGBW:18 IO_TYPE_STATUSLIGHT_RGB:18 CON_KEY_PIN_TYPE:1 CON_KEY_CARD_TYPE:1 MULTITOUCH:1 R14_BIN_IN_OUT:0[1=18,2=2]",
        "",
        "BACKLIGHT_P_50 BACKLIGHT_S_60 BUZZER_70 R14_OUT_BIN_101",
    ),
    (24, 11, 3, "IO_TYPE_FLAG_BIN:32", "", ""),
]


@pytest.mark.parametrize(
    ("typ", "pcb", "soft", "functions", "tables", "actions"), CASE_RESULTS
)
def test_every_typ_case_adds_what_designer_adds(
    typ: int, pcb: int, soft: int, functions: str, tables: str, actions: str
) -> None:
    assert render(run_legacy(typ, pcb, soft)) == (functions, tables, actions)


def test_the_preamble_adds_diagnostics_at_protocol_23() -> None:
    lists = run_legacy(24, 11, 3, protocol=23)
    assert render(lists) == ("IO_TYPE_FLAG_BIN:32 IO_TYPE_DIAG:1", "", "")


@pytest.mark.parametrize(
    ("typ", "pcb", "functions", "expected"),
    [
        (
            3,
            0,
            "IO_TYPE_ROLLER:2 IO_TYPE_FLAG_BIN:16",
            "IO_TYPE_ROLLER:2 IO_TYPE_FLAG_BIN:16",
        ),
        (
            3,
            0,
            "IO_TYPE_OUT_BIN:4 IO_TYPE_OUT_BIN:6",
            "IO_TYPE_OUT_BIN:6 IO_TYPE_FLAG_BIN:32 IO_TYPE_ROLLER:4",
        ),
        (
            51,
            8,
            "IO_TYPE_IN_BIN_EXT:16 IO_TYPE_IN_BIN_EXT:8",
            (
                "ICON_BIN_IN_CNT:16 IO_TYPE_IN_BIN_EXT:8 IO_TYPE_FLAG_BIN:32"
                " IO_TYPE_KEY_LOCK:1 MULTITOUCH:1 IO_TYPE_BACKLIGHT_RGBW:6"
                " IO_TYPE_STATUSLIGHT_RGB:6 LIGHT_PERCENT:1 TEXT_STATIC:1"
                " LCD_SET_SC_NO:1 LCD_SET_MULTIZONE:1"
            ),
        ),
        (
            44,
            2,
            "IO_TYPE_FLAG_BIN:16",
            "TEMPERATURE_INTERNAL_CNT:1 HUMIDITY_PRESSURE:3",
        ),
        (
            39,
            2,
            "IO_TYPE_IN_ANALOG_U8:4 IN_0_10V_CNT:4",
            "IO_TYPE_FLAG_BIN:32 CURVE_CNT:4 IN_0_10V_PLUS_10K_CNT:4",
        ),
    ],
)
def test_the_steps_merge_into_the_stored_functions(
    typ: int, pcb: int, functions: str, expected: str
) -> None:
    lists = run_legacy(typ, pcb, 0, functions=functions)
    assert render_functions(lists.supported) == expected


@pytest.mark.parametrize(
    ("typ", "expected"),
    [
        (5, "IN_OUT_BIN_STATE:0[1=0,2=4]"),
        (15, "IN_OUT_BIN_STATE:0[1=0,2=4]"),
        (17, "IN_OUT_BIN_STATE:0[1=0,2=4]"),
        (38, ""),
        (69, "IN_OUT_BIN_STATE:0[1=0,2=4]"),
    ],
)
def test_the_renames_change_the_first_in_out_entry(typ: int, expected: str) -> None:
    in_out = SupportedFunction(SF["IO_VIRTUAL_IN_OUT_BIN"], 0, ((1, 0), (2, 4)))
    lists = FunctionLists([in_out], [], [])
    run_steps(RENAMES[typ], Device(22, typ, 0, 0), lists, NAMES)
    assert render_functions(lists.supported) == expected


def test_the_tables_cover_every_typ_with_steps() -> None:
    assert sorted(CASES) == [
        3, 4, 5, 6, 8, 9, 10, 11, 12, 14, 15, 17, 18, 19, 20, 21, 22, 23, 25, 26,
        27, 29, 30, 31, 32, 33, 36, 37, 38, 39, 40, 41, 44, 49, 51, 54, 56, 61, 64,
        66, 67, 68, 69, 70, 73,
    ]  # fmt: skip
    assert sorted(RENAMES) == [5, 15, 17, 38, 69]
    assert legacy_steps(24) == PREAMBLE


def test_every_table_name_is_a_catalogue_member() -> None:
    found = set(legacy_members())
    check_names(FULL, found)
    counts = {enum: sum(e == enum for e, _ in found) for enum, _ in found}
    assert counts == {"special_function": 65, "action_id": 22, "broadcast_table": 3}


def test_a_catalogue_without_a_table_name_is_refused() -> None:
    lacking = make_catalogue(
        {name: value for name, value in SF.items() if name != "MRDN_BINARY"},
        action_id=ACTION,
        broadcast_table=TABLE,
    )
    with pytest.raises(CatalogueError, match=r"special_function\.MRDN_BINARY$"):
        check_names(lacking, legacy_members())


def complete(
    protocol: int,
    typ: int,
    pcb: int = 0,
    soft: int = 0,
    *,
    functions: str = "",
    tables: Sequence[str] = (),
    actions: Sequence[str] = (),
) -> tuple[str, str, str]:
    lists = complete_lists(
        Device(protocol, typ, pcb, soft),
        stored(functions),
        [TABLE[name] for name in tables],
        [ACTION[name] for name in actions],
        NAMES,
    )
    return render(lists)


def test_protocol_24_keeps_the_stored_lists() -> None:
    assert complete(
        24,
        3,
        8,
        functions="IO_TYPE_OUT_BIN:8",
        tables=["LAMEL_ANALOG"],
        actions=["OUT_BIN_00"],
    ) == (
        "IO_TYPE_OUT_BIN:8 IO_VIRTUAL_IN_OUT_BIN:0[1=0,2=8]",
        "LAMEL_ANALOG",
        "OUT_BIN_00",
    )


def test_below_protocol_24_the_event_entry_and_the_legacy_steps_run() -> None:
    assert complete(22, 3, 8, functions="IO_TYPE_OUT_BIN:8") == (
        "IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 IO_TYPE_ROLLER:4[1=4,2=4,3=4]",
        "ROLLER_ANALOG",
        "MROL_00",
    )
    assert complete(23, 24, 11, 3) == (
        "IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 IO_TYPE_DIAG:1[1=1,2=1]",
        "",
        "",
    )
    assert complete(22, 3, functions="IO_TYPE_ROLLER:2")[0] == (
        "IO_TYPE_ROLLER:2[1=2,2=2,3=2] IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32"
    )


@pytest.mark.parametrize(
    ("functions", "expected"),
    [
        (
            "IO_TYPE_IN_BIN:4 IO_TYPE_IN_BIN:6 IO_TYPE_OUT_BIN:2",
            (
                "IO_TYPE_IN_BIN:4 IO_TYPE_IN_BIN:6 IO_TYPE_OUT_BIN:2"
                " IO_VIRTUAL_IN_OUT_BIN:0[1=6,2=2]"
            ),
        ),
        (
            "IO_TYPE_OUT_BIN:4 IO_TYPE_OUT_BIN:6",
            "IO_TYPE_OUT_BIN:4 IO_TYPE_OUT_BIN:6 IO_VIRTUAL_IN_OUT_BIN:0[1=0,2=6]",
        ),
        ("IO_TYPE_IN_BIN:4", "IO_TYPE_IN_BIN:4 IO_VIRTUAL_IN_OUT_BIN:0[1=4,2=0]"),
        ("IO_TYPE_ROLLER:4", "IO_TYPE_ROLLER:4[1=4,2=4,3=4]"),
    ],
)
def test_the_in_out_entry_takes_the_last_counts(functions: str, expected: str) -> None:
    assert complete(24, 4, functions=functions)[0] == expected


def test_a_removed_input_and_output_leave_no_in_out_entry() -> None:
    assert complete(22, 73, functions="IO_TYPE_IN_BIN:18 IO_TYPE_OUT_BIN:2") == (
        (
            "IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 IO_TYPE_BUZZER:1"
            " IO_TYPE_BACKLIGHT_RGBW:18 IO_TYPE_STATUSLIGHT_RGB:18"
            " CON_KEY_PIN_TYPE:1 CON_KEY_CARD_TYPE:1 MULTITOUCH:1"
            " R14_BIN_IN_OUT:0[1=18,2=2]"
        ),
        "",
        "BACKLIGHT_P_50 BACKLIGHT_S_60 BUZZER_70 R14_OUT_BIN_101",
    )


DALI_ONE = (
    "DALI_DEVICE_CNT:64 DALI_BROADCAST_CNT:1 DALI_GROUP_CNT:16 DALI_DEVICE_BIN:64"
)
DALI_TWO = (
    "DALI_GROUP_BIN_CNT:16 DALI_MOTION_CNT:64 DALI_PRESENCE_CNT:64 DALI_LUX_CNT:64"
)
MODBUS = (
    "MODBUS1_QUERY_TAB:1 MODBUS1_CMD_TAB:1 MODBUS1_ORDERS:1 MODBUS1_REG:1"
    " GENERIC_BR_TEMPERATURE:6 GENERIC_BR_U8:18 GENERIC_BR_AU16:9 GENERIC_BR_I32:32"
)


def test_the_expansions_append_after_the_in_out_entry() -> None:
    assert complete(24, 4, functions="IO_TYPE_DALI:2 IO_TYPE_OUT_BIN:4")[0] == (
        "IO_TYPE_DALI:2 IO_TYPE_OUT_BIN:4 IO_VIRTUAL_IN_OUT_BIN:0[1=0,2=4]"
        f" {DALI_ONE} {DALI_TWO}"
    )


def test_only_a_dali_count_of_two_adds_the_second_group() -> None:
    assert (
        complete(24, 4, functions="IO_TYPE_DALI:3")[0] == f"IO_TYPE_DALI:3 {DALI_ONE}"
    )


def test_each_entry_expands_in_list_order() -> None:
    functions = "IO_TYPE_DALI:1 MODBUS1_TYPE:1 IO_TYPE_DALI:2"
    assert complete(24, 4, functions=functions)[0] == (
        f"{functions} {DALI_ONE} {MODBUS} {DALI_ONE} {DALI_TWO}"
    )


def test_an_entry_the_legacy_steps_add_expands_too() -> None:
    assert complete(23, 25, 3, 107) == (
        (
            "IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 IO_TYPE_DIAG:1[1=1,2=1]"
            f" MODBUS1_TYPE:1 {MODBUS}"
        ),
        "",
        "MODBUS_70",
    )


@pytest.mark.parametrize(
    ("typ", "pcb", "added", "tables", "actions"),
    [
        (5, 2, "MDIM_CNT:8", "", "MDIM_00"),
        (15, 0, "LED_U8_CNT:8", "", "LED_U8_00"),
        (17, 7, "IO_TYPE_MLED:16", "MLED_ANALOG_0C", "MLED_00"),
        (69, 0, "", "", "MDIM_00"),
    ],
)
def test_the_rename_runs_after_the_in_out_entry(
    typ: int, pcb: int, added: str, tables: str, actions: str
) -> None:
    functions = " ".join(
        word
        for word in (
            "IO_TYPE_OUT_BIN:4 IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32",
            added,
            "IN_OUT_BIN_STATE:0[1=0,2=4]",
        )
        if word
    )
    assert complete(22, typ, pcb, functions="IO_TYPE_OUT_BIN:4") == (
        functions,
        tables,
        actions,
    )


def test_the_rename_gate_is_protocol_24() -> None:
    at_23 = complete(23, 69, functions="IO_TYPE_OUT_BIN:4")
    at_24 = complete(24, 69, functions="IO_TYPE_OUT_BIN:4")
    assert at_23[0].endswith(" IN_OUT_BIN_STATE:0[1=0,2=4]")
    assert at_24[0] == "IO_TYPE_OUT_BIN:4 IO_VIRTUAL_IN_OUT_BIN:0[1=0,2=4]"


def test_typ_38_drops_the_in_out_entry_below_protocol_24_only() -> None:
    assert complete(22, 38, functions="IO_TYPE_IN_BIN:9")[0] == (
        "IO_TYPE_IN_BIN:9 IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 MRDN_VOLTAGE:7"
        " MRDN_BINARY:9"
    )
    assert complete(24, 38, functions="IO_TYPE_IN_BIN:9")[0] == (
        "IO_TYPE_IN_BIN:9 IO_VIRTUAL_IN_OUT_BIN:0[1=9,2=0]"
    )


def test_the_module_names_cover_the_table_and_the_expansions() -> None:
    found = set(module_members())
    counts = {enum: sum(e == enum for e, _ in found) for enum, _ in found}
    assert counts == {
        "special_function": 87,
        "action_id": 22,
        "broadcast_table": 3,
        "sub_function_in_out": 2,
        "sub_function_lcd_type": 1,
        "sub_function_thermostat": 2,
        "sub_function_time": 2,
        "sub_function_alarm": 9,
        "sub_function_satel": 9,
        "sub_function_amplifier": 6,
        "sub_function_tuner": 6,
    }
    assert check_module_names(FULL).special_function["IO_TYPE_DALI"] == 51
    lacking = make_catalogue(
        {name: value for name, value in SF.items() if name != "IO_TYPE_DALI"},
        action_id=ACTION,
        broadcast_table=TABLE,
        sub_functions=SUB,
    )
    with pytest.raises(CatalogueError, match=r"special_function\.IO_TYPE_DALI$"):
        check_module_names(lacking)


@pytest.mark.parametrize(
    ("functions", "expected"),
    [
        ("IO_TYPE_MRT:2", "IO_TYPE_MRT:2[1=2,2=2,3=2,4=2,5=2,6=2,7=2,8=2,9=2]"),
        (
            "IO_TYPE_SEND_TIME:1",
            "IO_TYPE_SEND_TIME:1[1=1,2=1,3=1,4=1,5=1,6=1,7=1,8=1,9=1]",
        ),
        ("IO_TYPE_LCD_TYPE:3", "IO_TYPE_LCD_TYPE:3[1=1]"),
        ("ICON_CNT:5", "ICON_CNT:5[1=5]"),
        ("IO_TYPE_DIAG:1", "IO_TYPE_DIAG:1[1=1,2=1]"),
        ("IO_TYPE_ROLLER:4", "IO_TYPE_ROLLER:4[1=4,2=4,3=4]"),
        ("SATEL_TYPE:1", "SATEL_TYPE:1[1=256,2=256,3=32,4=32,5=32,6=32,7=32,8=32,9=1]"),
        ("JABLOTRON:1", "JABLOTRON:1[1=128,2=128,3=16,4=16,5=1,6=16,7=128]"),
        ("MALARM:1", "MALARM:1[1=128,2=8,3=32,4=32,5=32,6=32,7=32,8=32,9=1]"),
        ("MAMP_AMP:1", "MAMP_AMP:1[1=1,2=1,3=1,4=1,5=1,6=1]"),
        ("MAMP_TUNER:1", "MAMP_TUNER:1[1=1,2=1,3=1,4=1,5=1,6=1]"),
        ("LED_WW_CNT:3", "LED_WW_CNT:3[1=3,2=3]"),
    ],
)
def test_the_walk_gives_each_expanded_entry_its_sub_counts(
    functions: str, expected: str
) -> None:
    assert complete(24, 4, functions=functions)[0] == expected


def test_the_screen_mask_takes_the_last_led_and_screen_counts() -> None:
    functions = "LED_S_CNT:3 IO_LCD_SC_NO_IN_MASK:1 IO_TYPE_SCREN_CNT:2 LED_S_CNT:4"
    assert complete(24, 4, functions=functions)[0] == (
        "LED_S_CNT:3 IO_LCD_SC_NO_IN_MASK:1[1=2,2=4,3=4,4=1,5=1,6=4]"
        " IO_TYPE_SCREN_CNT:2 LED_S_CNT:4"
    )
    assert complete(24, 4, functions="IO_LCD_SC_NO_IN_MASK:1")[0] == (
        "IO_LCD_SC_NO_IN_MASK:1[1=0,2=0,3=0,4=1,5=1,6=0]"
    )


def test_sub_counts_replace_the_pairs_an_entry_had_and_follow_each_repeat() -> None:
    lists = complete_lists(
        Device(24, 4, 0, 0),
        [fn(SF["IO_TYPE_ROLLER"], 2, (9, 9)), fn(SF["IO_TYPE_ROLLER"], 5)],
        [],
        [],
        NAMES,
    )
    assert render(lists)[0] == (
        "IO_TYPE_ROLLER:2[1=2,2=2,3=2] IO_TYPE_ROLLER:5[1=5,2=5,3=5]"
    )


def test_an_entry_the_legacy_steps_add_gets_its_sub_counts() -> None:
    assert complete(22, 19)[0] == (
        "IO_TYPE_EVENT:1 IO_TYPE_FLAG_BIN:32 IO_TYPE_MRT:1[1=1,2=1,3=1,4=1,5=1,6=1,7=1,8=1,9=1]"
        " IO_TYPE_SEND_TIME:1[1=1,2=1,3=1,4=1,5=1,6=1,7=1,8=1,9=1]"
    )


def test_named_sub_functions_take_their_ids_from_the_catalogue() -> None:
    moved = {
        **SUB,
        "sub_function_in_out": members("in=5 out=6"),
        "sub_function_thermostat": {**SUB["sub_function_thermostat"], "LcdLeaf": 18},
    }
    names = check_module_names(
        make_catalogue(SF, action_id=ACTION, broadcast_table=TABLE, sub_functions=moved)
    )
    lists = complete_lists(
        Device(24, 4, 0, 0), stored("IO_TYPE_IN_BIN:2 IO_TYPE_MRT:1"), [], [], names
    )
    assert render(lists)[0] == (
        "IO_TYPE_IN_BIN:2 IO_TYPE_MRT:1[1=1,2=1,3=1,4=1,5=1,6=1,7=1,18=1,9=1]"
        " IO_VIRTUAL_IN_OUT_BIN:0[5=2,6=0]"
    )


def test_a_catalogue_without_a_sub_function_name_is_refused() -> None:
    tuner = {
        name: value
        for name, value in SUB["sub_function_tuner"].items()
        if name != "MAMP_TUNER_RSSI"
    }
    lacking = make_catalogue(
        SF,
        action_id=ACTION,
        broadcast_table=TABLE,
        sub_functions={**SUB, "sub_function_tuner": tuner},
    )
    with pytest.raises(CatalogueError, match=r"sub_function_tuner\.MAMP_TUNER_RSSI$"):
        check_module_names(lacking)


def test_supported_functions_decode_as_ordered_pairs() -> None:
    raw = bytes([19, 4, 79, 0, 1, 8, 19, 6])
    assert decode_supported_functions(raw) == (fn(19, 4), fn(1, 8), fn(19, 6))
    assert decode_supported_functions(b"") == ()


def test_an_odd_supported_function_field_is_refused() -> None:
    with pytest.raises(MapError, match="has an odd byte count"):
        decode_supported_functions(bytes([19, 4, 1]))


def special(
    *,
    fixed: bool = False,
    generic: bool = False,
    broadcasts: dict[int, BroadcastLayout] | None = None,
    subs: dict[int, dict[int, BroadcastLayout]] | None = None,
) -> SpecialFunction:
    """A special function with only the fields the maps read."""
    return SpecialFunction(
        name="FUNCTION",
        rw=None,
        visual_type=None,
        trigger_type=None,
        action_type=None,
        action_dst_raw=None,
        fixed=fixed,
        generic=generic,
        broadcasts=broadcasts or {},
        sub_functions={
            sub: SubFunction(None, None, None, layouts)
            for sub, layouts in (subs or {}).items()
        },
    )


ROLLER, VIRTUAL, MRDN = (
    SF["IO_TYPE_ROLLER"],
    SF["IO_VIRTUAL_IN_OUT_BIN"],
    SF["MRDN_BINARY"],
)
LAYOUTS = make_catalogue(
    SF,
    action_id=ACTION,
    broadcast_table=TABLE,
    sub_functions=SUB,
    special_functions={
        SF["IO_TYPE_FLAG_BIN"]: special(
            fixed=True, broadcasts={128: BroadcastLayout(0, 32, "bin")}
        ),
        ROLLER: special(
            broadcasts={
                12: BroadcastLayout(0, 4, "rolBin"),
                13: BroadcastLayout(0, 4, "u8"),
            }
        ),
        VIRTUAL: special(
            broadcasts={15: BroadcastLayout(0, 48, "binInOut")},
            subs={2: {15: BroadcastLayout(24, 24, "binInOut", 5)}},
        ),
        SF["IN_OUT_BIN_STATE"]: special(
            broadcasts={15: BroadcastLayout(0, 48, "binInOut")}
        ),
        SF["R14_BIN_IN_OUT"]: special(
            broadcasts={15: BroadcastLayout(0, 48, "binInOut")},
            subs={2: {15: BroadcastLayout(18, 16, "binInOut", 5)}},
        ),
        MRDN: special(broadcasts={15: BroadcastLayout(0, 9, "bin")}),
        SF["IO_LCD_SC_MASK_IN_MASK"]: special(
            broadcasts={15: BroadcastLayout(0, 16, "bin")}
        ),
        SF["GENERIC_BR_U8"]: special(
            generic=True,
            broadcasts={6: BroadcastLayout(0, 6, "u8"), 7: BroadcastLayout(6, 6, "u8")},
        ),
        SF["OC_U8_CNT"]: special(broadcasts={12: BroadcastLayout(0, 6, "u8")}),
    },
    broadcast_tables={
        TABLE["ROLLER_ANALOG"]: {
            12: TableLayout(ROLLER, 1, 0, 6, "u8"),
            13: TableLayout(ROLLER, 2, 0, 6, "u8"),
            106: TableLayout(ROLLER, 3, 0, 6, "u8"),
        },
        TABLE["LAMEL_ANALOG"]: {12: TableLayout(SF["OC_U8_CNT"], 0, 0, 6, "u8")},
    },
    action_ids={
        ACTION["OUT_BIN_00"]: ActionId("OUT_BIN_00", 0, SF["IO_TYPE_OUT_BIN"], "bin"),
        ACTION["RGBW_00"]: ActionId("RGBW_00", 0, SF["IO_TYPE_RGBW"], "rgbw"),
        ACTION["MROL_00"]: ActionId("MROL_00", 16, ROLLER, "rol"),
    },
)
ROLLER_12 = ModuleLayout(ROLLER, 0, 0, 4, "rolBin", None, None)
ROLLER_13 = ModuleLayout(ROLLER, 0, 0, 4, "u8", None, None)
TABLE_106 = ModuleLayout(ROLLER, 3, 0, 6, "u8", None, TABLE["ROLLER_ANALOG"])
VIRTUAL_15 = ModuleLayout(VIRTUAL, 2, 24, 24, "binInOut", 5, None)


def test_a_function_overwrites_a_table_layout_on_a_shared_type() -> None:
    roller = [fn(ROLLER, 4)]
    assert broadcast_map([TABLE["ROLLER_ANALOG"]], roller, LAYOUTS) == {
        12: ROLLER_12,
        13: ROLLER_13,
        106: TABLE_106,
    }


def test_one_type_reads_differently_under_two_tables() -> None:
    roller, lamel = TABLE["ROLLER_ANALOG"], TABLE["LAMEL_ANALOG"]
    assert broadcast_map([roller], [], LAYOUTS)[12].sf_id == ROLLER
    assert broadcast_map([lamel], [], LAYOUTS)[12] == ModuleLayout(
        SF["OC_U8_CNT"], 0, 0, 6, "u8", None, lamel
    )
    both = broadcast_map([roller, lamel], [], LAYOUTS)
    assert (both[12].table, both[13].table) == (lamel, roller)


def test_a_sub_function_writes_after_its_function() -> None:
    assert broadcast_map([], [fn(VIRTUAL, 0)], LAYOUTS) == {15: VIRTUAL_15}


def test_the_higher_sub_function_wins_a_shared_type() -> None:
    low, high = BroadcastLayout(2, 2, "bin", 2), BroadcastLayout(7, 7, "u16", 7)
    two_subs = replace(
        LAYOUTS,
        special_functions={VIRTUAL: special(subs={2: {15: low}, 7: {15: high}})},
    )
    assert broadcast_map([], [fn(VIRTUAL, 1)], two_subs) == {
        15: ModuleLayout(VIRTUAL, 7, 7, 7, "u16", 7, None)
    }


def test_an_empty_or_absent_sub_function_mapping_writes_nothing() -> None:
    function = replace(
        special(broadcasts={15: BroadcastLayout(0, 48, "binInOut")}),
        sub_functions={
            1: SubFunction(None, None, None, {}),
            2: SubFunction(None, None, None, None),
        },
    )
    catalogue = replace(LAYOUTS, special_functions={VIRTUAL: function})
    assert broadcast_map([], [fn(VIRTUAL, 0)], catalogue) == {
        15: ModuleLayout(VIRTUAL, 0, 0, 48, "binInOut", None, None)
    }


def test_a_later_function_wins_a_type() -> None:
    assert broadcast_map([], [fn(VIRTUAL, 0), fn(MRDN, 9)], LAYOUTS)[15].sf_id == MRDN
    assert broadcast_map([], [fn(MRDN, 9), fn(VIRTUAL, 0)], LAYOUTS)[15] == VIRTUAL_15


def test_fixed_and_unknown_entries_write_nothing_and_generic_ones_write() -> None:
    supported = [fn(SF["IO_TYPE_FLAG_BIN"], 32), fn(1, 8), fn(SF["GENERIC_BR_U8"], 18)]
    assert broadcast_map([99], supported, LAYOUTS) == {
        6: ModuleLayout(SF["GENERIC_BR_U8"], 0, 0, 6, "u8", None, None),
        7: ModuleLayout(SF["GENERIC_BR_U8"], 0, 6, 6, "u8", None, None),
    }


def test_the_broadcast_map_is_ordered_by_type() -> None:
    written = broadcast_map(
        [TABLE["ROLLER_ANALOG"]], [fn(SF["GENERIC_BR_U8"], 18)], LAYOUTS
    )
    assert list(written) == [6, 7, 12, 13, 106]


def test_a_later_action_id_wins_a_destination() -> None:
    out_bin, rgbw = ACTION["OUT_BIN_00"], ACTION["RGBW_00"]
    assert action_map([out_bin, rgbw], LAYOUTS) == {
        0: ModuleAction(rgbw, SF["IO_TYPE_RGBW"], "rgbw")
    }
    assert action_map([rgbw, out_bin], LAYOUTS)[0].action_id == out_bin


def test_the_action_map_skips_unknown_ids_and_is_ordered() -> None:
    written = action_map([ACTION["MROL_00"], 99, ACTION["OUT_BIN_00"]], LAYOUTS)
    assert list(written) == [0, 16]


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def row(
    *,
    mac: int = 0x1000,
    user: int | None = None,
    protocol: int = 22,
    typ: int = 4,
    pcb: int = 8,
    soft: int = 3,
    functions: str = "",
    tables: Sequence[str] = (),
    actions: Sequence[str] = (),
) -> dict[str, object]:
    """A device entry as the device list carries it."""
    pairs = [(item.sf_id, item.count) for item in stored(functions)]
    entry: dict[str, object] = {
        "macProd": mac,
        "macUser": mac if user is None else user,
        "protocol": protocol,
        "typ": typ,
        "pcb": pcb,
        "soft": soft,
        "supportedFunctions": b64(bytes(byte for pair in pairs for byte in pair)),
    }
    if tables:
        entry["brTab"] = b64(bytes(TABLE[name] for name in tables))
    if actions:
        entry["actionTab"] = b64(bytes(ACTION[name] for name in actions))
    return entry


def build_one(entry: object) -> ModuleMap:
    (module,) = build_module_maps([entry], LAYOUTS).modules
    return module


def test_typ_38_keeps_its_own_binary_layout() -> None:
    module = build_one(row(typ=38, functions="IO_TYPE_IN_BIN:9"))
    assert (module.device, module.index) == (Device(22, 38, 8, 3), 0)
    assert module.broadcasts[15].sf_id == MRDN
    assert all(entry.sf_id != VIRTUAL for entry in module.supported)
    at_24 = build_one(row(protocol=24, typ=38, functions="IO_TYPE_IN_BIN:9"))
    assert at_24.broadcasts[15] == VIRTUAL_15


def test_typ_73_reads_its_outputs_from_a_sub_function() -> None:
    module = build_one(row(typ=73, functions="IO_TYPE_IN_BIN:18 IO_TYPE_OUT_BIN:2"))
    assert module.broadcasts[15] == ModuleLayout(
        SF["R14_BIN_IN_OUT"], 2, 18, 16, "binInOut", 5, None
    )


@pytest.mark.parametrize(
    ("typ", "pcb", "inputs"), [(51, 6, 10), (51, 7, 10), (64, 7, 2)]
)
def test_the_lcd_mask_replaces_the_inputs(typ: int, pcb: int, inputs: int) -> None:
    module = build_one(row(typ=typ, pcb=pcb, functions="IO_TYPE_IN_BIN:10"))
    mask = SF["IO_LCD_SC_MASK_IN_MASK"]
    assert module.broadcasts[15].sf_id == mask
    (entry,) = (entry for entry in module.supported if entry.sf_id == mask)
    assert entry.sub_counts == ((1, inputs), (2, 6))


@pytest.mark.parametrize(("typ", "pcb"), [(5, 2), (15, 0), (17, 7), (69, 0)])
def test_the_renamed_in_out_entry_owns_type_15(typ: int, pcb: int) -> None:
    module = build_one(row(typ=typ, pcb=pcb, functions="IO_TYPE_OUT_BIN:4"))
    assert module.broadcasts[15] == ModuleLayout(
        SF["IN_OUT_BIN_STATE"], 0, 0, 48, "binInOut", None, None
    )


def test_a_stored_table_yields_to_a_function_on_a_shared_type() -> None:
    stored_only = build_one(
        row(protocol=24, functions="IO_TYPE_ROLLER:4", tables=["ROLLER_ANALOG"])
    )
    built = build_one(row(typ=3))
    for module in (stored_only, built):
        assert module.broadcasts == {12: ROLLER_12, 13: ROLLER_13, 106: TABLE_106}
    assert built.actions == {16: ModuleAction(ACTION["MROL_00"], ROLLER, "rol")}


def test_a_legacy_action_id_follows_the_stored_ones() -> None:
    module = build_one(
        row(typ=12, pcb=10, functions="IO_TYPE_RGBW:4", actions=["OUT_BIN_00"])
    )
    assert module.action_ids == (ACTION["OUT_BIN_00"], ACTION["RGBW_00"])
    assert module.actions == {
        0: ModuleAction(ACTION["RGBW_00"], SF["IO_TYPE_RGBW"], "rgbw")
    }


def refused(**changes: object) -> dict[str, object]:
    entry = row()
    for key, value in changes.items():
        if value is ...:
            del entry[key]
        else:
            entry[key] = value
    return entry


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (refused(macProd=...), "the device field 'macProd' is missing or not a non-negative integer"),
        (refused(macProd=True), "the device field 'macProd' is missing or not a non-negative integer"),
        (refused(macProd=-1), "the device field 'macProd' is missing or not a non-negative integer"),
        (refused(macUser="1000"), "the device field 'macUser' is missing or not a non-negative integer"),
        (refused(macUser=-1), "the device field 'macUser' is missing or not a non-negative integer"),
        (refused(protocol=...), "the device field 'protocol' is missing or not an integer"),
        (refused(protocol=25), "the module map of protocol 25 and above is not supported"),
        (refused(typ=None), "the device field 'typ' is missing or not an integer"),
        (refused(pcb=1.5), "the device field 'pcb' is missing or not an integer"),
        (refused(soft=...), "the device field 'soft' is missing or not an integer"),
        (refused(supportedFunctions=...), "the device field 'supportedFunctions' is missing"),
        (refused(supportedFunctions=None), "the device field 'supportedFunctions' is not a string"),
        (refused(supportedFunctions="AQ"), "the device field 'supportedFunctions' is not base64"),
        (refused(supportedFunctions="AQID"), "the device field 'supportedFunctions' has an odd byte count"),
        (refused(brTab=None), "the device field 'brTab' is not a string"),
        (refused(actionTab="%%%%"), "the device field 'actionTab' is not base64"),
    ],
)  # fmt: skip
def test_an_unreadable_field_refuses_its_entry(
    entry: dict[str, object], reason: str
) -> None:
    module = build_one(entry)
    assert module.refusal == reason
    assert (module.supported, module.broadcasts, module.actions) == ((), {}, {})
    assert (module.device, module.index) == (None, 0)


def test_an_entry_that_is_not_an_object_is_refused() -> None:
    maps = build_module_maps([[1, 2]], LAYOUTS)
    assert maps.modules == (
        ModuleMap(None, None, "the device entry is not an object", index=0),
    )
    assert (maps.by_factory_mac, maps.by_user_mac) == ({}, {})


def test_a_refused_entry_keeps_its_macs_and_the_others_build() -> None:
    maps = build_module_maps(
        [refused(macProd=1, macUser=2, protocol=26), row(mac=3, typ=3)], LAYOUTS
    )
    first, second = maps.modules
    assert (first.factory_mac, first.user_mac) == (1, 2)
    assert first.refusal == "the module map of protocol 25 and above is not supported"
    assert second.refusal is None and second.broadcasts[106] == TABLE_106
    assert (first.device, second.device) == (None, Device(22, 3, 8, 3))
    assert (first.index, second.index) == (0, 1)
    assert maps.by_factory_mac == {1: first, 3: second}


def test_a_repeated_factory_mac_refuses_the_later_entry() -> None:
    maps = build_module_maps([row(mac=1), row(mac=1, user=5)], LAYOUTS)
    first, second = maps.modules
    assert second.refusal == "the factory mac repeats an earlier device entry"
    assert (first.index, second.index) == (0, 1)
    assert maps.by_factory_mac == {1: first}
    assert maps.by_user_mac[5] == (second,)


def test_a_repeated_factory_mac_is_refused_before_its_user_mac_is_read() -> None:
    maps = build_module_maps([row(mac=1), refused(macProd=1, macUser="x")], LAYOUTS)
    assert maps.modules[1].refusal == "the factory mac repeats an earlier device entry"


def test_the_map_is_keyed_by_factory_mac_and_a_source_by_user_mac() -> None:
    maps = build_module_maps(
        [
            row(mac=0x100, user=0x200),
            row(mac=0x200, user=0x201),
            row(mac=0x300, user=0x200),
        ],
        LAYOUTS,
    )
    a, b, c = maps.modules
    assert maps.by_factory_mac == {0x100: a, 0x200: b, 0x300: c}
    assert maps.by_user_mac == {0x200: (a, c), 0x201: (b,)}
    assert (maps.source(0x200), maps.source(0x201), maps.source(0x100)) == (c, b, None)


def test_a_source_can_be_a_refused_entry() -> None:
    maps = build_module_maps(
        [row(mac=1, user=5), refused(macProd=2, macUser=5, protocol=26)], LAYOUTS
    )
    last = maps.modules[1]
    assert maps.source(5) is last
    assert last.refusal is not None


def test_a_missing_name_fails_before_any_entry_is_read() -> None:
    lacking = make_catalogue(
        {name: value for name, value in SF.items() if name != "MULTITOUCH"},
        action_id=ACTION,
        broadcast_table=TABLE,
        sub_functions=SUB,
    )
    for devices in ([], [[1, 2]]):
        with pytest.raises(CatalogueError, match=r"special_function\.MULTITOUCH$"):
            build_module_maps(devices, lacking)


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")


def _contributes(function: SpecialFunction) -> bool:
    """Whether the function writes any type into a module's broadcast map."""
    layers = [
        function.broadcasts,
        *(s.broadcasts for s in function.sub_functions.values()),
    ]
    return not function.fixed and any(layers)


def _shape(layout: ModuleLayout) -> tuple[int, int, int, int, str]:
    """A layout without the fields only one writer sets."""
    return (
        layout.sf_id,
        layout.sub_sf_id,
        layout.io_offset,
        layout.io_count,
        layout.data_type,
    )


@pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)
def test_the_module_maps_build_from_a_real_capture() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    assert snapshot.bundle is None or snapshot.bundle.sha256 == catalogue.bundle_sha256
    devices = snapshot.device_list["devices"]
    maps = build_module_maps(devices, catalogue)
    names = check_module_names(catalogue)
    assert len(maps.modules) == len(devices)
    legacy = changed = 0
    for entry, module in zip(devices, maps.modules, strict=True):
        if module.refusal is not None:
            assert (module.supported, module.broadcasts, module.actions) == ((), {}, {})
            assert entry["protocol"] >= 24
            continue
        if entry["protocol"] >= 24:
            continue
        legacy += 1
        if not module.broadcasts:
            for function in module.supported:
                known = catalogue.special_functions.get(function.sf_id)
                assert known is None or not _contributes(known)
        device = Device(entry["protocol"], entry["typ"], entry["pcb"], entry["soft"])
        built = FunctionLists([], [], [])
        run_steps(legacy_steps(device.typ), device, built, names)
        stored_functions = decode_supported_functions(
            base64.b64decode(entry["supportedFunctions"])
        )
        stored_counts: dict[int, int] = {}
        for function in stored_functions:
            stored_counts.setdefault(function.sf_id, function.count)
        for function in built.supported:
            if function.sf_id in stored_counts:
                assert stored_counts[function.sf_id] == function.count
        for key, built_ids in (("brTab", built.tables), ("actionTab", built.actions)):
            stored_ids = set(base64.b64decode(entry.get(key, "")))
            assert not stored_ids or set(built_ids) <= stored_ids
        tables_only = broadcast_map(module.broadcast_tables, (), catalogue)
        functions_only = broadcast_map((), module.supported, catalogue)
        for br_type in tables_only.keys() & functions_only.keys():
            assert _shape(tables_only[br_type]) == _shape(functions_only[br_type])
        at_24 = complete_lists(
            replace(device, protocol=24),
            stored_functions,
            tuple(base64.b64decode(entry.get("brTab", ""))),
            tuple(base64.b64decode(entry.get("actionTab", ""))),
            names,
        )
        changed += module.broadcasts != broadcast_map(
            at_24.tables, at_24.supported, catalogue
        )
    assert legacy > 0
    assert changed > 0
