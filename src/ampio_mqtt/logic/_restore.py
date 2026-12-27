"""A backup of what a plan changes, and the plan that puts it back.

:func:`make_restore_plan` takes the rules of a backup and the link table that the
module has now. A restored rule keeps its stored bytes but for its link indices,
which name the same entries as in the backup. :func:`rebuild` makes a plan of
either kind again.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, cast

from ._catalogue import Catalogue
from ._change import CHANGE_SCHEMA
from ._checks import Finding, check, listed
from ._codec import (
    LinkEntry,
    LinkTable,
    decode_record,
    description_key,
    encode_record,
    split_container,
)
from ._data import read_data, read_value
from ._effects import Effects
from ._flags import clear_flag, flag_leaf, flag_name, placed_flags
from ._graph import LogicGraph
from ._graph_conditions import written_mac
from ._link_table import extend
from ._plan import (
    PROTECTED,
    Planner,
    Rule,
    Target,
    make_plan,
    named,
    new_findings,
    own_bundle,
)
from ._plan_file import (
    Blobs,
    ModuleFacts,
    NameRow,
    Plan,
    PlanError,
    document_text,
    json_sha256,
    read_blobs,
    read_document,
)
from ._sentences import name_text, quoted
from ._snapshot import BundleRef, LogicSnapshot

BACKUP_SCHEMA = "ampio-logic-backup/1"


@dataclass(frozen=True, slots=True)
class SavedName:
    """One row of the data table that a plan writes, or that names a rule of a
    module that the plan writes, with its value as stored text."""

    id: int | None  # None for a new row
    key: str
    before: str | None  # None for a row that the plan adds
    written: str  # what the run leaves; ``before`` for a row that it does not write


@dataclass(frozen=True, slots=True)
class Backup:
    """What a plan changes, as it was before, and the names of the rules of the
    modules that it writes."""

    taken_at: datetime  # a timezone-aware time
    bundle: BundleRef  # the web bundle that the plan was made with
    modules: tuple[tuple[ModuleFacts, Blobs], ...]
    names: tuple[SavedName, ...]
    # The factory mac, the slot and the name that the plan gives it.
    claimed_flags: tuple[tuple[int, int, str], ...]


def make_backup(plan: Plan, snapshot: LogicSnapshot, *, taken_at: datetime) -> Backup:
    """The backup of what ``plan`` changes on ``snapshot``, which it was made on.
    ``taken_at`` is a timezone-aware time."""
    written = {module.facts.factory_mac: module.after for module in plan.modules}
    names = {
        row.key: SavedName(row.id, row.key, row.before, row.after) for row in plan.names
    }
    stored = read_data(snapshot.data).descriptions
    for module in plan.modules:
        for key, _ in _meanings(module.before):
            row = stored.get(key)
            if row is not None and row.description is not None:
                value = snapshot.data["List"][row.position]["value"]
                names.setdefault(key, SavedName(row.id, key, value, value))
    return Backup(
        taken_at=taken_at,
        bundle=plan.bundle,
        modules=tuple((module.facts, module.before) for module in plan.modules),
        names=tuple(names.values()),
        claimed_flags=tuple(
            # A plan names each flag that it claims.
            (mac, slot, cast(str, flag_name(written[mac].descriptions, slot)))
            for mac, slot in plan.claimed_flags
        ),
    )


def dump_backup(backup: Backup) -> str:
    """The backup as JSON text in the ``ampio-logic-backup/1`` form."""
    document = {
        "schema": BACKUP_SCHEMA,
        **asdict(backup),
        "taken_at": backup.taken_at.isoformat(),
    }
    return document_text({**document, "sha256": json_sha256(document)})


def load_backup(text: str) -> Backup:
    """Read a backup from its JSON text.

    Raises :class:`PlanError` when the text is not JSON, names a schema other
    than ``ampio-logic-backup/1``, or is not exactly what :func:`dump_backup`
    wrote.
    """
    return read_document(text, "backup", BACKUP_SCHEMA, _backup, dump_backup)


def _backup(document: Mapping[str, Any]) -> Backup:
    return Backup(
        taken_at=datetime.fromisoformat(document["taken_at"]),
        bundle=BundleRef(**document["bundle"]),
        modules=tuple(
            (ModuleFacts(**facts), read_blobs(blobs))
            for facts, blobs in document["modules"]
        ),
        names=tuple(SavedName(**row) for row in document["names"]),
        claimed_flags=tuple(
            (mac, slot, name) for mac, slot, name in document["claimed_flags"]
        ),
    )


def make_restore_plan(
    snapshot: LogicSnapshot, catalogue: Catalogue, backup: str, *, now_ms: int
) -> Plan:
    """The plan that puts ``backup``, the text of a backup, back on the
    installation of ``snapshot``.

    The modules of the backup get its rules in place of their own. A name row that
    the change wrote over gets its old value, and a flag that it claimed loses its
    name. Each stays when somebody changed it since. A rule of the backup whose name
    row is gone gets a new one, because Designer moves the row of a rule that it
    changes. The name of a flag also stays when it has a room or a device type now,
    when a rule on another module uses the flag, or when rules that cannot be read
    could use it. A row that the change added stays.

    Raises :class:`PlanError` for text that is not a backup, for a restore that
    would change nothing, and for one that must not be written, and
    :class:`CompileError` for a link table or a channel name record that cannot
    take the change. A rule that can start something protected must be the same
    before the restore, after it, and between its writes, and a save of its module
    must not start it.
    """
    bundle = own_bundle(snapshot, catalogue)
    saved = load_backup(backup)
    planner = _RestorePlanner(snapshot, catalogue, now_ms)
    planner.put_back(saved)
    after = planner.refuse_protected()
    refs = planner.refs()
    return planner.plan(
        backup,
        bundle,
        after,
        planner.new_findings(after),
        asked=refs.names,
        notes=planner.notes,
    )


def refused_undo(
    plan: Plan, before: LogicSnapshot, after: LogicSnapshot, catalogue: Catalogue
) -> str | None:
    """Why a restore of the backup of ``plan`` is refused right after the run, or
    None. ``before`` and ``after`` are the installation without and with the plan."""
    backup = make_backup(plan, before, taken_at=before.captured_at)
    # No plan touches a rule that can start something protected, so the way back
    # does not either.
    try:
        _RestorePlanner(after, catalogue, plan.now_ms).put_back(backup)
    except PlanError as err:
        return str(err)
    return None


def rebuild(plan: Plan, snapshot: LogicSnapshot, catalogue: Catalogue) -> Plan:
    """``plan`` made again on ``snapshot``, whose own bundle does not count.

    The second plan has another id, or is refused, once a fact that the first one
    rests on has changed. Raises as :func:`make_plan` and :func:`make_restore_plan`
    do, and :class:`PlanError` for a plan that was made from another document.
    """
    makers = {CHANGE_SCHEMA: make_plan, BACKUP_SCHEMA: make_restore_plan}
    schema = json.loads(plan.origin)["schema"]
    if schema not in makers:
        raise PlanError(f"a plan made from a {schema!r} document cannot be made again")
    live = replace(snapshot, bundle=plan.bundle)
    return makers[schema](live, catalogue, plan.origin, now_ms=plan.now_ms)


# What a rule does: its description key, which holds all its bytes but the id and
# the link indices, and the entries that these name. Then its id.
type _Meaning = tuple[str, int | None]


def _meanings(blobs: Blobs) -> list[_Meaning]:
    """What each rule does, whatever the place of its entries in the link table."""
    table = LinkTable(blobs.links)
    records = map(decode_record, split_container(blobs.conditions).records)
    return [(description_key(record, table), record.id) for record in records]


class _RestorePlanner(Planner):
    """One backup on its way to a plan."""

    def __init__(
        self, snapshot: LogicSnapshot, catalogue: Catalogue, now_ms: int
    ) -> None:
        super().__init__(snapshot, catalogue, now_ms)
        self.notes: list[str] = []  # what happens to the names

    def put_back(self, backup: Backup) -> None:
        """Put ``backup`` back. Raises :class:`PlanError` and :class:`CompileError`
        for all that a restore refuses but a change of what can start something
        protected."""
        for facts, blobs in backup.modules:
            self._put_rules_back(facts, blobs)
        for mac, slot, name in backup.claimed_flags:
            with named(f"module {written_mac(mac)}"):
                self._clear_flag(self._target(mac), slot, name)
        kept = {key for _, blobs in backup.modules for key, _ in _meanings(blobs)}
        for saved in backup.names:
            self._put_name_back(saved, saved.key in kept)
        if not self.names.rows and not any(map(_changes, self._targets.values())):
            raise PlanError(" ".join(["a restore would change nothing.", *self.notes]))
        self._refuse_unfit()

    def new_findings(self, after: LogicGraph) -> list[Finding]:
        """The findings that only the logic ``after`` has."""
        before = check(LogicGraph(self._before))
        return new_findings(before, check(after), self.refs())

    # --- what comes back ---

    def _put_rules_back(self, saved: ModuleFacts, blobs: Blobs) -> None:
        """Give a module the rules of ``blobs``, in their order."""
        name = written_mac(saved.factory_mac)
        target = self._target(saved.factory_mac)
        if _kind(target.facts) != _kind(saved):
            raise PlanError(
                f"module {name} has {_kind(target.facts)}, and the one in the backup "
                f"has {_kind(saved)}"
            )
        if target.facts.user_mac != saved.user_mac:
            raise PlanError(
                f"module {name} has the user mac {written_mac(target.facts.user_mac)}, "
                f"and the one in the backup had {written_mac(saved.user_mac)}. The old "
                "rules can name the module by that mac"
            )
        # A plan was made on the table of the backup, so it is whole.
        links = cast(tuple[LinkEntry, ...], LinkTable(blobs.links).entries)
        gone = list(zip(_meanings(target.before), target.rules, strict=True))
        rules: list[Rule] = []
        back: list[Rule] = []
        records = split_container(blobs.conditions).records
        for ordinal, meaning in enumerate(_meanings(blobs)):
            same = next((pair for pair in gone if pair[0] == meaning), None)
            if same is not None:
                gone.remove(same)
                rules.append(same[1])
                continue
            rule = f"rule {name}#{ordinal} of the backup"
            with named(rule):
                raw = self._relinked(target, records[ordinal], links)
            back.append(Rule(rule, raw))
            rules.append(back[-1])
        left = [rule for _, rule in gone]
        _pair(back, left)
        target.rules = [*rules, *(replace(rule, raw=None) for rule in left)]

    def _relinked(
        self, target: Target, raw: bytes, links: Sequence[LinkEntry]
    ) -> bytes:
        """The record ``raw``, whose indices count in ``links``, with the indices of
        the same entries in the table of ``target``, which takes the missing ones."""
        record = decode_record(raw)
        entries = [links[index] for index in record.link_indices]
        sources = [record.address, *(entry.address for entry in entries)]
        self._refuse_shared(mac for mac in sources if mac is not None)
        target.table, indices = extend(target.table, entries)
        return encode_record(replace(record, link_indices=indices))

    def _clear_flag(self, target: Target, slot: int, name: str) -> None:
        """Clear the name of a flag that the change claimed, unless it has another
        name, a room or a device type now, or a rule that stays uses it or cannot be
        read."""
        now = flag_name(target.descriptions, slot)
        if now is None:
            return
        flag = f"slot {slot + 1} of {written_mac(target.facts.factory_mac)}, "
        flag += quoted(now)
        leaf = flag_leaf(target.facts.user_mac, slot, self._catalogue)
        restored = tuple(f"{written_mac(mac)}#" for mac in self._targets)
        users = [r for r in self._effects.users(leaf) if not r.startswith(restored)]
        unread = [name for name, _ in self._unread()]
        if now != name:
            self.notes.append(
                f"Flag name kept: {flag}. It was {quoted(name)} after the change."
            )
        elif slot in placed_flags(target.descriptions):
            self.notes.append(
                f"Flag name kept: {flag}. It got a room or a device type after the "
                "change."
            )
        elif users:
            self.notes.append(
                f"Flag name kept: {flag}, because {listed(users)} "
                f"{'uses' if len(users) == 1 else 'use'} it."
            )
        elif unread:
            self.notes.append(
                f"Flag name kept: {flag}, because rules that cannot be read could use "
                f"it: {listed(unread)}."
            )
        else:
            target.descriptions = clear_flag(target.descriptions, slot)
            self.notes.append(f"Flag name cleared: {flag}.")

    def _put_name_back(self, saved: SavedName, kept: bool) -> None:
        """Give a name row its old value, unless it changed since the run. ``kept``
        tells whether a rule of the backup has the key of the row. Such a rule gets
        its name in a new row when the row is gone."""
        row = self.names.stored(saved.key)
        value = row.get("value")
        if value == saved.before:
            return
        _, name, _ = read_value(value)
        now = name_text(name)
        if saved.before is None:
            if kept and name is not None:
                self.notes.append(
                    f"Name kept: {now}. The rule had none before the change."
                )
            return
        _, old_name, _ = read_value(saved.before)
        old = name_text(old_name)
        gone = kept and old_name is not None and not self.names.has_row(saved.key)
        if gone or value == saved.written:
            self.names.rows[saved.key] = NameRow(
                row.get("id"), saved.key, value, saved.before
            )
            change = old if gone else f"{now} -> {old}"
            self.notes.append(f"Name put back: {change}.")
        else:
            self.notes.append(
                f"Name kept: {now}. It changed after the run of this backup, so the "
                f"old name {old} does not come back."
            )

    # --- the alarm ---

    def refuse_protected(self) -> LogicGraph:
        """The logic after the restore. Raises :class:`PlanError` when the rules
        that can start something protected are not the present ones, then or after
        the write of a module before the last one."""
        now = self._protected(self._before, 0)
        held = Counter(now.values())
        states = [
            self.changed_logic(count) for count in range(1, len(self._targets) + 1)
        ]
        for count, state in enumerate(states, 1):
            then = self._protected(state.document, count)
            holds = Counter(then.values())
            if holds == held:
                continue
            when = "after" if count == len(states) else "during"
            differ = (held - holds) | (holds - held)
            found = [
                f"{listed(refs)} {time}"
                for rules, time in ((now, "now"), (then, f"{when} the restore"))
                if (refs := [ref for ref, rule in rules.items() if rule in differ])
            ]
            raise PlanError(
                f"a restore cannot add, remove or change a rule that {PROTECTED}: "
                f"{listed(found)}. Make this change in Designer"
            )
        return states[-1]

    def _protected(self, document: Mapping[str, Any], count: int) -> dict[str, object]:
        """The rules of ``document`` that can start something protected, by ref,
        each as its module and what it does. The first ``count`` modules are
        written."""
        effects = Effects(document)
        rules: dict[str, object] = {}
        for position, target in enumerate(self._targets.values()):
            mac = written_mac(target.facts.factory_mac)
            blobs = target.write().after if position < count else target.before
            for ordinal, meaning in enumerate(_meanings(blobs)):
                rules[f"{mac}#{ordinal}"] = (mac, meaning)
        refs = [condition["ref"] for condition in document["conditions"]]
        # A rule on a module that is not written is always the same one.
        return {
            ref: rules.get(ref, ref)
            for ref in refs
            if effects.protected_path(ref) is not None
        }


def _kind(facts: ModuleFacts) -> str:
    return f"type {facts.type}, board {facts.board} and protocol {facts.protocol}"


def _changes(target: Target) -> bool:
    """Whether the plan changes the rules or the channel names of a module."""
    before, after = target.before, target.write().after
    return (before.conditions, before.descriptions) != (
        after.conditions,
        after.descriptions,
    )


def _pair(back: list[Rule], gone: list[Rule]) -> None:
    """Take each rule of ``back`` that replaces one of ``gone`` out of both lists,
    and give it the name of that one. The two have one trigger and one action, or
    else one of them."""
    for shared in (2, 1):
        for rule in list(back):
            old = next((old for old in gone if _shared(rule, old) == shared), None)
            if old is not None:
                rule.name = old.name
                back.remove(rule)
                gone.remove(old)


def _shared(rule: Rule, old: Rule) -> int:
    """How many of the trigger and the action two rules share."""
    return sum(a == b for a, b in zip(_parts(rule), _parts(old), strict=True))


def _parts(rule: Rule) -> tuple[object, bytes]:
    """The trigger and the action of a rule, as they are stored."""
    raw = cast(bytes, rule.raw)  # no rule is deleted yet
    record = decode_record(raw)
    trigger = (
        record.address,
        record.broadcast_type,
        record.extra_types,
        record.function,
        record.data,
    )
    return trigger, raw[record.action_offset :]
