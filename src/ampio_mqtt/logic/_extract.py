"""Designer's function catalogue, extracted from the M-SERV web bundle.

The extraction reads the bundle as text through the literal reader and never
executes it. Each part of the catalogue is found by an anchor, so a bundle
whose shape has changed fails with a message that names the part and the
anchor.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, field
from typing import Any

from ._catalogue import (
    EXTRACTOR,
    JSON_TYPES,
    SUB_FUNCTION_ENUM_NAMES,
    ActionFallback,
    ActionId,
    BroadcastLayout,
    Catalogue,
    CatalogueError,
    FunctionEntry,
    SpecialFunction,
    SubFunction,
    TableLayout,
    is_kind,
)
from ._jsread import BundleText, EnumRef, ReaderError

_SHOWN = 40  # characters of a quoted bundle value that a message keeps

_VERSION = re.compile(
    r'const ([A-Za-z_$][\w$]*)="(\d+\.\d+\.\d+)",[A-Za-z_$][\w$]*=\{version:\1\}',
    re.ASCII,
)

_KINDS: Mapping[type, str] = {**JSON_TYPES, EnumRef: "an enum member"}


@dataclass(frozen=True, slots=True)
class _Section:
    """A part of the bundle, as messages name it, and the anchor that finds it."""

    words: str
    # An enum member, literal text, a regular expression, or a description of
    # the shape.
    anchor: str
    regex: bool = False

    def error(self, reason: str) -> CatalogueError:
        return CatalogueError(f"{self.words} (anchor {self.anchor!r}): {reason}")


_SPECIAL_FUNCTION_ENUM = _Section("the special-function enum", "IO_TYPE_NONE")
_ACTION_ID_ENUM = _Section("the action-id enum", "OUT_BIN_00")
_ACTION_TYPE_ENUM = _Section("the action-type enum", "U8EnumP25")
_BROADCAST_TABLE_ENUM = _Section("the broadcast-table enum", "ROLLER_BLOCK_6A")

_SPECIAL_FUNCTIONS = _Section("the special-function table", 'name:"IO_TYPE_NAME"')
# A regular-expression anchor can match only from the first digit of a run, so
# the search stays linear on a long run of digits.
_BROADCAST_TABLES = _Section(
    "the broadcast-table map", r"(?<!\d)\d+:\{broadcasts:\{\d+:\{sfId:", regex=True
)
_ACTION_IDS = _Section(
    "the action-id map", r"(?<!\d)\d+:\{action:\{\d+:\{sfId:", regex=True
)
_FUNCTIONS = _Section("the function table", '"0_version":{uuid:"0_version"')
_FUNCTION_LABELS = _Section(
    "the function-label switch", "switch(...){case <action type>.<member>:<name>="
)

# One case of the label switch ends with a break, and the cases end at the
# default branch.
_LABEL_BREAK = ";break;"
_LABEL_END = "default:"

# The members that find each sub-function enum: every enum that has all of
# them, or exactly them for an exact anchor. Every enum found must hold the
# same members and values, so two names with one anchor, as the alarm and the
# Satel names have, read the same members. The screen-mask anchor is exact,
# so an enum that holds Screen, BinInput and more is never read as the
# screen-mask enum.
_SUB_FUNCTION_ANCHORS: Mapping[str, tuple[str, ...]] = {
    "sub_function_in_out": ("in", "out"),
    "sub_function_lcd_type": ("LcdType", "Multizone"),
    "sub_function_thermostat": ("SetTemp", "LcdMultizone"),
    "sub_function_time": ("Year", "DateLcd"),
    "sub_function_alarm": ("Input", "PinFunc"),
    "sub_function_satel": ("Input", "PinFunc"),
    "sub_function_amplifier": ("MAMP_AMP_SRC", "MAMP_AMP_TEMPERATURE"),
    "sub_function_tuner": ("RDS0_5", "MAMP_TUNER_STEREO"),
    "sub_function_roller": ("DrivePos", "LockBin"),
    "sub_function_screen": ("BinInput", "KeyLock"),
    "sub_function_screen_mask": ("Screen", "BinInput"),
    "sub_function_remote": ("Short", "RemoteNum"),
    "sub_function_warm_white": ("WwPower", "WwColdness"),
}
_EXACT_ANCHORS = frozenset({"sub_function_screen_mask"})


def extract_catalogue(bundle: bytes) -> Catalogue:
    """Read Designer's function catalogue from the bytes of its web bundle.

    Raises :class:`CatalogueError` when the bundle is not UTF-8 text, or when
    a part of the catalogue is missing, occurs more than once, has a shape the
    extraction does not read, or reads a name the bundle writes to. The
    message names the part and the anchor that finds it.
    """
    try:
        text = bundle.decode("utf-8")
    except UnicodeDecodeError as err:
        raise CatalogueError("the bundle is not UTF-8 text") from err
    try:
        source = BundleText(text)
    except ReaderError as err:
        raise CatalogueError(f"the bundle's enums are not readable: {err}") from err
    extraction = _Extraction(source, text)
    special_functions, in_table = extraction.special_functions()
    broadcast_tables, in_map = extraction.broadcast_tables()
    data_types = in_table.data_types | in_map.data_types
    data_type = _one_enum("dataType", "data-type", data_types)
    trigger_type = _one_enum("sfTrgType", "trigger-type", in_table.trigger_types)
    action_fallback = _action_fallback(special_functions)
    action_ids = extraction.action_ids()
    functions = extraction.functions()
    function_labels = extraction.function_labels()
    variables = {
        "special_function": extraction.special_function.variable,
        "action_id": extraction.action_id.variable,
        "broadcast_table": extraction.broadcast_table.variable,
        "action_type": extraction.action_type.variable,
        "data_type": data_type,
        "trigger_type": trigger_type,
    }
    enums = {name: extraction.int_members(var) for name, var in variables.items()}
    for name in SUB_FUNCTION_ENUM_NAMES:
        enums[name] = extraction.sub_function_enum(name)
    return Catalogue(
        bundle_sha256=hashlib.sha256(bundle).hexdigest(),
        extractor=EXTRACTOR,
        designer_version=_designer_version(text),
        special_functions=special_functions,
        broadcast_tables=broadcast_tables,
        fixed_broadcasts=_broadcast_set(special_functions, lambda sf: sf.fixed),
        generic_broadcasts=_broadcast_set(special_functions, lambda sf: sf.generic),
        action_ids=action_ids,
        action_fallback=action_fallback,
        functions=functions,
        function_labels=function_labels,
        enums=enums,
    )


def _shown(value: object) -> str:
    """``repr(value)`` for a message: at most 40 characters, then "..."."""
    text = repr(value)
    return text if len(text) <= _SHOWN else text[:_SHOWN] + "..."


def _typed[T](section: _Section, value: object, kind: type[T], what: str) -> T:
    if is_kind(value, kind):
        return value
    raise section.error(f"{what} is not {_KINDS[kind]}")


def _keyed(
    section: _Section,
    entries: Mapping[Any, Any],
    what: str,
    keys: Container[object] | None = None,
    meaning: str = "an integer",
) -> list[tuple[int, Any]]:
    """The entries of an int-keyed object, by ascending key.

    Raises when a key is not an int, or not in ``keys`` when it is given.
    """
    for key in entries:
        if not isinstance(key, int) or (keys is not None and key not in keys):
            raise section.error(f"the key {_shown(key)} of {what} is not {meaning}")
    return sorted(entries.items())


class _Fields:
    """The fields of one object in a section, read with refusals that name both."""

    def __init__(self, section: _Section, value: object, what: str) -> None:
        self.section = section
        self.what = what
        self._fields: dict[Any, Any] = _typed(section, value, dict, what)

    def error(self, reason: str) -> CatalogueError:
        return self.section.error(f"{self.what} {reason}")

    def present(self, key: str) -> Any:
        """The field ``key``, which must be present."""
        value = self._fields.get(key)
        if value is None:
            raise self.error(f"has no field {key}")
        return value

    def optional[T](self, key: str, kind: type[T]) -> T | None:
        """The field ``key`` of type ``kind``, or None when it is absent."""
        value = self._fields.get(key)
        if value is None:
            return None
        return _typed(self.section, value, kind, f"the field {key} of {self.what}")

    def number(self, key: str) -> float | None:
        """The number ``key``, or None when it is absent."""
        value = self._fields.get(key)
        if value is None or is_kind(value, int) or is_kind(value, float):
            return value
        raise self.error(f"has the field {key}, which is not a number")

    def required[T](self, key: str, kind: type[T]) -> T:
        """The field ``key`` of type ``kind``."""
        what = f"the field {key} of {self.what}"
        return _typed(self.section, self.present(key), kind, what)

    def items[T](self, key: str, kind: type[T]) -> tuple[T, ...]:
        """The array ``key``, each item of type ``kind``."""
        what = f"an item of the field {key} of {self.what}"
        return tuple(
            _typed(self.section, item, kind, what) for item in self.required(key, list)
        )

    def keyed(self, key: str, *, required: bool = False) -> list[tuple[int, Any]]:
        """The int-keyed object ``key`` by ascending key, empty when it is absent."""
        entries = self.required(key, dict) if required else self.optional(key, dict)
        if entries is None:
            return []
        return _keyed(self.section, entries, f"the field {key} of {self.what}")

    def of_enum(self, key: str, ref: EnumRef, enum: _Enum) -> EnumRef:
        """``ref``, the value of the field ``key``, when it names a member of ``enum``."""
        if ref.enum != enum.variable:
            raise self.error(
                f"names the enum {_shown(ref.enum)} in the field {key}, "
                f"not {enum.words}"
            )
        return ref


@dataclass(frozen=True, slots=True)
class _Enum:
    """An anchoring enum: its variable in the bundle, and its words in messages."""

    variable: str
    words: str


@dataclass(slots=True)
class _Used:
    """The enum variables that one section's dataType and sfTrgType references name."""

    data_types: set[str] = field(default_factory=set)
    trigger_types: set[str] = field(default_factory=set)

    def data_type(self, fields: _Fields) -> str:
        """The member name of the field dataType."""
        ref = fields.required("dataType", EnumRef)
        self.data_types.add(ref.enum)
        return ref.member

    def trigger_type(self, fields: _Fields) -> str | None:
        """The member name of the optional field sfTrgType."""
        ref = fields.optional("sfTrgType", EnumRef)
        if ref is None:
            return None
        self.trigger_types.add(ref.enum)
        return ref.member


class _Extraction:
    """One bundle's anchoring enums, and the readers of its sections."""

    def __init__(self, source: BundleText, text: str) -> None:
        self._source = source
        self._text = text
        self.special_function = self._enum(_SPECIAL_FUNCTION_ENUM)
        self.action_id = self._enum(_ACTION_ID_ENUM)
        self.action_type = self._enum(_ACTION_TYPE_ENUM)
        self.broadcast_table = self._enum(_BROADCAST_TABLE_ENUM)

    def int_members(self, variable: str) -> dict[str, int]:
        """The members of an enum that have an int value, in source order."""
        members = self._source.enums[variable]
        return {
            name: value for name, value in members.items() if isinstance(value, int)
        }

    def sub_function_enum(self, name: str) -> dict[str, int]:
        """The members of the sub-function enum ``name``, found by its anchor."""
        anchor = _SUB_FUNCTION_ANCHORS[name]
        words = name.removeprefix("sub_function_").replace("_", " ")
        section = _Section(f"the {words} sub-function enum", ", ".join(anchor))
        try:
            owners = self._source.enums_with_members(
                anchor, exact=name in _EXACT_ANCHORS
            )
        except ReaderError as err:
            raise section.error(str(err)) from err
        found = [self.int_members(owner) for owner in owners]
        if any(members != found[0] for members in found[1:]):
            listed = ", ".join(_shown(owner) for owner in owners)
            raise section.error(f"the enums {listed} have the anchor and differ")
        return found[0]

    def _enum(self, section: _Section) -> _Enum:
        try:
            variable = self._source.enum_with_member(section.anchor)
        except ReaderError as err:
            raise section.error(str(err)) from err
        return _Enum(variable, section.words)

    def _section(self, section: _Section) -> Any:
        """The value of the constant that holds the anchor of ``section``.

        Every match of a regular-expression anchor must lie inside that
        constant. A literal anchor must occur exactly once, overlaps counted.
        """
        if section.regex:
            found = re.finditer(section.anchor, self._text, re.ASCII)
            spans = [match.span() for match in found]
        else:
            spans = []
            at = self._text.find(section.anchor)
            while at >= 0:
                spans.append((at, at + len(section.anchor)))
                at = self._text.find(section.anchor, at + 1)
            if len(spans) > 1:
                raise section.error(f"the anchor is found {len(spans)} times")
        if not spans:
            raise section.error("the bundle does not hold the anchor")
        try:
            name, start = self._source.constant_at(spans[0][0])
            value = self._source.read_constant(name)
            end = self._source.read_literal(start)[1]
        except ReaderError as err:
            raise section.error(str(err)) from err
        for at, stop in spans:
            if stop > end:
                raise section.error(
                    f"the anchor at character {at} lies outside the constant "
                    f"{_shown(name)}"
                )
        return value

    def special_functions(self) -> tuple[dict[int, SpecialFunction], _Used]:
        """The special-function table, and the enums its references name."""
        section = _SPECIAL_FUNCTIONS
        table = _typed(section, self._section(section), dict, "the table")
        ids = set(self.int_members(self.special_function.variable).values())
        used = _Used()
        return {
            sf_id: self._special_function(sf_id, value, used)
            for sf_id, value in _keyed(
                section, table, "the table", ids, "a special-function id"
            )
        }, used

    def _special_function(
        self, sf_id: int, value: object, used: _Used
    ) -> SpecialFunction:
        section = _SPECIAL_FUNCTIONS
        unnamed = _Fields(section, value, f"the special function {sf_id}")
        name = unnamed.required("name", str)
        fields = _Fields(section, value, f"the special function {_shown(name)}")
        return SpecialFunction(
            name=name,
            rw=_member_name(fields.optional("rw", EnumRef)),
            visual_type=_member_name(fields.optional("visualType", EnumRef)),
            trigger_type=used.trigger_type(fields),
            action_type=self._action_type(fields),
            action_dst_raw=fields.optional("actionDstRaw", int),
            fixed=fields.optional("fixedBroadcast", bool) or False,
            generic=fields.optional("genericBroadcast", bool) or False,
            broadcasts=_broadcasts(fields, used),
            sub_functions={
                sub_id: self._sub_function(
                    sub, f"the sub-function {sub_id} of {fields.what}", used
                )
                for sub_id, sub in fields.keyed("subSf")
            },
            unused=fields.optional("unused", bool) or False,
            not_a_leaf=fields.optional("notALeaf", bool) or False,
            minimum=fields.number("min"),
            maximum=fields.number("max"),
            precision=fields.optional("precision", int),
        )

    def _sub_function(self, value: object, what: str, used: _Used) -> SubFunction:
        fields = _Fields(_SPECIAL_FUNCTIONS, value, what)
        absent = fields.optional("broadcasts", dict) is None
        return SubFunction(
            name=fields.optional("name", str),
            action_type=self._action_type(fields),
            trigger_type=used.trigger_type(fields),
            broadcasts=None if absent else _broadcasts(fields, used),
            visual_type=_member_name(fields.optional("visualType", EnumRef)),
            minimum=fields.number("min"),
            maximum=fields.number("max"),
            precision=fields.optional("precision", int),
            not_a_leaf=fields.optional("notALeaf", bool) or False,
        )

    def _action_type(self, fields: _Fields) -> str | None:
        """The member name of the field actionType, from the action-type enum."""
        ref = fields.optional("actionType", EnumRef)
        if ref is None:
            return None
        return fields.of_enum("actionType", ref, self.action_type).member

    def _sf_id(self, fields: _Fields) -> int:
        """The value of the field sfId, from the special-function enum."""
        ref = fields.required("sfId", EnumRef)
        value = fields.of_enum("sfId", ref, self.special_function).value
        return _typed(fields.section, value, int, f"the field sfId of {fields.what}")

    def broadcast_tables(self) -> tuple[dict[int, dict[int, TableLayout]], _Used]:
        """The broadcast-table map, and the enums its references name."""
        section = _BROADCAST_TABLES
        tables = _typed(section, self._section(section), dict, "the map")
        used = _Used()
        result: dict[int, dict[int, TableLayout]] = {}
        for table_id, value in _keyed(section, tables, "the map"):
            fields = _Fields(section, value, f"the broadcast table {table_id}")
            layouts: dict[int, TableLayout] = {}
            for br_type, entry in fields.keyed("broadcasts", required=True):
                layout = _Fields(
                    section, entry, f"the broadcast {br_type} of {fields.what}"
                )
                layouts[br_type] = TableLayout(
                    sf_id=self._sf_id(layout),
                    sub_sf_id=layout.required("subSfId", int),
                    io_offset=layout.required("ioOffset", int),
                    io_count=layout.required("ioCount", int),
                    data_type=used.data_type(layout),
                )
            result[table_id] = layouts
        return result, used

    def action_ids(self) -> dict[int, ActionId]:
        section = _ACTION_IDS
        ids = _typed(section, self._section(section), dict, "the map")
        # A value names its last member, as the reverse mapping of a compiled
        # enum does.
        members = self.int_members(self.action_id.variable)
        names = {value: name for name, value in members.items()}
        result: dict[int, ActionId] = {}
        for action_id, value in _keyed(section, ids, "the map", names, "an action id"):
            fields = _Fields(section, value, f"the action id {action_id}")
            actions = fields.keyed("action", required=True)
            if len(actions) != 1:
                raise fields.error(
                    f"holds {len(actions)} raw destinations where one is expected"
                )
            ((raw_dst, entry),) = actions
            target = _Fields(
                section, entry, f"the raw destination {raw_dst} of {fields.what}"
            )
            action_type = target.required("actionType", EnumRef)
            result[action_id] = ActionId(
                name=names[action_id],
                raw_dst=raw_dst,
                sf_id=self._sf_id(target),
                action_type=target.of_enum(
                    "actionType", action_type, self.action_type
                ).member,
            )
        return result

    def functions(self) -> dict[str, FunctionEntry]:
        section = _FUNCTIONS
        table = _typed(section, self._section(section), dict, "the table")
        result: dict[str, FunctionEntry] = {}
        for key, value in table.items():
            fields = _Fields(section, value, f"the function {_shown(key)}")
            uuid = fields.required("uuid", str)
            if uuid != key:
                raise fields.error(f"has the uuid {_shown(uuid)}")
            kind = fields.present("type")
            if isinstance(kind, EnumRef):
                kind = fields.of_enum("type", kind, self.action_type).value
            result[uuid] = FunctionEntry(
                type=_typed(section, kind, int, f"the field type of {fields.what}"),
                func=fields.required("func", int),
                f_no=fields.items("fNo", int),
                fun_name=fields.required("funName", str),
                sub_names=fields.items("subName", str),
            )
        return result

    def function_labels(self) -> dict[str, dict[int, str]]:
        """Each action type's function labels by function id, in switch order."""
        section = _FUNCTION_LABELS
        enum = re.escape(self.action_type.variable)
        opening = re.compile(
            rf"switch\([\w$]+\)\{{(?=case {enum}\.[\w$]+:([\w$]+)=)", re.ASCII
        )
        found = list(opening.finditer(self._text))
        if len(found) != 1:
            raise section.error(f"the anchor is found {len(found)} times")
        start = found[0].end()
        # The name that the first case assigns, and every case must assign.
        assigned = found[0].group(1)
        case = re.compile(rf"case {enum}\.([\w$]+):([\w$]+)=", re.ASCII)
        members = self.int_members(self.action_type.variable)
        labels: dict[str, dict[int, str]] = {}
        position = start
        while not self._text.startswith(_LABEL_END, position):
            match = case.match(self._text, position)
            if match is None:
                raise section.error(f"unexpected text at character {position}")
            member, name = match.groups()
            if member not in members:
                raise section.error(f"names {_shown(member)}, no action type")
            if member in labels:
                raise section.error(f"names {_shown(member)} twice")
            if name != assigned:
                raise section.error(f"assigns {_shown(name)} after {_shown(assigned)}")
            try:
                value, end = self._source.read_literal(match.end())
            except ReaderError as err:
                raise section.error(
                    f"the labels of {_shown(member)} are not readable: {err}"
                ) from err
            if not self._text.startswith(_LABEL_BREAK, end):
                raise section.error(f"the case {_shown(member)} has no break")
            labels[member] = _labels(section, member, value)
            position = end + len(_LABEL_BREAK)
        # Other switches assign other names, so only a case that assigns the
        # switch's own name can be a label case left outside the parsed span.
        same = re.compile(rf"case {enum}\.[\w$]+:{re.escape(assigned)}=", re.ASCII)
        for outside in same.finditer(self._text):
            if not start <= outside.start() < position:
                raise section.error(
                    f"a label case at character {outside.start()} "
                    "lies outside the switch"
                )
        return labels


def _labels(section: _Section, member: str, value: object) -> dict[int, str]:
    """One action type's labels by function id, ascending."""
    entries = _typed(section, value, list, f"the label list of {_shown(member)}")
    labels: dict[int, str] = {}
    for entry in entries:
        fields = _Fields(section, entry, f"a label of {_shown(member)}")
        key = fields.required("key", int)
        if key in labels:
            raise fields.error(f"repeats the function id {key}")
        labels[key] = fields.required("desc", str)
    return dict(sorted(labels.items()))


def _broadcasts(fields: _Fields, used: _Used) -> dict[int, BroadcastLayout]:
    """The broadcasts of a special function or a sub-function, by type."""
    layouts: dict[int, BroadcastLayout] = {}
    for br_type, value in fields.keyed("broadcasts"):
        layout = _Fields(
            fields.section, value, f"the broadcast {br_type} of {fields.what}"
        )
        layouts[br_type] = BroadcastLayout(
            io_offset=layout.required("ioOffset", int),
            io_count=layout.required("ioCount", int),
            data_type=used.data_type(layout),
            start_byte=layout.optional("startByte", int),
        )
    return layouts


def _member_name(ref: EnumRef | None) -> str | None:
    return None if ref is None else ref.member


def _one_enum(field: str, words: str, found: set[str]) -> str:
    """The one enum variable that every ``field`` reference uses."""
    if len(found) != 1:
        names = ", ".join(_shown(name) for name in sorted(found)) or "none"
        raise _SPECIAL_FUNCTIONS.error(
            f"the {field} references must name one {words} enum, and they name {names}"
        )
    (variable,) = found
    return variable


def _broadcast_set(
    special_functions: Mapping[int, SpecialFunction],
    chosen: Callable[[SpecialFunction], bool],
) -> dict[int, TableLayout]:
    """The top-level broadcasts of the chosen special functions, by type.

    The special functions and their broadcasts are walked in ascending order,
    and a later special function overwrites an earlier one on a type.
    """
    found: dict[int, TableLayout] = {}
    for sf_id, sf in special_functions.items():
        if not chosen(sf):
            continue
        for br_type, layout in sf.broadcasts.items():
            found[br_type] = TableLayout(
                sf_id, 0, layout.io_offset, layout.io_count, layout.data_type
            )
    return dict(sorted(found.items()))


def _action_fallback(
    special_functions: Mapping[int, SpecialFunction],
) -> dict[int, ActionFallback]:
    """The special function of each raw action destination, by destination.

    The special functions are walked in ascending id order, and a later
    special function overwrites an earlier one on a destination.
    """
    fallback: dict[int, ActionFallback] = {}
    for sf_id, sf in special_functions.items():
        destination, action_type = sf.action_dst_raw, sf.action_type
        if destination is None or action_type is None:
            continue
        fallback[destination] = ActionFallback(sf_id, action_type)
    return dict(sorted(fallback.items()))


def _designer_version(text: str) -> str | None:
    """The Designer version string, when the bundle defines exactly one."""
    found = _VERSION.findall(text)
    return found[0][1] if len(found) == 1 else None
