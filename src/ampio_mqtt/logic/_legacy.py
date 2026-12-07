"""How Designer completes a module's function lists in code before it builds
the module's maps.

A module reports its supported functions, broadcast tables and action ids.
For a module below protocol 24, Designer adds to these lists by the module's
``typ``, ``pcb`` and ``soft``. Every protocol then gets the virtual in/out
entry and the expansion walk: a DALI or Modbus entry appends functions, and an
entry of another expanded function gets its sub-function counts. The additions
for protocol below 24 are a data table of steps, and :func:`run_steps`
interprets it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from ._catalogue import SUB_FUNCTION_ENUM_NAMES, Catalogue, CatalogueError

type Member = tuple[str, str]  # (catalogue enum name, member name)


@dataclass(frozen=True, slots=True)
class SupportedFunction:
    """One entry of a module's supported-function list."""

    sf_id: int
    count: int
    # (sub-function id, count) pairs, set only where Designer's code sets them
    sub_counts: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class Device:
    """The device facts the steps test."""

    protocol: int
    typ: int
    pcb: int
    soft: int


@dataclass(slots=True)
class FunctionLists:
    """A module's three lists while the steps run."""

    supported: list[SupportedFunction]
    tables: list[int]  # broadcast-table ids
    actions: list[int]  # action ids


@dataclass(frozen=True, slots=True)
class Names:
    """Member values by name, from a catalogue that holds every name asked for."""

    special_function: Mapping[str, int]
    broadcast_table: Mapping[str, int]
    action_id: Mapping[str, int]
    # each sub-function enum by its catalogue name
    sub_functions: Mapping[str, Mapping[str, int]]

    def sub_function(self, member: Member) -> int:
        """The value of a sub-function enum member."""
        enum, name = member
        return self.sub_functions[enum][name]


def check_names(catalogue: Catalogue, members: Iterable[Member]) -> Names:
    """Return the enum mappings, or raise when the catalogue lacks a member."""
    missing = sorted(
        {(enum, name) for enum, name in members if name not in catalogue.enums[enum]}
    )
    if missing:
        listed = ", ".join(f"{enum}.{name}" for enum, name in missing)
        raise CatalogueError(f"the catalogue lacks the members {listed}")
    return Names(
        catalogue.enums["special_function"],
        catalogue.enums["broadcast_table"],
        catalogue.enums["action_id"],
        {name: catalogue.enums[name] for name in SUB_FUNCTION_ENUM_NAMES},
    )


def js_remainder(value: int, divisor: int) -> int:
    """The remainder as JavaScript computes it, so its sign follows ``value``."""
    result = abs(value) % divisor
    return -result if value < 0 else result


@dataclass(frozen=True, slots=True)
class Pcb:
    """Holds when the board revision compares to ``value`` by ``op``."""

    op: Literal["==", "<=", "<"]
    value: int

    def holds(self, device: Device) -> bool:
        if self.op == "==":
            return device.pcb == self.value
        if self.op == "<=":
            return device.pcb <= self.value
        return device.pcb < self.value


@dataclass(frozen=True, slots=True)
class PcbIn:
    """Holds when the board revision is one of ``values``."""

    values: tuple[int, ...]

    def holds(self, device: Device) -> bool:
        return device.pcb in self.values


@dataclass(frozen=True, slots=True)
class SoftMod100:
    """Holds when the software version, remainder 100, equals ``value``."""

    value: int

    def holds(self, device: Device) -> bool:
        return js_remainder(device.soft, 100) == self.value


@dataclass(frozen=True, slots=True)
class Protocol:
    """Holds when the protocol equals ``value``."""

    value: int

    def holds(self, device: Device) -> bool:
        return device.protocol == self.value


type Condition = Pcb | PcbIn | SoftMod100 | Protocol


@dataclass(frozen=True, slots=True)
class Add:
    """Append the function with ``count`` when no entry has its id."""

    sf: str
    count: int

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        if all(entry.sf_id != sf_id for entry in lists.supported):
            lists.supported.append(SupportedFunction(sf_id, self.count))

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class Remove:
    """Delete the first entry that has the function's id."""

    sf: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        for index, entry in enumerate(lists.supported):
            if entry.sf_id == sf_id:
                del lists.supported[index]
                return

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class Rekey:
    """Give the first entry with the function's id the id of ``new``."""

    sf: str
    new: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        for index, entry in enumerate(lists.supported):
            if entry.sf_id == sf_id:
                lists.supported[index] = replace(
                    entry, sf_id=names.special_function[self.new]
                )
                return

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)
        yield ("special_function", self.new)


@dataclass(frozen=True, slots=True)
class Append:
    """Append the function with its count and sub-counts, whatever the list holds."""

    sf: str
    count: int
    subs: tuple[tuple[int, int], ...] = ()

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.supported.append(
            SupportedFunction(names.special_function[self.sf], self.count, self.subs)
        )

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class BrTab:
    """Append the broadcast-table id, whatever the list holds."""

    table: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.tables.append(names.broadcast_table[self.table])

    def members(self) -> Iterator[Member]:
        yield ("broadcast_table", self.table)


@dataclass(frozen=True, slots=True)
class ActionTab:
    """Append the action id, whatever the list holds."""

    action: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.actions.append(names.action_id[self.action])

    def members(self) -> Iterator[Member]:
        yield ("action_id", self.action)


@dataclass(frozen=True, slots=True)
class When:
    """Run ``then`` when the condition holds, and ``otherwise`` when it does not."""

    condition: Condition
    then: tuple[Step, ...]
    otherwise: tuple[Step, ...] = ()

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        branch = self.then if self.condition.holds(device) else self.otherwise
        run_steps(branch, device, lists, names)

    def members(self) -> Iterator[Member]:
        yield from step_members(self.then)
        yield from step_members(self.otherwise)


type Step = Add | Remove | Rekey | Append | BrTab | ActionTab | When


def run_steps(
    steps: Iterable[Step], device: Device, lists: FunctionLists, names: Names
) -> None:
    """Apply each step in order."""
    for step in steps:
        step.apply(device, lists, names)


def step_members(steps: Iterable[Step]) -> Iterator[Member]:
    """Yield the catalogue members each step names."""
    for step in steps:
        yield from step.members()


# Steps every module below protocol 24 runs, before the steps of its typ.
PREAMBLE: tuple[Step, ...] = (
    Add("IO_TYPE_FLAG_BIN", 32),
    When(Protocol(23), (Add("IO_TYPE_DIAG", 1),)),
)

# Steps by typ for a module below protocol 24, run after the preamble.
CASES: Mapping[int, tuple[Step, ...]] = {
    3: (
        Remove("IO_TYPE_OUT_BIN"),
        Add("IO_TYPE_ROLLER", 4),
        BrTab("ROLLER_ANALOG"),
        ActionTab("MROL_00"),
    ),
    4: (When(Pcb("<=", 7), (ActionTab("OUT_BIN_00"),)),),
    5: (
        When(
            Pcb("==", 2),
            (
                Add("MDIM_CNT", 8),
                Add("IO_TYPE_OUT_BIN", 8),
                ActionTab("MDIM_00"),
            ),
        ),
    ),
    6: (
        When(
            PcbIn((1, 3, 5)),
            (
                Add("MAMP_AMP", 1),
                Add("MAMP_TUNER", 1),
                Add("GENERIC_BR_LCD", 1),
                ActionTab("OUT_BIN_00"),
                ActionTab("MAMP_AMP_60"),
                ActionTab("MAMP_TUNER_70"),
            ),
        ),
    ),
    8: (
        When(
            Pcb("<=", 3),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 4),
                Add("IO_TYPE_STATUSLIGHT_RGB", 4),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_S_60"),
                ActionTab("BACKLIGHT_P_OLD_50"),
            ),
            (
                When(
                    Pcb("==", 4),
                    (
                        Add("LIGHT_PERCENT_NO_LCD", 1),
                        Add("MULTITOUCH", 1),
                    ),
                ),
            ),
        ),
    ),
    9: (
        When(
            Pcb("<=", 4),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 18),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_S_60"),
            ),
            (
                When(
                    Pcb("==", 5),
                    (
                        Add("LIGHT_PERCENT_NO_LCD", 1),
                        Add("MULTITOUCH", 1),
                    ),
                ),
            ),
        ),
    ),
    10: (
        When(
            Pcb("==", 6),
            (
                ActionTab("LORA_10"),
                Add("IO_TYPE_SEND_TIME", 1),
            ),
        ),
    ),
    11: (
        When(
            Pcb("<=", 11),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 9),
                Add("IO_TYPE_STATUSLIGHT_RGB", 9),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_P_OLD_50"),
                ActionTab("BACKLIGHT_S_60"),
            ),
            (
                When(
                    Pcb("==", 12),
                    (
                        Add("LIGHT_PERCENT_NO_LCD", 1),
                        Add("MULTITOUCH", 1),
                    ),
                ),
            ),
        ),
    ),
    12: (
        Add("IO_TYPE_RGBW", 4),
        When(PcbIn((10, 11, 14)), (ActionTab("RGBW_00"),)),
    ),
    14: (Add("OC_U8_CNT", 8),),
    15: (
        Add("LED_U8_CNT", 8),
        Add("IO_TYPE_OUT_BIN", 8),
        ActionTab("LED_U8_00"),
    ),
    17: (
        When(
            Pcb("<", 8),
            (
                Add("IO_TYPE_MLED", 16),
                BrTab("MLED_ANALOG_0C"),
                ActionTab("MLED_00"),
            ),
        ),
    ),
    18: (
        Add("MDIM_CNT", 1),
        ActionTab("MDIM_00"),
    ),
    19: (
        Add("IO_TYPE_MRT", 1),
        Add("IO_TYPE_SEND_TIME", 1),
    ),
    20: (
        Add("IO_TYPE_MRT", 4),
        Add("IO_TYPE_SEND_TIME", 1),
    ),
    21: (
        Add("IO_TYPE_MRT", 8),
        Add("IO_TYPE_SEND_TIME", 1),
    ),
    22: (
        Add("IO_TYPE_MRT", 16),
        Add("IO_TYPE_SEND_TIME", 1),
    ),
    23: (
        Add("IO_TYPE_MRT", 32),
        Add("IO_TYPE_SEND_TIME", 1),
    ),
    25: (
        When(
            PcbIn((2, 4, 6)),
            (
                When(
                    SoftMod100(1),
                    (
                        Add("SATEL_TYPE", 1),
                        ActionTab("SATEL_70"),
                    ),
                    (
                        When(
                            SoftMod100(3),
                            (
                                Add("RS232_INT_SYS", 1),
                                ActionTab("RS232_INT_SYS_70"),
                            ),
                        ),
                    ),
                ),
            ),
        ),
        When(
            PcbIn((3, 5, 7)),
            (
                When(
                    SoftMod100(7),
                    (
                        Add("MODBUS1_TYPE", 1),
                        ActionTab("MODBUS_70"),
                    ),
                ),
                When(
                    SoftMod100(8),
                    (
                        Add("JABLOTRON", 1),
                        ActionTab("JABLOTRON_70"),
                    ),
                ),
            ),
        ),
    ),
    26: (
        When(
            Pcb("<", 15),
            (
                Add("IO_TYPE_OUT_BIN", 4),
                Add("OC_U8_CNT", 4),
            ),
        ),
    ),
    27: (
        When(
            Pcb("==", 3),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 15),
                Add("IO_TYPE_STATUSLIGHT_RGB", 15),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_S_60"),
            ),
        ),
    ),
    29: (When(Pcb("==", 2), (Add("IN_0_10V_PLUS_10K_CNT", 8),)),),
    30: (
        Add("IO_TYPE_IR", 1),
        ActionTab("IR_70"),
    ),
    31: (
        Add("IO_TYPE_ROLLER", 1),
        Add("TYPE_CHANGE", 1),
        BrTab("ROLLER_ANALOG"),
        BrTab("LAMEL_ANALOG"),
        ActionTab("MROL_00"),
    ),
    32: (
        When(
            Pcb("<=", 6),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 6),
                Add("IO_TYPE_STATUSLIGHT_RGB", 6),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_S_60"),
            ),
        ),
    ),
    33: (
        When(
            Pcb("<=", 4),
            (
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 2),
                Add("IO_TYPE_STATUSLIGHT_RGB", 2),
                ActionTab("OUT_BIN_00"),
                ActionTab("BACKLIGHT_P_OLD_50"),
                ActionTab("BACKLIGHT_S_60"),
            ),
            (
                When(
                    Pcb("==", 5),
                    (
                        Add("LIGHT_PERCENT_NO_LCD", 1),
                        Add("MULTITOUCH", 1),
                    ),
                ),
            ),
        ),
    ),
    36: (Add("GEST_BR", 1),),
    37: (
        Add("ZWAVE_TYPE", 1),
        ActionTab("ZWAVE_70"),
    ),
    38: (
        Add("MRDN_VOLTAGE", 7),
        Add("MRDN_BINARY", 9),
    ),
    39: (
        ActionTab("OUT_0_10V_00"),
        Add("CURVE_CNT", 4),
        When(
            Pcb("==", 2),
            (
                Remove("IO_TYPE_IN_ANALOG_U8"),
                Remove("IN_0_10V_CNT"),
                Add("IN_0_10V_PLUS_10K_CNT", 4),
            ),
        ),
    ),
    40: (ActionTab("OUT_BIN_00"),),
    41: (
        Remove("IO_TYPE_OUT_BIN"),
        Add("OC_BIN_CNT", 32),
    ),
    44: (
        When(
            PcbIn((1, 2)),
            (
                Add("TEMPERATURE_INTERNAL_CNT", 1),
                Add("HUMIDITY_PRESSURE", 3),
                Remove("IO_TYPE_FLAG_BIN"),
            ),
            (
                When(
                    PcbIn((3, 5)),
                    (
                        Add("TEMPERATURE_INTERNAL_CNT", 3),
                        Add("HUMIDITY_PRESSURE_MIC", 3),
                        Add("LUX_IAQ_PRESSURE", 3),
                        Add("CO2", 1),
                        Add("IO_TYPE_IR", 1),
                        ActionTab("IR_70"),
                    ),
                    (
                        When(
                            Pcb("==", 4),
                            (
                                Add("TEMPERATURE_INTERNAL_CNT", 1),
                                Add("HUMIDITY_PRESSURE", 3),
                            ),
                        ),
                    ),
                ),
            ),
        ),
    ),
    49: (Append("RF_REMOTE_BR", 0, ((1, 4), (2, 4), (3, 1))),),
    51: (
        When(
            PcbIn((6, 7)),
            (
                Remove("IO_TYPE_IN_BIN"),
                Remove("IO_TYPE_OUT_BIN"),
                Remove("IO_LCD_SC_NO_IN_MASK"),
                Remove("IO_TYPE_IN_BIN_EXT"),
                Remove("IO_TYPE_OUT_BIN_EXT"),
                Remove("IO_TYPE_SCREN_CNT"),
                Remove("IO_TYPE_BUZZER"),
                Append("IO_LCD_SC_MASK_IN_MASK", 1, ((1, 10), (2, 6))),
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 6),
            ),
            (
                When(
                    Pcb("==", 8),
                    (
                        Add("IO_TYPE_KEY_LOCK", 1),
                        Add("MULTITOUCH", 1),
                        Add("IO_TYPE_BACKLIGHT_RGBW", 6),
                        Add("IO_TYPE_STATUSLIGHT_RGB", 6),
                        Add("LIGHT_PERCENT", 1),
                        Add("TEXT_STATIC", 1),
                        Add("LCD_SET_SC_NO", 1),
                        Add("LCD_SET_MULTIZONE", 1),
                        Add("LIGHT_PERCENT", 1),
                        Rekey("IO_TYPE_IN_BIN_EXT", "ICON_BIN_IN_CNT"),
                    ),
                ),
            ),
        ),
    ),
    54: (Add("TEMPERATURE_CNT", 3),),
    56: (
        Add("MP3", 1),
        ActionTab("MP3_50"),
    ),
    61: (Add("IO_TYPE_SEND_TIME", 1),),
    64: (
        When(
            Pcb("==", 7),
            (
                Remove("IO_TYPE_IN_BIN"),
                Remove("IO_TYPE_OUT_BIN"),
                Remove("IO_LCD_SC_NO_IN_MASK"),
                Remove("IO_TYPE_IN_BIN_EXT"),
                Remove("IO_TYPE_OUT_BIN_EXT"),
                Remove("IO_TYPE_SCREN_CNT"),
                Remove("IO_TYPE_BUZZER"),
                Append("IO_LCD_SC_MASK_IN_MASK", 1, ((1, 2), (2, 6))),
                Add("BUZZER_OLD", 1),
                Add("BACKLIGHT_RGB_OLD", 6),
            ),
        ),
    ),
    66: (Add("MALARM", 1),),
    67: (
        Add("IO_TYPE_LORA", 1),
        ActionTab("LORA_10"),
    ),
    68: (
        When(
            Pcb("==", 1),
            (
                Add("IO_TYPE_KEY_LOCK", 1),
                Add("IO_TYPE_BACKLIGHT_RGBW", 18),
                Add("IO_TYPE_STATUSLIGHT_RGB", 18),
                Add("IO_TYPE_LCD_LIC_MASK", 63),
                Add("TEXT_STATIC", 1),
                Add("ICON_BIN_IN_CNT", 48),
                Add("LCD_SET_SC_NO", 1),
                Add("LCD_SET_MULTIZONE", 1),
                Add("LIGHT_PERCENT", 1),
                Add("CON_KEY_PIN_TYPE", 1),
                Add("MULTITOUCH", 1),
            ),
        ),
    ),
    69: (
        Add("IO_TYPE_OUT_BIN", 2),
        ActionTab("MDIM_00"),
    ),
    70: (Add("LIGHT", 1),),
    73: (
        Remove("IO_TYPE_OUT_BIN"),
        Remove("IO_TYPE_IN_BIN"),
        Add("IO_TYPE_BUZZER", 1),
        Add("IO_TYPE_BACKLIGHT_RGBW", 18),
        Add("IO_TYPE_STATUSLIGHT_RGB", 18),
        Add("CON_KEY_PIN_TYPE", 1),
        Add("CON_KEY_CARD_TYPE", 1),
        Add("MULTITOUCH", 1),
        ActionTab("BACKLIGHT_P_50"),
        ActionTab("BACKLIGHT_S_60"),
        ActionTab("BUZZER_70"),
        Append("R14_BIN_IN_OUT", 0, ((1, 18), (2, 2))),
        ActionTab("R14_OUT_BIN_101"),
    ),
}

# Steps by typ that run after the in/out entry and the expansions, below
# protocol 24.
RENAMES: Mapping[int, tuple[Step, ...]] = {
    5: (Rekey("IO_VIRTUAL_IN_OUT_BIN", "IN_OUT_BIN_STATE"),),
    15: (Rekey("IO_VIRTUAL_IN_OUT_BIN", "IN_OUT_BIN_STATE"),),
    17: (Rekey("IO_VIRTUAL_IN_OUT_BIN", "IN_OUT_BIN_STATE"),),
    38: (Remove("IO_VIRTUAL_IN_OUT_BIN"),),
    69: (Rekey("IO_VIRTUAL_IN_OUT_BIN", "IN_OUT_BIN_STATE"),),
}


def legacy_steps(typ: int) -> tuple[Step, ...]:
    """The steps a module below protocol 24 runs before its in/out entry."""
    return (*PREAMBLE, *CASES.get(typ, ()))


def legacy_members() -> Iterator[Member]:
    """Every member name of the preamble, the cases and the renames."""
    yield from step_members(PREAMBLE)
    for steps in (*CASES.values(), *RENAMES.values()):
        yield from step_members(steps)


# Every module below protocol 24 gets one event entry before its steps run.
EVENT = Append("IO_TYPE_EVENT", 1)
# The last counts of these two functions size the virtual in/out entry.
IN_BIN = "IO_TYPE_IN_BIN"
OUT_BIN = "IO_TYPE_OUT_BIN"
VIRTUAL_IN_OUT = "IO_VIRTUAL_IN_OUT_BIN"
# The sub-functions of the virtual in/out entry.
INPUTS: Member = ("sub_function_in_out", "in")
OUTPUTS: Member = ("sub_function_in_out", "out")
# A DALI entry appends these functions, and four more when its count is 2.
DALI = "IO_TYPE_DALI"
DALI_FUNCTIONS: tuple[tuple[str, int], ...] = (
    ("DALI_DEVICE_CNT", 64),
    ("DALI_BROADCAST_CNT", 1),
    ("DALI_GROUP_CNT", 16),
    ("DALI_DEVICE_BIN", 64),
)
DALI_COUNT_TWO_FUNCTIONS: tuple[tuple[str, int], ...] = (
    ("DALI_GROUP_BIN_CNT", 16),
    ("DALI_MOTION_CNT", 64),
    ("DALI_PRESENCE_CNT", 64),
    ("DALI_LUX_CNT", 64),
)
# A Modbus entry appends these functions.
MODBUS = "MODBUS1_TYPE"
MODBUS_FUNCTIONS: tuple[tuple[str, int], ...] = (
    ("MODBUS1_QUERY_TAB", 1),
    ("MODBUS1_CMD_TAB", 1),
    ("MODBUS1_ORDERS", 1),
    ("MODBUS1_REG", 1),
    ("GENERIC_BR_TEMPERATURE", 6),
    ("GENERIC_BR_U8", 18),
    ("GENERIC_BR_AU16", 9),
    ("GENERIC_BR_I32", 32),
)


# A sub-function by its enum member, where Designer names one, or by number.
type SubId = int | Member
# A sub-function count: a number, the entry's own count, or the count of the
# last LED or screen entry in the list (0 without one).
type SubCount = int | Literal["count", "leds", "screens"]

# The functions whose entry the walk gives sub-function counts, and the
# (sub-function, count) pairs it sets. They replace any pairs the entry had.
SUB_COUNTS: Mapping[str, tuple[tuple[SubId, SubCount], ...]] = {
    "IO_TYPE_MRT": (
        *((sub, "count") for sub in range(1, 8)),
        (("sub_function_thermostat", "LcdLeaf"), "count"),
        (("sub_function_thermostat", "LcdMultizone"), "count"),
    ),
    "IO_TYPE_SEND_TIME": (
        *((sub, "count") for sub in range(1, 8)),
        (("sub_function_time", "HourLcd"), "count"),
        (("sub_function_time", "DateLcd"), "count"),
    ),
    "IO_TYPE_LCD_TYPE": ((("sub_function_lcd_type", "Multizone"), 1),),
    "IO_LCD_SC_NO_IN_MASK": (
        (1, "screens"),
        (2, "leds"),
        (3, "leds"),
        (4, 1),
        (5, 1),
        (6, "leds"),
    ),
    "ICON_CNT": ((1, "count"),),
    "IO_TYPE_DIAG": ((1, 1), (2, 1)),
    "IO_TYPE_ROLLER": ((1, "count"), (2, "count"), (3, "count")),
    "SATEL_TYPE": (
        (("sub_function_satel", "Input"), 256),
        (("sub_function_satel", "Output"), 256),
        (("sub_function_satel", "Armed"), 32),
        (("sub_function_satel", "Alarmed"), 32),
        (("sub_function_satel", "EntryTime"), 32),
        (("sub_function_satel", "ExitTimeAbove10s"), 32),
        (("sub_function_satel", "ExitTimeBelove10s"), 32),
        (("sub_function_satel", "Zone"), 32),
        (("sub_function_satel", "PinFunc"), 1),
    ),
    "JABLOTRON": ((1, 128), (2, 128), (3, 16), (4, 16), (5, 1), (6, 16), (7, 128)),
    "MALARM": (
        (("sub_function_alarm", "Input"), 128),
        (("sub_function_alarm", "Output"), 8),
        (("sub_function_alarm", "Armed"), 32),
        (("sub_function_alarm", "Alarmed"), 32),
        (("sub_function_alarm", "EntryTime"), 32),
        (("sub_function_alarm", "ExitTimeAbove10s"), 32),
        (("sub_function_alarm", "ExitTimeBelove10s"), 32),
        (("sub_function_alarm", "Zone"), 32),
        (("sub_function_alarm", "PinFunc"), 1),
    ),
    "MAMP_AMP": (
        (("sub_function_amplifier", "MAMP_AMP_SRC"), 1),
        (("sub_function_amplifier", "MAMP_AMP_VOL"), 1),
        (("sub_function_amplifier", "MAMP_AMP_BASS"), 1),
        (("sub_function_amplifier", "MAMP_AMP_MID"), 1),
        (("sub_function_amplifier", "MAMP_AMP_TREBLE"), 1),
        (("sub_function_amplifier", "MAMP_AMP_TEMPERATURE"), 1),
    ),
    "MAMP_TUNER": (
        (("sub_function_tuner", "RDS0_5"), 1),
        (("sub_function_tuner", "RDS6_7"), 1),
        (("sub_function_tuner", "MAMP_TUNER_FREQ"), 1),
        (("sub_function_tuner", "MAMP_TUNER_PROG_NUM"), 1),
        (("sub_function_tuner", "MAMP_TUNER_RSSI"), 1),
        (("sub_function_tuner", "MAMP_TUNER_STEREO"), 1),
    ),
    "LED_WW_CNT": ((1, "count"), (2, "count")),
}
# The last counts of these two functions size the screen-mask entry.
LEDS = "LED_S_CNT"
SCREENS = "IO_TYPE_SCREN_CNT"


def module_members() -> Iterator[Member]:
    """Every member name that completing a module's lists can use."""
    yield from legacy_members()
    yield from EVENT.members()
    singles = (IN_BIN, OUT_BIN, VIRTUAL_IN_OUT, DALI, MODBUS, LEDS, SCREENS)
    expanded = (*DALI_FUNCTIONS, *DALI_COUNT_TWO_FUNCTIONS, *MODBUS_FUNCTIONS)
    for name in (*singles, *(name for name, _ in expanded), *SUB_COUNTS):
        yield ("special_function", name)
    yield INPUTS
    yield OUTPUTS
    for pairs in SUB_COUNTS.values():
        yield from (sub for sub, _ in pairs if not isinstance(sub, int))


def check_module_names(catalogue: Catalogue) -> Names:
    """The catalogue's member values, once it holds every name in
    :func:`module_members`. Raises :class:`CatalogueError` otherwise."""
    return check_names(catalogue, module_members())


def complete_lists(
    device: Device,
    supported: Sequence[SupportedFunction],
    tables: Sequence[int],
    actions: Sequence[int],
    names: Names,
) -> FunctionLists:
    """The lists Designer builds a module's maps from.

    Below protocol 24 the event entry and the typ's steps run first. Every
    protocol then gets the in/out entry and the expansions. Below protocol 24
    the typ's renames run last.
    """
    lists = FunctionLists(list(supported), list(tables), list(actions))
    if device.protocol < 24:
        run_steps((EVENT, *legacy_steps(device.typ)), device, lists, names)
    _add_in_out(lists.supported, names)
    _expand(lists.supported, names)
    if device.protocol < 24:
        run_steps(RENAMES.get(device.typ, ()), device, lists, names)
    return lists


def _add_in_out(supported: list[SupportedFunction], names: Names) -> None:
    """Append the virtual in/out entry when the last input or output count is set."""
    inputs = outputs = 0
    for entry in supported:
        if entry.sf_id == names.special_function[IN_BIN]:
            inputs = entry.count
        if entry.sf_id == names.special_function[OUT_BIN]:
            outputs = entry.count
    if inputs > 0 or outputs > 0:
        pairs = (
            (names.sub_function(INPUTS), inputs),
            (names.sub_function(OUTPUTS), outputs),
        )
        supported.append(
            SupportedFunction(names.special_function[VIRTUAL_IN_OUT], 0, pairs)
        )


def _expand(supported: list[SupportedFunction], names: Names) -> None:
    """Expand each entry in list order, as Designer's walk does.

    A DALI or Modbus entry appends functions, and the walk visits them too.
    An entry of a function in :data:`SUB_COUNTS` gets its sub-function counts.
    """
    sub_counts = {
        names.special_function[name]: pairs for name, pairs in SUB_COUNTS.items()
    }
    index = 0
    while index < len(supported):
        entry = supported[index]
        added: tuple[tuple[str, int], ...] = ()
        if entry.sf_id == names.special_function[DALI]:
            added = DALI_FUNCTIONS
            if entry.count == 2:
                added += DALI_COUNT_TWO_FUNCTIONS
        elif entry.sf_id == names.special_function[MODBUS]:
            added = MODBUS_FUNCTIONS
        elif entry.sf_id in sub_counts:
            pairs = tuple(
                (
                    sub if isinstance(sub, int) else names.sub_function(sub),
                    _sub_count(count, entry, supported, names),
                )
                for sub, count in sub_counts[entry.sf_id]
            )
            supported[index] = replace(entry, sub_counts=pairs)
        supported.extend(
            SupportedFunction(names.special_function[name], count)
            for name, count in added
        )
        index += 1


def _sub_count(
    count: SubCount,
    entry: SupportedFunction,
    supported: Sequence[SupportedFunction],
    names: Names,
) -> int:
    """The number a sub-function count names, for one entry of the list."""
    if isinstance(count, int):
        return count
    if count == "count":
        return entry.count
    sf_id = names.special_function[LEDS if count == "leds" else SCREENS]
    last = 0
    for other in supported:
        if other.sf_id == sf_id:
            last = other.count
    return last
