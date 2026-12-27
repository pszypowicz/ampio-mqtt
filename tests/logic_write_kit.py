"""One invented installation for the tests that write Designer logic.

``CATALOGUE`` is a synthetic function catalogue and :func:`snapshot` a capture
of seven modules that decodes with it in full. The leaf constants name the
leaves of those modules. A button is numbered from 1, as its label reads, and
every other leaf by its io, from 0.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from conftest import decodable

from ampio_mqtt.logic import (
    EXTRACTOR,
    ActionId,
    BroadcastLayout,
    BundleRef,
    Catalogue,
    FunctionEntry,
    LogicSnapshot,
    SnapshotObject,
    SpecialFunction,
    SubFunction,
)
from ampio_mqtt.logic._catalogue import ENUM_NAMES, action_fallback, broadcast_set
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkTable,
    TermSpec,
    build_record,
    description_key,
    encode_record,
)
from ampio_mqtt.logic._leaves import leaf_key

# --- the modules ------------------------------------------------------------

# The factory macs. Every module but BLIND has its factory mac as its user mac.
RELAY = 0xC0DE
PANEL = 0xBEEF
SERVER = 0x1
SENSOR = 0xFACE
ALARM = 0xA1A1
BLIND = 0xB11D
LIGHTS = 0xD1CE

# The user mac of BLIND, which its leaves and its trigger address carry.
BLIND_USER = 0xB1D

# --- the catalogue ----------------------------------------------------------

# The special functions. A module stores a function id as one byte, and the
# library adds IN_OUT to a module by itself.
OUT_BIN, IN_BIN, FLAG, ROLLER, CLOCK, EVENT, JABLOTRON = 1, 2, 3, 4, 5, 6, 7
DIMMER, RGBW, LUX, SIMPLE_FLAG, MOTION_BITS = 20, 21, 34, 37, 40
IN_OUT = 257

# The sub-functions.
INPUT, OUTPUT = 1, 2
YEAR, MONTH, MONTH_DAY, WEEK_DAY, HOUR, MINUTE, DAY_NIGHT = 1, 2, 3, 4, 5, 6, 7
ZONE_INPUT, ZONE = 1, 6
MOVEMENT, SLAT, LOCK = 1, 2, 3

# The broadcast types.
IN_OUT_STATES, CLOCK_STATES, LUX_STATES = 14, 16, 34
COLOR_STATES, DIMMER_STATES, MOTION_STATES = 36, 37, 41
COVER_POSITIONS, COVER_MOVEMENTS, COVER_SLATS, COVER_LOCKS = 50, 51, 52, 53
SIMPLE_FLAG_STATES = 60
ZONE_INPUT_STATES, ZONE_INPUT_STATES_48, FLAG_STATES = 70, 71, 128

# The raw action destinations. The catalogue fallback names the flag and the
# event destination, and a module's action map names the others. DIMMER_LEVEL
# needs the two-byte action head.
FIRST_OUTPUT, FLAG_BITS, ALARM_PANEL = 0x00, 0x20, 0x70
SEND_EVENT, DIMMER_LEVEL = 0x90, 0x115

# The description types of the channel names.
INPUT_NAME, FLAG_NAME, OUTPUT_NAME = 4, 6, 8
COVER_NAME, COLOR_NAME = 26, 34


def _special(
    name: str,
    trigger: str | None = None,
    broadcasts: Mapping[int, BroadcastLayout] | None = None,
    *,
    fixed: bool = False,
    action: str | None = None,
    destination: int | None = None,
    subs: Mapping[int, SubFunction] | None = None,
    leaf: bool = True,
    visual: str | None = None,
    desc_id: int | None = None,
) -> SpecialFunction:
    return SpecialFunction(
        name=name,
        rw=None,
        visual_type=visual,
        trigger_type=trigger,
        action_type=action,
        action_dst_raw=destination,
        fixed=fixed,
        generic=False,
        broadcasts=broadcasts or {},
        sub_functions=subs or {},
        not_a_leaf=not leaf,
        desc_id=desc_id,
    )


_FUNCTIONS = {
    OUT_BIN: _special("IO_TYPE_OUT_BIN", leaf=False),
    IN_BIN: _special("IO_TYPE_IN_BIN", leaf=False),
    FLAG: _special(
        "IO_TYPE_FLAG_BIN",
        "bin",
        {FLAG_STATES: BroadcastLayout(0, 32, "bin")},
        fixed=True,
        action="bin",
        destination=FLAG_BITS,
        desc_id=FLAG_NAME,
    ),
    ROLLER: _special(
        "IO_TYPE_ROLLER",
        "roller",
        {COVER_POSITIONS: BroadcastLayout(0, 2, "u8")},
        action="rol",
        subs={
            MOVEMENT: SubFunction(
                "Movement",
                None,
                "roller",
                {COVER_MOVEMENTS: BroadcastLayout(0, 2, "rolBin")},
            ),
            SLAT: SubFunction(
                "Slat", None, "roller", {COVER_SLATS: BroadcastLayout(0, 2, "u8")}
            ),
            LOCK: SubFunction(
                "Lock", None, "roller", {COVER_LOCKS: BroadcastLayout(0, 2, "rolBin")}
            ),
        },
        desc_id=COVER_NAME,
    ),
    CLOCK: _special(
        "IO_TYPE_SEND_TIME",
        "time",
        {CLOCK_STATES: BroadcastLayout(0, 1, "time")},
        fixed=True,
        subs={
            YEAR: SubFunction("Year", None, "time", None),
            MONTH: SubFunction("Mon", None, "time", None),
            MONTH_DAY: SubFunction("MDay", None, "time", None),
            WEEK_DAY: SubFunction("WDay", None, "time", None),
            HOUR: SubFunction("Hour", None, "time", None),
            MINUTE: SubFunction("Min", None, "time", None),
            DAY_NIGHT: SubFunction("DayNight", None, "time", None),
        },
        leaf=False,
    ),
    EVENT: _special(
        "IO_TYPE_EVENT", action="event", destination=SEND_EVENT, leaf=False
    ),
    JABLOTRON: _special(
        "JABLOTRON",
        "bin",
        action="Jablotron",
        subs={
            # The second layout starts at io 48, so a link entry cannot name
            # its leaves.
            ZONE_INPUT: SubFunction(
                "Input",
                None,
                "bin",
                {
                    ZONE_INPUT_STATES: BroadcastLayout(0, 48, "bin"),
                    ZONE_INPUT_STATES_48: BroadcastLayout(48, 48, "bin"),
                },
            ),
            ZONE: SubFunction("Zone", "JablotronZone", None, None),
        },
        leaf=False,
    ),
    DIMMER: _special(
        "MDIM_CNT",
        "u8",
        {DIMMER_STATES: BroadcastLayout(0, 6, "u8")},
        action="u8",
    ),
    RGBW: _special(
        "IO_TYPE_RGBW",
        "u8",
        {COLOR_STATES: BroadcastLayout(0, 4, "u8")},
        action="rgbw",
        desc_id=COLOR_NAME,
    ),
    LUX: _special(
        "LUX_IAQ_PRESSURE",
        "ampio16",
        {LUX_STATES: BroadcastLayout(0, 3, "ampio16")},
        visual="LuxIaqPressure",
    ),
    SIMPLE_FLAG: _special(
        "IO_TYPE_FLAG_BIN_SIMPLE",
        "bin",
        {SIMPLE_FLAG_STATES: BroadcastLayout(0, 32, "bin")},
    ),
    MOTION_BITS: _special(
        "MOTION_BITS",
        "bin",
        {MOTION_STATES: BroadcastLayout(0, 8, "bin", start_byte=4)},
    ),
    IN_OUT: _special(
        "IO_VIRTUAL_IN_OUT_BIN",
        "binInOut",
        # An in/out layout places its ios in fixed bytes, whatever its start
        # byte says.
        {IN_OUT_STATES: BroadcastLayout(0, 24, "binInOut", start_byte=5)},
        action="bin",
        subs={
            INPUT: SubFunction("in", None, "binInOut", None, desc_id=INPUT_NAME),
            OUTPUT: SubFunction("out", "bin", "binInOut", None, desc_id=OUTPUT_NAME),
        },
        leaf=False,
    ),
}

_ACTION_IDS = {
    1: ActionId("OUT_BIN_00", FIRST_OUTPUT, IN_OUT, "bin"),
    2: ActionId("MROL_00", FIRST_OUTPUT, ROLLER, "rol"),
    3: ActionId("RGBW_00", FIRST_OUTPUT, RGBW, "rgbw"),
    4: ActionId("JABLOTRON_70", ALARM_PANEL, JABLOTRON, "Jablotron"),
    5: ActionId("DIMMER_115", DIMMER_LEVEL, DIMMER, "u8"),
}

_ACTION_TYPES = {"bin": 11, "u8": 12, "rgbw": 13, "rol": 14, "event": 15}
_ACTION_TYPES["JablotronZone"] = 16

# Each function of an action type by its id: the label, the sub-names, and the
# sub-function id of each sub-name.
_ACTION_FUNCTIONS: Mapping[
    str, Mapping[int, tuple[str, tuple[str, ...], tuple[int, ...]]]
] = {
    "bin": {
        0: ("BASIC", ("OFF", "ON", "TOGGLE", "REWRITE"), (0, 1, 2, 3)),
        1: ("TIME", ("SET", "TOGGLE", "OFF_IF_ON"), (0, 1, 4)),
    },
    "u8": {1: ("TIME", ("SET", "TOGGLE", "OFF_SET_ON_TIME"), (0, 1, 2))},
    "rgbw": {
        0: ("BASIC", ("SET", "TOGGLE"), (0, 1)),
        1: ("TIME", ("SET", "TOGGLE"), (0, 1)),
    },
    "rol": {
        0: (
            "TIME",
            (
                "START_STOP_START",
                "OPEN_ON_HOLD",
                "CLOSE_ON_HOLD",
                "CLOSE_ABSOLUTELY",
                "OPEN_ABSOLUTELY",
                "CLOSE_STOP",
                "OPEN_STOP",
            ),
            (0, 1, 2, 3, 4, 5, 6),
        ),
    },
    "event": {0: ("SEND", (), ())},
    "JablotronZone": {0: ("ARM", (), ()), 1: ("DISARM", (), ())},
}


def _enums() -> dict[str, dict[str, int]]:
    enums: dict[str, dict[str, int]] = {name: {} for name in ENUM_NAMES}
    enums["special_function"] = {sf.name: sf_id for sf_id, sf in _FUNCTIONS.items()}
    enums["action_id"] = {entry.name: key for key, entry in _ACTION_IDS.items()}
    enums["action_type"] = dict(_ACTION_TYPES)
    enums["sub_function_in_out"] = {"in": INPUT, "out": OUTPUT}
    enums["sub_function_roller"] = {
        "DrivePos": 0,
        "DriveBin": MOVEMENT,
        "SlatPos": SLAT,
        "LockBin": LOCK,
    }
    clock = _FUNCTIONS[CLOCK].sub_functions
    enums["sub_function_time"] = {str(sub.name): key for key, sub in clock.items()}
    return enums


CATALOGUE = decodable(
    Catalogue(
        bundle_sha256="5e" * 32,
        extractor=EXTRACTOR,
        designer_version=None,
        special_functions=_FUNCTIONS,
        broadcast_tables={},
        fixed_broadcasts=broadcast_set(_FUNCTIONS, lambda sf: sf.fixed),
        generic_broadcasts={},
        action_ids=_ACTION_IDS,
        action_fallback=action_fallback(_FUNCTIONS),
        functions={
            f"{_ACTION_TYPES[kind]}_{func}": FunctionEntry(
                _ACTION_TYPES[kind], func, f_no, label.capitalize(), names
            )
            for kind, entries in _ACTION_FUNCTIONS.items()
            for func, (label, names, f_no) in entries.items()
        },
        function_labels={
            kind: {func: label for func, (label, _, _) in entries.items()}
            for kind, entries in _ACTION_FUNCTIONS.items()
        },
        enums=_enums(),
    )
)

# --- the leaves -------------------------------------------------------------


def button(number: int) -> str:
    """The leaf of a panel button, 1 to 9."""
    return leaf_key(0, PANEL, IN_OUT, INPUT, number - 1)


def output(io: int) -> str:
    """The leaf of a relay output, 0 to 7."""
    return leaf_key(0, RELAY, IN_OUT, OUTPUT, io)


def flag(io: int) -> str:
    """The leaf of a relay flag, 0 to 31."""
    return leaf_key(0, RELAY, FLAG, 0, io)


def simple_flag(io: int) -> str:
    """The leaf of a simple flag of the relay, on a relay that has some."""
    return leaf_key(0, RELAY, SIMPLE_FLAG, 0, io)


BUTTON_1, BUTTON_2, BUTTON_3, BUTTON_4 = (button(number) for number in range(1, 5))
BUTTON_9 = button(9)  # the one button outside the first data byte
OUTPUT_0, OUTPUT_1, OUTPUT_2, OUTPUT_3 = (output(io) for io in range(4))
FLAG_4, FLAG_5 = flag(4), flag(5)
CLOCK_DAY_NIGHT = leaf_key(0, SERVER, CLOCK, DAY_NIGHT, 0)
CLOCK_HOUR = leaf_key(0, SERVER, CLOCK, HOUR, 0)
CLOCK_MINUTE = leaf_key(0, SERVER, CLOCK, MINUTE, 0)
SENSOR_VALUE = leaf_key(0, SENSOR, LUX, 0, 0)
MOTION = leaf_key(0, SENSOR, MOTION_BITS, 0, 0)
ROLLER_0, ROLLER_1 = (leaf_key(0, BLIND_USER, ROLLER, 0, io) for io in range(2))
ROLLER_0_MOVEMENT, ROLLER_0_SLAT, ROLLER_0_LOCK = (
    leaf_key(0, BLIND_USER, ROLLER, sub, 0) for sub in (MOVEMENT, SLAT, LOCK)
)
BLIND_FLAG_0 = leaf_key(0, BLIND_USER, FLAG, 0, 0)
# The red, the green, the blue and the white of one strip.
COLOR_0, COLOR_1, COLOR_2, COLOR_3 = (
    leaf_key(0, LIGHTS, RGBW, 0, io) for io in range(4)
)
DIMMER_0, DIMMER_1 = (leaf_key(0, LIGHTS, DIMMER, 0, io) for io in range(2))
ALARM_ZONE_0 = leaf_key(0, ALARM, JABLOTRON, ZONE, 0)
# An on/off leaf on a layout that starts at io 48.
ALARM_INPUT_48 = leaf_key(0, ALARM, JABLOTRON, ZONE_INPUT, 48)

# --- the stored bytes -------------------------------------------------------


def container(*records: ConditionRecord) -> bytes:
    """The conditions field that holds ``records``, without a terminator."""
    return b"".join(encode_record(record) for record in records)


def link_entry(
    mac: int, broadcast_type: int, byte: int, bit: int, *, negated: bool = False
) -> bytes:
    """One entry of a link table: a bit in a broadcast of the user mac ``mac``."""
    address = mac | negated << 31
    return address.to_bytes(4, "little") + bytes([broadcast_type, bit << 4 | byte])


def channel_name(
    kind: int, io: int, name: str, *, location: int = 0, device_type: int = 0
) -> bytes:
    """One record of a descriptions field, for the description type ``kind``."""
    text = name.encode()
    fields = (len(text) + 10, kind, io, location, device_type)
    return b"".join(value.to_bytes(2, "little") for value in fields) + text


def data_row(row_id: int, key: str, **value: object) -> dict[str, object]:
    """A row of the data table whose value is a JSON object."""
    return {"id": row_id, "key": key, "type": 0, "value": _b64(json.dumps(value))}


def _b64(value: bytes | str) -> str:
    raw = value.encode() if isinstance(value, str) else value
    return base64.b64encode(raw).decode("ascii")


# --- the rules --------------------------------------------------------------


def _button_rule(
    number: int, sub_function: int, io: int, *, links: bytes | None = None
) -> ConditionRecord:
    """A relay rule that starts on a button from 1 to 8 and drives one output."""
    bit = 1 << (number - 1)
    return build_record(
        trigger=PANEL,
        broadcast_type=IN_OUT_STATES,
        function=0,
        terms=(TermSpec(0, 2, bit, bit),),
        links=links,
        destination=FIRST_OUTPUT,
        action_function=0,
        action_data=bytes([sub_function, 1 << io]),
    )


_ON, _TOGGLE = 1, 2
# The relay's rules: button 1 toggles output 0, button 2 toggles output 1, and
# button 3 switches output 2 on while flag 4 is on.
RELAY_RULES = (
    _button_rule(1, _TOGGLE, 0),
    _button_rule(2, _TOGGLE, 1),
    _button_rule(3, _ON, 2, links=bytes([0])),
)
RELAY_CONDITIONS = container(*RELAY_RULES)
RELAY_LINKS = link_entry(RELAY, FLAG_STATES, 2, 4)
RELAY_DESCRIPTIONS = channel_name(
    OUTPUT_NAME, 2, "Night light", location=5, device_type=2
)
# The alarm's rule: event 77 arms zone 0.
ALARM_RULE = build_record(
    trigger=None,
    broadcast_type=0,
    function=2,
    terms=(TermSpec(0, 2, 0xFFFF, 77),),
    destination=ALARM_PANEL,
    action_function=0,
    action_data=bytes([11, 1, 0]),
)

# --- the snapshot -----------------------------------------------------------

_CREATED = 1767225600000
# The names of the relay's first two rules, and one rule group.
DATA_ROWS: tuple[Mapping[str, object], ...] = (
    data_row(
        1,
        description_key(RELAY_RULES[0], LinkTable(RELAY_LINKS)),
        created=_CREATED,
        description="Porch by button",
    ),
    data_row(
        2,
        description_key(RELAY_RULES[1], LinkTable(RELAY_LINKS)),
        created=_CREATED,
        description="Hallway by button",
    ),
    data_row(3, "conditionGroup_7", description="Ground floor"),
)
OBJECTS = (
    SnapshotObject(64, "Porch light", "przekaznik", OUTPUT_0),
    SnapshotObject(65, "Hallway light", "przekaznik", OUTPUT_1),
)


def _device(
    factory: int,
    name: str,
    typ: int,
    pcb: int,
    soft: int,
    supported: Sequence[tuple[int, int]],
    *,
    user: int | None = None,
    actions: Sequence[int] = (),
    conditions: bytes = b"",
    links: bytes = b"",
    descriptions: bytes = b"",
    params: bytes = bytes(32),
) -> dict[str, Any]:
    """A protocol 23 device entry with ``(function, count)`` pairs and action
    ids."""
    return {
        "macProd": factory,
        "macUser": factory if user is None else user,
        "typ": typ,
        "pcb": pcb,
        "soft": soft,
        "protocol": 23,
        "name": _b64(name),
        "conditions": _b64(conditions),
        "linkedConditions": _b64(links),
        "descriptions": _b64(descriptions),
        "params": _b64(params),
        "supportedFunctions": _b64(bytes(byte for pair in supported for byte in pair)),
        "actionTab": _b64(bytes(actions)),
        "conditionsMemSize": 4096,
    }


def snapshot(
    *,
    relay_conditions: bytes = RELAY_CONDITIONS,
    relay_links: bytes = RELAY_LINKS,
    relay_descriptions: bytes = RELAY_DESCRIPTIONS,
    relay_params: bytes = bytes(32),
    integrations: Sequence[Mapping[str, object]] = (),
    scenes: Sequence[Mapping[str, object]] = (),
    data: Sequence[Mapping[str, object]] = DATA_ROWS,
    objects: Sequence[SnapshotObject] = OBJECTS,
) -> LogicSnapshot:
    """The installation, with the given relay fields and table rows.

    Every row is a new dict on each call, so a test can change a device entry
    in place.
    """
    buttons = (channel_name(INPUT_NAME, io, f"Button {io + 1}") for io in range(9))
    devices = [
        _device(
            RELAY,
            "Hallway relay",
            4,
            8,
            11703,
            ((OUT_BIN, 8),),
            actions=(1,),
            conditions=relay_conditions,
            links=relay_links,
            descriptions=relay_descriptions,
            params=relay_params,
        ),
        _device(
            PANEL,
            "Hallway panel",
            11,
            12,
            10612,
            ((IN_BIN, 9),),
            descriptions=b"".join(buttons),
        ),
        _device(SERVER, "Server", 10, 7, 11200, ((CLOCK, 1),)),
        _device(SENSOR, "Porch sensor", 43, 1, 10801, ((LUX, 1), (MOTION_BITS, 1))),
        _device(
            ALARM, "Alarm gateway", 25, 7, 1108, (), conditions=container(ALARM_RULE)
        ),
        _device(
            BLIND,
            "Bedroom blinds",
            4,
            9,
            10417,
            ((ROLLER, 2),),
            user=BLIND_USER,
            actions=(2,),
        ),
        _device(LIGHTS, "Lounge lights", 12, 10, 10600, ((DIMMER, 2),), actions=(5,)),
    ]
    return LogicSnapshot(
        captured_at=datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        library="test",
        server_version="4.1.2",
        bundle=BundleRef("index-kit.js", CATALOGUE.bundle_sha256),
        device_list={"devices": devices},
        data={"List": [dict(row) for row in data]},
        flag_conditions={"List": [dict(row) for row in integrations]},
        scenes={"List": [dict(row) for row in scenes]},
        objects=tuple(objects),
    )
