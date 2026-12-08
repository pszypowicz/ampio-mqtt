"""The fields of a graph document that the checks read, and their forms.

:func:`validate` raises :class:`GraphError` for the first field that is
missing or has the wrong type, and names its path, never its value. A missing
key reads as null, so it passes wherever null is one of the field's forms. A
key no check reads is allowed. Every masked form the graph writes passes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from ._catalogue import is_kind
from ._graph import GraphError
from ._mask import MASKED

type _Item = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class _Form:
    """A test of a field's value, and the name of what passes it."""

    fits: Callable[[object], bool]
    name: str


def _or_null(form: _Form) -> _Form:
    return _Form(
        lambda value: value is None or form.fits(value), f"{form.name} or null"
    )


def _number(value: object) -> bool:
    return is_kind(value, int) or isinstance(value, float)


_OBJECT = _Form(lambda value: isinstance(value, dict), "an object")
_LIST = _Form(lambda value: isinstance(value, list), "a list")
_STRING = _Form(lambda value: isinstance(value, str), "a string")
_BOOL = _Form(lambda value: isinstance(value, bool), "a bool")
_INTEGER = _Form(lambda value: is_kind(value, int), "an integer")
_TRIGGER_KIND = _Form(
    lambda value: value in ("broadcast", "event"), '"broadcast" or "event"'
)
# A rewrite flag, which a secret action masks.
_FLAG = _Form(
    lambda value: value is None or isinstance(value, bool) or value == MASKED,
    "a bool, *** or null",
)
# A param value, which an opaque param masks.
_PARAM = _Form(
    lambda value: value is None or _number(value) or value == MASKED,
    "a number, *** or null",
)


def _get(item: _Item, path: str, name: str, form: _Form) -> Any:
    """The field ``name`` of ``item`` at ``path``. A missing key reads as
    null."""
    value = item.get(name)
    if not form.fits(value):
        where = f"{path}.{name}" if path else name
        raise GraphError(f"the graph's {where} is not {form.name}")
    return value


def _each(
    item: _Item, path: str, name: str, *, nullable: bool = False
) -> Iterator[tuple[str, _Item]]:
    """Each object in the list field ``name``, with its path. A nullable field
    that is null holds none."""
    values = _get(item, path, name, _or_null(_LIST) if nullable else _LIST)
    where = f"{path}.{name}" if path else name
    for index, value in enumerate(values or ()):
        here = f"{where}[{index}]"
        if not isinstance(value, dict):
            raise GraphError(f"the graph's {here} is not an object")
        yield here, value


def _entries(document: _Item, name: str) -> Iterator[tuple[str, _Item]]:
    """Each object value of the top-level mapping ``name``, with its path."""
    for key, value in _get(document, "", name, _OBJECT).items():
        here = f"{name}[{json.dumps(key)}]"
        if not isinstance(value, dict):
            raise GraphError(f"the graph's {here} is not an object")
        yield here, value


def validate(document: _Item) -> None:
    """Check every field the checks read, and raise :class:`GraphError` for
    the first one that is missing or has the wrong type."""
    for path, module in _each(document, "", "modules"):
        _get(module, path, "mac", _STRING)
        _get(module, path, "user_mac", _or_null(_STRING))
        _get(module, path, "user_mac_unique", _BOOL)
    for path, found in _entries(document, "objects"):
        _get(found, path, "leaf", _STRING)
    for path, leaf in _entries(document, "leaves"):
        _get(leaf, path, "module", _or_null(_STRING))
        _get(leaf, path, "in_tree", _or_null(_BOOL))
    for path, condition in _each(document, "", "conditions"):
        _condition(condition, path, document["leaves"])
    _get(document, "", "orphan_descriptions", _LIST)
    for path, row in _each(document, "", "integrations"):
        _get(row, path, "id", _INTEGER)
        trigger = _get(row, path, "trigger", _OBJECT)
        _get(trigger, f"{path}.trigger", "kind", _STRING)
        _get(trigger, f"{path}.trigger", "number", _INTEGER)
    for path, scene in _each(document, "", "scenes"):
        _get(scene, path, "id", _INTEGER)
        for action_path, action in _each(scene, path, "actions"):
            _get(action, action_path, "object", _or_null(_STRING))
    for path, entry in _each(document, "", "unsupported"):
        _get(entry, path, "module", _or_null(_STRING))


def _condition(condition: _Item, path: str, leaves: _Item) -> None:
    _get(condition, path, "ref", _STRING)
    _get(condition, path, "disabled", _BOOL)
    _get(condition, path, "duplicate_of", _or_null(_STRING))
    _trigger(_get(condition, path, "trigger", _OBJECT), f"{path}.trigger")
    middle = _get(condition, path, "middle", _or_null(_OBJECT))
    if middle is not None:
        _get(middle, f"{path}.middle", "function", _STRING)
    link = _get(condition, path, "link", _or_null(_OBJECT))
    if link is not None:
        for member_path, member in _each(link, f"{path}.link", "members"):
            _member(member, member_path)
    _action(_get(condition, path, "action", _OBJECT), f"{path}.action", leaves)


def _state(state: _Item, path: str) -> None:
    _get(state, path, "unresolved", _or_null(_BOOL))
    _get(state, path, "in_tree", _or_null(_BOOL))


def _trigger(trigger: _Item, path: str) -> None:
    if _get(trigger, path, "kind", _TRIGGER_KIND) == "event":
        _get(trigger, path, "event", _or_null(_INTEGER))
        _get(trigger, path, "first_value", _or_null(_INTEGER))
        _get(trigger, path, "unresolved", _or_null(_BOOL))
        return
    _get(trigger, path, "source", _STRING)
    _get(trigger, path, "known_source", _BOOL)
    _get(trigger, path, "group", _INTEGER)
    for state_path, state in _each(trigger, path, "predicates"):
        _state(state, state_path)


def _member(member: _Item, path: str) -> None:
    """A link member: its index, and unless it dangles, its source and its
    state."""
    _get(member, path, "index", _INTEGER)
    _state(member, path)
    if not _get(member, path, "dangling", _or_null(_BOOL)):
        _get(member, path, "source", _STRING)
        _get(member, path, "known_source", _BOOL)


def _action(action: _Item, path: str, leaves: _Item) -> None:
    """An action, decoded or not: an undecoded action has no targets, params,
    event or rewrite flags."""
    _get(action, path, "unresolved", _or_null(_BOOL))
    _get(action, path, "event", _or_null(_INTEGER))
    _get(action, path, "rewrite_gate", _FLAG)
    _get(action, path, "rewrite", _FLAG)
    params = _get(action, path, "params", _or_null(_OBJECT))
    if params is not None:
        _get(params, f"{path}.params", "interval_s", _PARAM)
    for target_path, target in _each(action, path, "targets", nullable=True):
        leaf = _get(target, target_path, "leaf", _or_null(_STRING))
        if leaf is None:
            _get(target, target_path, "group", _INTEGER)
        elif leaf not in leaves:
            raise GraphError(f"the graph's {target_path}.leaf is not a key of leaves")
