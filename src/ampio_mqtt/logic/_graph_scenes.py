"""The graph's scenes section, from the scene table's rows.

A row gives one entry: its name, ident, room, position, actions and schedules.
Each action string reads as its object, verb and args, or keeps its text when
it does not parse. Unless revealed, every arg that is not a number, every arm
and disarm arg, each verb the graph does not know, each unparsed action and
the schedules are masked. A row with a field of the wrong type gives an
unsupported entry instead, which never quotes the row. The ``userName`` and
``Infos`` fields are not read.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any

from ._catalogue import is_kind
from ._graph_conditions import JsonObject
from ._graph_integrations import REPEATED_ID
from ._graph_modules import Report
from ._mask import MASKED, masked_items, masked_text

# The verbs whose decimal args are numbers.
_NUMERIC_VERBS = frozenset(
    {
        "turnOn",
        "turnOff",
        "open",
        "close",
        "stop",
        "switch",
        "setValue",
        "setColor",
        "setColorW",
        "setColors",
        "setColorRF",
        "setRollerPos",
        "setVolume",
        "setInput",
        "setSeek",
        "setVirtualTemp",
        "setVirtualValue",
        "setTemperature",
    }
)
# The verbs whose args are an alarm PIN.
_PIN_VERBS = frozenset({"arm", "disarm"})
# The verbs the graph writes in the clear.
_KNOWN_VERBS = _NUMERIC_VERBS | _PIN_VERBS | {"setText", "setHeatingMode"}
# The fields of a schedule, in the order the graph writes them.
_SCHEDULE_FIELDS = ("day", "hour", "minute", "action")
_PREFIX = "set/"
_OBJECT_ID = re.compile(r"[0-9]+")
_DECIMAL = re.compile(r"-?[0-9]+")
NOT_SET = "the action does not start with set/"
NO_OBJECT = "the object id is not a decimal integer"
NO_VERB = "the action has no verb"

type _Test = Callable[[object], bool]


def _integer(value: object) -> bool:
    return is_kind(value, int)


def _string(value: object) -> bool:
    return isinstance(value, str)


def _list(value: object) -> bool:
    return isinstance(value, list)


def _null_or_number(value: object) -> bool:
    """Whether ``value`` is null or a finite number, where a bool is not one."""
    return (
        value is None
        or is_kind(value, int)
        or (isinstance(value, float) and math.isfinite(value))
    )


def _flag(value: object) -> bool:
    return isinstance(value, bool) or _null_or_number(value)


# Each field of a row the section reads, in the table's order, with its test
# and the name of what it must be. An absent field reads as null.
_COLUMNS: tuple[tuple[str, _Test, str], ...] = (
    ("id", _integer, "an integer"),
    ("parentId", _integer, "an integer"),
    ("sceneName", _string, "a string"),
    ("sceneIdent", _string, "a string"),
    ("active", _flag, "a number or a bool"),
    ("lp", _integer, "an integer"),
    ("Actions", _list, "a list"),
    ("Schedules", _list, "a list"),
)
# The fields of each list's items, likewise.
_ITEMS: tuple[tuple[str, tuple[tuple[str, _Test, str], ...]], ...] = (
    (
        "Actions",
        (("action", _string, "a string"), ("delay", _null_or_number, "a number")),
    ),
    (
        "Schedules",
        tuple((name, _null_or_number, "a number") for name in _SCHEDULE_FIELDS),
    ),
)


def _refusal(row: Mapping[str, Any]) -> str | None:
    """Why a row cannot give an entry, or None when it can."""
    for column, fits, kind in _COLUMNS:
        if not fits(row.get(column)):
            return f"the {column} field is not {kind}"
    for column, fields in _ITEMS:
        for index, item in enumerate(row[column]):
            if not isinstance(item, dict):
                return f"{column} item {index} is not an object"
            for name, fits, kind in fields:
                if not fits(item.get(name)):
                    return f"the {name} field of {column} item {index} is not {kind}"
    return None


def _unresolved(reason: str, text: str, reveal: bool) -> JsonObject:
    return {
        "unresolved": True,
        "reason": reason,
        "action": text if reveal else masked_text(text),
    }


def _arg(verb: str, arg: str, reveal: bool) -> int | str:
    """An arg as an int when its verb is numeric and it is a decimal, else as a
    string. Unless revealed, a string is masked, and an alarm PIN reads ``***``.
    """
    if verb in _PIN_VERBS:
        return arg if reveal else MASKED
    if verb in _NUMERIC_VERBS and _DECIMAL.fullmatch(arg):
        # A decimal past the interpreter's digit limit stays a string.
        with suppress(ValueError):
            return int(arg)
    return arg if reveal else masked_text(arg)


def _action(text: str, delay: float | None, reveal: bool) -> JsonObject:
    """An action string ``set/<object id>/<verb>[/<arg>...]`` as its parts, or
    its unresolved form when it does not parse."""
    if not text.startswith(_PREFIX):
        return _unresolved(NOT_SET, text, reveal)
    object_id, *rest = text.removeprefix(_PREFIX).split("/")
    if not _OBJECT_ID.fullmatch(object_id):
        return _unresolved(NO_OBJECT, text, reveal)
    if not rest or not rest[0]:
        return _unresolved(NO_VERB, text, reveal)
    verb, *args = rest
    return {
        "object": object_id.lstrip("0") or "0",
        "verb": verb if reveal or verb in _KNOWN_VERBS else masked_text(verb),
        "args": [_arg(verb, arg, reveal) for arg in args],
        "delay": delay,
    }


def read_scenes(
    rows: Sequence[Mapping[str, Any]], report: Report, *, reveal: bool
) -> list[JsonObject]:
    """The entries of the scene table's ``rows``, in reply order.

    Each refused row is reported, and the rest give entries. A row whose id an
    earlier entry has is refused, so each id names one entry.
    """
    entries: list[JsonObject] = []
    ids: set[int] = set()
    for position, row in enumerate(rows):
        refusal = _refusal(row)
        if refusal is None and row["id"] in ids:
            refusal = REPEATED_ID
        if refusal is not None:
            report(None, None, None, f"scene row {position}: {refusal}")
            continue
        ids.add(row["id"])
        active = row.get("active")
        room = row["parentId"]
        schedules = row["Schedules"]
        entries.append(
            {
                "id": row["id"],
                "name": row["sceneName"],
                "ident": row["sceneIdent"] or None,
                "active": None if active is None else active != 0,
                "room": None if room == -1 else room,
                "position": row["lp"],
                "actions": [
                    _action(item["action"], item.get("delay"), reveal)
                    for item in row["Actions"]
                ],
                "schedules": (
                    [
                        {name: item.get(name) for name in _SCHEDULE_FIELDS}
                        for item in schedules
                    ]
                    if reveal
                    else masked_items(schedules)
                ),
            }
        )
    return entries
