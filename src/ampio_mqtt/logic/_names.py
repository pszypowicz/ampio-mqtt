"""The CAN names of a module's leaves, read from its descriptions field."""

from __future__ import annotations

from collections.abc import Mapping

from ._catalogue import Catalogue, desc_id
from ._leaves import LeafAddress

_HEAD = 10


def module_names(raw: bytes) -> dict[tuple[int, int], str | None]:
    """Map (description type, io) to the record's text.

    A record is a u16 LE length that counts its 10-byte head, four u16 LE
    fields (description type, io, location, output type) and UTF-8 text. The
    first record of a pair wins, whatever its text, and "." or empty text
    reads None. Reading stops at a length below 10, at a trailing piece too
    short for a length, and at a record that runs past the field.
    """
    names: dict[tuple[int, int], str | None] = {}
    pos = 0
    while pos + 2 <= len(raw):
        length = int.from_bytes(raw[pos : pos + 2], "little")
        if length < _HEAD or pos + length > len(raw):
            break
        desc_type = int.from_bytes(raw[pos + 2 : pos + 4], "little")
        io = int.from_bytes(raw[pos + 4 : pos + 6], "little")
        text = raw[pos + _HEAD : pos + length].decode("utf-8", errors="replace")
        names.setdefault((desc_type, io), None if text in ("", ".") else text)
        pos += length
    return names


def can_name(
    names: Mapping[tuple[int, int], str | None],
    catalogue: Catalogue,
    address: LeafAddress,
) -> str | None:
    """The CAN name of a leaf, or None when it has none."""
    desc = desc_id(catalogue, address.sf_id, address.sub_sf_id)
    if desc is None:
        return None
    return names.get((desc, address.io))
