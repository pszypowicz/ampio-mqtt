"""docs/designer-logic.md and the logic documents pin each other.

The page's tables give the keys of the snapshot, the graph and the findings,
the finding codes, and the reasons of unsupported entries and undecoded
actions. Each table is compared with the documents that the library writes for
invented witnesses, each decoded masked and revealed.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import test_graph_integrations as integration_rows
import test_graph_scenes as scene_rows
from test_graph import (
    ABSENT,
    CUT,
    FLAG,
    GRAPH_CATALOGUE,
    GRAPH_FUNCTIONS,
    HEADLESS,
    HOLDER,
    HOLDER_FACTORY,
    LAMP,
    LINKED,
    PAST_THE_TAIL,
    RICH,
    SHORT,
    SOURCE,
    SOURCE_FACTORY,
    SWITCH,
    device,
    entry,
    fires,
    graph_function,
    logic_snapshot,
    record,
    switches,
    term,
    tree_snapshot,
)

from ampio_mqtt.logic import (
    BroadcastLayout,
    BundleRef,
    Catalogue,
    FunctionEntry,
    LogicGraph,
    LogicSnapshot,
    SnapshotObject,
    check,
    decode,
    dump_findings,
    dump_graph,
    dump_snapshot,
)
from ampio_mqtt.logic._actions._decode import REGISTRY, decode_data
from ampio_mqtt.logic._actions._layout import Context
from ampio_mqtt.logic._catalogue import action_fallback, broadcast_set
from ampio_mqtt.logic._checks import _CODES
from ampio_mqtt.logic._codec import (
    MIDDLE_FUNCTION_NAMES,
    MIDDLE_TAIL,
    ConditionRecord,
    Int32Value,
    encode_record,
)
from ampio_mqtt.logic._graph_integrations import _FIELDS, _TRIGGERS
from ampio_mqtt.logic._graph_scenes import _KNOWN_VERBS, _NUMERIC_VERBS, _PIN_VERBS
from ampio_mqtt.logic._legacy import check_names

_PAGE = Path(__file__).resolve().parents[1] / "docs" / "designer-logic.md"
_NAME = re.compile(r"`([^`]+)`")
_HEADING = re.compile(r"#{2,6} (.+)")
_TYPES = frozenset(
    {"string", "integer", "number", "boolean", "null", "array", "object"}
)

# A path's JSON types, and whether masking changes its value.
type Rows = dict[str, tuple[frozenset[str], bool]]


# --- the page -------------------------------------------------------------------


def _sections(text: str) -> dict[str, list[str]]:
    """The lines under each heading, up to the next heading. A heading that
    repeats fails."""
    sections: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in text.splitlines():
        found = _HEADING.fullmatch(line)
        if found is None:
            lines.append(line)
            continue
        assert found[1] not in sections, f"the heading {found[1]} repeats"
        lines = sections[found[1]] = []
    return sections


def _tables(lines: Sequence[str]) -> Iterator[tuple[tuple[str, ...], list[list[str]]]]:
    """Each table in ``lines``: its header cells and the cells of its rows."""
    rows: list[list[str]] = []
    for line in [*lines, ""]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif rows:
            header, rule, *body = rows
            assert all(cell and set(cell) <= set("-:") for cell in rule), rule
            yield tuple(header), body
            rows = []


def _table(text: str, heading: str, header: tuple[str, ...]) -> list[list[str]]:
    """The rows of the one table with ``header`` under ``heading``."""
    sections = _sections(text)
    assert heading in sections, f"no heading {heading}"
    found = [body for head, body in _tables(sections[heading]) if head == header]
    assert len(found) == 1, f"{heading} has {len(found)} tables with {header}"
    return found[0]


def _name(cell: str) -> str:
    """The one code span of a cell."""
    names = _NAME.findall(cell)
    assert len(names) == 1, cell
    return names[0]


def _types(cell: str) -> frozenset[str]:
    """The JSON types a cell names."""
    names = frozenset(_NAME.findall(cell))
    assert names, cell
    assert names <= _TYPES, cell
    return names


def _flag(cell: str) -> bool:
    assert cell in ("yes", "no"), cell
    return cell == "yes"


# --- JSON types and plain paths -------------------------------------------------


def _kind(value: object) -> str:
    """The JSON type of a decoded JSON value. A float is a number that can
    have a fraction, and an int is an integer."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    assert isinstance(value, dict), value
    return "object"


def _plain_paths(
    value: object, found: dict[str, set[str]], *, stop: frozenset[str] = frozenset()
) -> None:
    """Add the type of every path in ``value``, in order of first appearance.
    An object in a list adds only its keys, and a path in ``stop`` adds no
    paths below it."""

    def walk(value: object, path: str) -> None:
        if path and not (path.endswith("[]") and isinstance(value, dict)):
            found.setdefault(path, set()).add(_kind(value))
        if path in stop:
            return
        if isinstance(value, dict):
            for key, child in value.items():
                walk(child, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for child in value:
                walk(child, f"{path}[]")

    walk(value, "")


# --- graph paths ------------------------------------------------------------------

# The side of a masked and revealed pair that a masked form replaced whole.
_MISSING: Any = object()
# Each value of these maps is one item, and its key is data, written `*`.
_DATA_MAPS = frozenset({"objects", "leaves", "events"})
# The keys of these maps change with the layout or the kind, so a path ends at
# one, and its row gives the types of its values.
_OPEN_MAPS = frozenset({"capabilities", "params", "arrays", "fields"})


def _trigger(trigger: Mapping[str, Any]) -> str:
    if trigger["kind"] == "broadcast":
        return "Broadcast trigger"
    return "Unresolved event trigger" if "unresolved" in trigger else "Event trigger"


def _term(found: Mapping[str, Any]) -> str:
    if "byte" in found:
        return "Byte term"
    return "Typed-value block" if "data_type" in found else "32-bit block"


def _predicate(state: Mapping[str, Any]) -> str:
    if "raw" in state:
        return "Raw predicate"
    return "Unresolved predicate" if "unresolved" in state else "Leaf predicate"


def _member(member: Mapping[str, Any]) -> str:
    if "dangling" in member:
        return "Dangling link member"
    if "unresolved" in member:
        return "Link member with an unresolved state"
    return "Link member with a leaf predicate"


def _action(action: Mapping[str, Any]) -> str:
    return "Undecoded action" if "unresolved" in action else "Decoded action"


def _target(target: Mapping[str, Any]) -> str:
    return "Leaf target" if "leaf" in target else "Group target"


def _scene_action(action: Mapping[str, Any]) -> str:
    return "Unparsed scene action" if "unresolved" in action else "Scene action"


def _fixed(heading: str) -> Callable[[Mapping[str, Any]], str]:
    return lambda _: heading


# The heading of the table that lists an object's keys, by the object's path.
# An object at a path not listed here, such as `snapshot`, lists its keys in
# the table of the object around it. An object in a list or a data map must be
# listed.
_OWNERS: dict[str, Callable[[Mapping[str, Any]], str]] = {
    "": _fixed("Top level"),
    "modules[]": _fixed("Modules"),
    "objects.*": _fixed("Objects"),
    "leaves.*": _fixed("Leaves"),
    "groups[]": _fixed("Groups"),
    "conditions[]": _fixed("Conditions"),
    "conditions[].trigger": _trigger,
    "conditions[].trigger.terms[]": _term,
    "conditions[].trigger.predicates[]": _predicate,
    "conditions[].middle": _fixed("Middle function"),
    "conditions[].link": _fixed("Link"),
    "conditions[].link.members[]": _member,
    "conditions[].action": _action,
    "conditions[].action.targets[]": _target,
    "events.*": _fixed("Events"),
    "orphan_descriptions[]": _fixed("Orphan descriptions"),
    "integrations[]": _fixed("Integrations"),
    "scenes[]": _fixed("Scenes"),
    "scenes[].actions[]": _scene_action,
    "scenes[].schedules[]": _fixed("Scene schedule"),
    "unsupported[]": _fixed("Unsupported entries"),
}


class _GraphPaths:
    """The paths of masked and revealed graph pairs, by the heading of their
    table: each path's JSON types, and whether masking changes its value."""

    def __init__(self) -> None:
        self.tables: dict[str, Rows] = {}

    def add(self, masked: Mapping[str, Any], revealed: Mapping[str, Any]) -> None:
        self._walk("", "", masked, revealed, item=False)

    def _row(self, table: str, path: str, kinds: frozenset[str], changed: bool) -> None:
        rows = self.tables.setdefault(table, {})
        known, was = rows.get(path, (frozenset(), False))
        rows[path] = (known | kinds, was or changed)

    def _walk(
        self, table: str, path: str, masked: Any, revealed: Any, *, item: bool
    ) -> None:
        sides = [side for side in (masked, revealed) if side is not _MISSING]
        if path.rsplit(".", 1)[-1] in _OPEN_MAPS:
            self._open_map(table, path, masked, revealed)
            return
        objects = all(isinstance(side, dict) for side in sides)
        if path and not (item and objects):
            kinds = frozenset(_kind(side) for side in sides)
            self._row(table, path, kinds, _changed(path, masked, revealed))
        if any(isinstance(side, dict) for side in sides):
            self._keys(table, path, _only(dict, masked), _only(dict, revealed), item)
        elif any(isinstance(side, list) for side in sides):
            self._items(table, path, _only(list, masked), _only(list, revealed))

    def _open_map(self, table: str, path: str, masked: Any, revealed: Any) -> None:
        assert isinstance(masked, dict), path
        assert isinstance(revealed, dict), path
        assert masked.keys() == revealed.keys(), path
        kinds = frozenset(
            _kind(value) for side in (masked, revealed) for value in side.values()
        )
        changed = any(masked[key] != revealed[key] for key in masked)
        self._row(table, path, kinds, changed)

    def _keys(
        self, table: str, path: str, masked: Any, revealed: Any, item: bool
    ) -> None:
        if masked is not _MISSING and revealed is not _MISSING:
            assert masked.keys() == revealed.keys(), path
        keys = list(masked if revealed is _MISSING else revealed)
        if path in _DATA_MAPS:
            for key in keys:
                self._walk(
                    table,
                    f"{path}.*",
                    _at(masked, key),
                    _at(revealed, key),
                    item=True,
                )
            return
        owner = table
        pick = _OWNERS.get(path)
        if pick is None:
            assert not item, f"an object at {path} has no table"
        else:
            forms = {pick(side) for side in (masked, revealed) if side is not _MISSING}
            assert len(forms) == 1, path
            owner = forms.pop()
        for key in keys:
            child = f"{path}.{key}" if path else key
            self._walk(owner, child, _at(masked, key), _at(revealed, key), item=False)

    def _items(self, table: str, path: str, masked: Any, revealed: Any) -> None:
        if masked is not _MISSING and revealed is not _MISSING:
            assert len(masked) == len(revealed), path
            pairs = list(zip(masked, revealed, strict=True))
        elif revealed is not _MISSING:
            pairs = [(_MISSING, value) for value in revealed]
        else:
            pairs = [(value, _MISSING) for value in masked]
        for one, other in pairs:
            self._walk(table, f"{path}[]", one, other, item=True)


def _only(kind: type, value: Any) -> Any:
    """``value`` when it is of ``kind``, else the missing side."""
    return value if isinstance(value, kind) else _MISSING


def _at(side: Any, key: str) -> Any:
    return _MISSING if side is _MISSING else side[key]


def _changed(path: str, masked: Any, revealed: Any) -> bool:
    """Whether masking changes the value at ``path``. An object or a list on
    both sides compares by its parts, and ``revealed`` tells the two apart by
    design."""
    if path == "revealed" or masked is _MISSING or revealed is _MISSING:
        return False
    if _kind(masked) == _kind(revealed) and isinstance(masked, dict | list):
        return False
    return bool(masked != revealed)


# --- witnesses --------------------------------------------------------------------

TEMP, WIDE, BUZZER, PORT, GROUPS, ALARM = 20, 105, 41, 42, 43, 44
# The action destinations of the witness functions, and one that no function
# names.
BUZZING, FRAMING, GROUPING, ALARMING, UNNAMED = 0xA0, 0xB0, 0xC0, 0xE0, 0xD0
WITNESS_FUNCTIONS = {
    **GRAPH_FUNCTIONS,
    TEMP: replace(
        graph_function(
            "TEMP_VALUES",
            trigger="temperature",
            broadcasts={140: BroadcastLayout(0, 3, "temperature")},
        ),
        visual_type="temperature",
    ),
    WIDE: graph_function(
        "WIDE_VALUES", trigger="u32", broadcasts={24: BroadcastLayout(0, 32, "u32")}
    ),
    BUZZER: graph_function("BUZZER", action="buzzer", destination=BUZZING),
    PORT: graph_function("PORT", action="Rs232IntSys", destination=FRAMING),
    GROUPS: graph_function("GROUPS", action="GroupControl", destination=GROUPING),
    ALARM: graph_function("ALARM", action="Jablotron", destination=ALARMING),
}


def witness_catalogue() -> Catalogue:
    """The graph catalogue with a value trigger, a 32-bit trigger, and the
    action types whose layouts give scaled params, an array, a group target
    and a PIN digit with a sub-function."""
    enums = {name: dict(members) for name, members in GRAPH_CATALOGUE.enums.items()}
    enums["special_function"].update(
        {sf.name: sf_id for sf_id, sf in WITNESS_FUNCTIONS.items()}
    )
    switch = enums["action_type"]["bin"]
    names = ("SET", "RESET", "TOGGLE", "REWRITE")
    return replace(
        GRAPH_CATALOGUE,
        special_functions=WITNESS_FUNCTIONS,
        fixed_broadcasts=broadcast_set(WITNESS_FUNCTIONS, lambda sf: sf.fixed),
        action_fallback=action_fallback(WITNESS_FUNCTIONS),
        functions={f"{switch}_0": FunctionEntry(switch, 0, (), "Switch", names)},
        function_labels={**GRAPH_CATALOGUE.function_labels, "bin": {0: "Switch"}},
        enums=enums,
    )


WITNESS_CATALOGUE = witness_catalogue()
# Flag 5 of the source, past its supported count, and a value broadcast type
# whose layout is not one bit per io.
FORM_LINKS = entry(SOURCE, 128, 2, 5) + entry(SOURCE, 140, 2, 0)
# Each record reaches a form or a type that the other witnesses do not: a
# value with a unit, a 32-bit block, extra types, a middle function with a
# count and one without a time, an event trigger without a term, scaled
# params, a byte array, a group target, a destination without a type, a leaf
# outside the tree, a PIN digit with a sub-function, both unresolved link
# forms, and a function label with a sub-function name.
FORM_RECORDS: tuple[ConditionRecord, ...] = (
    switches(0x01, broadcast_type=140, function=2, terms=(term(0, 2, 0xFFFF, 1215),)),
    switches(
        0x01,
        broadcast_type=24,
        function=7,
        terms=(),
        int32_value=Int32Value(1, 6, 70000),
    ),
    switches(0x01, extra_types=bytes([5, 6])),
    switches(0x01, middle_function=2, middle_seconds=1.5, middle_count=3),
    switches(0x01, middle_function=4),
    fires(5, trigger=None, function=2, terms=()),
    record(BUZZING, (1, 3, 150, 9)),
    record(FRAMING, (2, 0x0A, 0x0B, 7)),
    record(GROUPING, (1, 0x35, 0x05, 2, 9)),
    record(UNNAMED, (1, 2)),
    switches(0x01, terms=(term(0, 2, 0x20, 0x20),)),
    record(ALARMING, (5,)),
    switches(0x01, links=bytes([0, 1])),
    record(SWITCH, (3, 0x01)),
)


def form_integrations() -> list[dict[str, object]]:
    """A row of every kind, a row of every trigger, a fractional number in a
    kept field, and a scene mode without a name."""
    rows = [
        integration_rows.row(kind, *columns, row_id=number, number=5)
        for number, (kind, columns, _, _) in enumerate(
            integration_rows.KIND_CASES, start=100
        )
    ]
    triggers = ("zbocze_narastajace", "zbocze_opadajace", "", "spare")
    rows += [
        integration_rows.row("bash_function", "true", row_id=number, trigger=trigger)
        for number, trigger in enumerate(triggers, start=200)
    ]
    rows.append(integration_rows.row("ipradio_volume", "73", 2.5, row_id=300))
    rows.append(integration_rows.row("run_scene", "Evening", 3, row_id=301))
    return rows


def form_scenes() -> list[dict[str, object]]:
    """A full scene, and one with an unknown verb, a fractional delay, no
    active field, and fractional and empty schedules."""
    odd = scene_rows.scene(
        (
            "set/007/fly/high",
            scene_rows.step("set/7/turnOn", 2.5),
        ),
        row_id=10,
        active=scene_rows.ABSENT,
        schedules=[{"day": 0.5, "hour": 6.5, "minute": 1.5, "action": 2.5}, {}],
    )
    return [scene_rows.FULL, odd]


FORMS = replace(
    logic_snapshot(
        [
            device(SOURCE_FACTORY, SOURCE, supported=(FLAG, 2, TEMP, 3, WIDE, 2)),
            device(HOLDER_FACTORY, HOLDER, *FORM_RECORDS, links=FORM_LINKS),
        ],
        objects=[SnapshotObject(5, None, "flaga", f"leaf_0_1a2b_{FLAG}_0_0")],
        integrations=form_integrations(),
        scenes=form_scenes(),
    ),
    server_version=None,
)


def module_snapshot() -> LogicSnapshot:
    """Device entries with each module field that the decoder cannot read, and
    records that do not decode before a container that stops early."""
    blob = SHORT + PAST_THE_TAIL + CUT + HEADLESS + encode_record(LAMP)
    return logic_snapshot(
        [
            device(0xA1, 0xB1, bytes([5, 1, 0, 0, 0]), protocol=25),
            device(0xA2, 0xB2, conditions="%%"),
            device(0xA3, 0xB3, conditions=ABSENT),
            device(
                0xA4,
                0xB4,
                fires(1),
                protocol=ABSENT,
                name="%%",
                linkedConditions=5,
                descriptions="%%",
            ),
            device(
                0xA5,
                ABSENT,
                fires(2),
                supportedFunctions=ABSENT,
                linkedConditions=ABSENT,
                descriptions=ABSENT,
                name=ABSENT,
                typ=ABSENT,
                conditionsMemSize=ABSENT,
            ),
            device(HOLDER_FACTORY, HOLDER, blob + bytes([3, 0, 0])),
        ]
    )


# Each witness snapshot and the catalogue it decodes with.
GRAPH_WITNESSES: tuple[tuple[LogicSnapshot, Catalogue], ...] = (
    (RICH, GRAPH_CATALOGUE),
    (LINKED, GRAPH_CATALOGUE),
    (tree_snapshot(), GRAPH_CATALOGUE),
    (module_snapshot(), GRAPH_CATALOGUE),
    (FORMS, WITNESS_CATALOGUE),
)


@functools.cache
def witness_graphs() -> tuple[tuple[dict[str, Any], dict[str, Any]], ...]:
    """Each witness decoded masked and revealed, as written and read back."""
    pairs = []
    for snapshot, catalogue in GRAPH_WITNESSES:
        masked, revealed = (
            json.loads(
                dump_graph(decode(snapshot, catalogue, library="0.81.0", reveal=reveal))
            )
            for reveal in (False, True)
        )
        pairs.append((masked, revealed))
    return tuple(pairs)


def graph_paths(
    pairs: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]],
) -> dict[str, Rows]:
    paths = _GraphPaths()
    for masked, revealed in pairs:
        paths.add(masked, revealed)
    return paths.tables


def snapshot_witnesses() -> tuple[LogicSnapshot, ...]:
    """A snapshot with every optional part present, and one with each absent."""
    present = replace(
        logic_snapshot(
            [],
            objects=[
                SnapshotObject(64, "Lamp", "przekaznik", f"leaf_0_1a2b_{FLAG}_0_0")
            ],
        ),
        bundle=BundleRef(asset="index-a1b2c3.js", sha256="ab" * 32),
    )
    absent = replace(
        present,
        server_version=None,
        bundle=None,
        objects=(SnapshotObject(65, None, "flaga", f"leaf_0_1a2b_{FLAG}_0_1"),),
    )
    return present, absent


def entry_snapshot() -> LogicSnapshot:
    """Device entries that give no module item, and a link table that is not
    a whole number of entries."""
    return logic_snapshot(
        [
            "not an object",
            device(ABSENT, 0xB1),
            device(0xA2, 0xB2, links=bytes(5)),
            device(0xA2, 0xB3),
        ]
    )


# A dispatch type, a func nibble and data for each undecoded-action reason
# that the graph witnesses do not reach.
ACTION_WITNESSES: tuple[tuple[str, int, bytes], ...] = (
    ("nope", 0, b""),
    ("rol", 9, b""),
    ("rol", 0, b""),
    ("MP3", 0, bytes([9])),
    ("Satel", 1, bytes([5, 6])),
    ("i16", 0, b""),
)


@functools.cache
def produced_reasons() -> tuple[frozenset[str], frozenset[str]]:
    """The reasons of the unsupported entries and of the undecoded actions
    that the witnesses give."""
    unsupported: set[str] = set()
    actions: set[str] = set()
    entries = decode(entry_snapshot(), GRAPH_CATALOGUE, library="0.81.0")
    graphs = [masked for masked, _ in witness_graphs()]
    for document in (*graphs, json.loads(dump_graph(entries))):
        unsupported.update(found["reason"] for found in document["unsupported"])
        for condition in document["conditions"]:
            if "unresolved" in condition["action"]:
                actions.add(condition["action"]["reason"])
    names = check_names(GRAPH_CATALOGUE, REGISTRY.catalogue_members())
    context = Context(SOURCE, 0, None, names)
    for kind, func, data in ACTION_WITNESSES:
        reason = decode_data(kind, 0, func, data, context).reason
        assert reason is not None, kind
        actions.add(reason)
    return frozenset(unsupported), frozenset(actions)


# --- the pins ---------------------------------------------------------------------

_SNAPSHOT = "The snapshot"
_SNAPSHOT_HEADER = ("Key", "Type", "Null", "Meaning")
_FINDINGS = "The findings document"
_FINDINGS_HEADER = ("Key", "Type", "Meaning")
_CODES_HEADING = "Finding codes"
_CODES_HEADER = ("Code", "Severity", "Designer", "Subjects", "Rule")
_GRAPH_HEADER = ("Path", "Type", "Masked", "Meaning")
_FIELDS_HEADING = "Integration fields"
_FIELDS_HEADER = ("Field", "Integrations", "Masked form")
_VERBS_HEADING = "Scene actions"
_VERBS_HEADER = ("Verbs", "Args")
_MIDDLE_HEADING = "Middle function"
_MIDDLE_HEADER = ("Function", "Label in Designer", "When the action runs", "Fills")
_UNSUPPORTED_REASONS = "Unsupported entry reasons"
_ACTION_REASONS = "Undecoded action reasons"
_REASONS_HEADER = ("Reason", "When")
# The pattern of each number placeholder in a reason template. Any other
# placeholder stands for any text.
_NUMBERS = {
    "<i>": "[0-9]+",
    "<n>": "[0-9]+",
    "<id>": "-?[0-9]+",
    "<mac>": "0x[0-9A-F]+",
}
_PLACEHOLDER = re.compile(r"<[a-z]+>")


def _graph_tables(text: str) -> dict[str, Rows]:
    """Every path table on the page, by its heading."""
    tables: dict[str, Rows] = {}
    for heading, lines in _sections(text).items():
        for header, body in _tables(lines):
            if header != _GRAPH_HEADER:
                continue
            assert heading not in tables, f"{heading} has two path tables"
            rows: Rows = {}
            for cells in body:
                path = _name(cells[0])
                assert path not in rows, f"{heading}: {path} is listed twice"
                rows[path] = (_types(cells[1]), _flag(cells[2]))
            tables[heading] = rows
    return tables


def check_graph(text: str, witnessed: Mapping[str, Rows]) -> None:
    """Each path table equals the paths the witnesses give its heading."""
    documented = _graph_tables(text)
    assert sorted(documented) == sorted(witnessed)
    for heading, rows in witnessed.items():
        assert documented[heading] == rows, heading


def check_snapshot(text: str) -> None:
    """The snapshot table lists the witnessed keys in their written order,
    each with its types and whether it can be null."""
    documented = [
        (_name(cells[0]), _types(cells[1]), _flag(cells[2]))
        for cells in _table(text, _SNAPSHOT, _SNAPSHOT_HEADER)
    ]
    found: dict[str, set[str]] = {}
    for snapshot in snapshot_witnesses():
        document = json.loads(dump_snapshot(snapshot))
        replies = frozenset(f"replies.{name}" for name in document["replies"])
        _plain_paths(document, found, stop=replies)
    witnessed = [
        (path, frozenset(kinds - {"null"}), "null" in kinds)
        for path, kinds in found.items()
    ]
    assert documented == witnessed


def check_findings(text: str) -> None:
    """The findings table lists the witnessed keys in their written order,
    each with its types."""
    documented = [
        (_name(cells[0]), _types(cells[1]))
        for cells in _table(text, _FINDINGS, _FINDINGS_HEADER)
    ]
    found: dict[str, set[str]] = {}
    for masked, revealed in witness_graphs():
        for document, shown in ((masked, False), (revealed, True)):
            findings = check(LogicGraph(document))
            written = dump_findings(findings, library="0.81.0", revealed=shown)
            _plain_paths(json.loads(written), found)
    witnessed = [(path, frozenset(kinds)) for path, kinds in found.items()]
    assert documented == witnessed


def check_codes(text: str) -> None:
    """The code table gives each code's severity and whether the rule is
    Designer's, once."""
    body = _table(text, _CODES_HEADING, _CODES_HEADER)
    documented = {_name(cells[0]): (_name(cells[1]), _flag(cells[2])) for cells in body}
    assert len(documented) == len(body)
    assert documented == dict(_CODES)


def reason_pattern(template: str) -> re.Pattern[str]:
    """The pattern of a reason template with its placeholders."""
    holes = [_NUMBERS.get(hole, ".+") for hole in _PLACEHOLDER.findall(template)]
    first, *rest = (re.escape(part) for part in _PLACEHOLDER.split(template))
    tail = "".join(hole + part for hole, part in zip(holes, rest, strict=True))
    return re.compile(first + tail)


def check_reasons(text: str, heading: str, produced: Collection[str]) -> None:
    """Each template of the reason table under ``heading`` fits a reason the
    witnesses give, and each reason they give fits one template."""
    body = _table(text, heading, _REASONS_HEADER)
    templates = {_name(cells[0]): reason_pattern(_name(cells[0])) for cells in body}
    assert len(templates) == len(body), heading
    for template, pattern in templates.items():
        assert any(pattern.fullmatch(reason) for reason in produced), template
    for reason in produced:
        fits = [t for t, pattern in templates.items() if pattern.fullmatch(reason)]
        assert len(fits) == 1, (reason, fits)


def _unsupported_check(text: str) -> None:
    check_reasons(text, _UNSUPPORTED_REASONS, produced_reasons()[0])


def _action_check(text: str) -> None:
    check_reasons(text, _ACTION_REASONS, produced_reasons()[1])


def test_the_reason_tables_give_the_reasons_the_code_gives() -> None:
    text = _PAGE.read_text()
    _unsupported_check(text)
    _action_check(text)


def test_a_reason_pattern_reads_its_placeholders() -> None:
    pattern = reason_pattern("entry <i> repeats <mac> for <type>")
    assert pattern.fullmatch("entry 12 repeats 0xC0DE for any text")
    assert not pattern.fullmatch("entry 1-2 repeats 0xC0DE for x")
    assert not pattern.fullmatch("entry 1 repeats 0xc0de for x")


@pytest.mark.parametrize(
    ("check", "first"),
    [
        (_unsupported_check, "cut action head"),
        (_action_check, "the holder has no user mac"),
    ],
)
def test_each_reason_check_fails_on_a_missing_and_an_extra_row(
    check: Callable[[str], None], first: str
) -> None:
    text = _PAGE.read_text()
    check(text)
    for changed in (_dropped(text, first), _added(text, first)):
        with pytest.raises(AssertionError):
            check(changed)


def test_the_code_table_pins_every_finding_code() -> None:
    check_codes(_PAGE.read_text())


def test_the_findings_table_pins_the_written_keys() -> None:
    check_findings(_PAGE.read_text())


def test_the_snapshot_table_pins_the_written_keys() -> None:
    check_snapshot(_PAGE.read_text())


def test_each_graph_table_pins_its_paths() -> None:
    check_graph(_PAGE.read_text(), graph_paths(witness_graphs()))


def test_the_field_table_names_every_integration_field() -> None:
    body = _table(_PAGE.read_text(), _FIELDS_HEADING, _FIELDS_HEADER)
    documented = [_name(cells[0]) for cells in body]
    named = {name for fields in _FIELDS.values() for name, _, _ in fields}
    assert len(documented) == len(set(documented))
    assert set(documented) == named


def test_the_verb_table_names_each_verb_group() -> None:
    body = _table(_PAGE.read_text(), _VERBS_HEADING, _VERBS_HEADER)
    groups = [frozenset(_NAME.findall(cells[0])) for cells in body]
    assert groups == [
        _NUMERIC_VERBS,
        _PIN_VERBS,
        _KNOWN_VERBS - _NUMERIC_VERBS - _PIN_VERBS,
        frozenset(),
    ]


def middle_fills() -> dict[str, frozenset[str]]:
    """The fields that each middle function name fills, read from a record
    of that function with a nonzero tail."""
    fills: dict[str, frozenset[str]] = {}
    for middle, name in MIDDLE_FUNCTION_NAMES.items():
        record = ConditionRecord(
            flags=middle << 4,
            extra_count=None,
            head=bytes(4),
            broadcast_type=0x10,
            extra_types=b"",
            id_bytes=b"",
            link_byte=None,
            link_indices=b"",
            function=0,
            data=b"",
            tail=bytes([1]) * MIDDLE_TAIL[middle],
            action_head=b"\x00",
            action_data=b"",
        )
        filled = {"time_s"} if record.middle_seconds is not None else set()
        if record.middle_count is not None:
            filled.add("count")
        fills[re.sub(r"_[0-9]+$", "_<n>", name)] = frozenset(filled)
    return fills


def check_middle(text: str) -> None:
    """The middle function table names each function once, with the fields
    that the function fills."""
    body = _table(text, _MIDDLE_HEADING, _MIDDLE_HEADER)
    documented: dict[str, frozenset[str]] = {}
    for cells in body:
        name = _name(cells[0])
        assert name not in documented, f"{name} is listed twice"
        documented[name] = frozenset(_NAME.findall(cells[3]))
    assert documented == middle_fills()


def test_the_middle_table_names_each_function_and_its_fields() -> None:
    check_middle(_PAGE.read_text())


def test_the_witnesses_reach_every_integration_kind_and_trigger() -> None:
    entries = [
        entry for masked, _ in witness_graphs() for entry in masked["integrations"]
    ]
    kinds = {found["kind"] for found in entries}
    assert set(_FIELDS) < kinds
    triggers = {found["trigger"]["kind"] for found in entries}
    assert triggers == {*_TRIGGERS.values(), "unknown"}


def test_a_form_no_witness_reaches_fails_the_graph_pin() -> None:
    # Without the forms witness, no action targets a group.
    fewer = graph_paths(witness_graphs()[:-1])
    assert "Group target" not in fewer
    with pytest.raises(AssertionError):
        check_graph(_PAGE.read_text(), fewer)


# --- each pin fails on a changed page -------------------------------------------


def _row(text: str, first: str) -> str:
    """The first table line whose first cell is the code span ``first``."""
    for line in text.splitlines():
        if line.startswith("|") and line.split("|")[1].strip() == f"`{first}`":
            return line
    raise AssertionError(f"no row {first}")


def _dropped(text: str, first: str) -> str:
    return text.replace(_row(text, first) + "\n", "", 1)


def _added(text: str, first: str) -> str:
    line = _row(text, first)
    extra = line.replace(f"`{first}`", f"`{first}x`", 1)
    return text.replace(line, f"{line}\n{extra}", 1)


def _edited(text: str, first: str, column: int, old: str, new: str) -> str:
    line = _row(text, first)
    cells = line.split("|")
    assert old in cells[column], (line, old)
    cells[column] = cells[column].replace(old, new, 1)
    return text.replace(line, "|".join(cells), 1)


def _graph_check(text: str) -> None:
    check_graph(text, graph_paths(witness_graphs()))


# Each pin, a row of its table, and a change to one of that row's cells.
PINS: list[tuple[Callable[[str], None], str, int, str, str]] = [
    (check_codes, "same-event", 2, "error", "warning"),
    (check_codes, "disabled", 3, "no", "yes"),
    (check_findings, "findings[].message", 2, "string", "integer"),
    (check_snapshot, "server_version", 2, "string", "integer"),
    (check_snapshot, "server_version", 3, "yes", "no"),
    (_graph_check, "conditions[].ref", 2, "string", "integer"),
    (_graph_check, "conditions[].key", 3, "yes", "no"),
    (check_middle, "counter", 4, "`count`", "`raw`"),
]


@pytest.mark.parametrize(("pin", "first", "column", "old", "new"), PINS)
def test_each_pin_fails_on_a_missing_an_extra_and_a_changed_row(
    pin: Callable[[str], None], first: str, column: int, old: str, new: str
) -> None:
    text = _PAGE.read_text()
    pin(text)
    for changed in (
        _dropped(text, first),
        _added(text, first),
        _edited(text, first, column, old, new),
    ):
        with pytest.raises(AssertionError):
            pin(changed)
