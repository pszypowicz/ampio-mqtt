"""Split and join Designer's stored CAN conditions, byte for byte.

A module's conditions blob is a container of records. Each record starts with
a length byte and an action offset. :func:`split_container` cuts the blob into
records and keeps every byte it does not use as the remainder, so
:func:`join_container` rebuilds the input exactly.

A link table is a run of 6-byte entries. :class:`LinkTable` keeps the bytes as
stored and reads the entries only when the length allows.

A condition record is held as its raw field slices. :func:`decode_record`
places the fields, :func:`encode_record` concatenates them, and every
interpreted value is a property over the raw fields.

:func:`build_record` makes a record from meaningful values, and
:func:`description_key` computes the key Designer stores for a condition's
description row.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal

_ENTRY_SIZE = 6


class CodecError(Exception):
    """Bytes that do not form the structure asked for."""


class Stop(StrEnum):
    """Why :func:`split_container` stopped reading records."""

    END = "end"  # the walk reached the end of the blob
    TERMINATOR = "terminator"  # a length byte of 0 or 255
    # a missing or invalid action offset, or a record past the blob
    BOUNDARY = "boundary"


@dataclass(frozen=True, slots=True)
class Container:
    """The records of a conditions blob and the bytes after them."""

    records: tuple[bytes, ...]
    remainder: bytes  # every byte after the last record, the stop byte included
    stop: Stop
    stop_offset: int  # where the walk stopped: len(blob) - len(remainder)


def split_container(blob: bytes) -> Container:
    """Split a conditions blob into records, stopping at the first record that
    does not fit the container layout."""
    records: list[bytes] = []
    pos = 0
    while True:
        if pos == len(blob):
            stop = Stop.END
            break
        length = blob[pos]
        if length in (0, 255):
            stop = Stop.TERMINATOR
            break
        if pos + 1 == len(blob):
            stop = Stop.BOUNDARY
            break
        action = blob[pos + 1]
        if action == 0 or action > length:
            stop = Stop.BOUNDARY
            break
        if pos + length > len(blob):
            stop = Stop.BOUNDARY
            break
        records.append(blob[pos : pos + length])
        pos += length
    return Container(
        records=tuple(records),
        remainder=blob[pos:],
        stop=stop,
        stop_offset=pos,
    )


def without_terminator(blob: bytes) -> bytes:
    """A conditions blob without its terminator. A blob with other bytes behind the
    terminator stays whole."""
    found = split_container(blob)
    ends = found.stop is Stop.TERMINATOR and len(found.remainder) == 1
    return blob[:-1] if ends else blob


def join_container(container: Container) -> bytes:
    """Rebuild the blob that :func:`split_container` read."""
    return b"".join(container.records) + container.remainder


@dataclass(frozen=True, slots=True)
class LinkEntry:
    """One 6-byte link table entry."""

    raw: bytes  # exactly 6 bytes

    def __post_init__(self) -> None:
        if len(self.raw) != _ENTRY_SIZE:
            raise CodecError(f"a link entry is 6 bytes, got {len(self.raw)}")

    @property
    def address(self) -> int:
        b0, b1, b2, b3, _, _ = self.raw
        return (b3 & 31) << 24 | b2 << 16 | b1 << 8 | b0

    @property
    def negated(self) -> bool:
        return bool(self.raw[3] & 0x80)

    @property
    def broadcast_type(self) -> int:
        return self.raw[4]

    @property
    def byte_number(self) -> int:
        return self.raw[5] & 15

    @property
    def bit(self) -> int:
        return self.raw[5] >> 4


@dataclass(frozen=True, slots=True)
class LinkTable:
    """A module's link table, kept as stored."""

    raw: bytes  # kept whole even when the length is not a multiple of 6

    @property
    def well_formed(self) -> bool:
        return len(self.raw) % _ENTRY_SIZE == 0

    @property
    def entries(self) -> tuple[LinkEntry, ...] | None:
        if not self.well_formed:
            return None
        return tuple(
            LinkEntry(self.raw[offset : offset + _ENTRY_SIZE])
            for offset in range(0, len(self.raw), _ENTRY_SIZE)
        )


def link_table_from_entries(entries: Sequence[LinkEntry]) -> LinkTable:
    """Join link entries into a table, the inverse of :attr:`LinkTable.entries`."""
    return LinkTable(b"".join(entry.raw for entry in entries))


# Middle function (flags >> 4) -> width of the tail before the action head.
MIDDLE_TAIL: Mapping[int, int] = {
    0: 0,
    1: 2,
    2: 4,
    3: 1,
    4: 0,
    5: 2,
    6: 0,
    7: 4,
    8: 6,
    9: 1,
    10: 0,
    11: 0,
    12: 0,
    13: 0,
    14: 0,
    15: 0,
}

# Middle function -> how many bytes Designer reads from the end of the tail.
MIDDLE_READ: Mapping[int, int] = {
    0: 0,
    1: 1,
    2: 2,
    3: 0,
    4: 0,
    5: 1,
    6: 0,
    7: 2,
    8: 3,
    9: 1,
    10: 0,
    11: 0,
    12: 0,
    13: 0,
    14: 0,
    15: 0,
}

# Broadcast function -> its name. Designer names 0-7, and every other value
# reads unknown_<n>.
BROADCAST_FUNCTION_NAMES: Mapping[int, str] = {
    0: "and1byte",
    1: "or1byte",
    2: "and2ubyte",
    3: "or2ubyte",
    4: "and2byte",
    5: "or2byte",
    6: "typeVal",
    7: "i32",
    **{function: f"unknown_{function}" for function in range(8, 256)},
}

# Middle function -> its name. Designer names 0-9, and 10-15 read unknown_<n>.
MIDDLE_FUNCTION_NAMES: Mapping[int, str] = {
    0: "simple",
    1: "aboveTime",
    2: "counter",
    3: "differentPrevState",
    4: "negation",
    5: "belowTime",
    6: "event",
    7: "eventCnt",
    8: "aboveTimeLong",
    9: "differentPrev",
    **{middle: f"unknown_{middle}" for middle in range(10, 16)},
}

# Operator -> its name. A term operator is 0-7 and a block operator is a byte.
# Designer names 0-6, and every other value reads unknown_<n>.
OPERATOR_NAMES: Mapping[int, str] = {
    0: "equal",
    1: "less",
    2: "greater",
    3: "notEqual",
    4: "any",
    5: "greaterEqual",
    6: "lessEqual",
    **{operator: f"unknown_{operator}" for operator in range(7, 256)},
}

_OR_FUNCTIONS = (1, 3, 5)
_SIGNED_FUNCTIONS = (4, 5)

_FLAG_EXTRA = 8
_FLAG_ID_OR_LINKS = 4
_FLAG_ID = 2
_FLAG_LINK_BYTE = 1
_FUNCTION_TYPE_VALUE = 6
_FUNCTION_INT32 = 7
_MIDDLE_EVENT_COUNT = 7
_BLOCK_SIZE = 6


@dataclass(frozen=True, slots=True)
class Term:
    """One term of a broadcast condition."""

    operator: int  # header bits 4-6
    byte_number: int  # header bits 0-3
    last: bool  # header bit 7
    mask: int
    value: int  # signed for functions 4 and 5


@dataclass(frozen=True, slots=True)
class TypeValue:
    """The block of broadcast function 6."""

    data_type: int
    data_number: int
    value_type: int
    operator: int
    value: int  # s16


@dataclass(frozen=True, slots=True)
class Int32Value:
    """The block of broadcast function 7."""

    data_number: int
    operator: int
    value: int  # s32


def _head_width(first: int) -> int:
    return 1 if first & 0x40 else 4


def _action_head_width(first: int) -> int:
    return 2 if first & 0xF0 == 0xF0 else 1


@dataclass(frozen=True, slots=True)
class ConditionRecord:
    """One stored condition record as its raw field slices.

    The constructor refuses fields that disagree with the flags or with the
    width rules, and a record over 254 bytes (255 is the container terminator),
    so every instance encodes to bytes that decode back to it.
    """

    flags: int
    extra_count: int | None  # the raw count byte, present exactly when flags & 8
    head: bytes  # 1 byte when head[0] & 0x40, else 4
    broadcast_type: int
    extra_types: bytes  # min(extra_count, 2) bytes
    id_bytes: bytes  # 2 bytes when flags & 4 and flags & 2, else empty
    link_byte: int | None  # present exactly when flags & 4 and flags & 1
    link_indices: bytes  # link_byte & 15 bytes
    function: int
    data: bytes
    tail: bytes  # MIDDLE_TAIL[flags >> 4] bytes
    action_head: bytes  # 2 bytes when action_head[0] & 0xF0 == 0xF0, else 1
    action_data: bytes

    def __post_init__(self) -> None:
        for name, number in (
            ("flags", self.flags),
            ("extra_count", self.extra_count),
            ("broadcast_type", self.broadcast_type),
            ("link_byte", self.link_byte),
            ("function", self.function),
        ):
            if number is not None and not 0 <= number <= 255:
                raise CodecError(f"{name} must be 0-255, got {number}")
        if (self.extra_count is not None) != bool(self.flags & _FLAG_EXTRA):
            raise CodecError(
                "the extra-type count must be present exactly when flags & 8"
            )
        count = 0 if self.extra_count is None else self.extra_count
        if len(self.extra_types) != min(count, 2):
            raise CodecError("the extra types must be min(count, 2) bytes")
        if not self.head or len(self.head) != _head_width(self.head[0]):
            raise CodecError("the head must be 1 byte for an event and 4 for a mac")
        has_id = bool(self.flags & _FLAG_ID_OR_LINKS and self.flags & _FLAG_ID)
        if len(self.id_bytes) != (2 if has_id else 0):
            raise CodecError(
                "the id must be 2 bytes exactly when flags & 4 and flags & 2"
            )
        has_link = bool(self.flags & _FLAG_ID_OR_LINKS and self.flags & _FLAG_LINK_BYTE)
        if (self.link_byte is not None) != has_link:
            raise CodecError(
                "the link byte must be present exactly when flags & 4 and flags & 1"
            )
        indices = 0 if self.link_byte is None else self.link_byte & 15
        if len(self.link_indices) != indices:
            raise CodecError("the link indices must be link_byte & 15 bytes")
        if len(self.tail) != MIDDLE_TAIL[self.flags >> 4]:
            raise CodecError("the tail width must match the middle function")
        if not self.action_head or len(self.action_head) != _action_head_width(
            self.action_head[0]
        ):
            raise CodecError("the action head must be 2 bytes when escaped, else 1")
        if self.length > 254:
            raise CodecError(f"a record is at most 254 bytes, got {self.length}")

    @property
    def middle_function(self) -> int:
        """The middle function, flags >> 4."""
        return self.flags >> 4

    @property
    def combine(self) -> Literal["and", "or"]:
        """How the term predicates join: ``"or"`` for broadcast functions 1, 3
        and 5, ``"and"`` for every other function."""
        return "or" if self.function in _OR_FUNCTIONS else "and"

    @property
    def signed_terms(self) -> bool:
        """True for broadcast functions 4 and 5, whose 2-byte terms are signed."""
        return self.function in _SIGNED_FUNCTIONS

    @property
    def disabled(self) -> bool:
        """True when the head has bit 7 set."""
        return bool(self.head[0] & 0x80)

    @property
    def is_event(self) -> bool:
        """True when the head has bit 6 set, which makes it a 1-byte event head."""
        return bool(self.head[0] & 0x40)

    @property
    def address(self) -> int | None:
        """The 29-bit trigger address. None for an event head."""
        if self.is_event:
            return None
        return (
            (self.head[0] & 31) << 24
            | self.head[1] << 16
            | self.head[2] << 8
            | self.head[3]
        )

    @property
    def id(self) -> int | None:
        """The u16 little-endian id. None without id bytes."""
        if not self.id_bytes:
            return None
        return self.id_bytes[0] | self.id_bytes[1] << 8

    @property
    def group(self) -> int | None:
        """The id masked to 10 bits. None without an id."""
        identifier = self.id
        return None if identifier is None else identifier & 1023

    @property
    def links_or(self) -> bool:
        """True when the link byte has bit 4 set. False without a link byte."""
        return self.link_byte is not None and bool(self.link_byte & 0x10)

    @property
    def terms(self) -> tuple[Term, ...]:
        """The broadcast terms.

        Empty when the data is not a whole number of terms or the function has
        none.
        """
        if self.function > 5:
            return ()
        size = 3 if self.function < 2 else 5
        data = self.data
        if len(data) % size:
            return ()
        signed = self.signed_terms
        terms: list[Term] = []
        for offset in range(0, len(data), size):
            header = data[offset]
            if size == 3:
                mask = data[offset + 1]
                value = data[offset + 2]
            else:
                mask = data[offset + 1] | data[offset + 2] << 8
                value = int.from_bytes(
                    data[offset + 3 : offset + 5], "little", signed=signed
                )
            terms.append(
                Term(
                    operator=(header >> 4) & 7,
                    byte_number=header & 15,
                    last=bool(header & 0x80),
                    mask=mask,
                    value=value,
                )
            )
        return tuple(terms)

    @property
    def type_value(self) -> TypeValue | None:
        """The function 6 block.

        None for another function or a data length other than 6.
        """
        if self.function != _FUNCTION_TYPE_VALUE or len(self.data) != _BLOCK_SIZE:
            return None
        data = self.data
        return TypeValue(
            data_type=data[0],
            data_number=data[1],
            value_type=data[2],
            operator=data[3],
            value=int.from_bytes(data[4:6], "little", signed=True),
        )

    @property
    def int32_value(self) -> Int32Value | None:
        """The function 7 block.

        None for another function or a data length other than 6.
        """
        if self.function != _FUNCTION_INT32 or len(self.data) != _BLOCK_SIZE:
            return None
        data = self.data
        return Int32Value(
            data_number=data[0],
            operator=data[1],
            value=int.from_bytes(data[2:6], "little", signed=True),
        )

    @property
    def event_number(self) -> int | None:
        """None for a mac head. The first term's value, or -1 without terms.

        -1 is also a real value under functions 4 and 5, so test ``terms`` for
        emptiness to tell "no term" apart.
        """
        if not self.is_event:
            return None
        terms = self.terms
        return terms[0].value if terms else -1

    @property
    def middle_values(self) -> bytes:
        """The last MIDDLE_READ bytes of the tail."""
        read = MIDDLE_READ[self.middle_function]
        return self.tail[len(self.tail) - read :]

    @property
    def middle_unverified(self) -> bool:
        """True for middle function 7, which Designer never interprets."""
        return self.middle_function == _MIDDLE_EVENT_COUNT

    @property
    def middle_seconds(self) -> float | None:
        """Seconds for middle functions 1, 2, 5 and 8, else None."""
        function = self.middle_function
        if function in (1, 5):
            return self.tail[-1] / 10
        if function == 2:
            return self.tail[-2] / 10
        if function == 8:
            tail = self.tail
            return (tail[-1] << 16 | tail[-2] << 8 | tail[-3]) / 100
        return None

    @property
    def middle_count(self) -> int | None:
        """The counter of middle function 2, else None."""
        return self.tail[-1] if self.middle_function == 2 else None

    @property
    def destination(self) -> int:
        """256 | action_head[1] for an escaped head, else action_head[0] & 0xF0."""
        if len(self.action_head) == 2:
            return 256 | self.action_head[1]
        return self.action_head[0] & 0xF0

    @property
    def action_function(self) -> int:
        """The low nibble of the first action head byte."""
        return self.action_head[0] & 15

    @property
    def action_offset(self) -> int:
        """The offset of the action head, as written to the A byte."""
        return (
            3
            + (self.extra_count is not None)
            + len(self.head)
            + 1
            + len(self.extra_types)
            + len(self.id_bytes)
            + (self.link_byte is not None)
            + len(self.link_indices)
            + 1
            + len(self.data)
            + len(self.tail)
        )

    @property
    def length(self) -> int:
        """The total encoded length, as written to the L byte."""
        return self.action_offset + len(self.action_head) + len(self.action_data)


def decode_record(raw: bytes) -> ConditionRecord:
    """Place the fields of one stored record, or raise :class:`CodecError`."""
    if len(raw) < 3:
        raise CodecError(f"short record: {len(raw)} bytes")
    if raw[0] != len(raw):
        raise CodecError(f"length byte {raw[0]} does not match {len(raw)} bytes")
    action = raw[1]
    flags = raw[2]
    if action >= len(raw):
        raise CodecError(f"no action head: offset {action} in {len(raw)} bytes")
    end = action - MIDDLE_TAIL[flags >> 4]
    if end < 3:
        raise CodecError("trigger past the tail: tail width")
    if raw[action] & 0xF0 == 0xF0 and action + 1 == len(raw):
        raise CodecError("cut action head")

    pos = 3

    def take(width: int, field: str) -> bytes:
        nonlocal pos
        if pos + width > end:
            raise CodecError(f"trigger past the tail: {field}")
        taken = raw[pos : pos + width]
        pos += width
        return taken

    extra_count: int | None = None
    if flags & _FLAG_EXTRA:
        extra_count = take(1, "extra count")[0]
    first = take(1, "head")
    pos -= 1
    head = take(_head_width(first[0]), "head")
    broadcast_type = take(1, "broadcast type")[0]
    extra_types = take(min(extra_count or 0, 2), "extra types")
    id_bytes = b""
    link_byte: int | None = None
    if flags & _FLAG_ID_OR_LINKS:
        if flags & _FLAG_ID:
            id_bytes = take(2, "id")
        if flags & _FLAG_LINK_BYTE:
            link_byte = take(1, "link byte")[0]
    link_indices = take((link_byte or 0) & 15, "link indices")
    function = take(1, "function")[0]
    data = raw[pos:end]
    tail = raw[end:action]
    head_width = _action_head_width(raw[action])
    return ConditionRecord(
        flags=flags,
        extra_count=extra_count,
        head=head,
        broadcast_type=broadcast_type,
        extra_types=extra_types,
        id_bytes=id_bytes,
        link_byte=link_byte,
        link_indices=link_indices,
        function=function,
        data=data,
        tail=tail,
        action_head=raw[action : action + head_width],
        action_data=raw[action + head_width :],
    )


def encode_record(record: ConditionRecord) -> bytes:
    """Concatenate the fields of a record, deriving the length and action offset."""
    parts = [
        bytes([record.flags]),
        b"" if record.extra_count is None else bytes([record.extra_count]),
        record.head,
        bytes([record.broadcast_type]),
        record.extra_types,
        record.id_bytes,
        b"" if record.link_byte is None else bytes([record.link_byte]),
        record.link_indices,
        bytes([record.function]),
        record.data,
        record.tail,
        record.action_head,
        record.action_data,
    ]
    return bytes([record.length, record.action_offset]) + b"".join(parts)


@dataclass(frozen=True, slots=True)
class TermSpec:
    """One term to write, in meaningful values."""

    operator: int  # 0-7
    byte_number: int  # 0-15
    mask: int
    value: int


def _term_bytes(function: int, terms: Sequence[TermSpec]) -> bytes:
    wide = function >= 2
    mask_max = 0xFFFF if wide else 255
    value_range = range(-32768, 32768) if function >= 4 else range(mask_max + 1)
    out = bytearray()
    for index, term in enumerate(terms):
        if not 0 <= term.operator <= 7:
            raise CodecError(f"a term operator must be 0-7, got {term.operator}")
        if not 0 <= term.byte_number <= 15:
            raise CodecError(f"a term byte number must be 0-15, got {term.byte_number}")
        if not 0 <= term.mask <= mask_max:
            raise CodecError(f"a term mask must be 0-{mask_max}, got {term.mask}")
        if term.value not in value_range:
            raise CodecError(
                f"a term value must be {value_range.start} to "
                f"{value_range.stop - 1}, got {term.value}"
            )
        header = term.operator << 4 | term.byte_number
        if index == len(terms) - 1:
            header |= 0x80
        out.append(header)
        out.append(term.mask & 255)
        if wide:
            out.append(term.mask >> 8 & 255)
        out.append(term.value & 255)
        if wide:
            out.append(term.value >> 8 & 255)
    return bytes(out)


def _check_range(name: str, low: int, high: int, number: int) -> None:
    if not low <= number <= high:
        raise CodecError(f"the {name} must be {low} to {high}, got {number}")


def _data_bytes(
    function: int,
    terms: Sequence[TermSpec],
    type_value: TypeValue | None,
    int32_value: Int32Value | None,
) -> bytes:
    if type_value is not None and function != _FUNCTION_TYPE_VALUE:
        raise CodecError("a type value belongs to function 6 only")
    if int32_value is not None and function != _FUNCTION_INT32:
        raise CodecError("an int32 value belongs to function 7 only")
    if terms and function > 5:
        raise CodecError("terms belong to functions 0 to 5 only")
    if function <= 5:
        return _term_bytes(function, terms)
    if function == _FUNCTION_TYPE_VALUE:
        if type_value is None:
            raise CodecError("function 6 needs a type value")
        _check_range("type value data_type", 0, 255, type_value.data_type)
        _check_range("type value data_number", 0, 255, type_value.data_number)
        _check_range("type value value_type", 0, 255, type_value.value_type)
        _check_range("type value operator", 0, 255, type_value.operator)
        _check_range("type value value", -32768, 32767, type_value.value)
        return bytes(
            [
                type_value.data_type,
                type_value.data_number,
                type_value.value_type,
                type_value.operator,
            ]
        ) + type_value.value.to_bytes(2, "little", signed=True)
    if function == _FUNCTION_INT32:
        if int32_value is None:
            raise CodecError("function 7 needs an int32 value")
        _check_range("int32 value data_number", 0, 255, int32_value.data_number)
        _check_range("int32 value operator", 0, 255, int32_value.operator)
        _check_range("int32 value value", -(2**31), 2**31 - 1, int32_value.value)
        return bytes(
            [int32_value.data_number, int32_value.operator]
        ) + int32_value.value.to_bytes(4, "little", signed=True)
    return b""


def _ticks(seconds: float, per_second: int, limit: int) -> int:
    scaled = seconds * per_second
    if not 0 <= scaled < limit + 1:
        raise CodecError(
            f"seconds must be 0 or more and below {(limit + 1) / per_second}, "
            f"got {seconds}"
        )
    return int(scaled)


def _tail_bytes(
    middle: int,
    function: int,
    seconds: float | None,
    count: int | None,
) -> bytes:
    if middle == _MIDDLE_EVENT_COUNT:
        raise CodecError("middle function 7 has no tail Designer can read back")
    if middle not in (1, 2, 5, 8):
        if seconds is not None:
            raise CodecError(f"middle function {middle} has no seconds, got {seconds}")
        if count is not None:
            raise CodecError(f"middle function {middle} has no count, got {count}")
    elif seconds is None:
        raise CodecError(f"middle function {middle} needs seconds")
    elif middle == 2:
        if count is None:
            raise CodecError("middle function 2 needs a count")
        _check_range("count", 0, 255, count)
    elif count is not None:
        raise CodecError(f"middle function {middle} has no count, got {count}")

    if seconds is not None:
        if middle == 2:
            return bytes([0, 0, _ticks(seconds, 10, 255), count or 0])
        if middle == 8:
            return bytes(3) + _ticks(seconds, 100, 0xFFFFFF).to_bytes(3, "little")
        return bytes([0, _ticks(seconds, 10, 255)])
    if middle == 9:
        return bytes([2 if 2 <= function <= 5 else 1])
    if middle == 3:
        return b"\x00"
    return b""


def build_record(
    *,
    trigger: int | None,
    disabled: bool = False,
    broadcast_type: int,
    extra_types: bytes = b"",
    id: int | None = None,
    links: bytes | None = None,
    links_or: bool = False,
    function: int,
    terms: Sequence[TermSpec] = (),
    type_value: TypeValue | None = None,
    int32_value: Int32Value | None = None,
    middle_function: int = 0,
    middle_seconds: float | None = None,
    middle_count: int | None = None,
    destination: int,
    action_function: int,
    action_data: bytes = b"",
) -> ConditionRecord:
    """Make a record from meaningful values, as Designer's serializer does.

    Raises :class:`CodecError` for any input the record cannot carry unchanged,
    so every accepted argument reads back as given. Fractional seconds are
    truncated to whole ticks as Designer's editor does, so a decoded
    ``middle_seconds`` can rebuild one tick short.
    """
    _check_range("middle function", 0, 15, middle_function)
    if len(extra_types) > 2:
        raise CodecError("at most 2 extra types")
    if links is not None and not 1 <= len(links) <= 15:
        raise CodecError("a link list holds 1 to 15 indices")
    if links_or and links is None:
        raise CodecError("links_or needs a link list")
    if trigger is not None and not 0 <= trigger <= 0x1FFFFFFF:
        raise CodecError(f"the trigger must be a 29-bit address, got {trigger}")
    if id is not None:
        _check_range("id", 0, 0xFFFF, id)
    _check_range("action function", 0, 15, action_function)
    _check_range("destination", 0, 511, destination)

    flags = middle_function << 4
    if links is not None:
        flags |= _FLAG_LINK_BYTE | _FLAG_ID_OR_LINKS
    if id is not None:
        flags |= _FLAG_ID | _FLAG_ID_OR_LINKS
    if extra_types:
        flags |= _FLAG_EXTRA

    if trigger is None:
        head = bytes([0xC0 if disabled else 0x40])
    else:
        head = bytes(
            [
                (trigger >> 24) & 31 | (0x80 if disabled else 0),
                (trigger >> 16) & 255,
                (trigger >> 8) & 255,
                trigger & 255,
            ]
        )

    link_byte: int | None = None
    if links is not None:
        link_byte = len(links) | (0x10 if links_or else 0)

    if destination & 256:
        action_head = bytes([0xF0 | action_function, destination & 255])
    elif destination & 15:
        raise CodecError(
            f"a short destination must have a zero low nibble, got {destination:#x}"
        )
    elif destination == 0xF0:
        raise CodecError(f"a short destination cannot be 0xF0, got {destination:#x}")
    else:
        action_head = bytes([destination | action_function])

    return ConditionRecord(
        flags=flags,
        extra_count=len(extra_types) if extra_types else None,
        head=head,
        broadcast_type=broadcast_type,
        extra_types=extra_types,
        id_bytes=b"" if id is None else id.to_bytes(2, "little"),
        link_byte=link_byte,
        link_indices=b"" if links is None else links,
        function=function,
        data=_data_bytes(function, terms, type_value, int32_value),
        tail=_tail_bytes(middle_function, function, middle_seconds, middle_count),
        action_head=action_head,
        action_data=action_data,
    )


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def description_key(record: ConditionRecord, link_table: LinkTable | None) -> str:
    """The key Designer stores for the description row of a condition.

    The record id and the link indices are zeroed in the trigger part, and the
    link table entries the indices name follow. A missing or malformed table
    adds no entries, and an index past the table adds nothing.
    """
    zeroed = replace(
        record,
        id_bytes=bytes(len(record.id_bytes)),
        link_indices=bytes(len(record.link_indices)),
    )
    raw = encode_record(zeroed)
    offset = record.action_offset
    parts = ["0", _b64(raw[2:offset]), _b64(raw[offset:])]
    if link_table is not None and link_table.well_formed:
        for index in record.link_indices:
            entry = link_table.raw[_ENTRY_SIZE * index : _ENTRY_SIZE * (index + 1)]
            if len(entry) == _ENTRY_SIZE:
                parts.append(_b64(entry))
    return "|".join(parts)
