"""Each module's broadcast map and action map, built the way Designer builds
them from the device list.

The broadcast map gives each broadcast type the layout the module's own
tables and functions define. The action map gives each raw action destination
the function and action type the module's action ids name. A device entry
whose fields cannot be read gets no maps and a refusal reason instead, and the
other entries still build.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from ._catalogue import Catalogue, is_kind
from ._leaves import leaf_tree
from ._legacy import (
    Device,
    Names,
    SupportedFunction,
    check_module_names,
    complete_lists,
)


class MapError(Exception):
    """A device entry field the module map cannot read."""


def decode_supported_functions(raw: bytes) -> tuple[SupportedFunction, ...]:
    """The ``(function id, count)`` byte pairs of a stored supported-function
    field, in order. A pair with count 0 is dropped and a repeated id is kept.

    Raises :class:`MapError` for an odd byte count.
    """
    if len(raw) % 2:
        raise MapError("the device field 'supportedFunctions' has an odd byte count")
    return tuple(
        SupportedFunction(raw[index], raw[index + 1])
        for index in range(0, len(raw), 2)
        if raw[index + 1]
    )


@dataclass(frozen=True, slots=True)
class ModuleLayout:
    """The layout a module's broadcast map gives one broadcast type."""

    sf_id: int
    sub_sf_id: int
    io_offset: int
    io_count: int
    data_type: str  # data-type member name
    # None when the layout carries none, which a broadcast table never does
    start_byte: int | None
    table: int | None  # the broadcast table that wrote it; None for a function


@dataclass(frozen=True, slots=True)
class ModuleAction:
    """What a module's action map gives one raw destination."""

    action_id: int  # the action id that wrote the entry
    sf_id: int
    action_type: str  # action-type member name


def broadcast_map(
    tables: Sequence[int],
    supported: Sequence[SupportedFunction],
    catalogue: Catalogue,
) -> dict[int, ModuleLayout]:
    """Broadcast type to layout, written in Designer's order.

    The tables write first and the supported functions second, each in list
    order, so a later write wins a type. A function writes its own layouts,
    then each sub-function's in ascending id. A function the catalogue marks
    fixed writes nothing, and so does an id the catalogue lacks. The result is
    ordered by ascending broadcast type.
    """
    written: dict[int, ModuleLayout] = {}
    for table_id in tables:
        for br_type, row in catalogue.broadcast_tables.get(table_id, {}).items():
            written[br_type] = ModuleLayout(
                row.sf_id,
                row.sub_sf_id,
                row.io_offset,
                row.io_count,
                row.data_type,
                None,
                table_id,
            )
    for entry in supported:
        function = catalogue.special_functions.get(entry.sf_id)
        if function is None or function.fixed:
            continue
        layers = [(0, function.broadcasts)]
        layers += [
            (sub_id, sub.broadcasts)
            for sub_id, sub in function.sub_functions.items()
            if sub.broadcasts is not None
        ]
        for sub_id, layouts in layers:
            for br_type, layout in layouts.items():
                written[br_type] = ModuleLayout(
                    entry.sf_id,
                    sub_id,
                    layout.io_offset,
                    layout.io_count,
                    layout.data_type,
                    layout.start_byte,
                    None,
                )
    return dict(sorted(written.items()))


def action_map(
    action_ids: Sequence[int], catalogue: Catalogue
) -> dict[int, ModuleAction]:
    """Raw destination to action, written in list order so a later id wins.

    An id the catalogue lacks writes nothing. The result is ordered by
    ascending destination.
    """
    written: dict[int, ModuleAction] = {}
    for action_id in action_ids:
        entry = catalogue.action_ids.get(action_id)
        if entry is not None:
            written[entry.raw_dst] = ModuleAction(
                action_id, entry.sf_id, entry.action_type
            )
    return dict(sorted(written.items()))


@dataclass(frozen=True, slots=True)
class ModuleMap:
    """One device entry's maps, or the reason it has none."""

    factory_mac: int | None  # `macProd`; None unless a non-negative integer
    user_mac: int | None  # `macUser`; None unless a non-negative integer
    refusal: str | None  # why the entry has no maps; None when they built
    supported: tuple[SupportedFunction, ...] = ()
    broadcast_tables: tuple[int, ...] = ()
    action_ids: tuple[int, ...] = ()
    broadcasts: Mapping[int, ModuleLayout] = field(default_factory=dict)
    actions: Mapping[int, ModuleAction] = field(default_factory=dict)
    device: Device | None = None  # the parsed device facts; None when refused
    index: int = field(kw_only=True)  # the entry's position in the device list


@dataclass(frozen=True, slots=True)
class ModuleMaps:
    """Every device entry's maps, in device-list order, with the mac lookups."""

    modules: tuple[ModuleMap, ...]
    by_factory_mac: Mapping[int, ModuleMap]  # the first entry with each factory mac
    by_user_mac: Mapping[int, tuple[ModuleMap, ...]]  # every entry, in list order

    def source(self, user_mac: int) -> ModuleMap | None:
        """The module a trigger or link source address names: the last entry
        with that user mac, as Designer keeps it. It can be a refused entry."""
        found = self.by_user_mac.get(user_mac, ())
        return found[-1] if found else None


class LeafTrees:
    """Each module's leaf tree, built once from its completed supported
    functions with one catalogue."""

    def __init__(self, catalogue: Catalogue) -> None:
        self._catalogue = catalogue
        self._trees: dict[int, frozenset[str]] = {}

    def tree(self, module: ModuleMap, user_mac: int) -> frozenset[str]:
        """The leaf tree of ``module``, whose user mac is ``user_mac``. A
        refused module lists no supported functions, so its tree is empty."""
        found = self._trees.get(module.index)
        if found is None:
            found = leaf_tree(user_mac, module.supported, self._catalogue)
            self._trees[module.index] = found
        return found


def build_module_maps(devices: Sequence[object], catalogue: Catalogue) -> ModuleMaps:
    """Every device entry's maps, in device-list order.

    Raises :class:`CatalogueError` before reading any entry when the catalogue
    lacks a member name the module map uses.
    """
    names = check_module_names(catalogue)
    claimed: set[int] = set()
    modules = tuple(
        _module(row, index, catalogue, names, claimed)
        for index, row in enumerate(devices)
    )
    by_factory: dict[int, ModuleMap] = {}
    by_user: dict[int, list[ModuleMap]] = {}
    for module in modules:
        if module.factory_mac is not None:
            by_factory.setdefault(module.factory_mac, module)
        if module.user_mac is not None:
            by_user.setdefault(module.user_mac, []).append(module)
    return ModuleMaps(
        modules,
        by_factory,
        {mac: tuple(found) for mac, found in by_user.items()},
    )


def _module(
    row: object, index: int, catalogue: Catalogue, names: Names, claimed: set[int]
) -> ModuleMap:
    if not isinstance(row, dict):
        return ModuleMap(None, None, "the device entry is not an object", index=index)
    factory = _mac_or_none(row, "macProd")
    user = _mac_or_none(row, "macUser")
    try:
        if factory is None:
            raise MapError(_not_mac("macProd"))
        if factory in claimed:
            raise MapError("the factory mac repeats an earlier device entry")
        claimed.add(factory)
        if user is None:
            raise MapError(_not_mac("macUser"))
        protocol = _integer(row, "protocol")
        if protocol >= 25:
            raise MapError("the module map of protocol 25 and above is not supported")
        device = Device(
            protocol, _integer(row, "typ"), _integer(row, "pcb"), _integer(row, "soft")
        )
        supported = decode_supported_functions(
            _field_bytes(row, "supportedFunctions", required=True)
        )
        tables = tuple(_field_bytes(row, "brTab", required=False))
        actions = tuple(_field_bytes(row, "actionTab", required=False))
    except MapError as err:
        return ModuleMap(factory, user, str(err), index=index)
    lists = complete_lists(device, supported, tables, actions, names)
    return ModuleMap(
        factory,
        user,
        None,
        tuple(lists.supported),
        tuple(lists.tables),
        tuple(lists.actions),
        broadcast_map(lists.tables, lists.supported, catalogue),
        action_map(lists.actions, catalogue),
        device,
        index=index,
    )


def _not_integer(key: str) -> str:
    return f"the device field {key!r} is missing or not an integer"


def _not_mac(key: str) -> str:
    return f"the device field {key!r} is missing or not a non-negative integer"


def _integer_or_none(row: Mapping[str, object], key: str) -> int | None:
    value = row.get(key)
    return value if is_kind(value, int) else None


def _mac_or_none(row: Mapping[str, object], key: str) -> int | None:
    value = _integer_or_none(row, key)
    return value if value is not None and value >= 0 else None


def _integer(row: Mapping[str, object], key: str) -> int:
    value = _integer_or_none(row, key)
    if value is None:
        raise MapError(_not_integer(key))
    return value


def _field_bytes(row: Mapping[str, object], key: str, *, required: bool) -> bytes:
    """The bytes of a base64 field. An absent optional field reads as empty."""
    if key not in row:
        if required:
            raise MapError(f"the device field {key!r} is missing")
        return b""
    value = row[key]
    if not isinstance(value, str):
        raise MapError(f"the device field {key!r} is not a string")
    try:
        return base64.b64decode(value, validate=True)
    except ValueError as err:
        raise MapError(f"the device field {key!r} is not base64") from err
