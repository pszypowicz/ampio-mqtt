"""Link entries from leaves, and a link table that grows at its end only.

A rule names a link by its index into the module's link table, and each entry
names one bit of another module's on/off broadcast. The table reaches the
module before the rules do, so a grown table must give every index of the old
one the same meaning.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import cast

from ..errors import AmpioError
from ._catalogue import Catalogue
from ._codec import (
    ConditionRecord,
    LinkEntry,
    LinkTable,
    link_table_from_entries,
)
from ._graph_modules import LINKS_NOT_BASE64, LINKS_NOT_WHOLE
from ._leaves import LeafAddress, parse_leaf_key
from ._legacy import OUTPUTS
from ._modulemap import LeafTrees, ModuleMap, ModuleMaps
from ._triggers import (
    NOT_IN_TREE,
    Layout,
    Predicate,
    TriggerResolver,
    Unresolved,
    lookup,
    refused_source,
)

_MAX_ENTRIES = 256  # a rule stores an index as one byte
_FIRST_INPUT_BYTE = 2
_FIRST_OUTPUT_BYTE = 5


class CompileError(AmpioError, ValueError):
    """Raised for a rule that cannot be stored as asked."""


def link_entry(
    leaf: str,
    negated: bool,
    maps: ModuleMaps,
    trees: LeafTrees,
    catalogue: Catalogue,
) -> LinkEntry:
    """The entry that names ``leaf``, as the resolver reads it back.

    The entry uses the first broadcast type that carries the leaf, in the
    order of :func:`lookup`: the fixed set, then the module's map. A layout
    with an io offset does not count, because Designer reads an entry on it as
    another channel.

    Raises :class:`CompileError` for a leaf of an unknown module or of one
    without a map, for a leaf outside its module's tree, and for a leaf that
    no entry can name.
    """
    address = parse_leaf_key(leaf)
    module = leaf_source(leaf, "be linked", maps, trees)
    resolver = TriggerResolver(maps, catalogue, trees)
    enum, name = OUTPUTS
    is_output = address.sub_sf_id == catalogue.enums[enum][name]
    for broadcast_type in (*catalogue.fixed_broadcasts, *module.broadcasts):
        layout = lookup(broadcast_type, module, catalogue)
        if isinstance(layout, str) or layout.io_offset != 0:
            continue
        start = start_byte(layout, is_output)
        entry = _pack(address, negated, broadcast_type, start)
        state = resolver.link_state(entry)
        if isinstance(state, Predicate) and state.leaf == leaf:
            return entry
    raise CompileError(
        f"{leaf} cannot be linked: no on/off broadcast that starts at io 0 carries "
        "it. Set a flag from it in another rule, and link the flag"
    )


def leaf_source(leaf: str, use: str, maps: ModuleMaps, trees: LeafTrees) -> ModuleMap:
    """The module whose tree holds ``leaf``.

    Raises :class:`CompileError`, which says that the leaf cannot ``use``, when
    no module has the leaf, or when its module has no map.
    """
    mac = parse_leaf_key(leaf).mac
    module = maps.source(mac)
    if module is None:
        raise CompileError(f"{leaf} cannot {use}: no module has the leaf's mac")
    if module.refusal is not None:
        raise CompileError(f"{leaf} cannot {use}: {refused_source(module.refusal)}")
    if leaf not in trees.tree(module, mac):
        raise CompileError(f"{leaf} cannot {use}: {NOT_IN_TREE}")
    return module


def start_byte(layout: Layout, is_output: bool) -> int:
    """The byte that holds io 0 of an on/off layout. An in/out layout has fixed
    bytes, whatever its start byte says."""
    if layout.data_type == "binInOut":
        return _FIRST_OUTPUT_BYTE if is_output else _FIRST_INPUT_BYTE
    return _FIRST_INPUT_BYTE if layout.start_byte is None else layout.start_byte


def _pack(
    address: LeafAddress, negated: bool, broadcast_type: int, start: int
) -> LinkEntry:
    """The entry for an io counted from byte ``start``. An io past the data
    bytes gives an entry that does not read back as the leaf."""
    source = address.mac | negated << 31
    place = (address.io & 7) << 4 | start + (address.io >> 3)
    return LinkEntry(source.to_bytes(4, "little") + bytes([broadcast_type, place]))


def unsound(
    table: LinkTable | None,
    records: Sequence[ConditionRecord],
    resolver: TriggerResolver,
) -> str | None:
    """Why a module's link table must not grow, or None when it can.

    ``records`` are all the module's rules, and ``table`` is None when its
    field is not base64. An index past the end would take the meaning of a new
    entry. Designer drops an entry that names no on/off leaf and counts the
    others again, so one such entry, used or not, moves the ones after it.
    """
    if table is None:
        return LINKS_NOT_BASE64
    entries = table.entries
    if entries is None:
        return LINKS_NOT_WHOLE
    if len(entries) > _MAX_ENTRIES:
        return (
            f"the link table has {len(entries)} entries, and a rule can name the "
            f"first {_MAX_ENTRIES}"
        )
    for record in records:
        for index in record.link_indices:
            if index >= len(entries):
                return (
                    f"a rule names link entry {index}, and the table has {len(entries)}"
                )
    for index, entry in enumerate(entries):
        state = resolver.link_state(entry)
        if isinstance(state, Unresolved):
            return f"link entry {index} names no on/off leaf: {state.reason}"
        if not state.in_tree:
            return f"link entry {index} names no on/off leaf: {NOT_IN_TREE}"
    return None


def mixed_up(table: LinkTable, old: int, resolver: TriggerResolver) -> str | None:
    """Why Designer would mix up an entry behind the first ``old`` ones of a sound
    table with another entry, or None.

    Designer adds no io offset to the place of an entry. So it can show entries of
    two leaves as one leaf, and it then writes one of them for both.
    """
    shown: dict[tuple[LeafAddress, bool], str] = {}  # the leaf by what Designer shows
    for index, entry in enumerate(table.entries or ()):
        leaf = cast(Predicate, resolver.link_state(entry)).leaf
        address = parse_leaf_key(leaf)
        seen = replace(address, io=address.io - resolver.link_offset(entry))
        other = shown.setdefault((seen, entry.negated), leaf)
        if other != leaf and index >= old:
            return (
                f"Designer would show the new link to {leaf} and the link to {other} as "
                "the same leaf, and mix them up on its next save of the module"
            )
    return None


def extend(table: LinkTable, entries: Sequence[LinkEntry]) -> tuple[LinkTable, bytes]:
    """``table`` with the missing ones of ``entries`` at its end, and the index
    of each of ``entries``.

    The old table is a prefix of the new one. The caller checks the old table
    with :func:`unsound` first.

    Raises :class:`CompileError` for a table that is not whole and for more
    than 256 entries.
    """
    held = table.entries
    if held is None:
        raise CompileError(LINKS_NOT_WHOLE)
    grown = (*held, *(entry for entry in dict.fromkeys(entries) if entry not in held))
    if len(grown) > _MAX_ENTRIES:
        raise CompileError(
            f"the link table would have {len(grown)} entries, and a rule can name "
            f"the first {_MAX_ENTRIES}"
        )
    return link_table_from_entries(grown), bytes(grown.index(e) for e in entries)
