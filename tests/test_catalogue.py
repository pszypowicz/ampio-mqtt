"""Catalogue extraction from a bundle, its refusals, and its JSON form."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    CATALOGUE_SCHEMA,
    EXTRACTOR,
    ActionFallback,
    ActionId,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    FunctionEntry,
    SpecialFunction,
    SubFunction,
    TableLayout,
    cached_bundle,
    cached_catalogue,
    default_cache_dir,
    dump_catalogue,
    extract_catalogue,
    load_catalogue,
    store_bundle,
    store_catalogue,
)
from ampio_mqtt.logic._catalogue import SUB_FUNCTION_ENUM_NAMES, desc_id
from ampio_mqtt.logic._extract import _Extraction
from ampio_mqtt.logic._jsread import BundleText

_MINI = (Path(__file__).parent / "data" / "mini_bundle.js").read_bytes()


def _sf(name: str, **fields: Any) -> SpecialFunction:
    base: dict[str, Any] = {
        "rw": None,
        "visual_type": None,
        "trigger_type": None,
        "action_type": None,
        "action_dst_raw": None,
        "fixed": False,
        "generic": False,
        "broadcasts": {},
        "sub_functions": {},
    }
    base.update(fields)
    return SpecialFunction(name=name, **base)


_EXPECTED = Catalogue(
    bundle_sha256=hashlib.sha256(_MINI).hexdigest(),
    extractor=EXTRACTOR,
    designer_version="1.1.99",
    special_functions={
        0: _sf("IO_TYPE_NAME"),
        1: _sf(
            "OUT_BIN",
            rw="rw",
            trigger_type="binInOut",
            action_type="bin",
            action_dst_raw=257,
            desc_id=3,
            generic=True,
            broadcasts={
                12: BroadcastLayout(0, 6, "bin"),
                14: BroadcastLayout(6, 6, "bin"),
            },
            sub_functions={
                2: SubFunction(
                    name="OUT_STATE",
                    action_type="BinSimple",
                    trigger_type=None,
                    broadcasts={13: BroadcastLayout(0, 6, "bin", 1)},
                    desc_id=12,
                ),
                3: SubFunction("OUT_EMPTY", None, None, {}),
                4: SubFunction(
                    "OUT_LEAF",
                    None,
                    None,
                    None,
                    visual_type="temperature",
                    minimum=-5,
                    maximum=12.5,
                    precision=2,
                    not_a_leaf=True,
                ),
            },
        ),
        5: _sf(
            "ROLLER",
            rw="rw",
            trigger_type="rolTrg",
            action_type="rol",
            action_dst_raw=16,
            desc_id=5,
            broadcasts={5: BroadcastLayout(0, 6, "u8")},
            sub_functions={0: SubFunction("ROLLER_ZERO", None, None, None, desc_id=10)},
            minimum=-99,
            maximum=99.9,
            precision=1,
        ),
        7: _sf(
            "MRT",
            action_dst_raw=48,
            desc_id=23,
            sub_functions={0: SubFunction("MRT_ZERO", None, None, None)},
            fixed=True,
            unused=True,
            broadcasts={
                200: BroadcastLayout(48, 2, "u8"),
                201: BroadcastLayout(0, 2, "u8"),
            },
        ),
        9: _sf(
            "EXTRA",
            rw="r",
            trigger_type="binInOut",
            broadcasts={40: BroadcastLayout(16, 4, "u8")},
            not_a_leaf=True,
        ),
    },
    broadcast_tables={
        10: {12: TableLayout(5, 0, 0, 6, "u8")},
        13: {12: TableLayout(1, 0, 0, 6, "u8"), 13: TableLayout(1, 2, 6, 6, "bin")},
    },
    fixed_broadcasts={
        200: TableLayout(7, 0, 48, 2, "u8"),
        201: TableLayout(7, 0, 0, 2, "u8"),
    },
    generic_broadcasts={
        12: TableLayout(1, 0, 0, 6, "bin"),
        14: TableLayout(1, 0, 6, 6, "bin"),
    },
    action_ids={
        1: ActionId("OUT_BIN_00", 0, 1, "bin"),
        4: ActionId("MROL_00", 16, 5, "rol"),
        10: ActionId("DALI", 112, 9, "u8"),
    },
    action_fallback={16: ActionFallback(5, "rol"), 257: ActionFallback(1, "bin")},
    functions={
        "0_version": FunctionEntry(0, 0, (), "VERSION", ()),
        "0_0": FunctionEntry(
            0, 0, (0, 1, 2, 3), "SIMPLE", ("OFF", "ON", "TOGGLE", "REWRITE")
        ),
        "2_12": FunctionEntry(2, 0, (1000,), "EVENT", ("RUN",)),
        "5_0": FunctionEntry(5, 0, (0, 1), "ROLLER", ("UP", "DOWN", "STOP")),
    },
    function_labels={
        "bin": {0: "PLAIN", 1: "TIMED"},
        "BinSimple": {0: "PLAIN", 1: "TIMED"},
        "event": {0: "EMIT"},
        "U8EnumP25": {0: "ONE", 1: "TWO"},
    },
    enums={
        "special_function": {
            "IO_TYPE_NONE": 0,
            "OUT_BIN": 1,
            "ROLLER": 5,
            "MRT": 7,
            "EXTRA": 9,
            "SPARE": 11,
        },
        "action_id": {"NONE": 0, "OUT_BIN_00": 1, "MROL_00": 4, "DALI": 10},
        "broadcast_table": {
            "NONE": 0,
            "IN_BIN": 1,
            "ROLLER_BLOCK_6A": 10,
            "OC_TABLE": 13,
        },
        "action_type": {
            "bin": 0,
            "u8": 1,
            "event": 2,
            "rol": 5,
            "BinSimple": 20,
            "U8EnumP25": 63,
        },
        "data_type": {"u8": 0, "bin": 1, "rolBin": 2},
        "trigger_type": {"undefined": -1, "binInOut": 4, "rolTrg": 6},
        "sub_function_in_out": {"in": 1, "out": 2},
        "sub_function_lcd_type": {"LcdType": 0, "Multizone": 1},
        "sub_function_thermostat": {"SetTemp": 1, "LcdMultizone": 9},
        "sub_function_time": {"Year": 1, "DateLcd": 9},
        "sub_function_alarm": {"Input": 1, "PinFunc": 9},
        "sub_function_satel": {"Input": 1, "PinFunc": 9},
        "sub_function_amplifier": {"MAMP_AMP_SRC": 1, "MAMP_AMP_TEMPERATURE": 6},
        "sub_function_tuner": {"RDS0_5": 1, "MAMP_TUNER_STEREO": 6},
        "sub_function_roller": {"DrivePos": 0, "LockBin": 3},
        "sub_function_screen": {"Screen": 1, "BinInput": 2, "KeyLock": 6},
        "sub_function_screen_mask": {"Screen": 1, "BinInput": 2},
        "sub_function_remote": {"Short": 1, "RemoteNum": 3},
        "sub_function_warm_white": {"WwPower": 1, "WwColdness": 2},
    },
)


def test_a_catalogue_error_is_a_library_error() -> None:
    assert issubclass(CatalogueError, AmpioError)


def test_the_mini_bundle_extracts_the_expected_catalogue() -> None:
    catalogue = extract_catalogue(_MINI)
    for field in Catalogue.__dataclass_fields__:
        assert getattr(catalogue, field) == getattr(_EXPECTED, field), field


def test_the_mappings_keep_the_documented_order() -> None:
    catalogue = extract_catalogue(_MINI)
    assert list(catalogue.fixed_broadcasts) == [200, 201]
    assert list(catalogue.special_functions) == [0, 1, 5, 7, 9]
    assert list(catalogue.special_functions[7].broadcasts) == [200, 201]
    assert list(catalogue.action_ids) == [1, 4, 10]
    assert list(catalogue.functions) == ["0_version", "0_0", "2_12", "5_0"]
    assert list(catalogue.function_labels) == ["bin", "BinSimple", "event", "U8EnumP25"]
    assert list(catalogue.function_labels["U8EnumP25"]) == [0, 1]
    assert list(catalogue.enums["special_function"]) == [
        "IO_TYPE_NONE",
        "OUT_BIN",
        "ROLLER",
        "MRT",
        "EXTRA",
        "SPARE",
    ]


def _broken(old: str, new: str, count: int = 1) -> bytes:
    text = _MINI.decode("utf-8")
    assert old in text, old
    return text.replace(old, new, count).encode("utf-8")


@pytest.mark.parametrize(
    ("old", "new", "words", "anchor"),
    [
        (
            'name:"IO_TYPE_NAME"',
            'name:"NONE_NAME"',
            "special-function table",
            'name:"IO_TYPE_NAME"',
        ),
        ("OUT_BIN_00", "OUT_BIN_X", "action-id", "OUT_BIN_00"),
        ("U8EnumP25", "U8Enum", "action-type", "U8EnumP25"),
        ("ROLLER_BLOCK_6A", "ROLLER_BLOCK", "broadcast-table", "ROLLER_BLOCK_6A"),
        ("{broadcasts:{", "{layouts:{", "broadcast-table map", "{broadcasts:"),
        ("{action:{", "{actions:{", "action-id map", "{action:"),
        (
            '"0_version":{uuid:"0_version"',
            '"0_v":{uuid:"0_v"',
            "function table",
            "0_version",
        ),
    ],
)
def test_a_missing_anchor_names_its_section(
    old: str, new: str, words: str, anchor: str
) -> None:
    # Every occurrence goes, so no match of the anchor is left.
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken(old, new, -1))
    assert words in str(caught.value)
    assert anchor in str(caught.value)


@pytest.mark.parametrize(
    ("old", "new", "words", "anchor"),
    [
        ('name:"ROLLER"', 'name:f("ROLLER")', "special-function table", "IO_TYPE_NAME"),
        ("rw:Rw.r,", "rw:Rw.missing,", "special-function table", "IO_TYPE_NAME"),
        ("fixedBroadcast:!0", "fixedBroadcast:5", "MRT", "IO_TYPE_NAME"),
        ("10:{broadcasts:{", "10:{layouts:{", "broadcast-table map", "{broadcasts:"),
        ("1:{action:{", "1:{actions:{", "action-id map", "{action:"),
        (
            "{0:{sfId:Me.OUT_BIN,actionType:At.bin}}",
            "{0:{sfId:Me.OUT_BIN,actionType:At.bin},1:{sfId:Me.OUT_BIN,actionType:At.bin}}",
            "action-id map",
            "{action:",
        ),
        ('"5_0":{uuid:"5_0"', '"5_0":{uuid:"5_1"', "function table", "0_version"),
        (
            "dataType:Dk.u8}}};\nconst Cv",
            "dataType:Ot.u8}}};\nconst Cv",
            "data-type",
            "IO_TYPE_NAME",
        ),
    ],
)
def test_a_broken_section_names_itself_and_its_anchor(
    old: str, new: str, words: str, anchor: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken(old, new))
    assert words in str(caught.value)
    assert anchor in str(caught.value)


_LABEL_LINE = (
    "var Lk=e=>{let t=[];switch(e){case At.bin:t=Lb;break;case At.BinSimple:t=Lb;"
    'break;case At.event:t=Le;break;case At.U8EnumP25:t=[{key:1,desc:"TWO"},'
    '{key:0,desc:"ONE",icon:"x"}];break;default:break}return t};'
)
_OTHER_SWITCH = (
    "var Zz=e=>{switch(e){case 1:return 2;case At.bin:t=Lb;break;default:break}};"
)
_LE = 'Le=[{key:0,desc:"EMIT"}]'


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("case At.bin:t=Lb", "case At.bin:t+=Lb", "the anchor is found 0 times"),
        (_LABEL_LINE, _LABEL_LINE + _LABEL_LINE, "the anchor is found 2 times"),
        ("case At.event:t=Le", "case At.nope:t=Le", "no action type"),
        ("case At.BinSimple:t=Lb", "case At.bin:t=Lb", "'bin' twice"),
        ("case At.event:t=Le", "case At.event:u=Le", "assigns 'u' after 't'"),
        ("t=Le;break;case", "t=Le;case", "has no break"),
        ("t=Le;break;", "t=f(Le);break;", "are not readable"),
        (_LE, "Le={key:0}", "the label list of 'event' is not an array"),
        (_LE, "Le=[{key:0}]", "has no field desc"),
        (_LE, 'Le=[{key:0,desc:"A"},{key:0,desc:"B"}]', "repeats the function id 0"),
        (_LE, 'Le=[{key:"0",desc:"EMIT"}]', "is not an integer"),
        ("case At.U8EnumP25", "x;case At.U8EnumP25", "unexpected text at character"),
        (
            "default:break}return t};",
            "default:break;case At.bin:t=Lb;break}return t};",
            "outside the switch",
        ),
        (
            "var Lk=",
            _OTHER_SWITCH + "var Lk=",
            "outside the switch",
        ),
    ],
    ids=[
        "no anchor",
        "two anchors",
        "no action type",
        "member twice",
        "other name",
        "no break",
        "unreadable",
        "not a list",
        "no label",
        "repeated id",
        "id not an integer",
        "unexpected text",
        "case after default",
        "case in another switch",
    ],
)
def test_a_broken_label_switch_names_itself(old: str, new: str, reason: str) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken(old, new))
    assert "function-label switch" in str(caught.value)
    assert reason in str(caught.value)


@pytest.mark.parametrize(
    "switch",
    [
        "var Zz=e=>{switch(e){case 1:return 2;default:return 0}};",
        "var Zz=e=>{let t=[];switch(e){case Dk.u8:t=Lb;break;default:break}return t};",
    ],
)
def test_another_switch_does_not_disturb_the_label_switch(switch: str) -> None:
    catalogue = extract_catalogue(_broken("var Lk=", switch + "var Lk="))
    assert catalogue.function_labels == _EXPECTED.function_labels


@pytest.mark.parametrize(
    ("old", "new", "words", "place"),
    [
        (
            "var At=",
            'var Me=(e=>(e[e.X=0]="X",e))(Me||{});var At=',
            "enums",
            "a second enum on the variable Me",
        ),
        (
            "[Me.EXTRA]:Ex",
            '[Me.EXTRA]:Ex,99:{name:"NINE"}',
            "special-function table",
            "key 99",
        ),
        ("4:{action:{16:", "5:{action:{16:", "action-id map", "key 5"),
        (
            "actionType:At.rol,actionDstRaw:16",
            "actionType:Dk.u8,actionDstRaw:16",
            "special-function table",
            "'ROLLER'",
        ),
        (
            "sfId:Me.ROLLER,subSfId:0",
            "sfId:At.rol,subSfId:0",
            "broadcast-table map",
            "broadcast table 10",
        ),
        (
            "sfTrgType:Tg.rolTrg",
            "sfTrgType:Rw.r",
            "special-function table",
            "trigger-type",
        ),
        (
            "type:At.rol",
            "type:Dk.u8",
            "function table",
            (
                "function '5_0' names the enum 'Dk' in the field type, "
                "not the action-type enum"
            ),
        ),
        (
            '"5_0":{uuid:"5_0",type:At.rol,',
            '"5_0":{uuid:"5_0",',
            "function table",
            "function '5_0' has no field type",
        ),
        (
            "const $F=",
            "const Zz={1:{action:{2:{sfId:Me.ROLLER,actionType:At.rol}}}};const $F=",
            "action-id map",
            "outside",
        ),
    ],
)
def test_a_refused_value_names_its_section_and_place(
    old: str, new: str, words: str, place: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken(old, new))
    assert words in str(caught.value)
    assert place in str(caught.value)


def test_a_long_run_of_digits_keeps_the_anchor_search_linear() -> None:
    start = time.perf_counter()
    catalogue = extract_catalogue(_MINI + b"/*" + b"9" * 200_000 + b"*/")
    assert time.perf_counter() - start < 5
    assert catalogue.broadcast_tables == _EXPECTED.broadcast_tables
    assert catalogue.action_ids == _EXPECTED.action_ids


@pytest.mark.parametrize(
    "tail",
    [
        b"/*" + b"a. " * 200_000 + b"*/",
        b"/*" + b"a[0]. " * 200_000 + b"*/",
        b"/*" + b"a ." * 200_000 + b"*/",
        b"/*x[" + b"a. " * 200_000 + b"]*/",
    ],
    ids=["a. ", "a[0]. ", "a .", "a. in one key"],
)
def test_a_long_member_chain_keeps_the_write_scan_linear(tail: bytes) -> None:
    start = time.perf_counter()
    catalogue = extract_catalogue(_MINI + tail)
    assert time.perf_counter() - start < 5
    assert catalogue.special_functions == _EXPECTED.special_functions


@pytest.mark.parametrize(
    "other",
    [
        'P=(e=>(e[e.OUT_BIN=99]="OUT_BIN",e[e.OUT_BIN=99]="OUT_BIN",e))(Me||{});',
        'P=(e=>(e[e.OUT_BIN=9007199254740992]="OUT_BIN",e))(Me||{});',
        'P=(e=>(e[e.OUT_BIN=99]="OUT_BIN",e))(Me||{});',
    ],
    ids=[
        "assigned to P, a repeated member",
        "assigned to P, an unsafe integer",
        "assigned to P",
    ],
)
def test_an_enum_iife_not_taken_on_a_used_enum_is_refused(other: str) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken("const qp=1", other + "const qp=1"))
    assert "special-function enum" in str(caught.value)
    assert "enum Me is changed outside its definition" in str(caught.value)


@pytest.mark.parametrize(
    ("write", "words", "reason"),
    [
        ("Me.OUT_BIN=99;", "special-function enum", "enum Me is written"),
        ('Ex.name="CHANGED";', "special-function table", "constant Ex is written"),
        ("Dk.u8+=1;", "special-function table", "enum Dk is written"),
        ("delete Os.DALI;", "action-id enum", "enum Os is written"),
        ("Object.assign(Am,{});", "action-id map", "constant Am is written"),
    ],
)
def test_a_write_to_a_name_a_section_reads_is_refused(
    write: str, words: str, reason: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken("const qp=1", write + "const qp=1"))
    assert words in str(caught.value)
    assert f"{reason} outside its definition" in str(caught.value)


@pytest.mark.parametrize(
    ("assignment", "words", "reason"),
    [
        ("Me={};", "special-function enum", "enum Me is assigned 2 times"),
        ("Dk={};", "special-function table", "enum Dk is assigned 2 times"),
        ("Io={};", "in out sub-function enum", "enum Io is assigned 2 times"),
    ],
)
def test_a_reassigned_enum_a_section_uses_is_refused(
    assignment: str, words: str, reason: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken("const qp=1", assignment + "const qp=1"))
    assert words in str(caught.value)
    assert reason in str(caught.value)


def test_a_reassigned_enum_no_section_uses_is_no_refusal() -> None:
    catalogue = extract_catalogue(_broken("const qp=1", "St={};const qp=1"))
    for field in Catalogue.__dataclass_fields__:
        if field != "bundle_sha256":
            assert getattr(catalogue, field) == getattr(_EXPECTED, field), field


def test_a_write_to_an_unrelated_name_is_no_refusal() -> None:
    catalogue = extract_catalogue(_broken("const qp=1", "Zz.k=1;const qp=1"))
    for field in Catalogue.__dataclass_fields__:
        if field != "bundle_sha256":
            assert getattr(catalogue, field) == getattr(_EXPECTED, field), field


@pytest.mark.parametrize(
    "tail",
    [
        b'var u="https://x/?a=1&Os=2";',
        b'var u="Me.A=1";',
        b"var u=`x-Os=2`;",
        b'var u="#Am=1";',
        b"var u=`Am=1`;",
        b'var u="\\\\Am=1";',
        b'var u="Object.assign(Am,1)";',
        b"var u='delete Os.DALI';",
    ],
)
def test_a_name_in_a_string_after_no_code_boundary_is_no_refusal(
    tail: bytes,
) -> None:
    catalogue = extract_catalogue(_MINI + tail)
    for field in Catalogue.__dataclass_fields__:
        if field != "bundle_sha256":
            assert getattr(catalogue, field) == getattr(_EXPECTED, field), field


@pytest.mark.parametrize(
    ("tail", "words", "reason"),
    [
        # A space can come before an assignment target, so the scan takes
        # the write in the string.
        (b'var u="see Me.A=1";', "special-function enum", "enum Me is written"),
        # The scan does not parse comments.
        (b"/* Am=1 */", "action-id map", "constant Am defined 2 times"),
    ],
    ids=["a string", "a comment"],
)
def test_a_name_after_a_space_in_a_string_or_comment_is_refused(
    tail: bytes, words: str, reason: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_MINI + tail)
    assert words in str(caught.value)
    assert reason in str(caught.value)


@pytest.mark.parametrize(
    ("copy", "words", "anchor"),
    [
        (
            (
                'const Other={"0_version":{uuid:"0_version",type:0,func:99,fNo:[],'
                'funName:"OTHER",subName:[]}};'
            ),
            "function table",
            "0_version",
        ),
        (
            'const Other={0:{name:"IO_TYPE_NAME"}};',
            "special-function table",
            "IO_TYPE_NAME",
        ),
    ],
)
def test_a_literal_anchor_that_occurs_twice_is_refused(
    copy: str, words: str, anchor: str
) -> None:
    for bundle in (_MINI + copy.encode(), copy.encode() + _MINI):
        with pytest.raises(CatalogueError) as caught:
            extract_catalogue(bundle)
        assert words in str(caught.value)
        assert anchor in str(caught.value)
        assert "found 2 times" in str(caught.value)


def test_overlapping_occurrences_of_a_literal_anchor_count_apart() -> None:
    overlap = 'const Other=["0_version":{uuid:"0_version":{uuid:"0_version"];'
    with pytest.raises(CatalogueError, match="found 3 times"):
        extract_catalogue(_MINI + overlap.encode())


def test_a_lone_surrogate_in_a_section_is_refused() -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken('funName:"VERSION"', 'funName:"\\ud800"'))
    assert "function table" in str(caught.value)
    assert "lone surrogate" in str(caught.value)


_ROLLER_BROADCASTS = "unused:!1,broadcasts:{5:{ioOffset:0,ioCount:6,dataType:Dk.u8}}"


def test_a_later_fixed_entry_wins_a_broadcast_type() -> None:
    # ROLLER (sf 5) and MRT (sf 7) both give the fixed type 200.
    catalogue = extract_catalogue(
        _broken(
            _ROLLER_BROADCASTS,
            "unused:!1,fixedBroadcast:!0,broadcasts:{5:{ioOffset:0,ioCount:6,"
            "dataType:Dk.u8},200:{ioOffset:9,ioCount:1,dataType:Dk.u8}}",
        )
    )
    assert catalogue.fixed_broadcasts == {
        5: TableLayout(5, 0, 0, 6, "u8"),
        200: TableLayout(7, 0, 48, 2, "u8"),
        201: TableLayout(7, 0, 0, 2, "u8"),
    }
    assert list(catalogue.fixed_broadcasts) == [5, 200, 201]


def test_a_later_generic_entry_wins_a_broadcast_type() -> None:
    # OUT_BIN (sf 1) and ROLLER (sf 5) both give the generic type 12.
    catalogue = extract_catalogue(
        _broken(
            _ROLLER_BROADCASTS,
            "unused:!1,genericBroadcast:!0,broadcasts:{5:{ioOffset:0,ioCount:6,"
            "dataType:Dk.u8},12:{ioOffset:3,ioCount:2,dataType:Dk.u8}}",
        )
    )
    assert catalogue.generic_broadcasts == {
        5: TableLayout(5, 0, 0, 6, "u8"),
        12: TableLayout(5, 0, 3, 2, "u8"),
        14: TableLayout(1, 0, 6, 6, "bin"),
    }
    assert list(catalogue.generic_broadcasts) == [5, 12, 14]


def test_a_later_special_function_wins_an_action_destination() -> None:
    # OUT_BIN (sf 1) and ROLLER (sf 5) both give the destination 257.
    catalogue = extract_catalogue(_broken("actionDstRaw:16,", "actionDstRaw:257,"))
    assert catalogue.special_functions[5].action_dst_raw == 257
    assert catalogue.action_fallback == {257: ActionFallback(5, "rol")}


def test_a_visual_type_reads_its_member_name() -> None:
    catalogue = extract_catalogue(
        _broken('name:"ROLLER",rw:Rw.rw,', 'name:"ROLLER",rw:Rw.rw,visualType:Rw.w,')
    )
    assert catalogue.special_functions[5].visual_type == "w"


def test_a_sub_function_trigger_type_reads_its_member_name() -> None:
    catalogue = extract_catalogue(
        _broken(
            'name:"OUT_STATE",actionType:At.BinSimple,',
            'name:"OUT_STATE",actionType:At.BinSimple,sfTrgType:Tg.rolTrg,',
        )
    )
    assert catalogue.special_functions[1].sub_functions[2].trigger_type == "rolTrg"


def test_a_message_quotes_at_most_40_characters_of_a_bundle_value() -> None:
    long_name = "M" * 100
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(
            _broken(
                'name:"MRT",fixedBroadcast:!0', f'name:"{long_name}",fixedBroadcast:5'
            )
        )
    assert f"'{'M' * 39}..." in str(caught.value)
    assert long_name not in str(caught.value)


def test_a_bundle_that_is_not_utf8_is_refused() -> None:
    with pytest.raises(CatalogueError, match="UTF-8"):
        extract_catalogue(b"\xff\xfe" + _MINI)


def test_a_bundle_without_a_version_records_none() -> None:
    catalogue = extract_catalogue(_broken('const Cv="1.1.99"', 'const Cv="x"'))
    assert catalogue.designer_version is None


def test_a_bundle_with_two_versions_records_none() -> None:
    second = 'const Cv="1.1.99",Vs={version:Cv};const Cw="1.1.98",Vt={version:Cw};'
    catalogue = extract_catalogue(_broken('const Cv="1.1.99",Vs={version:Cv};', second))
    assert catalogue.designer_version is None


def test_a_catalogue_survives_its_json_form() -> None:
    catalogue = extract_catalogue(_MINI)
    text = dump_catalogue(catalogue)
    document = json.loads(text)
    assert list(document)[:4] == [
        "schema",
        "extractor",
        "bundle_sha256",
        "designer_version",
    ]
    assert document["schema"] == CATALOGUE_SCHEMA
    assert load_catalogue(text) == catalogue
    assert dump_catalogue(load_catalogue(text)) == text
    assert text.endswith("}\n")


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.update(schema="ampio-logic-catalogue/2"),
        lambda d: d.pop("functions"),
        lambda d: d.update(special_functions=[]),
        lambda d: d["special_functions"].update({"x": d["special_functions"]["0"]}),
        lambda d: d["action_ids"]["1"].update(raw_dst="0"),
    ],
)
def test_load_refuses_a_malformed_catalogue(edit: Any) -> None:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    edit(document)
    with pytest.raises(CatalogueError):
        load_catalogue(json.dumps(document))


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d.update(extractor="1"),
        lambda d: d.update(extractor=True),
        lambda d: d["special_functions"].update({"01": d["special_functions"]["0"]}),
        lambda d: d["special_functions"].update({"-0": d["special_functions"]["0"]}),
        lambda d: d["special_functions"].update(
            {"9" * 5000: d["special_functions"]["0"]}
        ),
        lambda d: d["special_functions"]["1"].update(fixed=0),
        lambda d: d["functions"]["0_0"].update(f_no=[0, "1"]),
        lambda d: d["function_labels"]["bin"].update({"x": "A"}),
        lambda d: d["function_labels"]["bin"].update({"0": 5}),
        lambda d: d.pop("function_labels"),
        lambda d: d["enums"].pop("trigger_type"),
        lambda d: d["enums"].pop("sub_function_tuner"),
        lambda d: d["special_functions"]["5"].update(minimum="-99"),
        lambda d: d["special_functions"]["5"].update(maximum=True),
        lambda d: d["special_functions"]["1"]["sub_functions"]["4"].pop("not_a_leaf"),
        lambda d: d["special_functions"]["1"].update(desc_id="3"),
        lambda d: d["special_functions"]["1"]["sub_functions"]["4"].update(
            desc_id=True
        ),
    ],
)
def test_load_refuses_a_wrong_extractor_key_or_field(edit: Any) -> None:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    edit(document)
    with pytest.raises(CatalogueError):
        load_catalogue(json.dumps(document))


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["functions"]["0_version"].update(fun_name="\ud800"),
        lambda d: d["functions"]["0_0"]["sub_names"].append("\udc00"),
        lambda d: d["enums"]["action_type"].update({"\ud800": 1}),
        lambda d: d.update({"\udc00": None}),
    ],
)
def test_load_refuses_a_lone_surrogate(edit: Any, tmp_path: Path) -> None:
    catalogue = extract_catalogue(_MINI)
    document = json.loads(dump_catalogue(catalogue))
    edit(document)
    text = json.dumps(document)
    with pytest.raises(CatalogueError, match="lone surrogate"):
        load_catalogue(text)
    (tmp_path / f"{catalogue.bundle_sha256}.json").write_text(text, encoding="utf-8")
    with pytest.raises(CatalogueError, match="lone surrogate"):
        cached_catalogue(tmp_path, catalogue.bundle_sha256)


def test_load_reads_an_escaped_surrogate_pair() -> None:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    document["functions"]["0_version"]["fun_name"] = "\U0001f600"
    text = json.dumps(document)
    assert "\\ud83d\\ude00" in text
    assert load_catalogue(text).functions["0_version"].fun_name == "\U0001f600"


@pytest.mark.parametrize("extractor", [EXTRACTOR - 1, EXTRACTOR + 1])
def test_load_refuses_another_extractor(extractor: int) -> None:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    document["extractor"] = extractor
    with pytest.raises(CatalogueError) as caught:
        load_catalogue(json.dumps(document))
    assert str(caught.value) == (
        f"the catalogue was read by extractor {extractor}, "
        f"and this library reads extractor {EXTRACTOR}"
    )


@pytest.mark.parametrize("text", ["not json", "[]", "[" * 200000])
def test_load_refuses_text_that_is_no_catalogue(text: str) -> None:
    with pytest.raises(CatalogueError):
        load_catalogue(text)


_REAL = os.environ.get("AMPIO_TEST_BUNDLE")


@pytest.mark.skipif(_REAL is None, reason="set AMPIO_TEST_BUNDLE to a Designer bundle")
def test_a_real_bundle_extracts_the_surveyed_counts() -> None:
    assert _REAL is not None
    catalogue = extract_catalogue(Path(_REAL).read_bytes())
    assert len(catalogue.special_functions) == 129
    assert (
        sum(len(sf.sub_functions) for sf in catalogue.special_functions.values()) == 95
    )
    assert len(catalogue.broadcast_tables) == 13
    assert sum(len(t) for t in catalogue.broadcast_tables.values()) == 29
    assert len(catalogue.fixed_broadcasts) == 49
    assert len(catalogue.generic_broadcasts) == 17
    assert len(catalogue.action_ids) == 27
    assert len(catalogue.action_fallback) == 21
    assert len(catalogue.enums["action_type"]) == 57
    assert len(catalogue.enums["special_function"]) == 154
    assert len(catalogue.functions) == 90
    assert len(catalogue.function_labels) == 45
    assert sum(len(labels) for labels in catalogue.function_labels.values()) == 124
    assert catalogue.designer_version is not None
    functions = catalogue.special_functions.values()
    subs = [sub for sf in functions for sub in sf.sub_functions.values()]
    assert (
        sum(sf.unused for sf in functions),
        sum(sf.not_a_leaf for sf in functions),
    ) == (8, 5)
    assert sum(sf.precision is not None for sf in functions) == 11
    assert sum(sub.visual_type is not None for sub in subs) == 86
    assert sum(sf.desc_id is not None for sf in functions) == 47
    assert sum(sub.desc_id is not None for sub in subs) == 26
    assert sum(sub.broadcasts is None for sub in subs) == 66
    sizes = [len(catalogue.enums[name]) for name in SUB_FUNCTION_ENUM_NAMES]
    assert sizes == [2, 2, 9, 9, 9, 9, 6, 6, 4, 6, 2, 3, 2]
    assert load_catalogue(dump_catalogue(catalogue)) == catalogue


def test_the_default_cache_dir_follows_xdg(tmp_path: Path) -> None:
    assert default_cache_dir({"XDG_CACHE_HOME": str(tmp_path)}) == (
        tmp_path / "ampio-mqtt" / "catalogue"
    )
    home = Path.home() / ".cache" / "ampio-mqtt" / "catalogue"
    assert default_cache_dir({}) == home
    assert default_cache_dir({"XDG_CACHE_HOME": ""}) == home


def test_a_stored_catalogue_reads_back(tmp_path: Path) -> None:
    catalogue = extract_catalogue(_MINI)
    cache = tmp_path / "nested" / "cache"
    path = store_catalogue(cache, catalogue)
    assert path == cache / f"{catalogue.bundle_sha256}.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert cached_catalogue(cache, catalogue.bundle_sha256) == catalogue
    assert [p.name for p in cache.iterdir()] == [path.name]


def test_a_missing_entry_is_a_miss(tmp_path: Path) -> None:
    assert cached_catalogue(tmp_path, "0" * 64) is None


def test_another_extractor_version_is_a_miss(tmp_path: Path) -> None:
    catalogue = extract_catalogue(_MINI)
    path = store_catalogue(tmp_path, catalogue)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["extractor"] = EXTRACTOR + 1
    path.write_text(json.dumps(document), encoding="utf-8")
    assert cached_catalogue(tmp_path, catalogue.bundle_sha256) is None


def test_another_extractor_version_is_a_miss_whatever_its_fields(
    tmp_path: Path,
) -> None:
    catalogue = extract_catalogue(_MINI)
    path = store_catalogue(tmp_path, catalogue)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["extractor"] = EXTRACTOR + 1
    del document["functions"]
    document["special_functions"] = []
    path.write_text(json.dumps(document), encoding="utf-8")
    assert cached_catalogue(tmp_path, catalogue.bundle_sha256) is None


@pytest.mark.parametrize("extractor", ["1", True, None], ids=["string", "bool", "null"])
def test_an_entry_without_an_integer_extractor_raises(
    tmp_path: Path, extractor: object
) -> None:
    catalogue = extract_catalogue(_MINI)
    path = store_catalogue(tmp_path, catalogue)
    document = json.loads(path.read_text(encoding="utf-8"))
    document["extractor"] = extractor
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(CatalogueError, match="no extractor version"):
        cached_catalogue(tmp_path, catalogue.bundle_sha256)


@pytest.mark.parametrize("content", [b"{", b"\xff\xfe"])
def test_an_unreadable_entry_raises(tmp_path: Path, content: bytes) -> None:
    (tmp_path / f"{'0' * 64}.json").write_bytes(content)
    with pytest.raises(CatalogueError):
        cached_catalogue(tmp_path, "0" * 64)


def test_a_directory_in_place_of_an_entry_raises(tmp_path: Path) -> None:
    (tmp_path / f"{'0' * 64}.json").mkdir()
    with pytest.raises(CatalogueError):
        cached_catalogue(tmp_path, "0" * 64)


def test_an_entry_for_another_bundle_raises(tmp_path: Path) -> None:
    catalogue = extract_catalogue(_MINI)
    path = store_catalogue(tmp_path, catalogue)
    path.rename(tmp_path / f"{'f' * 64}.json")
    with pytest.raises(CatalogueError, match="another bundle"):
        cached_catalogue(tmp_path, "f" * 64)


_STORES = [
    pytest.param(
        lambda cache: store_catalogue(cache, extract_catalogue(_MINI)),
        "cannot write the cached catalogue ",
        id="catalogue",
    ),
    pytest.param(
        lambda cache: store_bundle(cache, _MINI),
        "cannot write the cached bundle ",
        id="bundle",
    ),
]


@pytest.mark.parametrize(("store", "message"), _STORES)
def test_a_failed_replace_leaves_no_file_and_raises(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    store: Callable[[Path], Path],
    message: str,
) -> None:
    def refuse(src: object, dst: object) -> None:
        raise OSError("refused")

    monkeypatch.setattr("ampio_mqtt.logic._cache.os.replace", refuse)
    with pytest.raises(CatalogueError, match=message):
        store(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("store", "message"), _STORES)
def test_a_file_in_place_of_the_cache_dir_raises(
    tmp_path: Path, store: Callable[[Path], Path], message: str
) -> None:
    blocker = tmp_path / "cache"
    blocker.write_text("", encoding="utf-8")
    with pytest.raises(CatalogueError, match=message):
        store(blocker)


def test_a_stored_bundle_reads_back(tmp_path: Path) -> None:
    sha256 = hashlib.sha256(_MINI).hexdigest()
    cache = tmp_path / "nested" / "cache"
    path = store_bundle(cache, _MINI)
    assert path == cache / f"{sha256}.js"
    assert path.read_bytes() == _MINI
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert cached_bundle(cache, sha256) == _MINI
    assert [p.name for p in cache.iterdir()] == [path.name]


def test_a_missing_bundle_is_a_miss(tmp_path: Path) -> None:
    assert cached_bundle(tmp_path, "0" * 64) is None


def test_a_bundle_that_hashes_to_another_name_is_a_miss(tmp_path: Path) -> None:
    sha256 = hashlib.sha256(_MINI).hexdigest()
    path = tmp_path / f"{sha256}.js"
    path.write_bytes(_MINI + b"\n")
    assert cached_bundle(tmp_path, sha256) is None
    assert store_bundle(tmp_path, _MINI) == path
    assert cached_bundle(tmp_path, sha256) == _MINI


def test_an_unreadable_bundle_raises(tmp_path: Path) -> None:
    (tmp_path / f"{'0' * 64}.js").mkdir()
    with pytest.raises(CatalogueError, match="cannot read the cached bundle "):
        cached_bundle(tmp_path, "0" * 64)


@pytest.mark.parametrize(
    ("old", "words", "anchor"),
    [
        ('e[e.in=1]="in",', "in out", "in, out"),
        ('e[e.LcdType=0]="LcdType",', "lcd type", "LcdType, Multizone"),
        ('e[e.SetTemp=1]="SetTemp",', "thermostat", "SetTemp, LcdMultizone"),
        ('e[e.Year=1]="Year",', "time", "Year, DateLcd"),
        (',e[e.PinFunc=9]="PinFunc"', "alarm", "Input, PinFunc"),
        ('e[e.MAMP_AMP_SRC=1]="MAMP_AMP_SRC",', "amplifier", "MAMP_AMP_SRC"),
        ('e[e.RDS0_5=1]="RDS0_5",', "tuner", "RDS0_5, MAMP_TUNER_STEREO"),
        ('e[e.DrivePos=0]="DrivePos",', "roller", "DrivePos, LockBin"),
        (',e[e.KeyLock=6]="KeyLock"', "screen", "BinInput, KeyLock"),
        ('e[e.Short=1]="Short",', "remote", "Short, RemoteNum"),
        ('e[e.WwPower=1]="WwPower",', "warm white", "WwPower, WwColdness"),
    ],
)
def test_a_sub_function_enum_without_its_anchor_is_refused(
    old: str, words: str, anchor: str
) -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken(old, "", -1))
    assert f"the {words} sub-function enum" in str(caught.value)
    assert anchor in str(caught.value)
    assert "no enum has the members" in str(caught.value)


def test_the_satel_sub_function_enum_without_its_anchor_is_refused() -> None:
    # The alarm enum shares the anchor and is read first, so the satel enum is
    # read on its own here.
    text = _broken(',e[e.PinFunc=9]="PinFunc"', "", -1).decode("utf-8")
    extraction = _Extraction(BundleText(text), text)
    with pytest.raises(CatalogueError) as caught:
        extraction.sub_function_enum("sub_function_satel")
    assert str(caught.value).startswith(
        "the satel sub-function enum (anchor 'Input, PinFunc'): "
        "no enum has the members Input, PinFunc"
    )


def test_an_exact_anchor_skips_an_enum_with_more_members() -> None:
    catalogue = extract_catalogue(_MINI)
    assert catalogue.enums["sub_function_screen_mask"] == {"Screen": 1, "BinInput": 2}
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken("Sm=(e=>(", 'Sm=(e=>(e[e.Extra=7]="Extra",'))
    assert str(caught.value) == (
        "the screen mask sub-function enum (anchor 'Screen, BinInput'): "
        "no enum has exactly the members Screen, BinInput at character 0"
    )


def test_two_enums_with_one_anchor_must_agree() -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken("Sa=(e=>(e[e.Input=1]", "Sa=(e=>(e[e.Input=3]"))
    assert str(caught.value) == (
        "the alarm sub-function enum (anchor 'Input, PinFunc'): "
        "the enums 'Al', 'Sa' have the anchor and differ"
    )


def test_a_limit_that_is_not_a_number_is_refused() -> None:
    with pytest.raises(
        CatalogueError, match="has the field min, which is not a number"
    ):
        extract_catalogue(_broken("min:-99,", 'min:"low",'))


def test_an_absent_and_an_empty_broadcasts_mapping_stay_apart() -> None:
    catalogue = load_catalogue(dump_catalogue(extract_catalogue(_MINI)))
    subs = catalogue.special_functions[1].sub_functions
    assert (subs[3].broadcasts, subs[4].broadcasts) == ({}, None)


def test_desc_id_reads_the_exact_pair() -> None:
    catalogue = extract_catalogue(_MINI)
    assert desc_id(catalogue, 1, 0) == 3  # the parent alone
    assert desc_id(catalogue, 1, 2) == 12  # the sub-function alone
    assert desc_id(catalogue, 1, 3) is None  # no fallback to the parent's type
    assert desc_id(catalogue, 5, 0) == 10  # sub-function 0 replaces the parent's
    assert desc_id(catalogue, 7, 0) == 23  # sub-function 0 without a type
    assert desc_id(catalogue, 9, 0) is None
    assert desc_id(catalogue, 99, 0) is None


@pytest.mark.parametrize(
    ("new", "reason"),
    [
        (
            "descId:3",
            "the field descId of the special function 'OUT_BIN' is not an enum member",
        ),
        (
            'descId:"3"',
            "the field descId of the special function 'OUT_BIN' is not an enum member",
        ),
        (
            "descId:Rw.r",
            (
                "the special function 'OUT_BIN' names the enum 'Rw' in the field "
                "descId, not the description-type enum or the special-function enum"
            ),
        ),
    ],
)
def test_a_malformed_desc_id_is_refused(new: str, reason: str) -> None:
    with pytest.raises(CatalogueError, match=reason):
        extract_catalogue(_broken("descId:Bi.OW", new))


def _edited(edit: Any) -> str:
    document = json.loads(dump_catalogue(extract_catalogue(_MINI)))
    edit(document)
    return json.dumps(document)


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["fixed_broadcasts"].pop("200"),
        lambda d: d["generic_broadcasts"]["12"].update(io_count=7),
        lambda d: d["action_fallback"].pop("16"),
    ],
    ids=["fixed", "generic", "fallback"],
)
def test_load_refuses_derived_sets_that_differ_from_the_functions(edit: Any) -> None:
    with pytest.raises(
        CatalogueError,
        match="the catalogue's derived sets differ from its special functions",
    ):
        load_catalogue(_edited(edit))


def test_a_missing_description_type_anchor_is_refused() -> None:
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(_broken('e[e.DEVICE_NAME=1]="DEVICE_NAME",', ""))
    assert str(caught.value) == (
        "the description-type enum (anchor 'DEVICE_NAME'): "
        "no enum has the member DEVICE_NAME at character 0"
    )


def test_a_second_enum_with_the_description_type_anchor_is_refused() -> None:
    other = 'var Zz=(e=>(e[e.DEVICE_NAME=1]="DEVICE_NAME",e))(Zz||{});\n'
    text = _MINI.decode("utf-8") + other
    with pytest.raises(CatalogueError) as caught:
        extract_catalogue(text.encode("utf-8"))
    assert str(caught.value).startswith(
        "the description-type enum (anchor 'DEVICE_NAME'): enums "
    )
    assert "enums Bi, Zz have the member DEVICE_NAME at character" in str(caught.value)


def test_a_file_of_the_previous_extractor_is_refused(tmp_path: Path) -> None:
    catalogue = extract_catalogue(_MINI)
    document = json.loads(dump_catalogue(catalogue))
    document["extractor"] = EXTRACTOR - 1
    text = json.dumps(document)
    with pytest.raises(CatalogueError, match=f"extractor {EXTRACTOR - 1}, "):
        load_catalogue(text)
    (tmp_path / f"{catalogue.bundle_sha256}.json").write_text(text, encoding="utf-8")
    assert cached_catalogue(tmp_path, catalogue.bundle_sha256) is None
