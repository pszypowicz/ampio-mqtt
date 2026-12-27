"""What a plan does, as the text that a person reads before they approve it.

:func:`render` describes the decoded bytes that a plan writes. The change file
takes no part, so a rule that was compiled wrongly reads wrongly.
:func:`render_rules` describes the rules of an installation in the same words.
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any

from ..errors import AmpioError
from ._catalogue import Catalogue
from ._checks import REFRESH_EVENT, Finding, listed
from ._codec import split_container
from ._effects import ALL_FLAG_FUNCTIONS, Effects, is_toggle
from ._flags import flag_name
from ._graph import decode
from ._graph_conditions import RUNS, written_mac
from ._graph_modules import RULES_READ, every_leaf
from ._plan_file import ModuleWrite, Plan
from ._sentences import Parts, Phrases, counted, name_text, plain, span
from ._snapshot import LogicSnapshot

type _Item = Mapping[str, Any]

_WIDTH = 100
_STEP = "  "  # from a heading to its items
# What the messages of the checks call the things that this text names.
_OWN_WORDS = (
    ("Condition", "Rule"),
    ("condition", "rule"),
    ("is a rewrite", "copies a state"),
)
_LEAF = re.compile(r"(?:the leaf )?(leaf(?:_[0-9a-f]+){5})")
_SHARED = "Shared name:"
_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')  # a name in quotes
# The findings that a plan does not list: the text says `(disabled)`, and the row
# of an old name stays on purpose.
_LEFT_OUT = frozenset({"disabled", "orphan-description"})


def render(
    plan: Plan,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    moved: Mapping[str, str | None],
    asked: Collection[str],
    findings: Sequence[Finding] = (),
    notes: Sequence[str] = (),
    leaves: Mapping[str, Any] | None = None,
) -> str:
    """The preview of ``plan``, in lines of 100 characters where the names allow
    it.

    ``before`` and ``after`` are the masked graph documents of the logic without
    and with the plan. ``moved`` gives the ref in ``after`` of each rule that a
    written module has in ``before``, or None for a deleted one. ``asked`` holds
    the refs in ``after`` of the rules that the change adds or edits by name.
    ``findings`` are those that only ``after`` has. ``notes`` are sentences to add.
    ``leaves`` holds every leaf of the installation in the form of the documents, so
    that a name shows its place when a leaf that no rule uses has it too.

    A ref has the number that the rule has after the change, and that of a
    deleted rule is its old one.
    """
    return _Preview(plan, before, after, moved, asked, leaves or {}).text(
        findings, notes
    )


def render_rules(
    snapshot: LogicSnapshot, catalogue: Catalogue, modules: Iterable[int]
) -> str:
    """The rules that the ``modules``, given by their factory macs, hold in
    ``snapshot``, in the words of a preview.

    Raises :class:`AmpioError` for a module without an entry and for one whose
    rules cannot be read, and :class:`CatalogueError` as :func:`decode` does.
    """
    document = decode(snapshot, catalogue, library="").document
    rows = snapshot.device_list["devices"]
    leaves = every_leaf(rows, catalogue, document["leaves"])
    phrases = Phrases({**document, "leaves": leaves})
    known = {module["mac"] for module in document["modules"]}
    unread = {
        entry["module"]: entry["reason"]
        for entry in document["unsupported"]
        if entry["reason"] not in RULES_READ
    }
    lines = []
    for mac in map(written_mac, modules):
        if mac not in known:
            raise AmpioError(f"the device list has no entry for module {mac}")
        if mac in unread:
            raise AmpioError(f"the rules of module {mac} cannot be read: {unread[mac]}")
        rules = [c for c in document["conditions"] if c["module"] == mac]
        lines.append(f"Module: {phrases.module(mac)}, {counted(len(rules), 'rule')}")
        for rule in rules:
            first = f"{_STEP}#{rule['ordinal']}  "
            lines += _line(first, phrases.rule(rule))
            lines += _labels(" " * len(first), phrases, rule)
    return _text(lines)


class _Preview:
    def __init__(
        self,
        plan: Plan,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
        moved: Mapping[str, str | None],
        asked: Collection[str],
        leaves: Mapping[str, Any],
    ) -> None:
        self._plan = plan
        self._after = after
        self._asked = asked
        # Both texts know the leaves of both graphs, so they tell leaves with one
        # name apart in the same way.
        old, new = before["leaves"], after["leaves"]
        self._was = Phrases({**before, "leaves": {**leaves, **new, **old}})
        self._now = Phrases({**after, "leaves": {**leaves, **old, **new}})
        self._old: dict[str, _Item] = {c["ref"]: c for c in before["conditions"]}
        self._new: dict[str, _Item] = {c["ref"]: c for c in after["conditions"]}
        self._modules: dict[str, _Item] = {m["mac"]: m for m in after["modules"]}
        self._integrations: dict[str, _Item] = {
            f"integration:{row['id']}": row for row in after["integrations"]
        }
        self._scenes = {f"scene:{s['id']}": s["name"] for s in after["scenes"]}
        self._effects = Effects(after)
        self._moved = {ref: moved.get(ref, ref) for ref in self._old}
        self._origin = {new: old for old, new in self._moved.items() if new is not None}
        # The rules that do something new, and those of them that the text has
        # already described.
        self._changed = {ref for ref in self._new if self._does_new(ref)}
        self._described: set[str] = set()

    def text(self, findings: Sequence[Finding], notes: Sequence[str]) -> str:
        lines = [line for write in self._plan.modules for line in self._module(write)]
        lines += self._shared_names()
        for note in notes:
            lines += _wrapped(note, 2)
        for finding in findings:
            if finding.code not in _LEFT_OUT:
                lines += _wrapped(self._finding(finding), 2)
        lines += self._refreshed()
        lines += self._unread()
        return _text(lines)

    def _finding(self, finding: Finding) -> str:
        """A finding in the words of this text."""
        subjects = [_node(subject) for subject in finding.subjects]
        text = f"New finding{f' on {listed(subjects)}' if subjects else ''}: "
        text += finding.message
        for word, own in _OWN_WORDS:
            text = text.replace(word, own)
        return _LEAF.sub(lambda found: self._now.leaf(found[1]), text)

    def _does_new(self, ref: str) -> bool:
        origin, rule = self._origin.get(ref), self._new[ref]
        if origin is None:
            return True
        was = self._old[origin]
        old, new = self._texts(was, rule)
        return any(was[part] != rule[part] for part in RUNS) and old != new

    def _texts(self, was: _Item, rule: _Item) -> tuple[Parts, Parts]:
        """A rule before and after. When both read the same, they name the modules of
        each part that is on other modules now."""
        old, new = self._was.rule(was), self._now.rule(rule)
        if old == new:
            before, after = self._was.modules(was), self._now.modules(rule)
            moved = [part for part in after if before[part] != after[part]]
            old, new = _on(old, before, moved), _on(new, after, moved)
        return old, new

    # --- one module ---

    def _module(self, write: ModuleWrite) -> Iterator[str]:
        mac = written_mac(write.facts.factory_mac)
        old = [c for c in self._old.values() if c["module"] == mac]
        new = [c for c in self._new.values() if c["module"] == mac]
        count = counted(len(old), "rule")
        if len(new) != len(old):
            count += f" -> {len(new)}"
        yield f"Module: {self._now.module(mac)}, {count}"
        for rule in old:
            if self._moved[rule["ref"]] is None:
                yield from self._whole("-", self._was, rule)
        yield from self._numbers(old)
        stored = split_container(write.before.conditions).records
        written = split_container(write.after.conditions).records
        for rule in new:
            origin = self._origin.get(rule["ref"])
            if origin is None:
                yield from self._whole("+", self._now, rule)
                yield from self._warnings(rule["ref"], _pad(rule))
            else:
                was = self._old[origin]
                same = stored[was["ordinal"]] == written[rule["ordinal"]]
                yield from self._kept(was, rule, same)
        for factory_mac, slot in self._plan.claimed_flags:
            if factory_mac == write.facts.factory_mac:
                name = flag_name(write.after.descriptions, slot)
                yield f"  New flag: slot {slot + 1}, {name_text(name)}"
        capacity = self._modules[mac]["condition_capacity"]
        yield f"  Memory after saving: {write.after.memory} of {capacity} bytes"
        if write.starts_rules:
            yield from self._started_again(new)

    def _started_again(self, rules: Iterable[_Item]) -> Iterator[str]:
        """What a module does with its ``rules`` when it takes new ones."""
        yield (
            f"{_STEP}Saving starts all rules of this module again. A rule whose trigger "
            "is true then runs once."
        )
        # A line does not break at a no-break space.
        found = [
            f"#{rule['ordinal']}{'\xa0(toggle)' if is_toggle(rule['action']) else ''}"
            for rule in rules
            if self._effects.runs_on_save(rule["ref"])
        ]
        if found:
            text = f"{_STEP}These rules can run then: {', '.join(found)}"
            for line in _wrapped(text, 4):
                yield line.replace("\xa0", " ")

    def _whole(self, mark: str, phrases: Phrases, rule: _Item) -> Iterator[str]:
        """A rule that is new or deleted."""
        yield from _split(f"  {mark} #{rule['ordinal']}  ", phrases.rule(rule))
        yield from _labels(_pad(rule), phrases, rule)

    def _kept(self, was: _Item, rule: _Item, same_bytes: bool) -> Iterator[str]:
        """What changes in a rule that stays, or nothing when nothing does."""
        ref, pad = rule["ref"], _pad(rule)
        notes = []
        if was["description"] != rule["description"]:
            names = name_text(was["description"]), name_text(rule["description"])
            notes.append(f"name: {' -> '.join(names)}")
        if was["id"] != rule["id"]:
            groups = self._was.group(was["id"]), self._now.group(rule["id"])
            notes.append(f"group: {' -> '.join(groups)}")
        head = f"  ~ #{rule['ordinal']}  "
        if ref in self._changed:
            moved = was["ordinal"] != rule["ordinal"]
            label = f"was #{was['ordinal']}: " if moved else "was: "
            before, after = self._texts(was, rule)
            yield from _line(head + label, before)
            yield from _line(pad + "now: ".ljust(len(label)), after)
        elif notes or not same_bytes:
            yield from _split(head, self._now.rule(rule))
        if not (notes or same_bytes or ref in self._changed):
            notes.append("The stored rule changes, but it reads as before.")
        if notes and same_bytes and ref not in self._asked:
            notes.append(
                f"{_SHARED} this rule equals a changed one, so its name changes too."
            )
        for note in notes:
            yield from _wrapped(pad + note, len(pad))
        if ref in self._changed:
            yield from self._warnings(ref, pad)

    def _numbers(self, old: Iterable[_Item]) -> Iterator[str]:
        """The rules of a module that get another number."""
        runs: list[list[int]] = []  # the first and the last rule, and the step
        for rule in old:
            moved = self._moved[rule["ref"]]
            if moved is None:
                continue
            number = rule["ordinal"]
            step = self._new[moved]["ordinal"] - number
            if runs and runs[-1][1:] == [number - 1, step]:
                runs[-1][1] = number
            else:
                runs.append([number, number, step])
        parts = [
            f"Rule #{first} becomes #{first + step}."
            if first == last
            else f"Rules {span(first, last, '#')} become "
            f"{span(first + step, last + step, '#')}."
            for first, last, step in runs
            if step
        ]
        if parts:
            yield from _wrapped(_STEP + " ".join(parts), 4)

    # --- what a changed rule touches ---

    def _warnings(self, ref: str, pad: str) -> Iterator[str]:
        """The other rules and the integrations that a changed rule meets, each under
        the first heading that fits it. Of two changed rules that are enabled, the
        later one names the other under the first two headings."""
        self._described.add(ref)
        rule = self._new[ref]
        hidden = set() if rule["disabled"] else self._changed - self._described
        found: list[tuple[str, Iterable[str]]] = [
            ("Also on this trigger:", self._effects.same_trigger(ref)),
            ("Also drives this output:", self._effects.same_target(ref)),
        ]
        found = [(text, [r for r in refs if r not in hidden]) for text, refs in found]
        if not rule["disabled"]:
            found += self._starts(ref)
        named = {ref}
        for heading, nodes in found:
            yield from self._items(pad, heading, nodes, named)
        loop = self._effects.loop(ref)
        if loop is not None:
            text = "Possible loop: this rule can start itself again"
            if through := [_node(node) for node in loop[1:]]:
                text += f", through {listed(through)}"
            more = list(self._items(pad, None, loop, named))
            yield from _wrapped(f"{pad}{text}{':' if more else '.'}", len(pad) + 4)
            yield from more

    def _starts(self, ref: str) -> Iterator[tuple[str, Iterable[str]]]:
        """What the action of an enabled rule starts, and then the integrations that
        it reaches through a scene, with what lies between. Each comes after its
        heading."""
        action, started = self._new[ref]["action"], self._effects.started(ref)
        leaves = [target.get("leaf") for target in action.get("targets", ())]
        functions = {
            self._after["leaves"].get(leaf, {}).get("function") for leaf in leaves
        }
        if action.get("event") is not None:
            yield "Its event starts:", started
        elif functions & ALL_FLAG_FUNCTIONS:
            yield "Its flag can start:", started
        else:
            yield "Its output can start:", started
        ways: dict[tuple[str, ...], list[str]] = {}
        for node, way in self._effects.integrations(ref).items():
            if node not in started:
                ways.setdefault(way, []).append(node)
        for way, nodes in ways.items():
            through = listed([_node(node) for node in way])
            yield f"Through {through} this can also start:", (*way, *nodes)

    def _items(
        self, pad: str, heading: str | None, nodes: Iterable[str], named: set[str]
    ) -> Iterator[str]:
        """Each rule, integration or scene with what it does, under a heading. One
        that is in ``named`` is left out, and the others are added to it."""
        shown = [node for node in nodes if node not in named]
        named.update(shown)
        if heading is not None and shown:
            yield from _wrapped(pad + heading, len(pad) + 4)
        for node in shown:
            first = f"{pad}{_STEP}{_node(node)}  "
            if node in self._scenes:
                yield from _wrapped(first + plain(self._scenes[node]), len(first))
            elif node in self._integrations:
                row = self._integrations[node]
                yield from _line(first, self._now.integration(row))
            else:
                yield from _line(first, self._now.rule(self._new[node]))

    # --- the rest of the installation ---

    def _shared_names(self) -> Iterator[str]:
        """The rules on modules that the plan does not write whose name changes
        with that of an equal rule."""
        written = {written_mac(w.facts.factory_mac) for w in self._plan.modules}
        renamed = [
            rule
            for ref, rule in self._new.items()
            if rule["module"] not in written
            and rule["description"] != self._old[ref]["description"]
        ]
        if renamed:
            yield from _wrapped(
                f"{_SHARED} these rules equal a changed one, so their names change too:",
                2,
            )
        for rule in renamed:
            yield from _line(f"{_STEP}{rule['ref']}  ", self._now.rule(rule))
            names = (
                name_text(self._old[rule["ref"]]["description"]),
                name_text(rule["description"]),
            )
            yield from _wrapped(f"{_STEP * 2}name: {' -> '.join(names)}", 4)

    def _refreshed(self) -> Iterator[str]:
        """The enabled rules, stored or new, that the event of a refresh starts.
        A stored rule still runs as it was while the plan is saved."""
        found: dict[str, Parts] = {}
        for ref, rule in self._old.items():
            if _hears_a_refresh(rule):
                name = self._moved[ref] or f"{ref} (deleted here)"
                found[name] = self._was.rule(rule)
        for ref, rule in self._new.items():
            if _hears_a_refresh(rule):
                found.setdefault(ref, self._now.rule(rule))
        if found:
            yield (
                "Connecting can start these rules, because they hear event "
                f"{REFRESH_EVENT}:"
            )
        for name, parts in found.items():
            yield from _line(f"{_STEP}{name}  ", parts)

    def _unread(self) -> Iterator[str]:
        """The places whose rules the graph lacks, and what that leaves open."""
        places: dict[str, None] = {}
        for entry in self._after["unsupported"]:
            mac, reason = entry["module"], entry["reason"]
            if mac is not None and reason not in RULES_READ:
                places[self._now.module(mac)] = None
            elif reason.startswith(("device entry ", "integration row ")):
                # The reason starts with the kind of the entry and its number.
                places[" ".join(reason.split()[:3]).rstrip(":")] = None
        if places:
            text = (
                f"Rules that cannot be read: {listed(list(places))}. The check for "
                "paths to the alarm does not cover them."
            )
            if self._plan.claimed_flags:
                text += " One of them could already use the new flag."
            yield from _wrapped(text, 2)


def _hears_a_refresh(rule: _Item) -> bool:
    return not rule["disabled"] and rule["trigger"].get("event") == REFRESH_EVENT


def _node(node: str) -> str:
    """A rule by its ref, and an integration or a scene by its kind and id."""
    return node.replace(":", " ")


def _on(text: Parts, modules: Mapping[str, list[str]], parts: Iterable[str]) -> Parts:
    """A rule with the ``modules`` of some of its ``parts``."""
    starts, runs = text
    where = ", ".join(f"{part} on {listed(modules[part])}" for part in parts)
    return (f"{starts} ({where})" if where else starts), runs


def _pad(rule: _Item) -> str:
    """The indent of the lines under a rule's mark and number."""
    return " " * len(f"  + #{rule['ordinal']}  ")


def _labels(pad: str, phrases: Phrases, rule: _Item) -> Iterator[str]:
    """The name and the group that a rule has, each after ``pad``."""
    if rule["description"] is not None:
        yield from _wrapped(f"{pad}name: {name_text(rule['description'])}", len(pad))
    if rule["id"] is not None:
        yield from _wrapped(f"{pad}group: {phrases.group(rule['id'])}", len(pad))


def _text(lines: list[str]) -> str:
    """The lines as one text, which explains the square brackets in it."""
    if "[" in _QUOTED.sub("", "\n".join(lines)):
        lines += _wrapped(
            "Square brackets hold Designer's own names, for a part that this text "
            "has no plain words for.",
            2,
        )
    return "\n".join(lines) + "\n"


def _wrapped(text: str, indent: int) -> list[str]:
    """``text`` in lines of the width of a preview, with ``indent`` spaces before
    each line but the first. Only a space ends a line."""
    return textwrap.wrap(
        text,
        _WIDTH,
        subsequent_indent=" " * indent,
        expand_tabs=False,
        replace_whitespace=False,
        break_long_words=False,
        break_on_hyphens=False,
    )


def _split(first: str, rule: Parts) -> list[str]:
    """A rule after ``first``, with what it does on a line of its own."""
    starts, runs = rule
    indent = len(first)
    return [
        *_wrapped(first + starts, indent),
        *_wrapped(f"{' ' * indent}-> {runs}", indent + 3),
    ]


def _line(first: str, rule: Parts) -> list[str]:
    """A rule after ``first``, on one line when it fits."""
    line = first + " -> ".join(rule)
    return [line] if len(line) <= _WIDTH else _split(first, rule)
