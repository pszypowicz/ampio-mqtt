"""A rule of a logic graph as one English sentence.

:func:`sentence` says what starts a rule and what the rule then does. Every
word comes from the decoded graph. A part that has no plain words here shows the
names that the graph gives it, in square brackets. Channels count from 1, as in
Designer. The graph must be a masked one.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ._checks import listed
from ._effects import INPUT, is_input
from ._leaves import leaf_key, parse_leaf_key
from ._mask import masked_items

type _Item = Mapping[str, Any]
type Parts = tuple[str, str]  # what starts a rule, and what it then does

# A name with one of these could read as a part of the sentence around it, and so
# could a name that is only a number or a span of numbers.
_UNCLEAR = re.compile(r'[",;\\\[\]]|->| and | or |\)$|^\s|\s$|^\d+( to \d+)?$')

# The plain word for a channel of a function, one for each function.
_CHANNELS = {
    "IO_TYPE_FLAG_BIN": "flag",
    "IO_TYPE_FLAG_BIN_SIMPLE": "simple flag",
    "IO_TYPE_ROLLER": "cover",
    "IO_TYPE_RGBW": "color channel",
    "IO_TYPE_BACKLIGHT_RGBW": "backlight",
    "MDIM_CNT": "dimmer",
    "OC_U8_CNT": "open collector",
    "LUX_IAQ_PRESSURE": "value",
}
# The in/out functions, which can show one channel of a module twice.
_IN_OUT = {
    "IO_VIRTUAL_IN_OUT_BIN": "",
    "IN_OUT_BIN_STATE": "reported ",
    "R14_BIN_IN_OUT": "R14 ",
}
_ROLLER = "IO_TYPE_ROLLER"
# What a sub-function of a cover tells. The cover itself tells its position.
_COVER_PARTS = {1: "movement", 2: "slat", 3: "lock"}
_STRIP = "IO_TYPE_RGBW"
_COLORS = ("red", "green", "blue", "white")  # the first channels of a strip
_CLOCK = "IO_TYPE_SEND_TIME"
_HOUR, _MINUTE, _DAY_NIGHT = 5, 6, 7  # the clock's sub-function ids
# The clock says 1 by day and 0 by night.
_DAY = ("night", "day")

_TESTS = {
    "equal": "",
    "notEqual": "not ",
    "less": "below ",
    "greater": "above ",
    "lessEqual": "at most ",
    "greaterEqual": "at least ",
}

# What each action does. `first` is the value that it sets, and `later` tells
# what comes after that and when.
_ACTIONS: Mapping[tuple[str | None, ...], str] = {
    ("bin", "BASIC", "OFF"): "{targets} off",
    ("bin", "BASIC", "ON"): "{targets} on",
    ("bin", "BASIC", "TOGGLE"): "toggle {targets}",
    ("bin", "BASIC", "REWRITE"): "copy this state to {targets}, on or off",
    ("bin", "TIME", "SET"): "{targets} {first}{later}",
    ("bin", "TIME", "OFF_IF_ON"): "{targets} off if on, else {first}{later}",
    ("u8", "TIME", "TOGGLE"): "toggle {targets} {first}{later}",
    ("u8", "TIME", "OFF_SET_ON_TIME"): "{targets} off if on, else {first}{later}",
    ("rgbw", "BASIC", "SET"): "{targets} {first}",
    ("rgbw", "BASIC", "TOGGLE"): "toggle {targets} {first}",
    ("rgbw", "TIME", "SET"): "{targets} {first}{later}",
    ("rgbw", "TIME", "TOGGLE"): "toggle {targets} {first}{later}",
    ("rol", "TIME", "START_STOP_START"): "start or stop {targets} in turn",
    ("rol", "TIME", "OPEN_ON_HOLD"): "open {targets} while this lasts",
    ("rol", "TIME", "CLOSE_ON_HOLD"): "close {targets} while this lasts",
    ("rol", "TIME", "CLOSE_ABSOLUTELY"): "close {targets}",
    ("rol", "TIME", "OPEN_ABSOLUTELY"): "open {targets}",
    ("rol", "TIME", "CLOSE_STOP"): "close {targets}, or stop it when it moves",
    ("rol", "TIME", "OPEN_STOP"): "open {targets}, or stop it when it moves",
    ("event", "SEND", None): "send event {event}",
}
# The timed action whose targets stay in the first state with a time of 0.
_STAYS_AT_0 = ("bin", "TIME", "SET")
# How fast a value changes, by the first of these params that the action has.
_FADES = {
    "speed_up": " (fades at speed {speed_up} up and {speed_down} down)",
    "step_size_final": " (fades in steps of {step_size}, then of {step_size_final})",
    "step_size": " (fades in steps of {step_size})",
}

# What a scene integration does, and with which scenes.
_SCENE_VERBS = {"run_scene": "runs", "undo_scene": "undoes", "off_scene": "turns off"}
_SCENES = {
    "exact_name": "the scene {}",
    "ident": "the scene with the ident {}",
    "name_contains": "every scene with {} in its name",
}
_UNKNOWN_EFFECT = ", and this tool cannot tell what it does"
_INTEGRATION_TRIGGERS = {
    "event": "event {} is sent",
    "flag_rising": "flag number {}, counted from 0 or 1, goes on",
    "flag_falling": "flag number {}, counted from 0 or 1, goes off",
}


def sentence(condition: Mapping[str, Any], document: Mapping[str, Any]) -> str:
    """What a rule of ``document`` does, on one line."""
    return " -> ".join(Phrases(document).rule(condition))


def quoted(text: str) -> str:
    """``text`` in double quotes on one line, with every quote, backslash and
    character that does not print escaped."""
    return f'"{"".join(map(_escaped, text))}"'


def name_text(name: str | None) -> str:
    """A name in quotes, or ``none`` without one."""
    return "none" if name is None else quoted(name)


def plain(text: str) -> str:
    """A name inside a sentence: as it is, or quoted when it could break the
    sentence or the line."""
    return text if text.isprintable() and not _UNCLEAR.search(text) else quoted(text)


def span(first: int, last: int, mark: str = "") -> str:
    """The numbers from ``first`` to ``last``, each written after ``mark``."""
    if first == last:
        return f"{mark}{first}"
    return f"{mark}{first} {'and' if last == first + 1 else 'to'} {mark}{last}"


def counted(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _escaped(char: str) -> str:
    if char in '"\\':
        return f"\\{char}"
    return char if char.isprintable() else char.encode("unicode_escape").decode()


def _spans(numbers: Iterable[int]) -> str:
    """``numbers`` in their order, with each run that counts up as one span."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return listed([span(first, last) for first, last in runs])


def _number(value: float) -> str:
    return str(value).removesuffix(".0")


def _time(seconds: float) -> str:
    """A time as people write it, exact to 0.01 s."""
    minutes, ticks = divmod(round(seconds * 100), 6000)
    hours, minutes = divmod(minutes, 60)
    units = ((hours, "h"), (minutes, "min"), (ticks / 100, "s"))
    return " ".join(f"{n:g} {unit}" for n, unit in units if n) or "0 s"


def _spaced(*words: object) -> str:
    """The words that are not empty, with a space between them."""
    return " ".join(str(word) for word in words if word)


def _fields(item: _Item) -> str:
    return ", ".join(f"{name} {_word(value)}" for name, value in item.items())


def _word(value: object) -> str:
    return _number(value) if isinstance(value, float) else str(value)


@dataclass(frozen=True, slots=True)
class _Place:
    """Where a leaf is: the module with the word for the channel, the channel's
    number, and the part of the channel that the leaf is."""

    kind: str
    number: int | None = None  # None for a color strip
    part: str = ""

    @property
    def channel(self) -> str:
        return _spaced(self.kind, self.number)


class Phrases:
    """The words for the parts of one graph document.

    Two leaves on modules of the document do not get the same words. A leaf that
    the document lacks does not count.
    """

    def __init__(self, document: Mapping[str, Any]) -> None:
        self._modules: dict[str, str | None] = {
            module["mac"]: module["name"] for module in document["modules"]
        }
        self._sources: dict[str, str] = {
            module["user_mac"]: module["mac"] for module in document["modules"]
        }
        self._leaves: Mapping[str, _Item] = document["leaves"]
        self._objects: Mapping[str, _Item] = document["objects"]
        self._groups: dict[int, str | None] = {
            group["id"]: group["name"] for group in document["groups"]
        }
        self._module_names = Counter(self._modules.values())
        self._places = {leaf: self._place(leaf) for leaf in self._leaves}
        self._tell_modules_apart()
        self._kinds = tuple({place.kind for place in self._places.values()})
        own = {leaf: self._own_name(leaf) for leaf in self._leaves}
        self._names = {
            leaf: name or own.get(self._whole(leaf)) for leaf, name in own.items()
        }
        self._shared = self._shared_names()

    def rule(self, condition: _Item) -> Parts:
        """What starts a rule, and what the rule then does."""
        starts = self._starts(condition)
        link = condition["link"]
        if link is not None:
            clauses = self._clauses(link["members"], link["op"])
            starts += f", only when {_joined(clauses, link['op'])}"
        runs = self._action(condition["action"])
        return starts, f"{runs} (disabled)" if condition["disabled"] else runs

    def module(self, mac: str) -> str:
        """A module by its name and its factory mac."""
        name = self._modules.get(mac)
        return f"{plain(name)} ({mac})" if name else mac

    def modules(self, condition: _Item) -> dict[str, list[str]]:
        """The modules that each part of a rule names, by the word for the part."""
        link, targets = condition["link"], condition["action"].get("targets", ())
        leaves = [target["leaf"] for target in targets if "leaf" in target]
        macs = {
            "trigger": [condition["trigger"].get("source")],
            "link": [m.get("source") for m in link["members"]] if link else [],
            "target": [f"0x{parse_leaf_key(leaf).mac:X}" for leaf in leaves],
        }
        return {
            part: [self._source(mac) for mac in dict.fromkeys(found) if mac]
            for part, found in macs.items()
        }

    def _source(self, user_mac: str) -> str:
        """The module with a user mac, or the mac alone without one."""
        return self.module(self._sources.get(user_mac, user_mac))

    def group(self, number: int | None) -> str:
        """A rule group by its name, or by its id when it has none."""
        if number is None:
            return "none"
        name = self._groups.get(number)
        return str(number) if name is None else quoted(name)

    def integration(self, row: _Item) -> Parts:
        """What starts an integration, and what it then does. A kind that this
        text cannot explain shows its name alone."""
        trigger, kind, fields = row["trigger"], row["kind"], row["fields"]
        starts = _INTEGRATION_TRIGGERS.get(trigger["kind"], f"[{trigger['kind']}] {{}}")
        does = plain(kind)
        if kind == "url_execute":
            does += f": calls {plain(fields['url'])}{_UNKNOWN_EFFECT}"
        elif kind == "bash_function":
            does += f": runs a shell command on the M-SERV{_UNKNOWN_EFFECT}"
        elif kind in _SCENE_VERBS:
            scenes = _SCENES.get(fields["mode"], f"[mode {fields['mode']}] {{}}")
            does += f": {_SCENE_VERBS[kind]} {scenes.format(plain(fields['selector']))}"
        return starts.format(trigger["number"]), does

    # --- the names ---

    def leaf(self, leaf: str) -> str:
        """A leaf by the name of its channel, or else by its place."""
        return _spaced(self._channel(leaf), self._places[leaf].part)

    def _channel(self, leaf: str) -> str:
        """The channel of a leaf by its name, with its place when something else
        reads like that name, or by its place alone. A name that starts like a
        place stands in quotes."""
        name, place = self._names[leaf], self._places[leaf].channel
        if name is None:
            return place
        words = quoted(name) if name.startswith(self._kinds) else plain(name)
        return f"{words} ({place})" if name in self._shared else words

    def _own_name(self, leaf: str) -> str | None:
        """The name of the leaf's first named object, or else its channel name."""
        entry = self._leaves[leaf]
        names = [self._objects[ref]["name"] for ref in entry["objects"]]
        return next(filter(None, (*names, entry["can_name"])), None)

    def _whole(self, leaf: str) -> str:
        """The leaf that names the whole of which ``leaf`` is a part: the red of a
        color strip, and the cover of a movement, a slat or a lock."""
        address, place = parse_leaf_key(leaf), self._places[leaf]
        if place.part in _COLORS:
            address = replace(address, io=0)
        elif place.part:
            address = replace(address, sub_sf_id=0)
        return leaf_key(
            address.group, address.mac, address.sf_id, address.sub_sf_id, address.io
        )

    def _shared_names(self) -> set[str]:
        """The names that more than one channel has, and those that make a leaf
        read like another one."""
        wholes: dict[str, set[str]] = {}
        readings: dict[str, list[str | None]] = {}
        for leaf, name in self._names.items():
            place = self._places[leaf]
            readings.setdefault(_spaced(name or place.channel, place.part), []).append(
                name
            )
            if name is not None:
                wholes.setdefault(name, set()).add(self._whole(leaf))
        shared = {name for name, found in wholes.items() if len(found) > 1}
        for names in readings.values():
            if len(names) > 1:
                shared.update(name for name in names if name is not None)
        return shared

    def _tell_modules_apart(self) -> None:
        """Add the mac to the places of modules whose names give them equal words,
        such as `Hall simple` with a flag and `Hall` with a simple flag."""
        macs: dict[str, set[int]] = {}
        for leaf, place in self._places.items():
            macs.setdefault(place.kind, set()).add(parse_leaf_key(leaf).mac)
        for leaf, place in self._places.items():
            if len(macs[place.kind]) > 1:
                self._places[leaf] = self._place(leaf, with_mac=True)

    def _place(self, leaf: str, *, with_mac: bool = False) -> _Place:
        entry, address = self._leaves[leaf], parse_leaf_key(leaf)
        module = entry["module"] or f"0x{address.mac:X}"
        name = self._modules.get(module)
        if name:
            alone = self._module_names[name] == 1 and not with_mac
            module = plain(name) if alone else self.module(module)
        function, sub, io = entry["function"], address.sub_sf_id, address.io
        if function in _IN_OUT:
            word = "input" if sub == INPUT else "output"
            return _Place(f"{module} {_IN_OUT[function]}{word}", io + 1)
        if function == _STRIP and io < len(_COLORS):
            return _Place(f"{module} color strip", None, _COLORS[io])
        if function == _ROLLER:
            return _Place(f"{module} cover", io + 1, _COVER_PARTS.get(sub, ""))
        raw = _spaced(function or address.sf_id, sub, entry["sub_function"])
        return _Place(f"{module} {_CHANNELS.get(function, f'[{raw}]')}", io + 1)

    def _leaf_list(self, leaves: Sequence[str]) -> str:
        """The leaves joined by "and". The colors of one strip stand together, and
        so do the unnamed channels of one kind on one module."""
        if not leaves:
            return "nothing"
        groups: dict[tuple[str, str | None], list[str]] = {}
        for leaf in leaves:
            name, key = self._names[leaf], leaf
            if self._places[leaf].part in _COLORS:
                key = self._whole(leaf)
            elif name is None and not self._places[leaf].part:
                key = leaf.rpartition("_")[0]  # without the io
            groups.setdefault((key, name), []).append(leaf)
        return listed([self._group(group) for group in groups.values()])

    def _group(self, leaves: Sequence[str]) -> str:
        """One leaf, some colors of one strip, or some unnamed channels of one
        kind on one module."""
        places = [self._places[leaf] for leaf in leaves]
        if len(leaves) == 1:
            return self.leaf(leaves[0])
        if places[0].part:
            return f"{self._channel(leaves[0])} {listed([p.part for p in places])}"
        many = "" if places[0].kind.endswith("]") else "s"
        numbers = [parse_leaf_key(leaf).io + 1 for leaf in leaves]
        return f"{places[0].kind}{many} {_spans(numbers)}"

    # --- the trigger ---

    def _starts(self, condition: _Item) -> str:
        """The trigger with its middle function and its extra broadcast types."""
        trigger, middle = condition["trigger"], condition["middle"]
        if trigger["kind"] == "event":
            text = f"event {trigger['event']} is sent"
            if trigger["event"] is None:
                text = "an event is sent, and its number cannot be read"
                if trigger["first_value"] is not None:
                    text += f" [first value {trigger['first_value']}]"
            # Designer gives each event trigger the function `event`.
            if middle is None or middle["function"] == "event":
                return text
            return f"{text} {_raw_middle(middle)}"
        states = trigger["predicates"]
        text = self._with_middle(trigger, middle)
        if not states or any("raw" in s or "unresolved" in s for s in states):
            terms = map(_fields, trigger["terms"])
            text += f" [{'; '.join((trigger['function'], *terms))}]"
        if extra := trigger["extra_types"]:
            text += (
                f", and it also listens to {'message' if len(extra) == 1 else 'messages'} "
                f"{listed(extra)} of the same module"
            )
        return text

    def _with_middle(self, trigger: _Item, middle: _Item | None) -> str:
        """The states of a broadcast trigger, and when its middle function lets
        the action run."""
        source, combine = trigger["source"], trigger["combine"]
        states = [{**state, "source": source} for state in trigger["predicates"]]
        clauses = self._clauses(states, combine)
        if not states:
            message = f"any message {trigger['broadcast_type']}"
            clauses = [(f"{self._source(source)} sends", message)]
        text, one = _joined(clauses, combine), len(states) == 1
        if middle is None:
            return text
        lasts = f"{text} for" if one else f"{text}, and that lasts"
        match middle["function"]:
            case "aboveTime" | "aboveTimeLong":
                return f"{lasts} {_time(middle['time_s'])}"
            case "belowTime":
                return f"{lasts} less than {_time(middle['time_s'])}"
            case "counter":
                times = counted(middle["count"], "time")
                return f"{text}, {times} within {_time(middle['time_s'])}"
            case "negation" if one:
                return f"{clauses[0][0]} no longer {clauses[0][1]}"
            case "negation":
                return f"{text}, and that ends"
        return f"{text} {_raw_middle(middle)}"

    def _clauses(self, states: Sequence[_Item], combine: str) -> list[tuple[str, str]]:
        """Each state as a subject with its verb, and what the subject must be.
        Leaves that must all be the same share one clause, and so do an hour and
        its minute."""
        found = [self._state(state) for state in states]
        fields = [self._clock_field(state) for state in states]
        time = [n for n, field in enumerate(fields) if field in (_HOUR, _MINUTE)]
        leaves = [leaf for leaf, _, _ in found if leaf is not None]
        if combine == "and" and sorted(fields[n] or 0 for n in time) == [
            _HOUR,
            _MINUTE,
        ]:
            hour, minute = (states[fields.index(n)]["value"] for n in (_HOUR, _MINUTE))
            rest = [words for n, words in enumerate(found) if n not in time]
            found = [(None, "it", f"{hour:02d}:{minute:02d}"), *rest]
        elif (
            len({must for _, _, must in found}) == 1
            and len(found) == len(set(leaves))
            and len(found) > 1
        ):
            both = "both" if len(leaves) == 2 else "all"
            about = f"{self._leaf_list(leaves)} are {both}"
            if combine == "or":
                about = f"any of {self._leaf_list(leaves)} is"
            return [(about, found[0][2])]
        return [(f"{about} is", must) for _, about, must in found]

    def _clock_field(self, state: _Item) -> int | None:
        """The field of the clock that a state compares with one value."""
        if state.get("op") != "equal" or state.get("leaf") is None:
            return None
        if self._leaves[state["leaf"]]["function"] != _CLOCK:
            return None
        return parse_leaf_key(state["leaf"]).sub_sf_id

    def _state(self, state: _Item) -> tuple[str | None, str, str]:
        """What a state is about, and what that must be. A state that is about a
        leaf and no more gives the leaf first."""
        negated = state.get("negated", False)
        if state.get("dangling"):
            return None, f"link entry {state['index']}", "missing"
        something = f"something on {self._source(state['source'])}"
        if state.get("raw"):
            mix = f"the mix of {self._leaf_list(state['leaves'])}"
            return None, mix if state["leaves"] else something, "unclear"
        if state.get("unresolved"):
            leaf = state["leaf"]
            places = [("message", "broadcast_type"), ("byte", "byte"), ("bit", "bit")]
            place = {name: state[key] for name, key in places if state[key] is not None}
            raw = f"{'not ' if negated else ''}{_fields(place)}"
            about = something if leaf is None else self.leaf(leaf)
            return None, about, f"unreadable [{raw}]"
        leaf, value = state["leaf"], state["value"]
        address, function = parse_leaf_key(leaf), self._leaves[leaf]["function"]
        test = _TESTS.get(state["op"], f"[{state['op']}] ")
        word = _number(value) + (f" {state['unit']}" if state["unit"] else "")
        if function == _CLOCK and address.sub_sf_id == _DAY_NIGHT:
            return None, "it", test + _DAY[value]
        if function == _CLOCK and address.sub_sf_id == _HOUR:
            return None, "the hour", test + word
        if function == _CLOCK and address.sub_sf_id == _MINUTE:
            return None, "the minute", test + word
        if function == _ROLLER and not self._places[leaf].part:
            return None, f"{self.leaf(leaf)} position", test + word
        if state["bit"] is not None and function != _ROLLER:
            on = value != negated  # a link entry names the value 1
            word = "on" if on else "off"
            if is_input(leaf, function):
                word = "pressed" if on else "released"
        return leaf, self.leaf(leaf), test + word

    # --- the action ---

    def _action(self, action: _Item) -> str:
        if action.get("unresolved"):
            kind = action["dispatch_type"]
            return f"{f'[{kind}]' if kind else 'an action'} that cannot be read"
        names = action["type"], action["function"], action["sub_function"]
        params, targets = action["params"], self._targets(action)
        if names in _ACTIONS:
            colors = [
                self._places[target["leaf"]].part
                for target in action["targets"]
                if action["type"] == "rgbw"
            ]
            many = len(action["targets"]) > 1
            first, later = _values(names, params, colors, many=many)
            text = _ACTIONS[names].format(
                targets=targets, first=first, later=later, event=action["event"]
            )
            if action["type"] == "rgbw":
                text += _held(params, colors)
            fade = next((_FADES[name] for name in _FADES if name in params), "")
            text += fade.format(**params)
            if params.get("roller_time"):
                text += f" (roller time {params['roller_time']})"
            if params.get("delay_s"):
                text = f"wait {_time(params['delay_s'])}, then {text}"
        else:
            text = f"[{_spaced(*names)}]"
            text += f" on {targets}" if action["targets"] else ""
            text += f" with {_fields(params)}" if params else ""
        nothing = masked_items(())
        if any(raw != nothing for raw in (action["extra"], *action["arrays"].values())):
            text += " (and data that is not shown)"
        return text

    def _targets(self, action: _Item) -> str:
        """What an action drives. A color action names the strip, because its
        colors stand with their levels."""
        targets = action["targets"]
        groups = [f"group {t['group']}" for t in targets if "group" in t]
        if groups:
            return listed(groups)
        leaves = [target["leaf"] for target in targets]
        if action["type"] == "rgbw" and leaves:
            strips = {
                (self._whole(leaf), self._names[leaf]): self._channel(leaf)
                for leaf in leaves
            }
            return listed(list(strips.values()))
        return self._leaf_list(leaves)


def _joined(clauses: Sequence[tuple[str, str]], combine: str) -> str:
    return f" {combine} ".join(" ".join(clause) for clause in clauses)


def _raw_middle(middle: _Item) -> str:
    return f"[{' '.join(map(str, (middle['function'], *middle['raw'])))}]"


def _values(
    action: tuple[str, str | None, str | None],
    params: _Item,
    colors: Collection[str],
    *,
    many: bool,
) -> tuple[str, str]:
    """The value that an action sets on one target or on ``many``, and what it
    stores for later. A color action sets its driven ``colors``. An action without
    values gives empty words."""
    kind = action[0]
    if kind == "rgbw":
        names = [f"{color}_final" for color in _COLORS if color in colors]
        first, last = _color(params, colors, ""), _color(params, colors, "_final")
    elif kind == "u8":
        names = ["value_final"]
        first, last = _level(params["value"]), _level(params["value_final"])
    else:
        names = ["value_after"]
        first, last = _on_off(params.get("value")), _on_off(params.get("value_after"))
    if "duration_s" not in params:
        return first, ""
    if params["duration_s"]:
        return first, f", then {last} after {_time(params['duration_s'])}"
    stored = any(params[name] for name in names)
    if action == _STAYS_AT_0:
        later = f" (the later value, {last}, is not used)" if stored else ""
        return first, f", and {'they stay' if many else 'it stays'} {first}{later}"
    # What a time of 0 does here is not known, so the text does not tell a step.
    later = f" (the later value is {last})" if stored else ""
    return first, f", with a stored time of 0{later}"


def _on_off(value: int | None) -> str:
    return {None: "", 0: "off", 1: "on"}.get(value, f"at {value}")


def _level(value: int) -> str:
    return f"at level {value} of 255" if value else "off"


def _color(params: _Item, colors: Collection[str], suffix: str) -> str:
    """The levels of the driven ``colors``, or "off" for a whole strip at 0."""
    levels = {c: params.get(c + suffix) for c in _COLORS if c in colors}
    if len(levels) == len(_COLORS) and not any(levels.values()):
        return "off"
    parts = [f"{color} {level}" for color, level in levels.items()]
    return f"at {listed(parts)}" if parts else "at no level"


def _held(params: _Item, colors: Collection[str]) -> str:
    """The levels that a color action stores for colors that it does not drive."""
    held = [
        f"{word}{color} {level}"
        for word, suffix in (("", ""), ("later ", "_final"))
        for color in _COLORS
        if color not in colors and (level := params.get(color + suffix))
    ]
    return f" (also stores {listed(held)}, which it does not drive)" if held else ""
