"""One condition record's trigger, middle, link and action as graph JSON.

Each function writes one part in the form the graph document gives it, from
what the trigger resolver and the action decoder return. Only an action holds
values that the graph masks by default.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ._actions import Action, Group
from ._catalogue import Catalogue
from ._codec import (
    BROADCAST_FUNCTION_NAMES,
    MIDDLE_FUNCTION_NAMES,
    OPERATOR_NAMES,
    ConditionRecord,
)
from ._mask import MASKED, masked_items
from ._triggers import (
    NOT_IN_TREE,
    BroadcastTrigger,
    DanglingLink,
    EventTrigger,
    LinkMember,
    Predicate,
    RawPredicate,
    State,
    Via,
)

type JsonObject = dict[str, Any]

# The sub-name that Designer's rewrite check compares against.
REWRITE = "REWRITE"


def written_mac(mac: int) -> str:
    """A mac in the graph's written form: ``0x`` and upper-case hex."""
    return f"0x{mac:X}"


def _terms(record: ConditionRecord) -> list[JsonObject]:
    """A broadcast record's terms, or the one block of a typeVal or an i32
    record. A block that is not 6 bytes gives none."""
    block = record.type_value
    if block is not None:
        return [
            {
                "data_type": block.data_type,
                "data_no": block.data_number,
                "value_type": block.value_type,
                "op": OPERATOR_NAMES[block.operator],
                "value": block.value,
            }
        ]
    wide = record.int32_value
    if wide is not None:
        return [
            {
                "data_no": wide.data_number,
                "op": OPERATOR_NAMES[wide.operator],
                "value": wide.value,
            }
        ]
    return [
        {
            "byte": term.byte_number,
            "mask": term.mask,
            "op": OPERATOR_NAMES[term.operator],
            "value": term.value,
        }
        for term in record.terms
    ]


def trigger_json(
    trigger: BroadcastTrigger | EventTrigger, record: ConditionRecord
) -> JsonObject:
    """A record's trigger: a broadcast with its terms and states, or an event.

    An event's ``first_value`` is its first term's value, or None without a
    term.
    """
    if isinstance(trigger, EventTrigger):
        terms = record.terms
        first_value = terms[0].value if terms else None
        if trigger.number is None:
            return {
                "kind": "event",
                "event": None,
                "first_value": first_value,
                "unresolved": True,
                "reason": trigger.reason,
            }
        return {"kind": "event", "event": trigger.number, "first_value": first_value}
    broadcast_type = record.broadcast_type
    return {
        "kind": "broadcast",
        "source": written_mac(trigger.source),
        "known_source": trigger.known_source,
        "group": trigger.group,
        "broadcast_type": broadcast_type,
        "extra_types": list(record.extra_types),
        "function": BROADCAST_FUNCTION_NAMES[record.function],
        "combine": record.combine,
        "terms": _terms(record),
        "predicates": [state_json(state, broadcast_type) for state in trigger.states],
    }


def _unresolved(
    leaf: str | None,
    reason: str,
    broadcast_type: int,
    byte: int | None,
    bit: int | None,
    term: int | None,
    via: Via | None,
) -> JsonObject:
    return {
        "leaf": leaf,
        "unresolved": True,
        "reason": reason,
        "broadcast_type": broadcast_type,
        "byte": byte,
        "bit": bit,
        "term": term,
        "via": None if via is None else via.value,
    }


def state_json(state: State, broadcast_type: int) -> JsonObject:
    """One state of a trigger or a link entry read from ``broadcast_type``.

    A predicate on a leaf outside the source module's tree takes the
    unresolved form with that leaf. A raw state keeps its form, and its
    ``in_tree`` is false when any of its leaves is outside that tree.
    """
    if isinstance(state, Predicate):
        if not state.in_tree:
            return _unresolved(
                state.leaf,
                NOT_IN_TREE,
                broadcast_type,
                state.byte,
                state.bit,
                state.term,
                state.via,
            )
        return {
            "leaf": state.leaf,
            "op": state.op,
            "value": state.value,
            "unit": state.unit,
            "term": state.term,
            "via": state.via.value,
            "byte": state.byte,
            "bit": state.bit,
        }
    if isinstance(state, RawPredicate):
        return {
            "raw": True,
            "op": state.op,
            "mask": state.mask,
            "value": state.value,
            "leaves": list(state.leaves),
            "term": state.term,
            "via": state.via.value,
            "in_tree": state.in_tree,
        }
    return _unresolved(
        None,
        state.reason,
        state.broadcast_type,
        state.byte,
        state.bit,
        state.term,
        state.via,
    )


def middle_json(record: ConditionRecord) -> JsonObject | None:
    """A record's middle function, or None for function 0."""
    function = record.middle_function
    if function == 0:
        return None
    return {
        "function": MIDDLE_FUNCTION_NAMES[function],
        "raw": list(record.middle_values),
        "time_s": record.middle_seconds,
        "count": record.middle_count,
        "unverified": record.middle_unverified,
    }


def _member(member: LinkMember | DanglingLink) -> JsonObject:
    if isinstance(member, DanglingLink):
        return {"index": member.index, "dangling": True}
    return {
        "index": member.index,
        "source": written_mac(member.source),
        "known_source": member.known_source,
        "negated": member.negated,
        **state_json(member.state, member.broadcast_type),
    }


def link_json(
    members: Sequence[LinkMember | DanglingLink], record: ConditionRecord
) -> JsonObject | None:
    """A record's links and how they join, or None without a link byte."""
    if record.link_byte is None:
        return None
    return {
        "op": "or" if record.links_or else "and",
        "members": [_member(member) for member in members],
    }


def _byte_list(raw: bytes, reveal: bool) -> list[int] | str:
    return list(raw) if reveal else masked_items(raw)


def action_json(action: Action, *, reveal: bool = False) -> JsonObject:
    """A record's action, decoded or undecoded.

    Unless ``reveal``, the arrays, the opaque params, the bytes past the
    layout and an undecoded action's data are masked. A secret action's
    function id, function and sub-function read ``***``, null included. Its
    sub-function id reads ``***``, or null when the layout has none.
    """
    layout = action.layout
    if layout is None:
        return {
            "dispatch_type": action.dispatch_type,
            "unresolved": True,
            "reason": action.reason,
            "data": _byte_list(action.extra, reveal),
        }
    function_id: int | str | None = action.function_id
    function = action.function
    sub_function_id: int | str | None = action.sub_function_id
    sub_function = action.sub_function
    if action.secret and not reveal:
        function_id = function = sub_function = MASKED
        if sub_function_id is not None:
            sub_function_id = MASKED
    opaque = action.opaque
    return {
        "dispatch_type": action.dispatch_type,
        "type": action.type,
        "layout": layout.key,
        "function_id": function_id,
        "function": function,
        "sub_function_id": sub_function_id,
        "sub_function": sub_function,
        "targets": [
            {"group": target.number} if isinstance(target, Group) else {"leaf": target}
            for target in action.targets
        ],
        "params": {
            name: MASKED if name in opaque and not reveal else value
            for name, value in action.params.items()
        },
        "arrays": {
            name: _byte_list(value, reveal) for name, value in action.arrays.items()
        },
        "extra": _byte_list(action.extra, reveal),
        "event": action.event,
        "unverified": action.unverified,
    }


def _sub_name(names: Sequence[str], index: int) -> str | None:
    """The sub-name at ``index``, or None past the end."""
    return names[index] if index < len(names) else None


def rewrite_json(
    action: Action, catalogue: Catalogue, *, reveal: bool = False
) -> JsonObject:
    """A decoded action's rewrite flags, and nothing for an undecoded action.

    The entry is the function table's entry for the action type and the
    function id. ``rewrite_gate`` holds when the entry exists and its sub-name
    at the function id's index is not empty. ``rewrite`` holds when the gate
    holds and the sub-name at the sub-function id's index is ``REWRITE``.
    Unless ``reveal``, a secret action's flags read ``***``.
    """
    layout = action.layout
    if layout is None:
        return {}
    if action.secret and not reveal:
        return {"rewrite_gate": MASKED, "rewrite": MASKED}
    function_id = action.id_of(layout.function)
    value = catalogue.enums["action_type"][layout.type]
    entry = catalogue.functions.get(f"{value}_{function_id}")
    names = () if entry is None else entry.sub_names
    gate = bool(_sub_name(names, function_id))
    sub_id = action.sub_function_id
    rewrite = gate and sub_id is not None and _sub_name(names, sub_id) == REWRITE
    return {"rewrite_gate": gate, "rewrite": rewrite}
