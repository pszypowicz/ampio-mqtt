"""The logic graph: a snapshot decoded with a catalogue into one JSON document.

:func:`decode` builds the ``ampio-logic-graph/1`` document, with its sensitive
values masked unless ``reveal``. Input that does not decode becomes an
``unsupported`` entry, and decoding goes on. :func:`dump_graph` and
:func:`load_graph` write and read the document's JSON text.
"""

from __future__ import annotations

import base64
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NoReturn

from ..errors import AmpioError
from ._actions import Action, ActionDecoder
from ._catalogue import Catalogue
from ._codec import (
    CodecError,
    ConditionRecord,
    Stop,
    decode_record,
    description_key,
    split_container,
)
from ._data import iso_created, read_data
from ._graph_conditions import (
    JsonObject,
    action_json,
    link_json,
    middle_json,
    rewrite_json,
    trigger_json,
)
from ._graph_integrations import read_integrations
from ._graph_modules import DeviceEntries, ModuleEntry
from ._graph_scenes import read_scenes
from ._leaves import LeafKeyError, parse_leaf_key
from ._mask import MASKED, masked_text
from ._modulemap import LeafTrees
from ._snapshot import LogicSnapshot, captured_text
from ._triggers import (
    BroadcastTrigger,
    DanglingLink,
    EventTrigger,
    LinkMember,
    Predicate,
    RawPredicate,
    TriggerResolver,
)
from ._utf8 import holds_lone_surrogate

GRAPH_SCHEMA = "ampio-logic-graph/1"

BOUNDARY = "the condition container stops at an invalid record"


class GraphError(AmpioError, ValueError):
    """Raised for a document that is not a usable ``ampio-logic-graph/1`` graph."""


@dataclass(frozen=True, slots=True)
class LogicGraph:
    """An installation's logic as the ``ampio-logic-graph/1`` JSON document."""

    document: Mapping[str, Any]


def dump_graph(graph: LogicGraph) -> str:
    """The graph as indented JSON text with a final newline.

    Raises :class:`ValueError` for NaN or an infinity, which JSON lacks.
    """
    text = json.dumps(graph.document, ensure_ascii=False, indent=2, allow_nan=False)
    return text + "\n"


def _no_constant(name: str) -> NoReturn:
    raise GraphError(f"the graph holds {name}, which JSON lacks")


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise GraphError(f"the graph holds {text}, which no finite float holds")
    return value


def load_graph(text: str) -> LogicGraph:
    """Read a graph from its JSON text.

    Raises :class:`GraphError` when the text is not JSON, holds NaN, an
    infinity, a number too large for a float or a lone surrogate, is not an
    object, or names a schema other than ``ampio-logic-graph/1``. A key this
    release does not know is kept.
    """
    try:
        document = json.loads(text, parse_constant=_no_constant, parse_float=_finite)
    except GraphError:
        raise
    except (ValueError, RecursionError) as err:
        raise GraphError("the graph is not JSON") from err
    if not isinstance(document, dict):
        raise GraphError("a logic graph is a JSON object")
    if holds_lone_surrogate(document):
        raise GraphError("the graph holds a lone surrogate")
    schema = document.get("schema")
    if schema != GRAPH_SCHEMA:
        raise GraphError(f"unknown graph schema {schema!r}, expected {GRAPH_SCHEMA!r}")
    return LogicGraph(document)


def decode(
    snapshot: LogicSnapshot,
    catalogue: Catalogue,
    *,
    library: str,
    reveal: bool = False,
) -> LogicGraph:
    """The logic of ``snapshot``, decoded with ``catalogue``, as a graph.

    ``library`` is the decoding library's version. Unless ``reveal``, every
    description key reads ``***``, and the capture time, the record bytes, the
    created times, the action payloads, each object leaf that is not a leaf
    key, each sensitive integration field, scene arg, unknown scene verb and
    unparsed scene action, and the scene schedules are masked. Raises
    :class:`CatalogueError` when the catalogue lacks a member name the
    decoders use.
    """
    return LogicGraph(_Decoder(snapshot, catalogue, reveal).document(library))


@dataclass(frozen=True, slots=True)
class _EventRefs:
    """The conditions that fire one event number, and those that hear it."""

    fired_by: list[str] = field(default_factory=list)
    heard_by: list[str] = field(default_factory=list)


class _Decoder:
    """One decode: the readers, and what the walk over the records finds."""

    def __init__(
        self, snapshot: LogicSnapshot, catalogue: Catalogue, reveal: bool
    ) -> None:
        self._snapshot = snapshot
        self._catalogue = catalogue
        self._reveal = reveal
        self._unsupported: list[JsonObject] = []
        devices = snapshot.device_list["devices"]
        trees = LeafTrees(catalogue)
        self._entries = DeviceEntries(devices, catalogue, trees, self._report)
        self._resolver = TriggerResolver(self._entries.maps, catalogue, trees)
        self._actions = ActionDecoder(catalogue)
        self._data = read_data(snapshot.data)
        self._conditions: list[JsonObject] = []
        self._leaves: set[str] = set()
        self._used_keys: set[str] = set()
        self._groups: set[int] = set()
        self._events: dict[int, _EventRefs] = {}

    def document(self, library: str) -> JsonObject:
        modules: list[JsonObject] = []
        for module in self._entries.maps.modules:
            entry = self._entries.entry(module)
            if entry is not None:
                if entry.blob is not None:
                    entry.item["conditions"] = self._records(entry, entry.blob)
                modules.append(entry.item)
        objects, by_leaf = self._objects()
        for position, reason in self._data.refused:
            self._report(None, None, None, f"data row {position}: {reason}")
        snapshot, catalogue = self._snapshot, self._catalogue
        integrations = read_integrations(
            snapshot.flag_conditions["List"],
            {number: refs.fired_by for number, refs in self._events.items()},
            self._report,
            reveal=self._reveal,
        )
        scenes = read_scenes(snapshot.scenes["List"], self._report, reveal=self._reveal)
        return {
            "schema": GRAPH_SCHEMA,
            "library": library,
            "revealed": self._reveal,
            "snapshot": {
                "captured_at": self._text(captured_text(snapshot.captured_at)),
                "server_version": snapshot.server_version,
            },
            "catalogue": {
                "bundle_sha256": catalogue.bundle_sha256,
                "extractor": catalogue.extractor,
            },
            "modules": modules,
            "objects": objects,
            "leaves": self._entries.leaves(self._leaves, by_leaf),
            "groups": self._group_list(),
            "conditions": self._conditions,
            "events": {
                str(number): {
                    "fired_by": refs.fired_by,
                    "heard_by": refs.heard_by,
                    "integration": integrations.event_rows.get(number),
                }
                for number, refs in sorted(self._events.items())
            },
            "orphan_descriptions": self._orphans(),
            "integrations": integrations.entries,
            "scenes": scenes,
            "unsupported": self._unsupported,
        }

    def _report(
        self, module: str | None, ordinal: int | None, offset: int | None, reason: str
    ) -> None:
        self._unsupported.append(
            {"module": module, "ordinal": ordinal, "offset": offset, "reason": reason}
        )

    def _records(self, entry: ModuleEntry, blob: bytes) -> int:
        """Add the conditions of one module's blob, and return how many decode."""
        container = split_container(blob)
        first: dict[str, str] = {}  # the first ref with each description key
        offset = count = 0
        for ordinal, raw in enumerate(container.records):
            try:
                record = decode_record(raw)
            except CodecError as err:
                self._report(entry.mac, ordinal, offset, str(err))
            else:
                self._conditions.append(
                    self._condition(entry, first, ordinal, raw, record)
                )
                count += 1
            offset += len(raw)
        if container.stop is Stop.BOUNDARY:
            self._report(entry.mac, None, container.stop_offset, BOUNDARY)
        return count

    def _condition(
        self,
        entry: ModuleEntry,
        first: dict[str, str],
        ordinal: int,
        raw: bytes,
        record: ConditionRecord,
    ) -> JsonObject:
        ref = f"{entry.mac}#{ordinal}"
        trigger = self._resolver.trigger(record)
        members = self._resolver.links(record, entry.table)
        action = self._actions.decode(record, entry.map)
        key = description_key(record, entry.key_table)
        earlier = first.setdefault(key, ref)
        self._used_keys.add(key)
        row = self._data.descriptions.get(key)
        self._note(ref, record, trigger, members, action)
        return {
            "ref": ref,
            "module": entry.mac,
            "ordinal": ordinal,
            "key": key if self._reveal else MASKED,
            "id": record.id,
            "group": record.group,
            "description": None if row is None else row.description,
            "created": None if row is None else self._created(row.created),
            "disabled": record.disabled,
            "trigger": trigger_json(trigger, record),
            "middle": middle_json(record),
            "link": link_json(members, record),
            "action": {
                **action_json(action, reveal=self._reveal),
                **rewrite_json(action, self._catalogue, reveal=self._reveal),
            },
            "duplicate_of": None if earlier == ref else earlier,
            "record": base64.b64encode(raw).decode("ascii") if self._reveal else None,
        }

    def _note(
        self,
        ref: str,
        record: ConditionRecord,
        trigger: BroadcastTrigger | EventTrigger,
        members: Sequence[LinkMember | DanglingLink],
        action: Action,
    ) -> None:
        """Gather the leaves, the event numbers and the group ids a condition
        names."""
        if isinstance(trigger, EventTrigger):
            if trigger.number is not None:
                self._event(trigger.number).heard_by.append(ref)
        else:
            for state in trigger.states:
                if isinstance(state, Predicate):
                    self._leaves.add(state.leaf)
                elif isinstance(state, RawPredicate):
                    self._leaves.update(state.leaves)
        for member in members:
            if isinstance(member, LinkMember) and isinstance(member.state, Predicate):
                self._leaves.add(member.state.leaf)
        self._leaves.update(t for t in action.targets if isinstance(t, str))
        if action.event is not None:
            self._event(action.event).fired_by.append(ref)
        if record.id is not None:
            self._groups.update((record.id, record.id & 1023))

    def _event(self, number: int) -> _EventRefs:
        return self._events.setdefault(number, _EventRefs())

    def _text(self, text: str) -> str:
        """``text`` as it is, or masked unless ``reveal``."""
        return text if self._reveal else masked_text(text)

    def _created(self, created: int | None) -> str | None:
        return None if created is None else self._text(iso_created(created))

    def _objects(self) -> tuple[JsonObject, dict[str, list[str]]]:
        """The objects by id, and the ids of the objects on each leaf key."""
        objects: JsonObject = {}
        by_leaf: dict[str, list[str]] = {}
        for found in sorted(self._snapshot.objects, key=lambda obj: obj.id):
            ref = str(found.id)
            leaf = found.leaf
            try:
                parse_leaf_key(leaf)
            except LeafKeyError:
                leaf = self._text(leaf)
                reason = f"object {ref} has a leaf that is not a leaf key"
                self._report(None, None, None, reason)
            else:
                by_leaf.setdefault(leaf, []).append(ref)
            objects[ref] = {"name": found.name, "kind": found.kind, "leaf": leaf}
        return objects, by_leaf

    def _group_list(self) -> list[JsonObject]:
        names = self._data.groups
        return [
            {"id": number, "name": names.get(number), "parent": _parent(number)}
            for number in sorted(names.keys() | self._groups)
        ]

    def _orphans(self) -> list[JsonObject]:
        """The description rows no record's key finds, and every shadowed
        row, in reply order."""
        data = self._data
        rows = [
            (row, False)
            for row in data.descriptions.values()
            if row.key not in self._used_keys
        ]
        rows += [(row, True) for row in data.shadowed]
        rows.sort(key=lambda pair: pair[0].position)
        return [
            {
                "key": row.key if self._reveal else MASKED,
                "created": self._created(row.created),
                "description": row.description,
                "shadowed": shadowed,
            }
            for row, shadowed in rows
        ]


def _parent(group: int) -> int | None:
    """The group a nested group sits in, or None for a top-level group."""
    return group & 1023 if group >= 1024 else None
