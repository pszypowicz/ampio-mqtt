"""The change file: which rules to add, to edit and to delete.

:func:`load_change` reads an ``ampio-logic-change/1`` JSON document into typed
operations. A rule can name a new flag by an id instead of a leaf key, and
:func:`resolve_flags` puts the leaf keys in once the flags have theirs.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Any, Literal

from ..errors import AmpioError
from ._catalogue import JSON_TYPES, is_kind
from ._leaves import parse_leaf_key
from ._utf8 import holds_lone_surrogate

CHANGE_SCHEMA = "ampio-logic-change/1"

_MAC = r"0x(0|[1-9A-F][0-9A-F]*)"
_MODULE = re.compile(_MAC)
_REF = re.compile(rf"{_MAC}#(0|[1-9][0-9]{{0,8}})")


class ChangeError(AmpioError, ValueError):
    """Raised for text that is not a usable ``ampio-logic-change/1`` document."""


@dataclass(frozen=True, slots=True)
class FlagRef:
    """A new flag, by its id in the change file."""

    id: str


type LeafRef = str | FlagRef  # a leaf key, or a new flag that has none yet


@dataclass(frozen=True, slots=True)
class PredicateSpec:
    """One leaf state of a trigger: the leaf compares to ``value`` by ``op``."""

    leaf: LeafRef
    op: str  # operator name
    value: float


@dataclass(frozen=True, slots=True)
class TriggerSpec:
    """The leaf states that start a rule, at least one."""

    combine: Literal["and", "or"]
    predicates: tuple[PredicateSpec, ...]


@dataclass(frozen=True, slots=True)
class MiddleSpec:
    """The middle function between a rule's trigger and its action."""

    function: str
    time_s: float | None
    count: int | None


@dataclass(frozen=True, slots=True)
class LinkMemberSpec:
    """One linked leaf, which must be on, or off when ``negated``."""

    leaf: LeafRef
    negated: bool


@dataclass(frozen=True, slots=True)
class LinkSpec:
    """The linked states that must be true together with the trigger, at least one."""

    op: Literal["and", "or"]
    members: tuple[LinkMemberSpec, ...]


@dataclass(frozen=True, slots=True)
class ActionSpec:
    """What a rule does. An event action has a number and a module and no
    target. Every other action has at least one target."""

    type: str
    function: str
    sub_function: str | None
    targets: tuple[LeafRef, ...]
    params: Mapping[str, int | float]
    event: int | None  # the number that an event action sends, else None
    module: int | None  # the factory mac of an event action's holder, else None


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """One whole rule."""

    trigger: TriggerSpec
    middle: MiddleSpec | None
    link: LinkSpec | None
    action: ActionSpec
    disabled: bool
    group: int | None


@dataclass(frozen=True, slots=True)
class RuleRef:
    """A stored rule, written ``0xC0DE#1``."""

    module: int  # factory mac
    ordinal: int  # the rule's place in the module's list, from 0


@dataclass(frozen=True, slots=True)
class NewFlag:
    """A flag to claim and to name on one module."""

    id: str
    module: int  # factory mac
    name: str


@dataclass(frozen=True, slots=True)
class Add:
    """A new rule at the end of its module's list."""

    rule: RuleSpec
    description: str | None


@dataclass(frozen=True, slots=True)
class Edit:
    """New values for some parts of a stored rule.

    ``parts`` holds only the parts that the change file names, under
    ``trigger``, ``middle``, ``link``, ``action``, ``disabled``, ``group`` and
    ``description``. None removes the part.
    """

    ref: RuleRef
    parts: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Delete:
    """The removal of a stored rule."""

    ref: RuleRef


@dataclass(frozen=True, slots=True)
class Change:
    """The operations of a change file in order, and the new flags they use."""

    operations: tuple[Add | Edit | Delete, ...]
    flags: tuple[NewFlag, ...]


def load_change(text: str) -> Change:
    """Read a change from its JSON text.

    Raises :class:`ChangeError` when the text is not JSON, names a schema other
    than ``ampio-logic-change/1``, or holds an unknown key, a key twice, a lone
    surrogate, a number that is not finite or a field of the wrong type. It
    also raises for a list without an entry where one is needed, for a second
    operation on one rule, and for a flag that is listed but not used or used
    but not listed. The message names the operation and the field.
    """
    try:
        document = json.loads(text, object_pairs_hook=_Object)
    except (ValueError, RecursionError) as err:
        raise ChangeError("the change file is not JSON") from err
    schema = _object(document, "the change file").get("schema")
    if schema != CHANGE_SCHEMA:
        raise ChangeError(unknown_schema("change", schema, CHANGE_SCHEMA))
    found = _fields(document, "the change file", ("schema", "operations"), ("flags",))
    flags = _flags(found.get("flags", []))
    reader = _Reader({flag.id for flag in flags})
    operations: list[Add | Edit | Delete] = []
    taken: dict[RuleRef, int] = {}
    for index, item in enumerate(_filled(found["operations"], "operations")):
        with _named(f"operation {index}"):
            operation = reader.operation(item)
            if not isinstance(operation, Add):
                first = taken.setdefault(operation.ref, index)
                if first != index:
                    raise ChangeError(f"{item['ref']} already has operation {first}")
            operations.append(operation)
    for index, flag in enumerate(flags):
        if flag.id not in reader.used:
            raise ChangeError(f"flag {index}: no rule uses {flag.id!r}")
    return Change(tuple(operations), flags)


def unknown_schema(what: str, found: object, expected: str) -> str:
    """The message for a document of another schema. It quotes a short text only,
    because a wrong file can hold anything there."""
    name = f" {found!r}" if isinstance(found, str) and len(found) <= 40 else ""
    return f"unknown {what} schema{name}, expected {expected!r}"


def resolve_flags(change: Change, leaves: Mapping[str, str]) -> Change:
    """``change`` with a leaf key in place of each new flag that a rule names.

    ``leaves`` maps the id of every new flag to its leaf key. The list of new
    flags stays as it is.
    """

    def resolved(value: Any) -> Any:
        if isinstance(value, FlagRef):
            return leaves[value.id]
        if isinstance(value, tuple):
            return tuple(resolved(item) for item in value)
        if isinstance(value, dict):
            return {key: resolved(item) for key, item in value.items()}
        if is_dataclass(value) and not isinstance(value, type):
            parts = {part.name: getattr(value, part.name) for part in fields(value)}
            return replace(value, **resolved(parts))
        return value

    return replace(change, operations=resolved(change.operations))


class _Object(dict[str, Any]):
    """A JSON object, and a key that its text holds more than once."""

    def __init__(self, pairs: Sequence[tuple[str, Any]]) -> None:
        super().__init__(pairs)
        counts = Counter(key for key, _ in pairs)
        self.repeated = next((key for key, n in counts.items() if n > 1), None)


@contextmanager
def _named(entry: str) -> Iterator[None]:
    """Put ``entry`` before the message of a :class:`ChangeError`."""
    try:
        yield
    except ChangeError as err:
        raise ChangeError(f"{entry}: {err}") from None


def _object(value: object, path: str) -> _Object:
    if not isinstance(value, _Object):
        raise ChangeError(f"{path} is not an object")
    if value.repeated is not None:
        raise ChangeError(f"{path} holds {value.repeated!r} twice")
    return value


def _fields(
    value: object, path: str, required: Collection[str], optional: Collection[str] = ()
) -> _Object:
    """The object at ``path``, which holds every required key and no key that is
    neither required nor optional."""
    found = _object(value, path)
    for key in found:
        if key not in required and key not in optional:
            raise ChangeError(f"unknown key {key!r} in {path}")
    for key in required:
        if key not in found:
            raise ChangeError(f"{path} lacks {key!r}")
    return found


def _typed[T](value: object, kind: type[T], path: str) -> T:
    if is_kind(value, kind):
        return value
    raise ChangeError(f"{path} is not {JSON_TYPES[kind]}")


def _filled(value: object, path: str) -> list[Any]:
    """The array at ``path``, which holds at least one item."""
    items = _typed(value, list, path)
    if not items:
        raise ChangeError(f"{path} is empty")
    return items


def _string(value: object, path: str) -> str:
    text = _typed(value, str, path)
    if holds_lone_surrogate(text):
        raise ChangeError(f"{path} holds a lone surrogate")
    return text


def _integer(value: object, path: str) -> int:
    return _typed(value, int, path)


def _boolean(value: object, path: str) -> bool:
    return _typed(value, bool, path)


def _number(value: object, path: str) -> int | float:
    if not (is_kind(value, int) or isinstance(value, float)):
        raise ChangeError(f"{path} is not a number")
    # NaN compares false, and so does an integer that no float can hold.
    if not abs(value) <= sys.float_info.max:
        raise ChangeError(f"{path} is not a finite number")
    return value


def _join(value: object, path: str) -> Literal["and", "or"]:
    if value == "and":
        return "and"
    if value == "or":
        return "or"
    raise ChangeError(f'{path} is not "and" or "or"')


def _module(value: object, path: str) -> int:
    match = _MODULE.fullmatch(_string(value, path))
    if match is None:
        raise ChangeError(f"{path} is not a module such as 0xC0DE")
    return int(match[1], 16)


def _rule_ref(value: object, path: str) -> RuleRef:
    match = _REF.fullmatch(_string(value, path))
    if match is None:
        raise ChangeError(f"{path} is not a rule such as 0xC0DE#1")
    return RuleRef(int(match[1], 16), int(match[2]))


type _Read[T] = Callable[[object, str], T]


def _nullable[T](read: _Read[T]) -> _Read[T | None]:
    return lambda value, path: None if value is None else read(value, path)


def _flags(value: object) -> tuple[NewFlag, ...]:
    flags: dict[str, NewFlag] = {}
    for index, item in enumerate(_typed(value, list, "flags")):
        with _named(f"flag {index}"):
            found = _fields(item, "the flag", ("id", "module", "name"))
            flag = NewFlag(
                id=_string(found["id"], "id"),
                module=_module(found["module"], "module"),
                name=_string(found["name"], "name"),
            )
            if flag.id in flags:
                raise ChangeError(f"{flag.id!r} is already listed")
            flags[flag.id] = flag
    return tuple(flags.values())


def _middle(value: object, path: str) -> MiddleSpec:
    found = _fields(value, path, ("function",), ("time_s", "count"))
    return MiddleSpec(
        function=_string(found["function"], f"{path}.function"),
        time_s=_number(found["time_s"], f"{path}.time_s")
        if "time_s" in found
        else None,
        count=_integer(found["count"], f"{path}.count") if "count" in found else None,
    )


def _params(value: object, path: str) -> dict[str, int | float]:
    return {
        _string(key, f"a key of {path}"): _number(item, f"{path}.{key}")
        for key, item in _object(value, path).items()
    }


class _Reader:
    """Reads operations, and notes in ``used`` which new flags they name.

    ``flags`` holds the ids of the listed flags.
    """

    def __init__(self, flags: Collection[str]) -> None:
        self._flags = flags
        self.used: set[str] = set()
        self._parts: Mapping[str, _Read[object]] = {
            "trigger": self._trigger,
            "middle": _nullable(_middle),
            "link": _nullable(self._link),
            "action": self._action,
            "disabled": _boolean,
            "group": _nullable(_integer),
            "description": _nullable(_string),
        }

    def operation(self, value: object) -> Add | Edit | Delete:
        path = "the operation"
        kind = _object(value, path).get("op")
        if kind == "add":
            found = _fields(value, path, ("op", "rule"), ("description",))
            return Add(
                self._rule(found["rule"], "rule"),
                _nullable(_string)(found.get("description"), "description"),
            )
        if kind == "edit":
            found = _fields(value, path, ("op", "ref", "set"))
            return Edit(_rule_ref(found["ref"], "ref"), self._set(found["set"], "set"))
        if kind == "delete":
            found = _fields(value, path, ("op", "ref"))
            return Delete(_rule_ref(found["ref"], "ref"))
        raise ChangeError('op is not "add", "edit" or "delete"')

    def _set(self, value: object, path: str) -> dict[str, object]:
        found = _fields(value, path, (), self._parts)
        if not found:
            raise ChangeError(f"{path} names no part")
        return {
            key: self._parts[key](item, f"{path}.{key}") for key, item in found.items()
        }

    def _rule(self, value: object, path: str) -> RuleSpec:
        optional = ("middle", "link", "disabled", "group")
        found = _fields(value, path, ("trigger", "action"), optional)
        return RuleSpec(
            trigger=self._trigger(found["trigger"], f"{path}.trigger"),
            middle=_nullable(_middle)(found.get("middle"), f"{path}.middle"),
            link=_nullable(self._link)(found.get("link"), f"{path}.link"),
            action=self._action(found["action"], f"{path}.action"),
            disabled=_boolean(found.get("disabled", False), f"{path}.disabled"),
            group=_nullable(_integer)(found.get("group"), f"{path}.group"),
        )

    def _trigger(self, value: object, path: str) -> TriggerSpec:
        found = _fields(value, path, ("combine", "predicates"))
        return TriggerSpec(
            combine=_join(found["combine"], f"{path}.combine"),
            predicates=self._each(
                found["predicates"], f"{path}.predicates", self._predicate
            ),
        )

    def _predicate(self, value: object, path: str) -> PredicateSpec:
        found = _fields(value, path, ("op", "value"), ("leaf", "flag"))
        return PredicateSpec(
            leaf=self._leaf(found, path),
            op=_string(found["op"], f"{path}.op"),
            value=_number(found["value"], f"{path}.value"),
        )

    def _link(self, value: object, path: str) -> LinkSpec:
        found = _fields(value, path, ("op", "members"))
        return LinkSpec(
            op=_join(found["op"], f"{path}.op"),
            members=self._each(found["members"], f"{path}.members", self._member),
        )

    def _member(self, value: object, path: str) -> LinkMemberSpec:
        found = _fields(value, path, (), ("leaf", "flag", "negated"))
        return LinkMemberSpec(
            leaf=self._leaf(found, path),
            negated=_boolean(found.get("negated", False), f"{path}.negated"),
        )

    def _action(self, value: object, path: str) -> ActionSpec:
        kind = _string(_object(value, path).get("type"), f"{path}.type")
        whole = f"{path} of type {kind!r}"
        optional = ("sub_function", "params")
        targets: tuple[LeafRef, ...] = ()
        event = module = None
        if kind == "event":
            required = ("type", "function", "event", "module")
            found = _fields(value, whole, required, ("targets", *optional))
            if _typed(found.get("targets", []), list, f"{path}.targets"):
                raise ChangeError(
                    f"{path}.targets is not empty, but an event action has no target"
                )
            event = _integer(found["event"], f"{path}.event")
            module = _module(found["module"], f"{path}.module")
        else:
            found = _fields(value, whole, ("type", "function", "targets"), optional)
            targets = self._each(found["targets"], f"{path}.targets", self._target)
        return ActionSpec(
            type=kind,
            function=_string(found["function"], f"{path}.function"),
            sub_function=_string(found["sub_function"], f"{path}.sub_function")
            if "sub_function" in found
            else None,
            targets=targets,
            params=_params(found["params"], f"{path}.params")
            if "params" in found
            else {},
            event=event,
            module=module,
        )

    def _target(self, value: object, path: str) -> LeafRef:
        return self._leaf(_fields(value, path, (), ("leaf", "flag")), path)

    def _each[T](self, value: object, path: str, read: _Read[T]) -> tuple[T, ...]:
        """Each item of the array at ``path``, which holds at least one."""
        items = _filled(value, path)
        return tuple(read(item, f"{path}[{n}]") for n, item in enumerate(items))

    def _leaf(self, found: Mapping[str, object], path: str) -> LeafRef:
        """The leaf key or the new flag that the object at ``path`` names."""
        if ("leaf" in found) == ("flag" in found):
            raise ChangeError(f"{path} needs one of 'leaf' and 'flag'")
        if "flag" in found:
            flag = _string(found["flag"], f"{path}.flag")
            if flag not in self._flags:
                raise ChangeError(f"{path}.flag {flag!r} is not listed in flags")
            self.used.add(flag)
            return FlagRef(flag)
        leaf = _string(found["leaf"], f"{path}.leaf")
        try:
            parse_leaf_key(leaf)
        except ValueError:
            raise ChangeError(f"{path}.leaf is not a leaf key") from None
        return leaf
