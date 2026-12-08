"""Decoding a record's action through its holder's maps, and encoding it.

The holder module's action map names the action type of a raw destination
first, and the catalogue fallback second. The type's selector picks the
layout.
"""

from __future__ import annotations

from dataclasses import replace

from .._catalogue import ActionFallback, Catalogue, FunctionEntry
from .._codec import ConditionRecord
from .._legacy import check_names
from .._modulemap import ModuleAction, ModuleMap
from ._action import Action, action_head
from ._core import CORE
from ._devices import DEVICES
from ._gateways import GATEWAYS
from ._layout import (
    ActionError,
    Context,
    Registry,
    merged,
    read_layout,
    write_layout,
)
from ._panels import PANELS

# Every dispatch type with a parser: the core, device, panel and gateway
# registries, merged.
REGISTRY = merged(CORE, DEVICES, PANELS, GATEWAYS)


def decode_data(
    dispatch_type: str,
    destination: int,
    func: int,
    data: bytes,
    context: Context,
    registry: Registry = REGISTRY,
) -> Action:
    """One action from its dispatch type, head fields, data and context."""
    selector = registry.selectors.get(dispatch_type)
    if selector is None:
        reason = f"no parser for the action type {dispatch_type}"
        return Action(
            destination, func, dispatch_type, context, None, extra=data, reason=reason
        )
    chosen = selector(func, data, context)
    if isinstance(chosen, str):
        return Action(
            destination, func, dispatch_type, context, None, extra=data, reason=chosen
        )
    read = read_layout(chosen, data)
    if read is None:
        reason = f"data too short for the {chosen.key} layout"
        return Action(
            destination, func, dispatch_type, context, None, extra=data, reason=reason
        )
    values, extra = read
    return Action(destination, func, dispatch_type, context, chosen, values, extra)


def encode_action(action: Action, registry: Registry = REGISTRY) -> bytes:
    """The action's head and data bytes.

    Raises ActionError when the values do not write back to bytes that decode
    as them. An action as decoded writes back.
    """
    head = action_head(action.destination, action.func)
    if action.layout is None:
        return head + action.extra
    if action.dispatch_type is None or action.context is None:
        raise ActionError("a decoded action needs its dispatch type and context")
    data = write_layout(action.layout, action.values, action.extra)
    again = decode_data(
        action.dispatch_type,
        action.destination,
        action.func,
        data,
        action.context,
        registry,
    )
    if (again.layout, again.values, again.extra) != (
        action.layout,
        action.values,
        action.extra,
    ):
        raise ActionError(
            f"the values do not read back as the {action.layout.key} layout"
        )
    return head + data


def function_entry(catalogue: Catalogue, action: Action) -> FunctionEntry | None:
    """The function table's entry ``<semantic type value>_<function id>`` for
    ``action``, or None when the action is undecoded or the table lacks it."""
    layout = action.layout
    if layout is None:
        return None
    value = catalogue.enums["action_type"][layout.type]
    return catalogue.functions.get(f"{value}_{action.function_id}")


def _sub_function(entry: FunctionEntry | None, sub_id: int | None) -> str | None:
    """The sub-name at the position whose number equals the id, else at the id
    as a direct index, else None."""
    if entry is None or sub_id is None:
        return None
    names = entry.sub_names
    if sub_id in entry.f_no and entry.f_no.index(sub_id) < len(names):
        return names[entry.f_no.index(sub_id)]
    return names[sub_id] if sub_id < len(names) else None


class ActionDecoder:
    """Decodes record actions with one catalogue's maps and names.

    Raises :class:`CatalogueError` when the catalogue lacks an action type or a
    member the layouts name.
    """

    def __init__(self, catalogue: Catalogue, registry: Registry = REGISTRY) -> None:
        self._names = check_names(catalogue, registry.catalogue_members())
        self._catalogue = catalogue
        self._registry = registry

    def decode(self, record: ConditionRecord, holder: ModuleMap) -> Action:
        """The action of a record that ``holder``'s conditions hold."""
        destination, func = record.destination, record.action_function
        data = record.action_data
        found: ModuleAction | ActionFallback | None = holder.actions.get(destination)
        if found is None:
            found = self._catalogue.action_fallback.get(destination)
        if found is None:
            reason = f"no action type for destination {destination}"
            return Action(
                destination, func, None, None, None, extra=data, reason=reason
            )
        if holder.user_mac is None:
            reason = "the holder has no user mac"
            return Action(
                destination,
                func,
                found.action_type,
                None,
                None,
                extra=data,
                reason=reason,
            )
        typ = None if holder.device is None else holder.device.typ
        context = Context(holder.user_mac, found.sf_id, typ, self._names)
        action = decode_data(
            found.action_type, destination, func, data, context, self._registry
        )
        return self._named(action)

    def _named(self, action: Action) -> Action:
        layout = action.layout
        if layout is None:
            return action
        function_id = action.id_of(layout.function)
        labels = self._catalogue.function_labels.get(layout.type, {})
        entry = function_entry(self._catalogue, action)
        sub = _sub_function(entry, action.sub_function_id)
        return replace(action, function=labels.get(function_id), sub_function=sub)
