"""Resolve a condition's trigger and its link members to leaf states.

A broadcast trigger names its source module by user mac, and a broadcast
type. The lookup finds the type's layout in the fixed set, then in the source
module's map, then in the generic set. The trigger type of the layout's
function picks a resolver, which turns each term into states of the source
module's leaves. A link entry resolves through the same lookup to one
single-bit leaf.

The resolvers read each term on the layout of its broadcast type, in the form
that Designer's record writer stores. Where Designer's condition view reads a
term another way, the resolvers keep the stored form.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum

from ._catalogue import Catalogue
from ._codec import OPERATOR_NAMES, ConditionRecord, LinkEntry, LinkTable, Term
from ._leaves import CAN_GROUP, leaf_key, parse_leaf_key
from ._legacy import INPUTS, OUTPUTS, Member, Names, SubId, check_names
from ._modulemap import LeafTrees, ModuleMap, ModuleMaps


class Via(StrEnum):
    """Where the lookup found a broadcast type's layout."""

    FIXED = "fixed"
    MODULE = "module"
    GENERIC = "generic"


@dataclass(frozen=True, slots=True)
class Layout:
    """The layout the lookup found for a broadcast type, and where."""

    sf_id: int
    sub_sf_id: int
    io_offset: int
    io_count: int
    data_type: str  # data-type member name
    start_byte: int | None
    via: Via

    @property
    def end(self) -> int:
        """The first io past the layout: ``io_offset + io_count``."""
        return self.io_offset + self.io_count


@dataclass(frozen=True, slots=True)
class Predicate:
    """One leaf state: the leaf compares to ``value`` by ``op``."""

    term: int | None  # the index into the record's terms; None for a block or a link
    leaf: str
    op: str  # operator name
    value: float  # an int where the resolver applies no scale
    unit: str | None
    via: Via
    in_tree: bool  # the leaf is in the source module's leaf tree
    byte: int | None = None  # the byte the state reads; None for a block
    # the io's first bit in that byte; None for a value or a block
    bit: int | None = None


@dataclass(frozen=True, slots=True)
class RawPredicate:
    """A term that tests no single leaf state: the term's bytes, masked by
    ``mask``, compare to ``value`` by ``op``.

    On a one-bit or two-bit layout, ``leaves`` are the leaves of the ios the
    mask covers, low bit first, and none for a mask of 0. On a whole value or
    a field, ``leaves`` is that value's one leaf.
    """

    term: int
    leaves: tuple[str, ...]
    op: str  # operator name
    mask: int
    value: int
    via: Via
    in_tree: bool  # every leaf is in the source module's leaf tree


@dataclass(frozen=True, slots=True)
class Unresolved:
    """A term, a block, a whole record or a link entry that names no leaf,
    with the coordinates it gives."""

    term: int | None  # the term index; None when no single term is at fault
    reason: str
    broadcast_type: int
    byte: int | None = None  # the byte number; None for a block or a whole record
    bit: int | None = None  # the io's first bit in that byte; None for a value
    via: Via | None = None  # where the lookup found the layout; None without one


type State = Predicate | RawPredicate | Unresolved


@dataclass(frozen=True, slots=True)
class BroadcastTrigger:
    """The leaf states a broadcast trigger tests, in term order."""

    source: int  # the 29-bit source address, a user mac
    known_source: bool  # a device entry has the source as its user mac
    # the mac group of the source's leaves: KNX_GROUP for a typeVal record
    # from a source with the KNX bits, else CAN_GROUP
    group: int
    states: tuple[State, ...]


@dataclass(frozen=True, slots=True)
class EventTrigger:
    """The event an event trigger hears, or why it hears no single one.

    The number is the value of the record's one term, read as unsigned
    16-bit, when that term tests equal on the whole of bytes 2 and 3.
    """

    number: int | None  # None for any other record
    reason: str | None  # why there is no number; None with a number


@dataclass(frozen=True, slots=True)
class LinkMember:
    """One link index of a record, the coordinates its entry gives, and the
    single-bit leaf the entry names."""

    index: int
    negated: bool
    source: int  # the entry's 29-bit address, a user mac
    known_source: bool
    broadcast_type: int
    byte: int  # the entry's byte number, as stored
    bit: int  # the entry's bit, as stored
    state: Predicate | Unresolved


@dataclass(frozen=True, slots=True)
class DanglingLink:
    """A link index past the end of the holder's link table."""

    index: int


# Lookup and dispatch reasons.
PROTOCOL_25 = "protocol-25 broadcast types are not supported"
NO_LAYOUT = "no layout for the broadcast type"
NO_TRIGGER_TYPE = "the function has no trigger type"
NO_FUNCTION = "the typeVal data type names no special function"
FUNCTION_MISMATCH = "the broadcast function does not match the layout"
SHORT_BLOCK = "the block is not 6 bytes"
# Link reasons.
NO_LINK_BIT = "the link names no bit of the data bytes"
NOT_ONE_BIT = "the link layout is not one bit per io"
# Term reasons.
NOT_WHOLE_TERMS = "the data is not a whole number of terms"
BIT_OUTSIDE = "the bit is outside the layout's bytes"
MASK_OUTSIDE = "the mask covers a bit outside the layout's bytes"
NO_VALUE = "the byte starts no value of the layout"
WIDTH_MISMATCH = "the term width does not match the value"
NO_FIELD = "no field of the layout at this byte and mask"
NO_SCREEN = "the screen-number term tests no single screen"
NO_SUB_FUNCTION = "the layout's sub-function has no resolver"
# The reason for a state that names a leaf the source module's tree lacks. A
# state carries that fact as ``in_tree``, and a consumer that reports such a
# state as unresolved gives this reason.
NOT_IN_TREE = "the leaf is not in the source module's tree"
# The event reason.
NOT_EVENT_TERM = "the event term is not a single equal on the number"


def refused_source(refusal: str) -> str:
    """The reason a refused source module gives every lookup that reaches it."""
    return f"the source module has no map: {refusal}"


def no_resolver(trigger_type: str) -> str:
    """The reason a trigger type without a resolver gives."""
    return f"the trigger type {trigger_type} has no resolver"


_EQUAL = 0
_NOT_EQUAL = 3
_ANY = 4
_ORDERED = (1, 2, 5, 6)  # less, greater, greaterEqual, lessEqual
_TYPE_VALUE_FUNCTION = 6
_INT32_FUNCTION = 7
_FIRST_DATA_BYTE = 2
_LAST_DATA_BYTE = 7
_ENTRY_SIZE = 6

# A leaf (sub-function, io) from a byte number and the io's place in that
# byte, or None outside the layout.
type _Place = Callable[[int, int], tuple[int, int] | None]

# A typeVal record whose source address has these bits comes from a KNX
# device, and its leaves are in the KNX mac group.
_KNX_BITS = 0x11010000
KNX_GROUP = 5


def lookup(
    broadcast_type: int, module: ModuleMap | None, catalogue: Catalogue
) -> Layout | str:
    """The layout of ``broadcast_type`` from ``module``, or why there is none.

    The fixed set wins, then the module's map, then the generic set. A
    module with a refusal ends the lookup, because Designer reads that
    module's own map. ``module`` is None for a source no device entry has.
    """
    if broadcast_type & 0xF0 == 0xF0:
        return PROTOCOL_25
    fixed = catalogue.fixed_broadcasts.get(broadcast_type)
    if fixed is not None:
        return Layout(
            fixed.sf_id,
            fixed.sub_sf_id,
            fixed.io_offset,
            fixed.io_count,
            fixed.data_type,
            None,
            Via.FIXED,
        )
    if module is not None:
        if module.refusal is not None:
            return refused_source(module.refusal)
        mapped = module.broadcasts.get(broadcast_type)
        if mapped is not None:
            return Layout(
                mapped.sf_id,
                mapped.sub_sf_id,
                mapped.io_offset,
                mapped.io_count,
                mapped.data_type,
                mapped.start_byte,
                Via.MODULE,
            )
    generic = catalogue.generic_broadcasts.get(broadcast_type)
    if generic is not None:
        return Layout(
            generic.sf_id,
            generic.sub_sf_id,
            generic.io_offset,
            generic.io_count,
            generic.data_type,
            None,
            Via.GENERIC,
        )
    return NO_LAYOUT


def _bounded(place: _Place, layout: Layout) -> _Place:
    """``place``, with every io at or past the layout's end outside the layout."""

    def bounded(byte: int, position: int) -> tuple[int, int] | None:
        spot = place(byte, position)
        if spot is None or spot[1] >= layout.end:
            return None
        return spot

    return bounded


def _halves(low: int, high: int) -> _Place:
    """One bit per io: sub-function ``low`` in bytes 2-4 and ``high`` in bytes
    5-7, each counted from io 0."""

    def place(byte: int, bit: int) -> tuple[int, int] | None:
        if 2 <= byte <= 4:
            return low, (byte - 2) * 8 + bit
        if 5 <= byte <= _LAST_DATA_BYTE:
            return high, (byte - 5) * 8 + bit
        return None

    return place


def _in_out_place(names: Names, layout: Layout) -> _Place:
    """Inputs in bytes 2-4 and outputs in bytes 5-7, each up to the layout's
    end."""
    place = _halves(names.sub_function(INPUTS), names.sub_function(OUTPUTS))
    return _bounded(place, layout)


def _bin_place(layout: Layout) -> _Place:
    """One bit per io from the layout's start byte, after its io offset, up to
    the layout's end."""
    start = _FIRST_DATA_BYTE if layout.start_byte is None else layout.start_byte

    def place(byte: int, bit: int) -> tuple[int, int] | None:
        if start <= byte <= _LAST_DATA_BYTE:
            return layout.sub_sf_id, layout.io_offset + (byte - start) * 8 + bit
        return None

    return _bounded(place, layout)


def _source_group(record: ConditionRecord, source: int) -> int:
    """The mac group of the leaves a broadcast record from ``source`` names."""
    knx = source & _KNX_BITS == _KNX_BITS
    if record.function == _TYPE_VALUE_FUNCTION and knx:
        return KNX_GROUP
    return CAN_GROUP


@dataclass(frozen=True, slots=True)
class _Scope:
    """What the resolver of one trigger reads."""

    record: ConditionRecord
    source: int
    group: int  # the mac group of every leaf the record names
    layout: Layout
    sf_id: int  # the function that picked the resolver
    tree: frozenset[str]
    names: Names
    catalogue: Catalogue

    @property
    def wide(self) -> bool:
        """Whether the record's terms are 2 bytes wide."""
        return self.record.function >= 2

    def key(self, sub_sf_id: int, io: int) -> str:
        return leaf_key(self.group, self.source, self.sf_id, sub_sf_id, io)

    def predicate(
        self,
        term: int | None,
        sub_sf_id: int,
        io: int,
        op: str,
        value: float,
        unit: str | None,
        *,
        byte: int | None,
        bit: int | None = None,
    ) -> Predicate:
        leaf = self.key(sub_sf_id, io)
        return Predicate(
            term,
            leaf,
            op,
            value,
            unit,
            self.layout.via,
            leaf in self.tree,
            byte,
            bit,
        )

    def raw(self, index: int, spots: list[tuple[int, int]], term: Term) -> RawPredicate:
        leaves = tuple(self.key(sub_sf_id, io) for sub_sf_id, io in spots)
        return RawPredicate(
            index,
            leaves,
            OPERATOR_NAMES[term.operator],
            term.mask,
            term.value,
            self.layout.via,
            all(leaf in self.tree for leaf in leaves),
        )

    def unresolved(
        self,
        term: int | None,
        reason: str,
        byte: int | None = None,
        bit: int | None = None,
    ) -> Unresolved:
        """A state of this record that names no leaf, after the lookup."""
        return Unresolved(
            term, reason, self.record.broadcast_type, byte, bit, self.layout.via
        )


type _Resolve = Callable[[_Scope], list[State]]
type _ReadTerm = Callable[[_Scope, int, Term], list[State]]


def _per_term(read: _ReadTerm) -> _Resolve:
    """A resolver that reads each term of a record of functions 0 to 5."""

    def resolve(scope: _Scope) -> list[State]:
        record = scope.record
        if record.function > 5:
            return [scope.unresolved(None, FUNCTION_MISMATCH)]
        terms = record.terms
        if record.data and not terms:
            return [scope.unresolved(None, NOT_WHOLE_TERMS)]
        states: list[State] = []
        for index, term in enumerate(terms):
            states.extend(read(scope, index, term))
        return states

    return resolve


def _exact(scope: _Scope, term: Term, width: int, ios: int) -> bool:
    """Whether a term on ``ios`` ios splits into one state per io without
    losing meaning: no value bit outside the mask, and equal or notEqual on one
    io, or AND with equal or OR with notEqual on several."""
    pattern = term.value & ((1 << width) - 1)
    if pattern & ~term.mask:
        return False
    if ios == 1:
        return term.operator in (_EQUAL, _NOT_EQUAL)
    combine = scope.record.combine
    return (combine == "and" and term.operator == _EQUAL) or (
        combine == "or" and term.operator == _NOT_EQUAL
    )


def _split(
    scope: _Scope, index: int, term: Term, place: _Place, size: int = 1
) -> list[State]:
    """The states of a term on ``size`` bits per io, 1 or 2.

    ``place`` maps a byte number and the io's place in that byte to a leaf.
    An exact term whose mask covers whole ios gives one state per io, with the
    io's byte and first bit: a one-bit io equals 0 or 1, and a two-bit io keeps
    the operator. Any other term, a mask that covers no io included, gives one
    raw predicate over the leaves its mask covers.
    """
    width = 16 if scope.wide else 8
    full = (1 << size) - 1
    per_byte = 8 // size
    fields = [
        field for field in range(width // size) if term.mask >> (size * field) & full
    ]
    places = [
        (term.byte_number + field // per_byte, field % per_byte) for field in fields
    ]
    spots = [place(byte, position) for byte, position in places]
    whole = all(term.mask >> (size * field) & full == full for field in fields)
    if fields and whole and _exact(scope, term, width, len(fields)):
        states: list[State] = []
        for field, (byte, position), spot in zip(fields, places, spots, strict=True):
            bit = position * size
            if spot is None:
                states.append(scope.unresolved(index, BIT_OUTSIDE, byte, bit))
                continue
            value = term.value >> (size * field) & full
            op = OPERATOR_NAMES[term.operator]
            if size == 1 and term.operator == _NOT_EQUAL:
                op, value = "equal", 1 - value
            states.append(
                scope.predicate(index, *spot, op, value, None, byte=byte, bit=bit)
            )
        return states
    placed = [spot for spot in spots if spot is not None]
    if len(placed) < len(spots):
        return [scope.unresolved(index, MASK_OUTSIDE, term.byte_number)]
    return [scope.raw(index, placed, term)]


def _in_out_term(scope: _Scope, index: int, term: Term) -> list[State]:
    return _split(scope, index, term, _in_out_place(scope.names, scope.layout))


def _bin_term(scope: _Scope, index: int, term: Term) -> list[State]:
    return _split(scope, index, term, _bin_place(scope.layout))


# The sub-functions of the screen-mask layout.
_MASK_SCREEN: Member = ("sub_function_screen_mask", "Screen")
_MASK_INPUT: Member = ("sub_function_screen_mask", "BinInput")


def _screen_mask_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Inputs in bytes 2-4 and screens in bytes 5-7, one bit each. The layout's
    io count does not bound them."""
    names = scope.names
    place = _halves(names.sub_function(_MASK_INPUT), names.sub_function(_MASK_SCREEN))
    return _split(scope, index, term, place)


_CELSIUS = "\u00b0C"
# The unit by the leaf's visual type, for the visual types whose unit
# depends on the io.
_UNIT_BY_IO: Mapping[str, tuple[str | None, ...]] = {
    "HumidityPressureMic": ("%", "hPa", None),
    "HumidityPressure": ("%", "hPa", "hPa"),
    "LuxIaqPressure": ("lux", "IAQ", "hPa"),
}
# The unit by the leaf's visual type.
_UNIT_BY_VISUAL: Mapping[str, str | None] = {
    "temperature": _CELSIUS,
    "temperatureRO": _CELSIUS,
    "temperatureRW": _CELSIUS,
    "ow": _CELSIUS,
    "owOld": _CELSIUS,
    "CO2": "ppm",
    "blindSlat": None,
    "blind": None,
    "KeyLock": None,
    "buzzer": None,
}
# The functions whose values are lux, and the one whose values are volts
# whatever its visual type.
LUX_FUNCTIONS = ("DALI_LUX_CNT", "LIGHT")
VOLT_FUNCTION = "MRDN_VOLTAGE"


def leaf_unit(
    catalogue: Catalogue, names: Names, sf_id: int, sub_sf_id: int, io: int
) -> str | None:
    """The unit of a leaf's value, from its visual type and its function."""
    function = catalogue.special_functions[sf_id]
    if sub_sf_id == 0:
        visual = function.visual_type
    else:
        sub = function.sub_functions.get(sub_sf_id)
        visual = None if sub is None else sub.visual_type
    if visual is not None:
        if visual in _UNIT_BY_IO:
            units = _UNIT_BY_IO[visual]
            return units[io] if io < len(units) else None
        if visual in _UNIT_BY_VISUAL:
            return _UNIT_BY_VISUAL[visual]
    special = names.special_function
    if sf_id in (special[name] for name in LUX_FUNCTIONS):
        return "lux"
    if visual == "valueU16" or sf_id == special[VOLT_FUNCTION]:
        return "V"
    return None


type _Convert = Callable[[int], float]


def _same(raw: int) -> float:
    return raw


def _reinterpret(value: int, bits: int, signed: bool) -> int:
    """The low ``bits`` of ``value`` read as a signed or an unsigned number."""
    pattern = value & ((1 << bits) - 1)
    if signed and pattern >> (bits - 1):
        return pattern - (1 << bits)
    return pattern


def _value(
    scope: _Scope,
    index: int,
    term: Term,
    sub_sf_id: int,
    io: int,
    convert: _Convert,
    *,
    wide: bool,
    signed: bool = False,
) -> State:
    """The state of a term on one whole value, one byte or two when wide.

    An io at or past the layout's end reads unresolved. Operator any gives a
    leaf state with the converted value. So does a mask over the whole value
    with equal or notEqual, which read the term's bits in the value's
    signedness, or with an ordered operator when the term and the value share
    a signedness. The term is signed by its function and the value by
    ``signed``. Any other term keeps the raw comparison.
    """
    byte = term.byte_number
    if io >= scope.layout.end:
        return scope.unresolved(index, NO_VALUE, byte)
    if scope.wide != wide:
        return scope.unresolved(index, WIDTH_MISMATCH, byte)
    operator = term.operator
    if operator == _ANY:
        raw = term.value
    elif term.mask != (0xFFFF if wide else 0xFF):
        return scope.raw(index, [(sub_sf_id, io)], term)
    elif operator in (_EQUAL, _NOT_EQUAL):
        raw = _reinterpret(term.value, 16 if wide else 8, signed)
    elif operator in _ORDERED and scope.record.signed_terms == signed:
        raw = term.value
    else:
        return scope.raw(index, [(sub_sf_id, io)], term)
    op = OPERATOR_NAMES[operator]
    unit = leaf_unit(scope.catalogue, scope.names, scope.sf_id, sub_sf_id, io)
    return scope.predicate(index, sub_sf_id, io, op, convert(raw), unit, byte=byte)


def _byte_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """One value per byte, in bytes 2-7."""
    byte = term.byte_number
    if not _FIRST_DATA_BYTE <= byte <= _LAST_DATA_BYTE:
        return [scope.unresolved(index, NO_VALUE, byte)]
    layout = scope.layout
    io = layout.io_offset + byte - 2
    return [_value(scope, index, term, layout.sub_sf_id, io, _same, wide=False)]


def _word(convert: _Convert, *, signed: bool = False) -> _ReadTerm:
    """One 2-byte value at each of bytes 2, 4 and 6, converted by ``convert``."""

    def read(scope: _Scope, index: int, term: Term) -> list[State]:
        byte = term.byte_number
        if byte not in (2, 4, 6):
            return [scope.unresolved(index, NO_VALUE, byte)]
        layout = scope.layout
        io = layout.io_offset + (byte - 2) // 2
        return [
            _value(
                scope,
                index,
                term,
                layout.sub_sf_id,
                io,
                convert,
                wide=True,
                signed=signed,
            )
        ]

    return read


def _block_state(scope: _Scope, number: int, operator: int, value: int) -> State:
    """The one state of a block: its number counts from the layout's io offset,
    and its value has no scale."""
    layout = scope.layout
    io = layout.io_offset + number
    op = OPERATOR_NAMES[operator]
    unit = leaf_unit(scope.catalogue, scope.names, scope.sf_id, layout.sub_sf_id, io)
    return scope.predicate(None, layout.sub_sf_id, io, op, value, unit, byte=None)


def _type_value(scope: _Scope) -> list[State]:
    record = scope.record
    if record.function != _TYPE_VALUE_FUNCTION:
        return [scope.unresolved(None, FUNCTION_MISMATCH)]
    block = record.type_value
    if block is None:
        return [scope.unresolved(None, SHORT_BLOCK)]
    return [_block_state(scope, block.data_number, block.operator, block.value)]


def _int32(scope: _Scope) -> list[State]:
    record = scope.record
    if record.function != _INT32_FUNCTION:
        return [scope.unresolved(None, FUNCTION_MISMATCH)]
    block = record.int32_value
    if block is None:
        return [scope.unresolved(None, SHORT_BLOCK)]
    return [_block_state(scope, block.data_number, block.operator, block.value)]


def _sub_id(names: Names, sub: SubId) -> int:
    return sub if isinstance(sub, int) else names.sub_function(sub)


def _by_byte(fields: Mapping[int, tuple[SubId, _Convert]], *, wide: bool) -> _ReadTerm:
    """One whole value per byte number in ``fields``, at the layout's io offset."""

    def read(scope: _Scope, index: int, term: Term) -> list[State]:
        found = fields.get(term.byte_number)
        if found is None:
            return [scope.unresolved(index, NO_FIELD, term.byte_number)]
        sub, convert = found
        sub_sf_id, io = _sub_id(scope.names, sub), scope.layout.io_offset
        return [_value(scope, index, term, sub_sf_id, io, convert, wide=wide)]

    return read


def _field(
    scope: _Scope,
    index: int,
    term: Term,
    fields: Mapping[tuple[int, int], tuple[Member, _Convert]],
) -> list[State]:
    """The state of a term on a field that a byte number and a mask name.

    The field is at the layout's io offset, and an empty layout holds none.
    The value converts only where that keeps the comparison: operator equal
    or notEqual, and no value bit outside the field's mask. It then shifts
    down to the field. Any other term keeps the raw comparison.
    """
    byte = term.byte_number
    found = fields.get((byte, term.mask))
    if found is None:
        return [scope.unresolved(index, NO_FIELD, byte)]
    member, convert = found
    sub_sf_id, io = scope.names.sub_function(member), scope.layout.io_offset
    if io >= scope.layout.end:
        return [scope.unresolved(index, NO_VALUE, byte)]
    pattern = term.value & (0xFFFF if scope.wide else 0xFF)
    if term.operator not in (_EQUAL, _NOT_EQUAL) or pattern & ~term.mask:
        return [scope.raw(index, [(sub_sf_id, io)], term)]
    shift = (term.mask & -term.mask).bit_length() - 1
    field = pattern >> shift
    op = OPERATOR_NAMES[term.operator]
    unit = leaf_unit(scope.catalogue, scope.names, scope.sf_id, sub_sf_id, io)
    value = convert(field)
    return [scope.predicate(index, sub_sf_id, io, op, value, unit, byte=byte)]


# Diagnostics: the supply voltage in byte 2, the temperature in byte 3.
_DIAGNOSTICS: Mapping[int, tuple[SubId, _Convert]] = {
    2: (1, lambda raw: raw / 5),
    3: (2, lambda raw: raw - 100),
}

# The clock's fields by (byte, mask).
_CLOCK: Mapping[tuple[int, int], tuple[Member, _Convert]] = {
    (2, 0xFF): (("sub_function_time", "Year"), _same),
    (3, 0xFF): (("sub_function_time", "Mon"), _same),
    (4, 0xFF): (("sub_function_time", "MDay"), _same),
    (5, 0xFF): (("sub_function_time", "WDay"), _same),
    (6, 0x80): (("sub_function_time", "DayNight"), _same),
    (6, 0x7F): (("sub_function_time", "Hour"), _same),
    (7, 0xFF): (("sub_function_time", "Min"), _same),
}


def _clock_term(scope: _Scope, index: int, term: Term) -> list[State]:
    return _field(scope, index, term, _CLOCK)


# One thermostat: two 2-byte temperatures, then a status word at byte 6.
_THERMOSTAT_WORDS: Mapping[int, tuple[Member, _Convert]] = {
    2: (("sub_function_thermostat", "MeansTemp"), lambda raw: (raw - 1000) / 10),
    4: (("sub_function_thermostat", "SetTemp"), lambda raw: (raw - 1000) / 10),
}
_THERMOSTAT_STATUS: Mapping[tuple[int, int], tuple[Member, _Convert]] = {
    (6, 0x00FF): (
        ("sub_function_thermostat", "DiffTemp"),
        lambda raw: (raw - 100) / 10,
    ),
    (6, 0x3000): (("sub_function_thermostat", "Mode"), _same),
    (6, 0x0200): (("sub_function_thermostat", "OnOff"), _same),
    (6, 0x4000): (("sub_function_thermostat", "Lock"), _same),
    (6, 0x8000): (("sub_function_thermostat", "Colling"), _same),
}
_THERMOSTAT_WORD = _by_byte(_THERMOSTAT_WORDS, wide=True)


def _thermostat_term(scope: _Scope, index: int, term: Term) -> list[State]:
    if term.byte_number in _THERMOSTAT_WORDS:
        return _THERMOSTAT_WORD(scope, index, term)
    return _field(scope, index, term, _THERMOSTAT_STATUS)


_THERMOSTAT_BITS = _per_term(_bin_term)
_THERMOSTAT = _per_term(_thermostat_term)


# The broadcast type of every thermostat's state bits. Each other
# thermostat type carries one thermostat.
_THERMOSTAT_STATE_TYPE = 200


def _thermostats(scope: _Scope) -> list[State]:
    """The state bits of every thermostat on their broadcast type, else the
    fields of the one thermostat that the layout's io offset numbers."""
    if scope.record.broadcast_type == _THERMOSTAT_STATE_TYPE:
        return _THERMOSTAT_BITS(scope)
    return _THERMOSTAT(scope)


def _pairs_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Two bits per io, four ios per byte from byte 2."""
    layout = scope.layout

    def place(byte: int, field: int) -> tuple[int, int] | None:
        if _FIRST_DATA_BYTE <= byte <= _LAST_DATA_BYTE:
            return layout.sub_sf_id, layout.io_offset + (byte - 2) * 4 + field
        return None

    return _split(scope, index, term, _bounded(place, layout), 2)


_ROLLER_BYTES = _per_term(_byte_term)
_ROLLER_PAIRS = _per_term(_pairs_term)
_ROLLER_POSITION: Member = ("sub_function_roller", "DrivePos")
_ROLLER_MOVEMENT: Member = ("sub_function_roller", "DriveBin")
_ROLLER_SLAT: Member = ("sub_function_roller", "SlatPos")
_ROLLER_LOCK: Member = ("sub_function_roller", "LockBin")


def _roller(scope: _Scope) -> list[State]:
    """By the layout's sub-function: the position and the slat hold a byte per
    io, the movement and the lock two bits per io."""
    names, sub_sf_id = scope.names, scope.layout.sub_sf_id
    if sub_sf_id in {names.sub_function(m) for m in (_ROLLER_POSITION, _ROLLER_SLAT)}:
        return _ROLLER_BYTES(scope)
    if sub_sf_id in {names.sub_function(m) for m in (_ROLLER_MOVEMENT, _ROLLER_LOCK)}:
        return _ROLLER_PAIRS(scope)
    return [scope.unresolved(None, NO_SUB_FUNCTION)]


_SCREEN: Member = ("sub_function_screen", "Screen")
_SCREEN_INPUT: Member = ("sub_function_screen", "BinInput")


def _screen_number_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Byte 2 holds the active screen's number, which names a screen leaf.
    Bytes 4-7 hold one bit per input. Both count from the layout's io offset,
    and the layout's io count does not bound them."""
    names, offset = scope.names, scope.layout.io_offset
    if term.byte_number == 2:
        if (
            term.mask != 0xFF
            or term.operator not in (_EQUAL, _NOT_EQUAL)
            or term.value & ~term.mask
        ):
            return [scope.unresolved(index, NO_SCREEN, 2)]
        active = int(term.operator == _EQUAL)
        screen, io = names.sub_function(_SCREEN), offset + term.value
        return [scope.predicate(index, screen, io, "equal", active, None, byte=2)]
    inputs = names.sub_function(_SCREEN_INPUT)

    def place(byte: int, bit: int) -> tuple[int, int] | None:
        if 4 <= byte <= _LAST_DATA_BYTE:
            return inputs, offset + (byte - 4) * 8 + bit
        return None

    return _split(scope, index, term, place)


_REMOTE_SHORT: Member = ("sub_function_remote", "Short")
_REMOTE_LONG: Member = ("sub_function_remote", "Long")
_REMOTE_NUMBER: Member = ("sub_function_remote", "RemoteNum")
_REMOTE_NUMBER_TERM = _by_byte({4: (_REMOTE_NUMBER, _same)}, wide=False)


def _remote_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Byte 2 holds the short presses and byte 3 the long ones, one bit per
    button from the layout's io offset, which the layout's io count does not
    bound. Byte 4 holds the remote's number."""
    if term.byte_number == 4:
        return _REMOTE_NUMBER_TERM(scope, index, term)
    names, offset = scope.names, scope.layout.io_offset
    buttons = {
        2: names.sub_function(_REMOTE_SHORT),
        3: names.sub_function(_REMOTE_LONG),
    }

    def place(byte: int, bit: int) -> tuple[int, int] | None:
        sub_sf_id = buttons.get(byte)
        return None if sub_sf_id is None else (sub_sf_id, offset + bit)

    return _split(scope, index, term, place)


_WW_POWER: Member = ("sub_function_warm_white", "WwPower")
_WW_COLDNESS: Member = ("sub_function_warm_white", "WwColdness")


def _cct_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Each io is a byte pair from byte 2: the power on the even byte and the
    coldness on the odd one."""
    byte = term.byte_number
    if not _FIRST_DATA_BYTE <= byte <= _LAST_DATA_BYTE:
        return [scope.unresolved(index, NO_FIELD, byte)]
    member = _WW_POWER if byte % 2 == 0 else _WW_COLDNESS
    sub_sf_id = scope.names.sub_function(member)
    io = scope.layout.io_offset + byte // 2 - 1
    return [_value(scope, index, term, sub_sf_id, io, _same, wide=False)]


def _gesture_term(scope: _Scope, index: int, term: Term) -> list[State]:
    """Byte 2 holds the gesture code."""
    if term.byte_number != 2:
        return [scope.unresolved(index, NO_FIELD, term.byte_number)]
    layout = scope.layout
    io = layout.io_offset
    return [_value(scope, index, term, layout.sub_sf_id, io, _same, wide=False)]


_AMPLIFIER: Mapping[int, tuple[Member, _Convert]] = {
    2: (("sub_function_amplifier", "MAMP_AMP_SRC"), _same),
    3: (("sub_function_amplifier", "MAMP_AMP_VOL"), _same),
    4: (("sub_function_amplifier", "MAMP_AMP_BASS"), lambda raw: raw - 100),
    5: (("sub_function_amplifier", "MAMP_AMP_MID"), lambda raw: raw - 100),
    6: (("sub_function_amplifier", "MAMP_AMP_TREBLE"), lambda raw: raw - 100),
    7: (("sub_function_amplifier", "MAMP_AMP_TEMPERATURE"), lambda raw: raw - 100),
}
_TUNER: Mapping[int, tuple[Member, _Convert]] = {
    4: (("sub_function_tuner", "MAMP_TUNER_FREQ"), lambda raw: (raw + 875) / 10),
    5: (("sub_function_tuner", "MAMP_TUNER_PROG_NUM"), _same),
    6: (("sub_function_tuner", "MAMP_TUNER_RSSI"), _same),
    7: (("sub_function_tuner", "MAMP_TUNER_STEREO"), _same),
}


# The trigger type of a layout's function -> its resolver.
_RESOLVERS: Mapping[str, _Resolve] = {
    "binInOut": _per_term(_in_out_term),
    "bin": _per_term(_bin_term),
    "ScMaskInMask": _per_term(_screen_mask_term),
    "u8": _per_term(_byte_term),
    "temperature": _per_term(_word(lambda raw: (raw - 1000) / 10)),
    "i16": _per_term(_word(_same, signed=True)),
    "i16Mul10": _per_term(_word(lambda raw: raw / 10, signed=True)),
    "i16Mul100": _per_term(_word(lambda raw: raw / 100, signed=True)),
    "u16": _per_term(_word(_same)),
    "u16Mul100Plus10k": _per_term(_word(lambda raw: (raw - 10000) / 100)),
    "ampio16": _per_term(_word(lambda raw: (raw - 10000) / 10)),
    "TypeVal": _type_value,
    "u32": _int32,
    "diag": _per_term(_by_byte(_DIAGNOSTICS, wide=False)),
    "time": _per_term(_clock_term),
    "mrt": _thermostats,
    "roller": _roller,
    "scNoInMask": _per_term(_screen_number_term),
    "Rke": _per_term(_remote_term),
    "CCT": _per_term(_cct_term),
    "Gest": _per_term(_gesture_term),
    "MampAmp": _per_term(_by_byte(_AMPLIFIER, wide=False)),
    "MampTuner": _per_term(_by_byte(_TUNER, wide=False)),
}


def trigger_members() -> Iterator[Member]:
    """Every catalogue member name the resolvers use."""
    yield INPUTS
    yield OUTPUTS
    yield _MASK_SCREEN
    yield _MASK_INPUT
    for name in (*LUX_FUNCTIONS, VOLT_FUNCTION):
        yield ("special_function", name)
    fields = (
        *_CLOCK.values(),
        *_THERMOSTAT_WORDS.values(),
        *_THERMOSTAT_STATUS.values(),
        *_AMPLIFIER.values(),
        *_TUNER.values(),
    )
    for sub, _ in fields:
        yield sub
    yield from (_ROLLER_POSITION, _ROLLER_MOVEMENT, _ROLLER_SLAT, _ROLLER_LOCK)
    yield from (_SCREEN, _SCREEN_INPUT, _REMOTE_SHORT, _REMOTE_LONG, _REMOTE_NUMBER)
    yield from (_WW_POWER, _WW_COLDNESS)


def _event(record: ConditionRecord) -> EventTrigger:
    """The event a record with an event head hears.

    Only one term that tests equal on the whole of bytes 2 and 3 names a
    number, its value read as unsigned 16-bit.
    """
    terms = record.terms
    if len(terms) == 1:
        (term,) = terms
        if (
            term.byte_number == _FIRST_DATA_BYTE
            and term.mask == 0xFFFF
            and term.operator == _EQUAL
        ):
            return EventTrigger(term.value & 0xFFFF, None)
    return EventTrigger(None, NOT_EVENT_TERM)


class TriggerResolver:
    """Resolves the triggers and link members of one device list's records.

    ``trees`` holds the leaf trees of ``maps``' modules, built with
    ``catalogue``. Raises :class:`CatalogueError` when the catalogue lacks a
    member name the resolvers use.
    """

    def __init__(
        self, maps: ModuleMaps, catalogue: Catalogue, trees: LeafTrees
    ) -> None:
        self._names = check_names(catalogue, trigger_members())
        self._maps = maps
        self._catalogue = catalogue
        self._functions = frozenset(catalogue.enums["special_function"].values())
        self._trees = trees

    def unit(self, leaf: str) -> str | None:
        """The unit of the value of ``leaf``, or None when it has none."""
        address = parse_leaf_key(leaf)
        return leaf_unit(
            self._catalogue,
            self._names,
            address.sf_id,
            address.sub_sf_id,
            address.io,
        )

    def trigger(self, record: ConditionRecord) -> BroadcastTrigger | EventTrigger:
        """The leaf states a record's trigger tests, or the event it hears."""
        source = record.address
        if source is None:
            return _event(record)
        module = self._maps.source(source)
        group = _source_group(record, source)
        found = lookup(record.broadcast_type, module, self._catalogue)
        if isinstance(found, str):
            states: list[State] = [Unresolved(None, found, record.broadcast_type)]
        else:
            states = self._resolve(record, source, group, module, found)
        return BroadcastTrigger(source, module is not None, group, tuple(states))

    def links(
        self, record: ConditionRecord, table: LinkTable | None
    ) -> tuple[LinkMember | DanglingLink, ...]:
        """Each link index of a record, resolved through ``table``.

        ``table`` is the holder's link table, or None when it has none. An
        index reads the 6 bytes at that place in the table as stored.
        """
        raw = b"" if table is None else table.raw
        members: list[LinkMember | DanglingLink] = []
        for index in record.link_indices:
            chunk = raw[_ENTRY_SIZE * index : _ENTRY_SIZE * (index + 1)]
            if len(chunk) < _ENTRY_SIZE:
                members.append(DanglingLink(index))
                continue
            entry = LinkEntry(chunk)
            members.append(
                LinkMember(
                    index,
                    entry.negated,
                    entry.address,
                    self._maps.source(entry.address) is not None,
                    entry.broadcast_type,
                    entry.byte_number,
                    entry.bit,
                    self.link_state(entry),
                )
            )
        return tuple(members)

    def link_state(self, entry: LinkEntry) -> Predicate | Unresolved:
        """The single-bit leaf state that a link entry names, before its
        negation, or why it names none."""
        module = self._maps.source(entry.address)
        broadcast_type, byte, bit = entry.broadcast_type, entry.byte_number, entry.bit
        if not _FIRST_DATA_BYTE <= byte <= _LAST_DATA_BYTE or bit > 7:
            return Unresolved(None, NO_LINK_BIT, broadcast_type, byte, bit)
        found = lookup(broadcast_type, module, self._catalogue)
        if isinstance(found, str):
            return Unresolved(None, found, broadcast_type, byte, bit)
        if found.data_type == "binInOut":
            place = _in_out_place(self._names, found)
        elif found.data_type == "bin":
            place = _bin_place(found)
        else:
            return Unresolved(None, NOT_ONE_BIT, broadcast_type, byte, bit, found.via)
        spot = place(byte, bit)
        if spot is None:
            return Unresolved(None, BIT_OUTSIDE, broadcast_type, byte, bit, found.via)
        leaf = leaf_key(CAN_GROUP, entry.address, found.sf_id, *spot)
        in_tree = leaf in self._tree(module, entry.address)
        return Predicate(None, leaf, "equal", 1, None, found.via, in_tree, byte, bit)

    def link_offset(self, entry: LinkEntry) -> int:
        """The io offset that Designer does not add when it shows a link entry."""
        module = self._maps.source(entry.address)
        found = lookup(entry.broadcast_type, module, self._catalogue)
        if isinstance(found, str) or found.data_type != "bin":
            return 0
        return found.io_offset

    def _resolve(
        self,
        record: ConditionRecord,
        source: int,
        group: int,
        module: ModuleMap | None,
        layout: Layout,
    ) -> list[State]:
        def unresolved(reason: str) -> list[State]:
            return [Unresolved(None, reason, record.broadcast_type, via=layout.via)]

        sf_id = layout.sf_id
        if layout.data_type == "TypeVal":
            if record.function != _TYPE_VALUE_FUNCTION:
                return unresolved(FUNCTION_MISMATCH)
            block = record.type_value
            if block is None:
                return unresolved(SHORT_BLOCK)
            named = block.data_type
            if named not in self._functions:
                return unresolved(NO_FUNCTION)
            sf_id = named
        function = self._catalogue.special_functions.get(sf_id)
        trigger_type = None if function is None else function.trigger_type
        if trigger_type is None:
            return unresolved(NO_TRIGGER_TYPE)
        resolve = _RESOLVERS.get(trigger_type)
        if resolve is None:
            return unresolved(no_resolver(trigger_type))
        scope = _Scope(
            record,
            source,
            group,
            layout,
            sf_id,
            self._tree(module, source),
            self._names,
            self._catalogue,
        )
        return resolve(scope)

    def _tree(self, module: ModuleMap | None, source: int) -> frozenset[str]:
        """The leaf tree of ``module``, the source module at ``source``, and
        empty for none."""
        return frozenset() if module is None else self._trees.tree(module, source)
