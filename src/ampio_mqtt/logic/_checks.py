"""The checks over a logic graph: Designer's own rules and structural faults.

:func:`check` validates the fields its rules read, then gives every finding of
a graph, sorted. :func:`dump_findings` writes findings as the
``ampio-logic-findings/1`` JSON document. A message names refs and numbers
only, so it never quotes a name, a description or a masked value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ._check_fields import validate
from ._graph import LogicGraph
from ._leaves import CAN_GROUP
from ._triggers import KNX_GROUP

FINDINGS_SCHEMA = "ampio-logic-findings/1"

type Severity = Literal["error", "warning", "info"]

_SEVERITIES: tuple[Severity, ...] = ("error", "warning", "info")

# Each code's severity, and whether its rule is exactly Designer's.
_CODES: Mapping[str, tuple[Severity, bool]] = {
    "same-event": ("error", True),
    "infinite-repeat": ("error", True),
    "rewrite-conflict": ("warning", True),
    "duplicate": ("warning", True),
    "mac-collision": ("error", False),
    "missing-integration": ("error", False),
    "orphan-integration": ("warning", False),
    "detached-integration": ("info", False),
    "dangling-link": ("error", False),
    "unknown-source": ("warning", False),
    "unknown-target": ("warning", False),
    "scene-unknown-object": ("warning", False),
    "unheard-event": ("info", False),
    "unfired-event": ("info", False),
    "disabled": ("info", False),
    "unresolved": ("info", False),
    "unsupported-module": ("info", False),
    "orphan-description": ("info", False),
    "object-without-module": ("info", False),
}

# The middle functions under which Designer's repeat check holds.
_RESTARTING = frozenset({"counter", "differentPrevState", "belowTime", "differentPrev"})
# An event number from this one up fires an integration.
INTEGRATION_EVENTS = 60000
# The event that the M-SERV raises at a `states` request (docs/bus-events.md).
REFRESH_EVENT = 254
# The start of every leaf key in the CAN mac group.
_CAN_LEAF = f"leaf_{CAN_GROUP}_"
# A number run of a ref: `0x` and uppercase hex digits, the written form of a
# mac, or a run of decimal digits.
_NUMBER = re.compile(r"(0x[0-9A-F]+|[0-9]+)")

type _Item = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Finding:
    """One fault in a graph: its code, its severity, the refs it concerns, a
    sentence about it, and whether the rule is exactly Designer's."""

    code: str
    severity: Severity
    subjects: tuple[str, ...]
    message: str
    designer: bool


def check(graph: LogicGraph) -> tuple[Finding, ...]:
    """The findings of ``graph``, sorted by severity (error, warning, info),
    then code, then first subject. Subjects compare in natural order, where a
    hex mac or a run of decimal digits compares as a number, and then as plain
    strings.

    Reads only the graph document. Raises :class:`GraphError` when a field a
    rule reads is missing or has the wrong type. A key no rule reads is
    allowed.
    """
    document = graph.document
    validate(document)
    findings = [finding for rule in _RULES for finding in rule(document)]
    return tuple(sorted(findings, key=_order))


def dump_findings(findings: Iterable[Finding], *, library: str, revealed: bool) -> str:
    """The ``ampio-logic-findings/1`` document as indented JSON text with a
    final newline. ``library`` is the checking library's version, and
    ``revealed`` tells whether the checked graph was revealed."""
    document = {
        "schema": FINDINGS_SCHEMA,
        "library": library,
        "graph": {"revealed": revealed},
        "findings": [
            {
                "code": finding.code,
                "severity": finding.severity,
                "subjects": list(finding.subjects),
                "message": finding.message,
                "designer": finding.designer,
            }
            for finding in findings
        ],
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _natural(text: str) -> list[str | tuple[int, str]]:
    """``text`` as text runs and number runs. A number run compares by the
    count of its digits without leading zeros, then by those digits."""
    parts = _NUMBER.split(text)
    return [_value(part) if index % 2 else part for index, part in enumerate(parts)]


def _value(run: str) -> tuple[int, str]:
    """A number run's key. Uppercase hex digits sort after decimal ones in
    ASCII, so a key of either base orders runs of that base by value."""
    digits = run.removeprefix("0x").lstrip("0")
    return len(digits), digits


def _order(finding: Finding) -> tuple[int, str, list[str | tuple[int, str]], str]:
    first = finding.subjects[0] if finding.subjects else ""
    return _SEVERITIES.index(finding.severity), finding.code, _natural(first), first


def _finding(code: str, subjects: Iterable[str], message: str) -> Finding:
    severity, designer = _CODES[code]
    return Finding(code, severity, tuple(subjects), message, designer)


def listed(items: Sequence[object]) -> str:
    """The items joined by commas, with "and" before the last one."""
    words = [str(item) for item in items]
    if len(words) == 1:
        return words[0]
    return f"{', '.join(words[:-1])} and {words[-1]}"


def _named(items: Sequence[object], one: str, many: str) -> str:
    """The items after the noun that fits their count."""
    return f"{one if len(items) == 1 else many} {listed(items)}"


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _members(condition: _Item) -> list[_Item]:
    link = condition.get("link")
    return [] if link is None else link["members"]


def _targets(condition: _Item) -> list[_Item]:
    """An action's targets. An undecoded action has none."""
    targets: list[_Item] | None = condition["action"].get("targets")
    return [] if targets is None else targets


def _off(state: _Item) -> bool:
    """Whether a state is unresolved, or raw with a leaf outside its tree."""
    return state.get("unresolved") is True or state.get("in_tree") is False


# --- Designer's rules -----------------------------------------------------------


def _same_event(document: _Item) -> Iterator[Finding]:
    """One finding that lists every enabled condition whose action fires the
    event its event trigger's first value names."""
    refs = [
        condition["ref"]
        for condition in document["conditions"]
        if not condition["disabled"]
        and condition["trigger"]["kind"] == "event"
        and (value := condition["trigger"].get("first_value")) is not None
        and value == condition["action"].get("event")
    ]
    if refs:
        yield _finding(
            "same-event",
            refs,
            "Each listed condition is enabled and fires the event that its own "
            "trigger hears.",
        )


def _infinite_repeat(document: _Item) -> Iterator[Finding]:
    """One finding per enabled condition whose action repeats at an interval
    above 0, under an event trigger or a middle function that restarts it."""
    for condition in document["conditions"]:
        params = condition["action"].get("params")
        interval = None if params is None else params.get("interval_s")
        middle = condition.get("middle")
        restarts = condition["trigger"]["kind"] == "event" or (
            middle is not None and middle["function"] in _RESTARTING
        )
        if (
            not condition["disabled"]
            and restarts
            and isinstance(interval, int | float)
            and interval > 0
        ):
            yield _finding(
                "infinite-repeat",
                (condition["ref"],),
                f"The action repeats every {interval} s and its trigger can "
                "start it again, so it can repeat without end.",
            )


def _rewrite_conflict(document: _Item) -> Iterator[Finding]:
    """One finding per target that more than one write from enabled
    broadcast conditions reaches, when one of them rewrites it.

    A write counts only when the action passes Designer's gate. Every group
    target shares one key, and a masked flag counts as false.
    """
    writes: dict[str | None, list[str]] = {}  # None is the key of every group
    rewritten: set[str | None] = set()
    for condition in document["conditions"]:
        action = condition["action"]
        if (
            condition["disabled"]
            or condition["trigger"]["kind"] != "broadcast"
            or action.get("rewrite_gate") is not True
        ):
            continue
        for target in _targets(condition):
            key = target.get("leaf")
            writes.setdefault(key, []).append(condition["ref"])
            if action.get("rewrite") is True:
                rewritten.add(key)
    for key, refs in writes.items():
        if len(refs) > 1 and key in rewritten:
            written = "group targets" if key is None else f"the leaf {key}"
            yield _finding(
                "rewrite-conflict",
                dict.fromkeys(refs),
                f"Enabled conditions write {written} {len(refs)} times, and at "
                "least one of these writes is a rewrite.",
            )


def _duplicate(document: _Item) -> Iterator[Finding]:
    """One finding per condition with the description key of an earlier
    condition on its module, disabled conditions included."""
    for condition in document["conditions"]:
        earlier = condition.get("duplicate_of")
        if earlier is not None:
            yield _finding(
                "duplicate",
                (condition["ref"], earlier),
                "The condition has the same description key as "
                f"{earlier}, the first such condition on its module.",
            )


# --- structural faults ----------------------------------------------------------


def _mac_collision(document: _Item) -> Iterator[Finding]:
    """One finding per user mac that is not unique, naming its modules."""
    modules: dict[str | None, list[str]] = {}
    for module in document["modules"]:
        if not module["user_mac_unique"]:
            modules.setdefault(module.get("user_mac"), []).append(module["mac"])
    for user_mac, macs in modules.items():
        yield _finding(
            "mac-collision",
            macs,
            f"More than one device entry carries the user mac {user_mac}, so a "
            "trigger, a link or a description key that names it is ambiguous.",
        )


def _events(document: _Item) -> Iterator[Finding]:
    """The faults of the event numbers that the conditions fire and hear."""
    enabled: dict[int, list[str]] = {}  # the enabled conditions firing each
    fired: set[int] = set()
    heard: dict[int, list[str]] = {}
    for condition in document["conditions"]:
        number = condition["action"].get("event")
        if number is not None:
            fired.add(number)
            if not condition["disabled"]:
                enabled.setdefault(number, []).append(condition["ref"])
        trigger = condition["trigger"]
        if trigger["kind"] == "event" and trigger.get("event") is not None:
            heard.setdefault(trigger["event"], []).append(condition["ref"])
    # An event integration with number n hears event n.
    integrated = {
        row["trigger"]["number"]
        for row in document["integrations"]
        if row["trigger"]["kind"] == "event"
    }
    for number, refs in sorted(enabled.items()):
        if number < INTEGRATION_EVENTS:
            if number not in heard and number not in integrated:
                yield _finding(
                    "unheard-event",
                    refs,
                    f"An enabled condition fires event {number}, and no "
                    "condition or integration with an event trigger hears it.",
                )
        elif number not in integrated:
            yield _finding(
                "missing-integration",
                refs,
                f"An enabled condition fires event {number}, and no integration "
                "with an event trigger has that number.",
            )
    for number, refs in sorted(heard.items()):
        if number not in fired:
            yield _finding(
                "unfired-event",
                refs,
                f"A condition hears event {number} and no condition fires it, "
                "though the app or /api may fire it.",
            )
    for row in document["integrations"]:
        ref = f"integration:{row['id']}"
        kind, number = row["trigger"]["kind"], row["trigger"]["number"]
        if kind == "event" and number >= INTEGRATION_EVENTS and number not in enabled:
            yield _finding(
                "orphan-integration",
                (ref,),
                f"The integration waits for event {number}, and no enabled "
                "condition fires it.",
            )
        elif kind == "detached":
            yield _finding(
                "detached-integration",
                (ref,),
                "The integration has no trigger, so Designer hides it and can "
                "reuse its id, but its stored fields and their secrets stay on "
                "the server.",
            )


def _conditions(document: _Item) -> Iterator[Finding]:
    """The faults of each condition's link, sources, targets and parts."""
    leaves = document["leaves"]
    for condition in document["conditions"]:
        ref = condition["ref"]
        members = _members(condition)
        dangling = [member["index"] for member in members if member.get("dangling")]
        if dangling:
            yield _finding(
                "dangling-link",
                (ref,),
                f"The link names {_named(dangling, 'index', 'indices')} past "
                "the end of the module's link table.",
            )
        sources = _unknown_sources(condition, members)
        if sources:
            yield _finding(
                "unknown-source",
                (ref,),
                "No module in the device list carries "
                f"{_named(sources, 'the source mac', 'the source macs')} that "
                "the condition names.",
            )
        outside = dict.fromkeys(
            leaf
            for target in _targets(condition)
            if (leaf := target.get("leaf")) is not None
            and leaves[leaf].get("in_tree") is False
        )
        if outside:
            yield _finding(
                "unknown-target",
                (ref, *outside),
                f"The action targets {_counted(len(outside), 'leaf', 'leaves')} "
                "that no module's leaf tree holds.",
            )
        if condition["disabled"]:
            yield _finding("disabled", (ref,), "The condition is disabled.")
        parts = _unresolved_parts(condition, members)
        if parts:
            yield _finding(
                "unresolved",
                (ref,),
                "The decoder could not resolve part of the condition's "
                f"{listed(parts)}.",
            )


def _unknown_sources(condition: _Item, members: Sequence[_Item]) -> list[str]:
    """The source macs no device entry has, trigger first, each once. A KNX
    trigger source never counts."""
    trigger = condition["trigger"]
    sources: list[str] = []
    if (
        trigger["kind"] == "broadcast"
        and not trigger["known_source"]
        and trigger["group"] != KNX_GROUP
    ):
        sources.append(trigger["source"])
    sources += [
        member["source"]
        for member in members
        if not member.get("dangling") and not member["known_source"]
    ]
    return list(dict.fromkeys(sources))


def _unresolved_parts(condition: _Item, members: Sequence[_Item]) -> list[str]:
    """The parts of a condition that hold something unresolved."""
    trigger = condition["trigger"]
    if trigger["kind"] == "event":
        trigger_off = trigger.get("unresolved") is True
    else:
        trigger_off = any(_off(state) for state in trigger["predicates"])
    flags = {
        "trigger": trigger_off,
        "link": any(_off(member) for member in members),
        "action": condition["action"].get("unresolved") is True,
    }
    return [part for part, off in flags.items() if off]


def _scenes(document: _Item) -> Iterator[Finding]:
    """One finding per scene that acts on an object outside the inventory."""
    objects = document["objects"]
    for scene in document["scenes"]:
        unknown = dict.fromkeys(
            found
            for action in scene["actions"]
            if (found := action.get("object")) is not None and found not in objects
        )
        if unknown:
            yield _finding(
                "scene-unknown-object",
                (f"scene:{scene['id']}", *unknown),
                "The scene acts on "
                f"{_counted(len(unknown), 'object', 'objects')} outside the "
                "object inventory, which lists only the objects the library "
                "admits.",
            )


def _unsupported(document: _Item) -> Iterator[Finding]:
    """One finding per unsupported entry, about its module when it names one."""
    for index, entry in enumerate(document["unsupported"]):
        module = entry.get("module")
        yield _finding(
            "unsupported-module",
            () if module is None else (module,),
            f"Unsupported entry {index} of the graph names a part of the "
            "snapshot that the decoder could not read.",
        )


def _orphans(document: _Item) -> Iterator[Finding]:
    """One finding that counts the orphan description rows, if any."""
    count = len(document["orphan_descriptions"])
    if count:
        yield _finding(
            "orphan-description",
            (),
            "No decoded condition matches "
            f"{_counted(count, 'description row', 'description rows')} of the "
            "data table, and such a row can belong to a record the graph could "
            "not decode.",
        )


def _objects(document: _Item) -> Iterator[Finding]:
    """One finding per object on a CAN leaf that no module item carries."""
    leaves = document["leaves"]
    for ref, found in document["objects"].items():
        leaf = found["leaf"]
        entry = leaves.get(leaf)
        if (
            entry is not None
            and leaf.startswith(_CAN_LEAF)
            and entry.get("module") is None
        ):
            yield _finding(
                "object-without-module",
                (ref, leaf),
                "The object's leaf is a CAN leaf whose mac no module of the "
                "graph carries.",
            )


_RULES: tuple[Callable[[_Item], Iterator[Finding]], ...] = (
    _same_event,
    _infinite_repeat,
    _rewrite_conflict,
    _duplicate,
    _mac_collision,
    _events,
    _conditions,
    _scenes,
    _unsupported,
    _orphans,
    _objects,
)
