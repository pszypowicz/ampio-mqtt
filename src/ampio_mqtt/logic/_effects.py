"""What a rule of a logic graph can start.

A walk goes from a rule to the rules that its target leaves or its event
start, to the integrations that its event or its flags fire, from a scene
integration to its scenes, and from a scene to what its objects start. A node
is a rule's ref, ``integration:<id>``, ``scene:<id>``, or
``unsupported:<index>`` for an integration row that did not decode. No answer
depends on whether the graph is revealed.
"""

from __future__ import annotations

import operator
from collections.abc import Collection, Iterator, Mapping
from typing import Any

from ._graph_conditions import REWRITE
from ._graph_integrations import FIELDS
from ._graph_scenes import KNOWN_VERBS, PIN_VERBS
from ._leaves import LeafKeyError, parse_leaf_key

# The action types that drive an alarm, a PIN pad or a key lock.
PROTECTED_ACTIONS = frozenset(
    {
        "Satel",
        "SatelPin",
        "SatelZone",
        "SatelOutput",
        "Jablotron",
        "JablotronPin",
        "JablotronZone",
        "JablotronOutput",
        "KeyLock",
    }
)
# The action types that send a frame or a command to another system, or act on a
# condition group. The graph cannot say what they do.
OPAQUE_ACTIONS = frozenset(
    {
        "GroupControl",
        "IR",
        "KNX",
        "LoRa",
        "ModbusOrders",
        "ModbusReg",
        "Rs232IntSys",
        "ZWave",
    }
)
# The sub-functions without TOGGLE in their name whose second run undoes the first.
_IN_TURN = frozenset({"OFF_IF_ON", "OFF_SET_ON_TIME", "START_STOP_START"})
# The middle functions with a known rule, and None for a rule without one.
_KNOWN_MIDDLES = frozenset(
    {None, "aboveTime", "aboveTimeLong", "belowTime", "counter", "negation"}
)
# The integration kinds that drive a door lock.
PROTECTED_INTEGRATIONS = frozenset({"tedee_lock", "tedee_unlock", "tedee_pull"})

_SCENE_KINDS = frozenset({"run_scene", "undo_scene", "off_scene"})
_ALARM_KIND = "satel_alarm"
_FLAG_TRIGGERS = frozenset({"flag_rising", "flag_falling", "unknown"})
_EVENT_TRIGGERS = frozenset({"event", "unknown"})
# The functions of the on/off flags, which flag integrations count.
_FLAG_FUNCTIONS = frozenset({"IO_TYPE_FLAG_BIN", "IO_TYPE_FLAG_BIN_SIMPLE"})
# Every flag function. A flag changes only by a write to its own leaf.
ALL_FLAG_FUNCTIONS = _FLAG_FUNCTIONS | {
    "IO_TYPE_FLAG_ANALOG_U8",
    "IO_TYPE_FLAG_ANALOG_I16",
}
IN_OUT_FUNCTIONS = frozenset(
    {"IO_VIRTUAL_IN_OUT_BIN", "IN_OUT_BIN_STATE", "R14_BIN_IN_OUT"}
)
# The sub-function ids of the two halves of an in/out function.
INPUT, OUTPUT = 1, 2
# How the operator of a state compares. Any other operator has no known meaning.
_COMPARISONS = {
    "equal": operator.eq,
    "notEqual": operator.ne,
    "less": operator.lt,
    "lessEqual": operator.le,
    "greater": operator.gt,
    "greaterEqual": operator.ge,
}
# The functions whose channels a loop walk does not tell apart.
_LOOP_WIDE_FUNCTIONS = frozenset({"IO_TYPE_RGBW", "IO_TYPE_ROLLER"})

type _Item = Mapping[str, Any]


class Effects:
    """The effects of the rules in a graph document.

    What the document leaves open counts against safety. These are protected: an
    undecoded or opaque action, an integration of an unknown kind, a refused
    integration or scene row, and a scene that cannot be found or that holds an
    action which cannot be followed. For a protected path, a write to anything
    but a flag or an in/out output is heard on every leaf of its module except
    the flags and inputs. A write to an in/out output is heard on its io under
    every in/out function, and on every leaf of its module outside those
    functions and the flags. A rule with a link, one that copies its trigger, and one
    with a middle function without a known rule can run at any message of the
    broadcast that its trigger reads, so they hear every leaf of that module. A trigger or a link that names no leaf hears every
    leaf and event of its source, a dangling link hears every source, a trigger
    with extra broadcast types hears its source, and an event trigger without a
    number hears every event.

    Every method raises :class:`KeyError` for a ref the document lacks.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        self._conditions: dict[str, _Item] = {
            c["ref"]: c for c in document["conditions"]
        }
        self._integrations: list[_Item] = document["integrations"]
        self._scenes: list[_Item] = document["scenes"]
        self._objects: Mapping[str, _Item] = document["objects"]
        self._user_macs: dict[str, str | None] = {
            module["mac"]: module["user_mac"] for module in document["modules"]
        }
        self._leaves: Mapping[str, _Item] = document["leaves"]
        self._known: dict[tuple[str, bool], tuple[str, ...]] = {}  # what _after gave
        refused = dict(enumerate(entry["reason"] for entry in document["unsupported"]))
        self._refused_integrations = [
            f"unsupported:{index}"
            for index, reason in refused.items()
            if reason.startswith("integration row ")
        ]
        refused_scene = any(r.startswith("scene row ") for r in refused.values())
        self._protected = {
            ref
            for ref, condition in self._conditions.items()
            if condition["action"].get("unresolved")
            or condition["action"]["type"] in PROTECTED_ACTIONS | OPAQUE_ACTIONS
        }
        self._protected.update(self._refused_integrations)
        self._protected.update(
            f"integration:{row['id']}"
            for row in self._integrations
            if row["kind"] in PROTECTED_INTEGRATIONS
            or row["kind"] not in FIELDS
            or (
                row["kind"] in _SCENE_KINDS
                and (refused_scene or not self._selected(row))
            )
        )
        self._protected.update(
            f"scene:{scene['id']}"
            for scene in self._scenes
            if any(self._unsafe(action) for action in scene["actions"])
        )

    def is_protected(self, ref: str) -> bool:
        """Whether the rule's own action is protected."""
        self._conditions[ref]
        return ref in self._protected

    def protected_path(self, ref: str) -> tuple[str, ...] | None:
        """A shortest path from the rule to something protected, both included,
        or None. Disabled rules count."""
        if self.is_protected(ref):
            return (ref,)
        for path, node in self._walk(ref, guard=True):
            if node in self._protected:
                return (*path, node)
        return None

    def runs_on_save(self, ref: str) -> bool:
        """Whether the rule can run because its module takes new rules and starts
        all of them again.

        A disabled rule cannot. An enabled one can when its trigger is true at rest,
        and with ``negation`` when it is false at rest. A trigger that is not known
        at rest counts as both. A middle function without a known rule can run, but
        ``event`` on an event trigger waits for the event. An action that copies the
        trigger can run too, because it writes the state of the trigger, on or off.
        """
        condition = self._conditions[ref]
        trigger, middle = condition["trigger"], condition["middle"]
        function = None if middle is None else middle["function"]
        # Designer gives each event trigger the function `event`.
        if condition["disabled"] or (function, trigger["kind"]) == ("event", "event"):
            return False
        at_rest = self._at_rest(condition)
        if _copies(condition) or function not in _KNOWN_MIDDLES or at_rest is None:
            return True
        return at_rest != (function == "negation")

    def _at_rest(self, condition: _Item) -> bool | None:
        """Whether a trigger is true while every physical input is released and no
        event is sent. None when it reads anything else, and for an event trigger
        without a number."""
        trigger = condition["trigger"]
        if trigger["kind"] == "event":
            return None if trigger["event"] is None else False
        leaves, _ = self._trigger(condition)
        held = [_holds_at_0(state) for state in trigger["predicates"]]
        if (
            None in held
            or _open_sources(trigger, [])
            or not all(is_input(leaf, self._function(leaf)) for leaf in leaves)
        ):
            return None
        return all(held) if trigger["combine"] == "and" else any(held)

    def loop(self, ref: str) -> tuple[str, ...] | None:
        """A shortest cycle of enabled rules through the rule, from the rule
        and without repeating it, or None. A rule that sets a leaf of its own
        link makes a cycle by that alone only with a timed action."""
        if self._conditions[ref]["disabled"]:
            return None
        for path, node in self._walk(ref, guard=False):
            if node == ref:
                return path
        return None

    def same_trigger(self, ref: str) -> tuple[str, ...]:
        """The other enabled rules that hear a trigger leaf or the event of the
        rule's trigger."""
        leaves, event = self._trigger(self._conditions[ref])
        found = []
        for other, condition in self._others(ref):
            other_leaves, other_event = self._trigger(condition)
            if leaves & other_leaves or (event is not None and event == other_event):
                found.append(other)
        return tuple(found)

    def same_target(self, ref: str) -> tuple[str, ...]:
        """The other enabled rules that write a target leaf of the rule."""
        leaves = self._targets(self._conditions[ref])
        return tuple(
            other
            for other, condition in self._others(ref)
            if leaves & self._targets(condition)
        )

    def users(self, leaf: str) -> tuple[str, ...]:
        """The rules that name ``leaf`` in their trigger, their link or their
        targets. Disabled rules count."""
        return tuple(
            ref
            for ref, condition in self._conditions.items()
            if leaf in self._trigger(condition)[0]
            or leaf in _linked(_members(condition))
            or leaf in self._targets(condition)
        )

    def started(self, ref: str) -> tuple[str, ...]:
        """The integrations and the enabled rules that the event of the rule or a
        leaf that it writes can start, the nearest first. A rule can read the leaf
        in its trigger, or in its link. One that reads it in its link runs at the
        next message of its trigger's broadcast. A rule in the answer leads on in
        the same way."""
        self._conditions[ref]
        found = [ref]
        for node in found:
            if not node.startswith("integration:"):
                after = self._after(node, guard=False)
                found += [other for other in after if other not in found]
        return tuple(found[1:])

    def integrations(self, ref: str) -> dict[str, tuple[str, ...]]:
        """The integrations that the rule can start, directly or through enabled
        rules and scenes, the nearest first. Each has what lies on a shortest way
        to it."""
        self._conditions[ref]
        found: dict[str, tuple[str, ...]] = {}
        for path, node in self._walk(ref, guard=False):
            if node.startswith("integration:"):
                found.setdefault(node, path[1:])
        return found

    def _others(self, ref: str) -> Iterator[tuple[str, _Item]]:
        for other, condition in self._conditions.items():
            if other != ref and not condition["disabled"]:
                yield other, condition

    def _walk(
        self, start: str, *, guard: bool
    ) -> Iterator[tuple[tuple[str, ...], str]]:
        """Each step of a breadth-first walk from ``start``: the path to a node,
        and a node that it leads to.

        A ``guard`` walk takes every step that could happen. Without it, the
        walk takes only enabled rules and resolved states.
        """
        paths: dict[str, tuple[str, ...]] = {start: (start,)}
        queue = [start]
        for node in queue:
            for found in self._after(node, guard):
                yield paths[node], found
                if found not in paths:
                    paths[found] = (*paths[node], found)
                    queue.append(found)

    def _after(self, node: str, guard: bool) -> tuple[str, ...]:
        """The nodes that ``node`` leads to, found once for each node."""
        if (node, guard) not in self._known:
            self._known[node, guard] = tuple(self._next(node, guard))
        return self._known[node, guard]

    def _next(self, node: str, guard: bool) -> Iterator[str]:
        if condition := self._conditions.get(node):
            event = condition["action"].get("event")
            yield from self._started(node, self._targets(condition), event, guard)
            return
        for row in self._integrations:
            if node == f"integration:{row['id']}" and row["kind"] in _SCENE_KINDS:
                for scene in self._selected(row):
                    yield f"scene:{scene['id']}"
        for scene in self._scenes:
            if node == f"scene:{scene['id']}":
                leaves = {
                    self._objects[found]["leaf"]
                    for action in scene["actions"]
                    if (found := action.get("object")) in self._objects
                }
                yield from self._started(node, leaves, None, guard)

    def _started(
        self,
        source: str,
        leaves: Collection[str],
        event: int | None,
        guard: bool,
    ) -> Iterator[str]:
        """The rules and integrations that setting ``leaves`` or sending
        ``event`` from ``source`` can start."""
        writes = {mac for leaf in leaves if (mac := _mac(leaf)) is not None}
        macs = set(writes)
        if event is not None:
            # A broadcast rule can hear the events of the sending module.
            user_mac = self._user_macs.get(self._conditions[source]["module"])
            if user_mac is not None:
                macs.add(int(user_mac, 16))
        written = [leaf for leaf in leaves if _mac(leaf) is not None]
        for ref, condition in self._conditions.items():
            if not guard and condition["disabled"]:
                continue
            trigger = condition["trigger"]
            heard, number = self._trigger(condition)
            # A rule runs again through its own link only when a message of its
            # trigger's broadcast finds the link false and a later one finds it
            # true. A timed action writes twice, so it can cause both. Any other
            # action cannot do that alone.
            timed = condition["action"].get("function") == "TIME"
            members = _members(condition) if ref != source or timed else []
            heard |= _linked(members)
            heard_here = (event is not None and event == number) or any(
                self._reports(target, leaf, guard)
                for target in written
                for leaf in heard
            )
            could_hear = guard and bool(
                _message_source(condition) in writes
                or (trigger["kind"] == "event" and event is not None and number is None)
                or (macs and any(m.get("dangling") for m in members))
                or _open_sources(trigger, members) & macs
            )
            if heard_here or could_hear:
                yield ref
        flags = {
            parse_leaf_key(leaf).io
            for leaf in leaves
            if self._function(leaf) in _FLAG_FUNCTIONS
        }
        # An integration counts flags from 0 or from 1.
        numbers = flags | {io + 1 for io in flags}
        for row in self._integrations:
            kind, number = row["trigger"]["kind"], row["trigger"]["number"]
            if (kind in _EVENT_TRIGGERS and number == event) or (
                kind in _FLAG_TRIGGERS and number in numbers
            ):
                yield f"integration:{row['id']}"
        if guard and (event is not None or flags):
            yield from self._refused_integrations

    def _function(self, leaf: str) -> str | None:
        return self._leaves.get(leaf, {}).get("function")

    def _reports(self, written: str, heard: str, guard: bool) -> bool:
        """Whether a write to the leaf ``written`` can change what the leaf
        ``heard`` reports. A ``guard`` walk takes every such case, and a loop
        walk only the likely ones."""
        if written == heard:
            return True
        target, leaf = parse_leaf_key(written), parse_leaf_key(heard)
        if (target.group, target.mac) != (leaf.group, leaf.mac):
            return False
        if not guard:
            return (
                target.sf_id == leaf.sf_id
                and self._function(written) in _LOOP_WIDE_FUNCTIONS
            )
        written_function = self._function(written)
        heard_function = self._function(heard)
        if (
            written_function in ALL_FLAG_FUNCTIONS
            or heard_function in ALL_FLAG_FUNCTIONS
        ):
            return False
        if heard_function not in IN_OUT_FUNCTIONS:
            return True
        if written_function in IN_OUT_FUNCTIONS and target.sub_sf_id == OUTPUT:
            # A module can write an output under one in/out function and report
            # it under another.
            return (leaf.sub_sf_id, leaf.io) == (target.sub_sf_id, target.io)
        return leaf.sub_sf_id != INPUT

    def _trigger(self, condition: _Item) -> tuple[set[str], int | None]:
        """The leaves and the event number that a rule's trigger names."""
        trigger = condition["trigger"]
        if trigger["kind"] == "event":
            return set(), trigger["event"]
        leaves: set[str] = set()
        for state in trigger["predicates"]:
            if state.get("raw"):
                leaves.update(state["leaves"])
            elif state["leaf"] is not None:
                leaves.add(state["leaf"])
        return leaves, None

    def _targets(self, condition: _Item) -> set[str]:
        targets = condition["action"].get("targets", ())
        return {target["leaf"] for target in targets if "leaf" in target}

    def _selected(self, row: _Item) -> list[_Item]:
        """The scenes that a scene integration names. Names compare without
        case, and an unknown selection mode names none."""
        selector = row["fields"]["selector"].casefold()
        mode = row["fields"]["mode"]
        if mode == "name_contains":
            return [s for s in self._scenes if selector in s["name"].casefold()]
        if mode == "exact_name":
            return [s for s in self._scenes if selector == s["name"].casefold()]
        if mode == "ident":
            return [
                s for s in self._scenes if selector == (s["ident"] or "").casefold()
            ]
        return []

    def _unsafe(self, action: _Item) -> bool:
        """Whether a scene action is an alarm verb or an unknown one, acts on an
        alarm object, or cannot be followed."""
        if (
            action.get("unresolved")
            or action["verb"] in PIN_VERBS
            or action["verb"] not in KNOWN_VERBS
        ):
            return True
        found = self._objects.get(action["object"])
        if found is None or found["kind"] == _ALARM_KIND:
            return True
        return _mac(found["leaf"]) is None


def is_input(leaf: str, function: str | None) -> bool:
    """Whether a leaf of ``function`` is a physical input."""
    return function in IN_OUT_FUNCTIONS and parse_leaf_key(leaf).sub_sf_id == INPUT


def is_toggle(action: _Item) -> bool:
    """Whether an action turns something the other way round at each run."""
    name = action.get("sub_function") or ""
    return "TOGGLE" in name or name in _IN_TURN


def _mac(leaf: str) -> int | None:
    """The mac a leaf key names, or None for text that is not a leaf key."""
    try:
        return parse_leaf_key(leaf).mac
    except LeafKeyError:
        return None


def _members(condition: _Item) -> list[_Item]:
    """The members of a rule's link."""
    link = condition["link"]
    return [] if link is None else link["members"]


def _linked(members: list[_Item]) -> set[str]:
    """The leaves that the members of a link name."""
    return {m["leaf"] for m in members if m.get("leaf") is not None}


def _holds_at_0(state: _Item) -> bool | None:
    """Whether a state holds while each of its leaves is off, or None when that is
    not known."""
    compare = _COMPARISONS.get(state.get("op", ""))
    return None if compare is None else bool(compare(0, state["value"]))


def _message_source(condition: _Item) -> int | None:
    """The user mac of the module whose messages can run the rule although its
    trigger does not change, or None. The link can have become true since the last
    message, an action that copies the trigger runs at each one, and a middle
    function without a known rule can."""
    trigger, middle = condition["trigger"], condition["middle"]
    unknown = middle is not None and middle["function"] not in _KNOWN_MIDDLES
    if trigger["kind"] == "event" or not (
        condition["link"] or _copies(condition) or unknown
    ):
        return None
    return int(trigger["source"], 16)


def _copies(condition: _Item) -> bool:
    """Whether the action copies the state or the value of its trigger."""
    action = condition["action"]
    return any(
        REWRITE in (action.get(key) or "") for key in ("function", "sub_function")
    )


def _open(state: _Item) -> bool:
    """Whether a state names no leaf."""
    return not state["leaves"] if state.get("raw") else state["leaf"] is None


def _open_sources(trigger: _Item, members: list[_Item]) -> set[int]:
    """The user macs of which a rule hears more than the leaves it names."""
    sources = [
        member["source"]
        for member in members
        if not member.get("dangling") and _open(member)
    ]
    if trigger["kind"] == "broadcast":
        states = trigger["predicates"]
        if trigger["extra_types"] or not states or any(map(_open, states)):
            sources.append(trigger["source"])
    return {int(source, 16) for source in sources}
