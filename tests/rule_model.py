"""How modules run their rules, as a small simulation, and rules to run in it.

The model shares nothing with the walk of the library over a logic graph. It only
reads the rules of a decoded document. It follows these rules of a module:

- A change of a state sends the states of its whole group in one message, for
  example of all flags of a module.
- A module tests a rule when a message of the group of its trigger arrives. The
  rule runs when its trigger and its link are both true then and were not both true
  at the test before.
- With ``aboveTime``, the rule runs at the end of the time, if its link is true.
- ``REWRITE`` writes the state of the trigger at every message of the group.

Messages of one group keep their order. Everything else happens in random order.
"""

from __future__ import annotations

import random
from collections import deque
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from logic_write_kit import (
    BLIND_FLAG_0,
    BLIND_USER,
    FLAG_4,
    FLAG_5,
    FLAG_BITS,
    FLAG_STATES,
    IN_OUT_STATES,
    OUTPUT_0,
    PANEL,
    RELAY,
    SEND_EVENT,
    link_entry,
)

from ampio_mqtt.logic import SnapshotObject
from ampio_mqtt.logic._codec import ConditionRecord, TermSpec, build_record

type _Item = Mapping[str, Any]
type _Group = tuple[str, str]

# The event that arms, and the other events of the rules here.
ARMS = 77
EVENTS = (75, 76, 78)


@dataclass(frozen=True, slots=True)
class _State:
    """A state, and whether a rule under suspicion had a part in its last change."""

    on: bool
    caused: bool = False


@dataclass(frozen=True, slots=True)
class _Message:
    group: _Group
    states: Mapping[str, _State]
    caused: bool


def _group(leaf: str) -> _Group:
    """The module and the function of a leaf. The states of both are one group."""
    _, _, mac, function, _, _ = leaf.split("_")
    return mac, function


class Model:
    """The rules of ``document`` while states change, with ``suspects`` as the refs
    of the rules whose effects are followed."""

    def __init__(
        self, document: _Item, suspects: Collection[str], rng: random.Random
    ) -> None:
        self._rng = rng
        self._suspects = suspects
        self._document = document
        self._rules = [rule for rule in document["conditions"] if not rule["disabled"]]
        leaves = {OUTPUT_0, FLAG_4, FLAG_5, BLIND_FLAG_0}
        for rule in self._rules:
            leaves.update(p["leaf"] for p in rule["trigger"].get("predicates", ()))
            leaves.update(m["leaf"] for m in _members(rule) if "leaf" in m)
            leaves.update(t["leaf"] for t in rule["action"].get("targets", ()))
        self._leaves = sorted(leaves)
        self._now = {leaf: _State(rng.random() < 0.5) for leaf in self._leaves}
        # What the modules know from the last message of each group.
        self._seen = dict(self._now)
        self._messages: dict[_Group, deque[_Message]] = {}
        self._events: list[tuple[int, bool]] = []
        # The result of the last test of each rule, and the running times.
        self._last = {
            rule["ref"]: _State(self._trigger(rule).on and self._link(rule).on)
            for rule in self._rules
        }
        self._held = {rule["ref"]: self._trigger(rule).on for rule in self._rules}
        self._times: dict[str, bool] = {}
        self.armed = False  # whether a suspect had a part in event 77

    def run(self, steps: int) -> bool:
        """Whether a suspect leads to event 77 within ``steps`` random steps."""
        for _ in range(steps):
            waiting = [group for group, queue in self._messages.items() if queue]
            step = self._rng.random()
            if waiting and step < 0.5:
                self._deliver(self._messages[self._rng.choice(waiting)].popleft())
            elif self._events and step < 0.7:
                number, caused = self._events.pop(
                    self._rng.randrange(len(self._events))
                )
                self._hear(number, caused)
            elif self._times and step < 0.8:
                self._end_of_time(self._rng.choice(sorted(self._times)))
            elif step < 0.95:
                # Somebody presses a button or switches something.
                leaf = self._rng.choice(self._leaves)
                self._write(leaf, not self._now[leaf].on, caused=False)
            else:
                self._events.append((self._rng.choice(EVENTS), False))
            if self.armed:
                return True
        return False

    # --- what a module does ---

    def _deliver(self, message: _Message) -> None:
        self._seen.update(message.states)
        for rule in self._rules:
            trigger = rule["trigger"]
            if trigger["kind"] == "event" or message.group != _group(
                trigger["predicates"][0]["leaf"]
            ):
                continue
            self._test(rule, message.caused)

    def _test(self, rule: _Item, caused: bool) -> None:
        """One test of a rule, at a message that a suspect ``caused`` or not."""
        ref, trigger, link = rule["ref"], self._trigger(rule), self._link(rule)
        if rule["action"].get("sub_function") == "REWRITE":
            self._act(rule, caused or trigger.caused, trigger.on)
        elif rule["middle"] is not None:
            assert rule["middle"]["function"] == "aboveTime"
            if not trigger.on:
                self._times.pop(ref, None)
            elif not self._held[ref]:
                self._times[ref] = caused or trigger.caused
            self._held[ref] = trigger.on
        else:
            before, both = self._last[ref], trigger.on and link.on
            if both != before.on:
                self._last[ref] = _State(both, caused)
            if both and not before.on:
                self._act(
                    rule, caused or before.caused or trigger.caused or link.caused
                )

    def _end_of_time(self, ref: str) -> None:
        (rule,) = [rule for rule in self._rules if rule["ref"] == ref]
        caused, link = self._times.pop(ref), self._link(rule)
        if link.on:
            self._act(rule, caused or link.caused)

    def _hear(self, number: int, caused: bool) -> None:
        for rule in self._rules:
            if rule["trigger"].get("event") == number:
                link = self._link(rule)
                if link.on:
                    self._act(rule, caused or link.caused)
        for row in self._document["integrations"]:
            if row["trigger"] != {"kind": "event", "number": number}:
                continue
            assert row["kind"] == "run_scene"
            for scene in self._document["scenes"]:
                if scene["name"] == row["fields"]["selector"]:
                    for action in scene["actions"]:
                        found = self._document["objects"][action["object"]]
                        self._write(found["leaf"], action["verb"] == "turnOn", caused)

    def _act(self, rule: _Item, caused: bool, state: bool = True) -> None:
        """The action of a rule. ``state`` is what ``REWRITE`` copies."""
        action = rule["action"]
        caused = caused or rule["ref"] in self._suspects
        if action.get("event") is not None:
            self.armed |= caused and action["event"] == ARMS
            self._events.append((action["event"], caused))
        for target in action.get("targets", ()):
            leaf, name = target["leaf"], action["sub_function"]
            on = {"ON": True, "OFF": False, "REWRITE": state}
            if leaf in self._now:
                self._write(leaf, on.get(name, not self._now[leaf].on), caused)

    def _write(self, leaf: str, on: bool, caused: bool) -> None:
        """A change of a state, which sends its group. No change sends nothing."""
        if self._now[leaf].on == on:
            return
        self._now[leaf] = _State(on, caused)
        group = _group(leaf)
        states = {k: state for k, state in self._now.items() if _group(k) == group}
        queue = self._messages.setdefault(group, deque())
        queue.append(_Message(group, states, caused))

    # --- what a rule reads ---

    def _trigger(self, rule: _Item) -> _State:
        states = [
            (self._seen[p["leaf"]].on == bool(p["value"]), self._seen[p["leaf"]].caused)
            for p in rule["trigger"].get("predicates", ())
        ]
        return self._joined(states, rule["trigger"].get("combine", "and"))

    def _link(self, rule: _Item) -> _State:
        """The state of a link. A member that names no entry is random."""
        if rule["link"] is None:
            return _State(True)
        states = [
            (self._rng.random() < 0.5, False)
            if member.get("dangling")
            else (
                self._seen[member["leaf"]].on != member["negated"],
                self._seen[member["leaf"]].caused,
            )
            for member in _members(rule)
        ]
        return self._joined(states, rule["link"]["op"])

    @staticmethod
    def _joined(states: list[tuple[bool, bool]], op: str) -> _State:
        join = all if op == "and" else any
        return _State(join(on for on, _ in states), any(by for _, by in states))


def _members(rule: _Item) -> list[_Item]:
    return [] if rule["link"] is None else rule["link"]["members"]


# --- random rules ---------------------------------------------------------------

# The link table of both modules: a flag of each module, a button, and a flag of the
# relay that must be off. Index 4 names no entry.
LINKS = (
    link_entry(RELAY, FLAG_STATES, 2, 4)
    + link_entry(BLIND_USER, FLAG_STATES, 2, 0)
    + link_entry(PANEL, IN_OUT_STATES, 2, 1)
    + link_entry(RELAY, FLAG_STATES, 2, 5, negated=True)
)
# Event 76 runs a scene that switches a flag of the relay on.
SCENE_OBJECT = SnapshotObject(90, "Helper", "flaga", FLAG_5)
SCENE = {
    "id": 2,
    "parentId": -1,
    "sceneName": "Calm",
    "sceneIdent": "",
    "active": 1,
    "lp": 0,
    "Actions": [{"action": "set/90/turnOn", "delay": 0}],
    "Schedules": [],
}
RUNS_SCENE = {
    "id": 5,
    "nrFlagi": 76,
    "wymuszenie": "zdarzenie",
    "akcja": "run_scene",
    "ipAddr": "Calm",
    "wartosc": 2,
    "value1": "",
}

# The on/off triggers: the module, the broadcast, and the byte and the bit.
_READS = (
    *((PANEL, IN_OUT_STATES, 2, bit) for bit in (0, 1)),
    *((RELAY, FLAG_STATES, 2, bit) for bit in (4, 5)),
    *((BLIND_USER, FLAG_STATES, 2, bit) for bit in (0, 1)),
    (RELAY, IN_OUT_STATES, 5, 0),
)
_OFF, _ON, _TOGGLE, _REWRITE = range(4)


def some_rules(
    rng: random.Random,
    flags: tuple[int, int],
    *,
    arms: float,
    linked: float = 0.5,
    dangling: bool = False,
) -> list[ConditionRecord]:
    """From 2 to 5 rules of a module that owns ``flags``. ``arms`` is the share of
    event 77 among the events that they send, and ``linked`` the share of rules with
    a link. A link can be a ``dangling`` one."""
    return [
        _some_rule(rng, flags, arms, linked, dangling) for _ in range(rng.randint(2, 5))
    ]


def _some_rule(
    rng: random.Random,
    flags: tuple[int, int],
    arms: float,
    linked: float,
    dangling: bool,
) -> ConditionRecord:
    trigger: dict[str, Any]
    middle: dict[str, Any] = {}
    sub_functions = [_OFF, _ON, _TOGGLE]
    if rng.random() < 0.25:
        number = rng.choice((*EVENTS, ARMS))
        term = TermSpec(0, 2, 0xFFFF, number)
        trigger = {"trigger": None, "broadcast_type": 0, "function": 2}
    else:
        source, broadcast, byte, bit = rng.choice(_READS)
        term = TermSpec(0, byte, 1 << bit, rng.randint(0, 1) << bit)
        trigger = {"trigger": source, "broadcast_type": broadcast, "function": 0}
        if rng.random() < 0.2:
            middle = {"middle_function": 1, "middle_seconds": 1}
    entries = range(5 if dangling else 4)
    links = (
        bytes(rng.sample(entries, rng.randint(1, 2))) if rng.random() < linked else None
    )
    if links is None and not middle:
        sub_functions.append(_REWRITE)
    action: dict[str, Any]
    if rng.random() < 0.5:
        number = ARMS if rng.random() < arms else rng.choice(EVENTS)
        action = {"destination": SEND_EVENT, "action_data": bytes([number])}
    else:
        sub_function, mask = rng.choice(sub_functions), 1 << rng.choice(flags)
        data = bytes([sub_function]) + mask.to_bytes(4, "little")
        action = {"destination": FLAG_BITS, "action_data": data}
    return build_record(
        **trigger,
        **middle,
        **action,
        terms=(term,),
        action_function=0,
        links=links,
        links_or=links is not None and rng.random() < 0.3,
        disabled=rng.random() < 0.1,
    )
