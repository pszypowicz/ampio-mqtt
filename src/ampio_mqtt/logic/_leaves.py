"""Leaf keys, and the leaves a module's supported functions give it.

A leaf is one io of a special function, or of one of its sub-functions, on
one module. Designer builds a module's leaves from its completed supported
functions.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ..errors import AmpioError
from ._catalogue import Catalogue
from ._legacy import SupportedFunction

# The mac group of every module in the device list.
CAN_GROUP = 0

_DECIMAL = "(0|[1-9][0-9]*)"
_LEAF_KEY = re.compile(
    rf"leaf_{_DECIMAL}_(0|[1-9a-f][0-9a-f]*)_{_DECIMAL}_{_DECIMAL}_{_DECIMAL}"
)


class LeafKeyError(AmpioError, ValueError):
    """Raised when a string is not a leaf key."""


@dataclass(frozen=True, slots=True)
class LeafAddress:
    """The fields of a leaf key."""

    group: int  # the mac group
    mac: int
    sf_id: int
    sub_sf_id: int
    io: int  # counted from 0


def leaf_key(group: int, mac: int, sf_id: int, sub_sf_id: int, io: int) -> str:
    """The key of a leaf: the mac group, the mac in lower-case hex without
    padding, then the function, the sub-function and the io counted from 0."""
    return f"leaf_{group}_{mac:x}_{sf_id}_{sub_sf_id}_{io}"


def parse_leaf_key(key: str) -> LeafAddress:
    """The fields of ``key``, the inverse of :func:`leaf_key`.

    Raises :class:`LeafKeyError` for any string that :func:`leaf_key` does
    not give for non-negative fields.
    """
    match = _LEAF_KEY.fullmatch(key)
    if match is None:
        raise LeafKeyError(f"{key!r} is not a leaf key")
    group, mac, sf_id, sub_sf_id, io = match.groups()
    return LeafAddress(int(group), int(mac, 16), int(sf_id), int(sub_sf_id), int(io))


def leaf_tree(
    user_mac: int, supported: Sequence[SupportedFunction], catalogue: Catalogue
) -> frozenset[str]:
    """Every leaf key that a module's completed supported functions give it,
    in the CAN mac group.

    An entry gives nothing when the catalogue lacks its function or marks it
    unused. Otherwise it gives ``count`` leaves of the function itself, unless
    the function is marked not a leaf, and each ``(sub-function, count)`` pair
    gives ``count`` leaves of a sub-function the catalogue has and does not
    mark not a leaf.
    """
    keys: set[str] = set()
    for entry in supported:
        function = catalogue.special_functions.get(entry.sf_id)
        if function is None or function.unused:
            continue
        if not function.not_a_leaf:
            keys.update(
                leaf_key(CAN_GROUP, user_mac, entry.sf_id, 0, io)
                for io in range(entry.count)
            )
        for sub_id, count in entry.sub_counts:
            sub = function.sub_functions.get(sub_id)
            if sub is not None and not sub.not_a_leaf:
                keys.update(
                    leaf_key(CAN_GROUP, user_mac, entry.sf_id, sub_id, io)
                    for io in range(count)
                )
    return frozenset(keys)
