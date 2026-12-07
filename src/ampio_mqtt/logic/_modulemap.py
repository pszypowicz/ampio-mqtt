"""Each module's broadcast map and action map, built the way Designer builds
them from the device list.

The broadcast map gives each broadcast type the layout the module's own
tables and functions define. The action map gives each raw action destination
the function and action type the module's action ids name. A device entry
whose fields cannot be read gets no maps and a refusal reason instead, and the
other entries still build.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ._catalogue import Catalogue
from ._legacy import SupportedFunction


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
    start_byte: int | None  # None from a broadcast table, which carries none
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
            (sub_id, sub.broadcasts) for sub_id, sub in function.sub_functions.items()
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
