"""The graph's sections that the device entries give: the modules and the leaves.

An entry that is an object with a non-negative integer factory mac no earlier
entry has gives one module item. Every other entry gives one unsupported entry. A leaf
takes its module from its user mac, its names from the catalogue, its CAN
name from that module's descriptions field, and ``in_tree`` from that module's
leaf tree.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._catalogue import Catalogue, is_kind
from ._codec import LinkTable
from ._graph_conditions import JsonObject, written_mac
from ._leaves import CAN_GROUP, parse_leaf_key
from ._modulemap import LeafTrees, ModuleMap, build_module_maps
from ._names import can_name, module_names

# Adds an unsupported entry: the module's mac, the record's ordinal, the byte
# offset and the reason, each None where it does not apply.
type Report = Callable[[str | None, int | None, int | None, str], None]

# The reasons of a module's unsupported entries.
PROTOCOL_25 = "protocol 25 condition container"
NO_CONDITIONS = "the conditions field is missing"
CONDITIONS_NOT_BASE64 = "the conditions field is not base64"
LINKS_NOT_BASE64 = "the linkedConditions field is not base64"
LINKS_NOT_WHOLE = "the link table is not a whole number of entries"
DESCRIPTIONS_NOT_BASE64 = "the descriptions field is not base64"
# The ones that leave the rules of the module readable.
RULES_READ = frozenset({LINKS_NOT_BASE64, LINKS_NOT_WHOLE, DESCRIPTIONS_NOT_BASE64})


def base64_bytes(value: object) -> bytes | None:
    """The bytes of a base64 string, or None for any other value."""
    if not isinstance(value, str):
        return None
    try:
        return base64.b64decode(value, validate=True)
    except ValueError:
        return None


def link_table(row: Mapping[str, Any]) -> LinkTable | None:
    """A device entry's link table: empty without the field, and None when the
    field is not base64."""
    if "linkedConditions" not in row:
        return LinkTable(b"")
    raw = base64_bytes(row["linkedConditions"])
    return None if raw is None else LinkTable(raw)


@dataclass(frozen=True, slots=True)
class ModuleEntry:
    """A device entry that gives a module item."""

    map: ModuleMap
    mac: str  # the written factory mac
    item: JsonObject  # the module item; the caller counts its conditions
    blob: bytes | None  # the conditions blob; None when it is not decoded
    table: LinkTable | None  # the entry's own link table
    key_table: LinkTable | None  # the link table its description keys read


class DeviceEntries:
    """The device list's entries and their maps.

    ``trees`` holds the leaf trees of the entries' modules, built with
    ``catalogue``. Raises :class:`CatalogueError` when the catalogue lacks a
    member name the module maps use.
    """

    def __init__(
        self,
        devices: Sequence[object],
        catalogue: Catalogue,
        trees: LeafTrees,
        report: Report,
    ) -> None:
        self.maps = build_module_maps(devices, catalogue)
        self._catalogue = catalogue
        self._trees = trees
        self._report = report
        self._rows: dict[int, Mapping[str, Any]] = {
            index: row for index, row in enumerate(devices) if isinstance(row, dict)
        }
        # A value names its last member, as a compiled enum's reverse map does.
        self._members = {
            value: name for name, value in catalogue.enums["special_function"].items()
        }
        self._names: dict[int, Mapping[tuple[int, int], str | None]] = {}

    def entry(self, module: ModuleMap) -> ModuleEntry | None:
        """Report what one device entry cannot give, and return its module
        item, or None when the entry gives none."""
        index, factory = module.index, module.factory_mac
        row = self._rows.get(index)
        if row is None:
            self._report(None, None, None, f"device entry {index} is not an object")
            return None
        if factory is None:
            self._report(None, None, None, f"device entry {index} has no factory mac")
            return None
        mac = written_mac(factory)
        if self.maps.by_factory_mac[factory] is not module:
            reason = f"device entry {index} repeats the factory mac {mac}"
            self._report(None, None, None, reason)
            return None
        user = module.user_mac
        blob = base64_bytes(row.get("conditions"))
        undecoded = undecoded_rules(row)
        table = link_table(row)
        entries = None if table is None else table.entries
        item: JsonObject = {
            "mac": mac,
            "user_mac": None if user is None else written_mac(user),
            "name": _name(row),
            "type": _integer(row, "typ"),
            "protocol": _integer(row, "protocol"),
            "decoded": undecoded is None,
            "map_refusal": module.refusal,
            "user_mac_unique": user is None or len(self.maps.by_user_mac[user]) == 1,
            "condition_bytes": 0 if blob is None else len(blob),
            "condition_capacity": _integer(row, "conditionsMemSize"),
            "conditions": 0,
            "links": None if entries is None else len(entries),
            "capabilities": _capabilities(module),
        }
        if undecoded is not None:
            self._report(mac, None, None, undecoded)
        if table is None:
            self._report(mac, None, None, LINKS_NOT_BASE64)
        elif entries is None:
            self._report(mac, None, None, LINKS_NOT_WHOLE)
        if "descriptions" in row and base64_bytes(row["descriptions"]) is None:
            self._report(mac, None, None, DESCRIPTIONS_NOT_BASE64)
        key_table = table if user is None else self._key_table(user)
        blob = None if undecoded is not None else blob
        return ModuleEntry(module, mac, item, blob, table, key_table)

    def _key_table(self, user_mac: int) -> LinkTable | None:
        """The link table of the first entry with ``user_mac``."""
        first = self.maps.by_user_mac[user_mac][0]
        return link_table(self._rows[first.index])

    def leaves(
        self, named: Collection[str], objects: Mapping[str, Sequence[str]]
    ) -> JsonObject:
        """Each leaf named in ``named`` or by an object, by key. ``objects``
        holds the ids of the objects on each leaf key, ascending."""
        return {
            key: self._leaf(key, objects.get(key, ()))
            for key in sorted({*named, *objects})
        }

    def _leaf(self, key: str, objects: Sequence[str]) -> JsonObject:
        """One leaf. ``in_tree`` is null when its module's map was refused, and
        false without a module."""
        address = parse_leaf_key(key)
        source = self.maps.source(address.mac) if address.group == CAN_GROUP else None
        module = name = None
        in_tree: bool | None = False
        # Only the entry that gives a module item names it. An entry that
        # repeats a factory mac gives no item, so its leaves name no module.
        if (
            source is not None
            and (factory := source.factory_mac) is not None
            and self.maps.by_factory_mac[factory] is source
        ):
            module = written_mac(factory)
            names = self._module_names(source.index)
            name = can_name(names, self._catalogue, address)
            if source.refusal is None:
                in_tree = key in self._trees.tree(source, address.mac)
            else:
                in_tree = None
        member = self._members.get(address.sf_id)
        function = self._catalogue.special_functions.get(address.sf_id)
        sub = None
        if member is not None and function is not None:
            sub = function.sub_functions.get(address.sub_sf_id)
        return {
            "module": module,
            "function": member,
            "sub_function": None if sub is None else sub.name,
            "channel": address.io,
            "objects": list(objects),
            "can_name": name,
            "in_tree": in_tree,
        }

    def _module_names(self, index: int) -> Mapping[tuple[int, int], str | None]:
        """The CAN names in one entry's descriptions field. A field that is
        missing or not base64 gives none."""
        names = self._names.get(index)
        if names is None:
            raw = base64_bytes(self._rows[index].get("descriptions"))
            names = {} if raw is None else module_names(raw)
            self._names[index] = names
        return names


def every_leaf(
    devices: Sequence[object], catalogue: Catalogue, known: Mapping[str, Any]
) -> JsonObject:
    """The leaves of every module that has a map, in the form of a graph's leaves.
    ``known`` holds the leaves of the graph, which stay and give the objects."""
    trees = LeafTrees(catalogue)
    entries = DeviceEntries(devices, catalogue, trees, lambda *_: None)
    named = {
        leaf
        for module in entries.maps.modules
        if module.user_mac is not None
        for leaf in trees.tree(module, module.user_mac)
    }
    objects = {leaf: entry["objects"] for leaf, entry in known.items()}
    return entries.leaves(named, objects)


def _integer(row: Mapping[str, Any], key: str) -> int | None:
    value = row.get(key)
    return value if is_kind(value, int) else None


def _name(row: Mapping[str, Any]) -> str | None:
    """The entry's name field read as UTF-8 with replacement, or None when it
    is not base64."""
    raw = base64_bytes(row.get("name"))
    return None if raw is None else raw.decode("utf-8", errors="replace")


def undecoded_rules(row: Mapping[str, Any]) -> str | None:
    """Why the conditions of a device entry are not decoded, or None when they
    are."""
    protocol = _integer(row, "protocol")
    if protocol is not None and protocol >= 25:
        return PROTOCOL_25
    if "conditions" not in row:
        return NO_CONDITIONS
    if base64_bytes(row["conditions"]) is None:
        return CONDITIONS_NOT_BASE64
    return None


def _capabilities(module: ModuleMap) -> dict[str, int]:
    """Each completed supported function's count by id, ascending. A later
    entry for an id wins."""
    counts = {entry.sf_id: entry.count for entry in module.supported}
    return {str(sf_id): counts[sf_id] for sf_id in sorted(counts)}
