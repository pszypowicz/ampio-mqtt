"""A change as the exact bytes to write, or a refusal with its reason.

:func:`make_plan` compiles a change file on a snapshot. :class:`Planner` holds what
every plan does with an installation, whatever it is made from.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import count, islice
from typing import Any, cast

from ._catalogue import ActionFallback, ActionId, Catalogue, is_kind
from ._change import (
    Add,
    Change,
    Delete,
    Edit,
    RuleRef,
    load_change,
    resolve_flags,
)
from ._checks import INTEGRATION_EVENTS, REFRESH_EVENT, Finding, check
from ._codec import (
    LinkTable,
    decode_record,
    description_key,
    split_container,
    without_terminator,
)
from ._compile import RuleCompiler
from ._data import read_data
from ._effects import PROTECTED_ACTIONS, Effects
from ._flags import assign_flags, name_flag, named_leaves
from ._graph import LogicGraph, decode
from ._graph_conditions import RUNS, written_mac
from ._graph_modules import RULES_READ, every_leaf, link_table, undecoded_rules
from ._leaves import parse_leaf_key
from ._link_table import CompileError, mixed_up, unsound
from ._modulemap import LeafTrees, ModuleMap, build_module_maps
from ._plan_file import (
    Blobs,
    ModuleFacts,
    ModuleWrite,
    NameRow,
    Plan,
    PlanError,
    base64_text,
    json_sha256,
)
from ._preview import render
from ._snapshot import BundleRef, LogicSnapshot
from ._triggers import TriggerResolver

# The findings about a rule with a part that the graph does not resolve.
_UNRESOLVED = frozenset(
    {"dangling-link", "unknown-source", "unknown-target", "unresolved"}
)

PROTECTED = (
    "can start something that drives an alarm or a lock, or that cannot be followed"
)


def make_plan(
    snapshot: LogicSnapshot, catalogue: Catalogue, change: str, *, now_ms: int
) -> Plan:
    """The plan that writes ``change``, the text of a change file, to the
    installation of ``snapshot``.

    Raises :class:`ChangeError` for text that is not a change file,
    :class:`CompileError` for a rule or a flag that cannot be stored as asked,
    and :class:`PlanError` for any other change that must not be written. A
    snapshot without a bundle, and a catalogue of another bundle, raise
    :class:`PlanError` too. A message names the operation, the flag or the
    module.
    """
    bundle = own_bundle(snapshot, catalogue)
    planner = _ChangePlanner(snapshot, catalogue, load_change(change), now_ms)
    planner.compile()
    after = planner.changed_logic()
    findings = planner.new_findings(after)
    return planner.plan(
        change,
        bundle,
        after,
        findings,
        asked=planner.refs().operations,
        claimed=planner.claimed,
    )


def own_bundle(snapshot: LogicSnapshot, catalogue: Catalogue) -> BundleRef:
    """The web bundle of ``snapshot``. Raises :class:`PlanError` when it names none,
    and when ``catalogue`` is of another one."""
    if snapshot.bundle is None:
        raise PlanError("the snapshot does not name its web bundle")
    if catalogue.bundle_sha256 != snapshot.bundle.sha256:
        raise PlanError("the catalogue is of another web bundle than the snapshot")
    return snapshot.bundle


def _logic_sha256(
    snapshot: LogicSnapshot, catalogue: Catalogue, after: LogicGraph
) -> str:
    """The digest of all the logic in ``snapshot``, masked values included, and of
    every leaf that a rule of ``after`` names. The time of the capture and the
    counters of the devices do not count."""
    document = decode(snapshot, catalogue, library="", reveal=True).document
    before = {key: document[key] for key in document if key != "snapshot"}
    return json_sha256([before, after.document["leaves"]])


@contextmanager
def named(entry: str) -> Iterator[None]:
    """Put ``entry`` before the message of a refusal."""
    try:
        yield
    except (CompileError, PlanError) as err:
        raise type(err)(f"{entry}: {err}") from None


@dataclass(slots=True)
class Rule:
    """One rule of a module that a plan writes."""

    name: str  # its ref in the snapshot, or what a message calls a new rule
    raw: bytes | None  # None for a deleted rule
    operation: int | None = None  # the operation that changes or adds it


@dataclass(slots=True)
class Target:
    """A module that a plan writes, with its fields as they are so far."""

    map: ModuleMap
    facts: ModuleFacts
    capacity: int
    before: Blobs
    rules: list[Rule]  # in the order to write; first the snapshot's by ordinal
    table: LinkTable
    descriptions: bytes

    def records(self) -> list[bytes]:
        return [rule.raw for rule in self.rules if rule.raw is not None]

    def write(self) -> ModuleWrite:
        after = Blobs(b"".join(self.records()), self.table.raw, self.descriptions)
        return ModuleWrite(self.facts, self.before, after)

    def key(self, raw: bytes) -> str:
        """The description key of a record of this module."""
        return description_key(decode_record(raw), self.table)


class Refs:
    """What the rules of the written modules are called in the changed logic."""

    def __init__(self, targets: Iterable[Target]) -> None:
        # The new ref by the rule's name, or None for a deleted rule.
        self.moved: dict[str, str | None] = {}
        self.operations: dict[str, int] = {}  # of each new or edited rule, by new ref
        for target in targets:
            ordinals = count()
            for rule in target.rules:
                ref = None
                if rule.raw is not None:
                    ref = f"{written_mac(target.facts.factory_mac)}#{next(ordinals)}"
                    if rule.operation is not None:
                        self.operations[ref] = rule.operation
                self.moved[rule.name] = ref
        # The rule's name by its new ref.
        self.names = {ref: name for name, ref in self.moved.items() if ref is not None}

    def named(self, refs: Iterable[str]) -> list[str]:
        """``refs`` as the change file names them."""
        return [self.names.get(ref, ref) for ref in refs]


class _Names:
    """The name rows that a plan writes. A name belongs to a description key, so
    equal rules on two modules share it."""

    def __init__(self, reply: Mapping[str, Any], now_ms: int) -> None:
        self.rows: dict[str, NameRow] = {}  # by key
        self._stored = read_data(reply).descriptions
        self._reply = reply
        self._now_ms = now_ms
        self._asked: dict[str, str | None] = {}

    def ask(self, key: str, description: str | None) -> None:
        """Note that an operation wants ``description`` for ``key``, and raise
        :class:`PlanError` when another one wants something else."""
        if self._asked.setdefault(key, description) != description:
            raise PlanError(
                "another operation gives an equal rule another description, and "
                "equal rules share one"
            )

    def put(self, key: str, description: str | None, *, asked: bool) -> None:
        """Give the rule with ``key`` the name ``description``.

        A rule without a name takes the one that ``key`` has, unless the change
        ``asked`` for none. A row that already says what it must is not written.
        """
        stored = self._stored.get(key)
        if description is not None or asked:
            self.ask(key, description)
        elif stored is not None or key in self.rows:
            return
        if stored is None or stored.description != description:
            self.rows[key] = self._row(key, description)

    def stored(self, key: str) -> Mapping[str, Any]:
        """The stored row of ``key``, or an empty one."""
        found = self._stored.get(key)
        return {} if found is None else self._reply["List"][found.position]

    def has_row(self, key: str) -> bool:
        """Whether the table has a row of ``key``, also one that cannot be read."""
        return any(row.get("key") == key for row in self._reply["List"])

    def table(self) -> dict[str, Any]:
        """The data reply with the written rows. A new row has no id yet, and it
        stands at the end with the id 0."""
        rows = list(self._reply["List"])
        for key, row in self.rows.items():
            if key in self._stored:
                position = self._stored[key].position
                rows[position] = {**rows[position], "value": row.after}
            else:
                rows.append({"id": 0, "key": key, "type": None, "value": row.after})
        return {**self._reply, "List": rows}

    def _row(self, key: str, description: str | None) -> NameRow:
        """The row of ``key`` with ``description`` and with the rest of its
        stored value."""
        row = self.stored(key)
        before = row.get("value")
        body: dict[str, Any] = {"created": self._now_ms}
        if before is not None:
            body = json.loads(base64.b64decode(before))
        if description is None:
            body.pop("description", None)
        else:
            body["description"] = description
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        return NameRow(row.get("id"), key, before, base64_text(text.encode()))


class Planner:
    """What a plan writes to one installation, and what it refuses whatever it is
    made from.

    Raises :class:`PlanError` for a module that can run an alarm action and has
    rules that the graph lacks.
    """

    def __init__(
        self, snapshot: LogicSnapshot, catalogue: Catalogue, now_ms: int
    ) -> None:
        # The device list shows the terminator of a write until the server reads the
        # module again. No plan depends on that.
        snapshot = _without_terminators(snapshot)
        self._snapshot = snapshot
        self._catalogue = catalogue
        self._now_ms = now_ms
        self._rows: Sequence[Any] = snapshot.device_list["devices"]
        self._before = decode(snapshot, catalogue, library="").document
        self._effects = Effects(self._before)
        self._maps = build_module_maps(self._rows, catalogue)
        self._trees = LeafTrees(catalogue)
        self._resolver = TriggerResolver(self._maps, catalogue, self._trees)
        self._targets: dict[int, Target] = {}  # by factory mac
        self.names = _Names(snapshot.data, now_ms)
        self._refuse_unread_alarms()

    def refs(self) -> Refs:
        """What the rules are called once the plan is written."""
        return Refs(self._targets.values())

    # --- the modules ---

    def _refuse_unread_alarms(self) -> None:
        """Raise :class:`PlanError` for a module that can run an alarm action and
        has rules that the graph lacks. One of them could be on a path to the
        alarm."""
        for name, module in self._unread():
            if self._can_run_alarm(module):
                raise PlanError(
                    f"{name} can have an alarm function, and it has rules that cannot "
                    "be read. One of them could lead from the change to the alarm"
                )

    def _unread(self) -> Iterator[tuple[str, ModuleMap]]:
        """The modules that have rules which the graph lacks, each after what a
        message calls it."""
        unread = {
            entry["module"]
            for entry in self._before["unsupported"]
            if entry["reason"] not in RULES_READ
        }
        for module in self._maps.modules:
            mac = module.factory_mac
            if mac is None or self._maps.by_factory_mac[mac] is not module:
                yield f"device entry {module.index}", module
            elif written_mac(mac) in unread:
                yield f"module {written_mac(mac)}", module

    def _can_run_alarm(self, module: ModuleMap) -> bool:
        """Whether a module has an alarm action, or a function that one drives.

        An entry without a map is read as one of an older protocol, which adds
        the functions and the actions of its type. An entry whose lists of them
        cannot be read counts too.
        """
        row = self._rows[module.index]
        if not isinstance(row, dict):
            return False
        if module.refusal is not None:
            older = {**row, "macProd": 0, "macUser": 0, "protocol": 23}
            (module,) = build_module_maps([older], self._catalogue).modules
        kinds = PROTECTED_ACTIONS - {"KeyLock"}
        actions: tuple[ActionId | ActionFallback, ...] = (
            *self._catalogue.action_ids.values(),
            *self._catalogue.action_fallback.values(),
        )
        alarms = {entry.sf_id for entry in actions if entry.action_type in kinds}
        return (
            module.refusal is not None
            or any(entry.sf_id in alarms for entry in module.supported)
            or any(entry.action_type in kinds for entry in module.actions.values())
        )

    def _target(self, mac: int) -> Target:
        """The module with the factory mac ``mac``.

        Raises :class:`PlanError` when a part of its logic cannot be read, when
        another device entry has one of its macs, and when its link table is not
        sound.
        """
        if mac in self._targets:
            return self._targets[mac]
        name = written_mac(mac)
        module = self._maps.by_factory_mac.get(mac)
        if module is None:
            raise PlanError(f"module {name} is not in the installation")
        with named(f"module {name} cannot be written"):
            for entry in self._before["unsupported"]:
                if entry["module"] == name:
                    ordinal = entry["ordinal"]
                    rule = "" if ordinal is None else f"rule {name}#{ordinal}: "
                    raise PlanError(f"{rule}{entry['reason']}")
            device = module.device
            if device is None:
                raise PlanError(str(module.refusal))
            if sum(other.factory_mac == mac for other in self._maps.modules) > 1:
                raise PlanError("more than one device entry has its factory mac")
            user = cast(int, module.user_mac)  # a module with a map has one
            self._refuse_shared([user])
            # Every field below decoded, or it would have an unsupported entry.
            row = self._rows[module.index]
            table = cast(LinkTable, link_table(row))
            before = Blobs(
                base64.b64decode(row["conditions"]),
                table.raw,
                base64.b64decode(row.get("descriptions", "")),
            )
            rules = split_container(before.conditions)
            if rules.remainder:
                raise PlanError("other bytes follow its last rule")
            capacity = row.get("conditionsMemSize")
            if not is_kind(capacity, int):
                raise PlanError("it does not state the size of its rule memory")
            target = Target(
                module,
                ModuleFacts(
                    mac, user, device.typ, device.pcb, device.protocol, device.soft
                ),
                capacity,
                before,
                [Rule(f"{name}#{n}", raw) for n, raw in enumerate(rules.records)],
                table,
                before.descriptions,
            )
            self._refuse_unsound(target)
        self._targets[mac] = target
        return target

    def _refuse_unsound(self, target: Target) -> None:
        records = [decode_record(raw) for raw in target.records()]
        reason = unsound(target.table, records, self._resolver)
        if reason is not None:
            raise PlanError(reason)

    def _refuse_unfit(self) -> None:
        """Raise :class:`PlanError` when a module that is written ends with a link
        table that is not sound, needs more memory than it has, gets a link or holds
        a rule that Designer would damage, or already holds a rule that the save must
        not start."""
        for target in self._targets.values():
            with named(f"module {written_mac(target.facts.factory_mac)}"):
                self._refuse_unsound(target)
                _refuse_overflow(target)
                if target.write().starts_rules:
                    self._refuse_mixed_up(target)
                    _refuse_damaged(target)
                    self._refuse_started(target)

    def _refuse_mixed_up(self, target: Target) -> None:
        old = LinkTable(target.before.links).entries or ()
        reason = mixed_up(target.table, len(old), self._resolver)
        if reason is not None:
            raise PlanError(reason)

    def _refuse_started(self, target: Target) -> None:
        """Raise :class:`PlanError` when the module holds an enabled rule that can
        start something protected, and that waits on a state or can run without the
        event that it waits for.

        This is about the rules before the write. A rule that the write brings must
        not start something protected at all.
        """
        module = written_mac(target.facts.factory_mac)
        for condition in self._before["conditions"]:
            ref = condition["ref"]
            if condition["module"] != module or condition["disabled"]:
                continue
            if condition["trigger"]["kind"] == "event" and not (
                self._effects.runs_on_save(ref)
            ):
                continue
            path = self._effects.protected_path(ref)
            if path is not None:
                raise PlanError(
                    f"a save starts all of its rules, and rule {ref} "
                    f"{PROTECTED}: {' -> '.join(path)}. Change this module in Designer"
                )

    def _refuse_shared(self, user_macs: Iterable[int]) -> None:
        """Raise :class:`PlanError` when more than one module has one of
        ``user_macs``."""
        for mac in user_macs:
            if len(self._maps.by_user_mac.get(mac, ())) > 1:
                raise PlanError(
                    f"more than one module has the user mac {written_mac(mac)}, so a "
                    "rule cannot tell them apart"
                )

    # --- the changed logic ---

    def changed_logic(self, count: int | None = None) -> LogicGraph:
        """The logic of :meth:`_changed`."""
        return decode(self._changed(count), self._catalogue, library="")

    def _changed(self, count: int | None = None) -> LogicSnapshot:
        """The snapshot with the written names and with the written fields of each
        module, or of the first ``count`` ones."""
        rows = list(self._rows)
        for target in islice(self._targets.values(), count):
            after = target.write().after
            rows[target.map.index] = {
                **rows[target.map.index],
                "conditions": base64_text(after.conditions),
                "linkedConditions": base64_text(after.links),
                "descriptions": base64_text(after.descriptions),
            }
        device_list = {**self._snapshot.device_list, "devices": rows}
        return replace(self._snapshot, device_list=device_list, data=self.names.table())

    def plan(
        self,
        origin: str,
        bundle: BundleRef,
        after: LogicGraph,
        findings: Sequence[Finding],
        *,
        asked: Collection[str],
        claimed: Iterable[tuple[int, int]] = (),
        notes: Sequence[str] = (),
    ) -> Plan:
        """The plan that leads to the logic ``after``, described as :func:`render`
        does with ``findings``, ``asked`` and ``notes``. One more note says when a
        restore cannot undo the plan."""
        # That module builds on this one.
        from ._restore import refused_undo

        plan = Plan(
            origin=origin,
            bundle=bundle,
            now_ms=self._now_ms,
            modules=tuple(target.write() for target in self._targets.values()),
            names=tuple(self.names.rows.values()),
            claimed_flags=tuple(claimed),
            preview="",
            logic_sha256=_logic_sha256(self._snapshot, self._catalogue, after),
        )
        document, changed = after.document, self._changed()
        reason = refused_undo(plan, self._snapshot, changed, self._catalogue)
        if reason is not None:
            text = f"This change cannot be undone with a restore: {reason}"
            notes = [*notes, f"{text.removesuffix('.')}."]
        preview = render(
            plan,
            self._before,
            document,
            moved=self.refs().moved,
            asked=asked,
            findings=findings,
            notes=notes,
            leaves=every_leaf(
                changed.device_list["devices"], self._catalogue, document["leaves"]
            ),
        )
        return replace(plan, preview=preview)


class _ChangePlanner(Planner):
    """One change on its way to a plan."""

    def __init__(
        self, snapshot: LogicSnapshot, catalogue: Catalogue, change: Change, now_ms: int
    ) -> None:
        super().__init__(snapshot, catalogue, now_ms)
        self._change = change
        self._conditions = {c["ref"]: c for c in self._before["conditions"]}
        stored_ids = {c["id"] for c in self._conditions.values()} - {None}
        self._compiler = RuleCompiler(
            self._maps,
            self._trees,
            catalogue,
            groups=stored_ids | read_data(snapshot.data).groups.keys(),
        )
        self.claimed: list[tuple[int, int]] = []

    def compile(self) -> None:
        """Run the operations of the change on the modules that they name."""
        self._claim_flags()
        for index, operation in enumerate(self._change.operations):
            with named(f"operation {index}"):
                if isinstance(operation, Add):
                    self._add(index, operation)
                elif isinstance(operation, Edit):
                    self._edit(index, operation)
                else:
                    self._delete(operation)
        self._refuse_unfit()

    # --- the operations ---

    def _claim_flags(self) -> None:
        """Name the new flags, and put their leaves into the change."""
        flags = self._change.flags
        for index, flag in enumerate(flags):
            with named(f"flag {index}"):
                self._target(flag.module)
        slots = assign_flags(
            self._change, self._maps, self._rows, self._before, self._catalogue
        )
        for index, flag in enumerate(flags):
            slot, _ = slots[flag.id]
            target = self._target(flag.module)
            with named(f"flag {index}"):
                target.descriptions = name_flag(target.descriptions, slot, flag.name)
            self.claimed.append((flag.module, slot))
        leaves = {flag_id: leaf for flag_id, (_, leaf) in slots.items()}
        self._change = resolve_flags(self._change, leaves)

    def _add(self, index: int, operation: Add) -> None:
        rule = operation.rule
        holder = self._compiler.holder(rule.action)
        target = self._target(cast(int, holder.factory_mac))  # a holder has one
        self._refuse_shared(_named_macs(operation))
        raw, target.table = self._compiler.build(rule, holder, target.table)
        target.rules.append(Rule(f"operation {index}", raw, index))
        self.names.put(target.key(raw), operation.description or None, asked=False)

    def _edit(self, index: int, operation: Edit) -> None:
        target, rule = self._stored_rule(operation.ref)
        condition = self._conditions[rule.name]
        parts = operation.parts
        self._refuse_shared(_named_macs(operation))
        self._refuse_shared(_kept_sources(condition, parts))
        old = cast(bytes, rule.raw)  # one operation per rule, so it is not deleted
        old_key = target.key(old)
        new, target.table = self._compiler.edit(old, parts, target.map, target.table)
        rule.raw, rule.operation = new, index
        name = condition["description"]
        asked = "description" in parts
        description = cast(str | None, parts["description"]) or None if asked else name
        key = target.key(new)
        if key != old_key or description != name:
            self.names.put(key, description, asked=asked)
        elif new == old:
            raise PlanError("the rule is already as asked, so nothing would change")
        elif asked:
            self.names.ask(key, description)

    def _delete(self, operation: Delete) -> None:
        _, rule = self._stored_rule(operation.ref)
        rule.raw = None

    def _stored_rule(self, ref: RuleRef) -> tuple[Target, Rule]:
        """The rule that ``ref`` names in the snapshot, with its module."""
        target = self._target(ref.module)
        name = f"{written_mac(ref.module)}#{ref.ordinal}"
        if name not in self._conditions:
            raise PlanError(f"rule {name} is not in the snapshot")
        path = self._effects.protected_path(name)
        if path is not None:
            raise PlanError(
                f"rule {name} is protected, because it {PROTECTED}: "
                f"{' -> '.join(path)}. Edit or delete it in Designer"
            )
        return target, target.rules[ref.ordinal]

    # --- the changed logic ---

    def new_findings(self, after: LogicGraph) -> list[Finding]:
        """The findings that only the changed logic has. Raises
        :class:`PlanError` when that logic must not run."""
        refs = self.refs()
        found = check(after)
        self._refuse_events(after, refs)
        _refuse_unresolved(found, refs)
        new = new_findings(check(LogicGraph(self._before)), found, refs)
        _refuse_faults(new, refs)
        _refuse_paths(after, refs)
        return new

    def _refuse_events(self, after: LogicGraph, refs: Refs) -> None:
        """Raise :class:`PlanError` when a rule sends an event that no rule can
        send, because its action is new or because an enabled rule changes in
        more than its group and its name."""
        integrated = {
            row["trigger"]["number"]
            for row in self._before["integrations"]
            if row["trigger"]["kind"] == "event"
        }
        for condition in after.document["conditions"]:
            ref, number = condition["ref"], condition["action"].get("event")
            if ref not in refs.operations or number is None:
                continue
            stored = self._conditions.get(refs.names[ref])
            changed = {p for p in RUNS if stored is None or stored[p] != condition[p]}
            if "action" not in changed and (condition["disabled"] or not changed):
                continue
            where = f"operation {refs.operations[ref]}: a rule cannot send event"
            if number == REFRESH_EVENT:
                raise PlanError(
                    f"{where} {number}, because the M-SERV raises it itself when a "
                    "client asks for the object states"
                )
            if number >= INTEGRATION_EVENTS and number not in integrated:
                raise PlanError(
                    f"{where} {number}, because no integration with an event trigger "
                    "has that number"
                )


def _without_terminators(snapshot: LogicSnapshot) -> LogicSnapshot:
    """``snapshot`` with the rules of each module as the module itself holds them.
    Rules that the library does not decode stay as they are."""
    rows = list(snapshot.device_list["devices"])
    for index, row in enumerate(rows):
        if isinstance(row, dict) and undecoded_rules(row) is None:
            rules = without_terminator(base64.b64decode(row["conditions"]))
            rows[index] = {**row, "conditions": base64_text(rules)}
    return replace(snapshot, device_list={**snapshot.device_list, "devices": rows})


def _refuse_overflow(target: Target) -> None:
    """Raise :class:`PlanError` when the module needs more memory than before and
    more than it has, at the end or while it holds the new links with the old
    rules, because the links are written first."""
    after = target.write().after
    for blobs, what in (
        (after, "the rules and links"),
        (replace(target.before, links=after.links), "the old rules and the new links"),
    ):
        if blobs.memory > max(target.capacity, target.before.memory):
            raise PlanError(
                f"{what} need {blobs.memory} bytes, and the module has "
                f"{target.capacity}"
            )


def _refuse_damaged(target: Target) -> None:
    """Raise :class:`PlanError` when a rule that the module ends with has links and
    a count of extra broadcast types."""
    for rule in target.rules:
        if rule.raw is None:
            continue
        record = decode_record(rule.raw)
        # A count of 0 moves the link byte too.
        if record.extra_count is not None and record.link_byte is not None:
            raise PlanError(
                f"{rule.name}: the rule has links and a count of extra broadcast "
                "types, and Designer would damage it on its next save of the module. "
                "Make this change in Designer"
            )


def _named_macs(operation: Add | Edit) -> Iterator[int]:
    """The user macs of the leaves that ``operation`` names."""
    yield from (parse_leaf_key(leaf).mac for leaf in named_leaves(operation))


def _kept_sources(
    condition: Mapping[str, Any], parts: Mapping[str, object]
) -> Iterator[int]:
    """The user macs in the trigger and the link of a stored rule, without those
    that ``parts`` replace."""
    link = condition["link"]
    states = [] if "trigger" in parts else [condition["trigger"]]
    states += [] if "link" in parts or link is None else link["members"]
    # An event has no source, and neither has a dangling link.
    yield from (int(state["source"], 16) for state in states if "source" in state)


def _refuse_unresolved(found: Sequence[Finding], refs: Refs) -> None:
    """Raise :class:`PlanError` when a new or edited rule holds something that the
    graph does not resolve."""
    for finding in found:
        if finding.code in _UNRESOLVED and finding.subjects[0] in refs.operations:
            index = refs.operations[finding.subjects[0]]
            raise PlanError(f"operation {index}: {finding.message}")


def new_findings(
    before: Sequence[Finding], after: Sequence[Finding], refs: Refs
) -> list[Finding]:
    """The findings of ``after`` that ``before`` does not hold.

    A finding that only loses subjects is the same fault, and so are all
    duplicates of one rule.
    """
    known: dict[tuple[str, tuple[str, ...]], set[str]] = {}
    for finding in before:
        subjects = finding.subjects
        fault = subjects[-1:] if finding.code == "duplicate" else subjects
        moved = (refs.moved.get(subject, subject) for subject in subjects)
        held = known.setdefault((finding.code, fault), set())
        held.update(ref for ref in moved if ref is not None)
    return [
        finding
        for finding in after
        if not any(
            code == finding.code and held.issuperset(finding.subjects)
            for (code, _), held in known.items()
        )
    ]


def _refuse_faults(new: Sequence[Finding], refs: Refs) -> None:
    """Raise :class:`PlanError` for a new error or a new duplicate."""
    for finding in new:
        if finding.severity != "error" and finding.code != "duplicate":
            continue
        reason = finding.message
        if finding.code == "duplicate":
            reason = "the rules would be equal, and they are on one module"
        raise PlanError(f"{' and '.join(refs.named(finding.subjects))}: {reason}")


def _refuse_paths(after: LogicGraph, refs: Refs) -> None:
    """Raise :class:`PlanError` when a new or edited rule can start something
    protected."""
    effects = Effects(after.document)
    for ref, index in refs.operations.items():
        path = effects.protected_path(ref)
        if path is not None:
            raise PlanError(
                f"operation {index}: the rule {PROTECTED}: "
                + " -> ".join(refs.named(path))
            )
