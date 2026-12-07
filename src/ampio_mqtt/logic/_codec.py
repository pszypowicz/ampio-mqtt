"""Split and join Designer's stored CAN conditions, byte for byte.

A module's conditions blob is a container of records. Each record starts with
a length byte and an action offset. :func:`split_container` cuts the blob into
records and keeps every byte it does not use as the remainder, so
:func:`join_container` rebuilds the input exactly.

A link table is a run of 6-byte entries. :class:`LinkTable` keeps the bytes as
stored and reads the entries only when the length allows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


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


def join_container(container: Container) -> bytes:
    """Rebuild the blob that :func:`split_container` read."""
    return b"".join(container.records) + container.remainder


@dataclass(frozen=True, slots=True)
class LinkEntry:
    """One 6-byte link table entry."""

    raw: bytes  # exactly 6 bytes

    def __post_init__(self) -> None:
        if len(self.raw) != 6:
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
        return len(self.raw) % 6 == 0

    @property
    def entries(self) -> tuple[LinkEntry, ...] | None:
        if not self.well_formed:
            return None
        return tuple(
            LinkEntry(self.raw[offset : offset + 6])
            for offset in range(0, len(self.raw), 6)
        )


def link_table_from_entries(entries: Sequence[LinkEntry]) -> LinkTable:
    """Join link entries into a table, the inverse of :attr:`LinkTable.entries`."""
    return LinkTable(b"".join(entry.raw for entry in entries))
