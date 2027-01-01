"""The 32 flags of a module: which are free, and their names.

A flag's name is a frame of the module's descriptions field, which also names
the module's other channels and reaches the module as a whole. Writing a name
changes that one frame and keeps every other byte.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Any, cast

from ._catalogue import Catalogue
from ._change import (
    ActionSpec,
    Add,
    Change,
    Delete,
    Edit,
    LeafRef,
    LinkSpec,
    TriggerSpec,
)
from ._graph_conditions import written_mac
from ._graph_modules import DESCRIPTIONS_NOT_BASE64, base64_bytes
from ._leaves import CAN_GROUP, leaf_key, parse_leaf_key
from ._link_table import CompileError
from ._modulemap import ModuleMap, ModuleMaps
from ._names import module_names

# (type, board) -> the offset in `params` of the mask of the flags that start
# on: 4 bytes, little-endian, bit n for flag n.
FLAG_DEFAULTS: Mapping[tuple[int, int], int] = {(4, 8): 3, (4, 9): 2}

_FLAG_COUNT = 32
_FLAG_FUNCTION = "IO_TYPE_FLAG_BIN"
_FLAG_NAME = 6  # the description class of a flag's name
_FLAG_STATES = 128  # the broadcast type of a module's flags
_HEAD = 10
# The parts of a frame after its class and channel, each with its bytes.
_PARTS = {"text": slice(_HEAD, None), "location": slice(6, 8), "type": slice(8, 10)}
# Designer's cleared form of a name: this text, this location and type 0.
_CLEARED = "."
_NO_LOCATION = 16383
_MAX_NAME = 46  # in UTF-8 bytes
# A trigger kind the graph does not name can be a flag trigger too.
_FLAG_TRIGGERS = ("flag_rising", "flag_falling", "unknown")


def free_flags(
    module: ModuleMap, row: Mapping[str, Any], document: Mapping[str, Any]
) -> tuple[int, ...] | None:
    """The flags of ``module`` that nothing uses, ascending, or None when that
    is not known.

    ``row`` is the module's device entry and ``document`` the logic graph of
    the same snapshot. It is not known on a board outside
    :data:`FLAG_DEFAULTS`, or with ``params`` or ``descriptions`` that cannot
    be read. No flag is free when a rule can use one that the graph does not
    name: an action of the module that did not decode, or a trigger or a link on
    the module's states that names no leaf or that the graph reads in part.
    """
    found = _survey(module, row, document)
    return None if isinstance(found, str) else found[0]


def name_flag(descriptions: bytes, slot: int, name: str) -> bytes:
    """``descriptions`` with ``name`` for flag ``slot``.

    Raises :class:`CompileError` for a name that is empty, is ``.`` or is
    longer than 46 bytes of UTF-8, and for a field that is not whole frames.
    """
    text = name.encode()
    if not 0 < len(text) <= _MAX_NAME or name == _CLEARED:
        raise CompileError(
            f"a flag name has 1 to {_MAX_NAME} bytes of UTF-8 and is not {_CLEARED!r}"
        )
    return _put(descriptions, slot, 0, text)


def clear_flag(descriptions: bytes, slot: int) -> bytes:
    """``descriptions`` with the name of flag ``slot`` cleared, as Designer
    clears one.

    Raises :class:`CompileError` for a field that is not whole frames.
    """
    return _put(descriptions, slot, _NO_LOCATION, _CLEARED.encode())


def flag_name(descriptions: bytes, slot: int) -> str | None:
    """The name of flag ``slot``, or None when it has none.

    Raises :class:`CompileError` for a field that is not whole frames.
    """
    _frames(descriptions)
    return module_names(descriptions).get((_FLAG_NAME, slot))


def flag_leaf(user_mac: int, slot: int, catalogue: Catalogue) -> str:
    """The leaf key of flag ``slot`` of the module with ``user_mac``."""
    function = catalogue.enums["special_function"][_FLAG_FUNCTION]
    return leaf_key(CAN_GROUP, user_mac, function, 0, slot)


def named_leaves(operation: Add | Edit | Delete) -> Iterator[str]:
    """The leaf keys that ``operation`` names. A new flag has none yet."""
    if isinstance(operation, Delete):
        return
    specs: Collection[object]
    if isinstance(operation, Edit):
        specs = operation.parts.values()
    else:
        rule = operation.rule
        specs = (rule.trigger, rule.link, rule.action)
    for spec in specs:
        found: Sequence[LeafRef] = ()
        if isinstance(spec, TriggerSpec):
            found = [predicate.leaf for predicate in spec.predicates]
        elif isinstance(spec, LinkSpec):
            found = [member.leaf for member in spec.members]
        elif isinstance(spec, ActionSpec):
            found = spec.targets
        yield from (leaf for leaf in found if isinstance(leaf, str))


def assign_flags(
    change: Change,
    maps: ModuleMaps,
    rows: Sequence[Mapping[str, Any]],
    document: Mapping[str, Any],
    catalogue: Catalogue,
) -> Mapping[str, tuple[int, str]]:
    """The slot and the leaf key of each new flag of ``change``, by its id.

    ``rows`` are the device entries of ``maps``. The flags of one module take
    its free slots from the lowest, without the flags that ``change`` names by
    their leaves.

    Raises :class:`CompileError` for a module that the device list lacks, for
    one whose free flags are not known and for one without enough of them.
    """
    named = {leaf for item in change.operations for leaf in named_leaves(item)}
    slots: dict[int, Iterator[tuple[int, str]]] = {}  # the free ones, by factory mac
    assigned: dict[str, tuple[int, str]] = {}
    for index, flag in enumerate(change.flags):
        where = f"flag {index}: module {written_mac(flag.module)}"
        module = maps.by_factory_mac.get(flag.module)
        if module is None:
            raise CompileError(f"{where}: no module has this mac")
        if flag.module not in slots:
            found = _survey(module, rows[module.index], document)
            if isinstance(found, str):
                raise CompileError(
                    f"{where}: its free flags are not known, because {found}"
                )
            free, blocked = found
            if blocked is not None:
                raise CompileError(f"{where}: no flag is free, because {blocked}")
            user = cast(int, module.user_mac)  # a module with free flags has one
            leaves = [(n, flag_leaf(user, n, catalogue)) for n in free]
            slots[flag.module] = iter([pair for pair in leaves if pair[1] not in named])
        slot = next(slots[flag.module], None)
        if slot is None:
            raise CompileError(f"{where}: no free flag is left")
        assigned[flag.id] = slot
    return assigned


def _survey(
    module: ModuleMap, row: Mapping[str, Any], document: Mapping[str, Any]
) -> tuple[tuple[int, ...], str | None] | str:
    """The free flags of ``module`` and why a rule leaves none free, or why the
    free flags are not known."""
    device = module.device
    if device is None:
        return f"the device entry has no module map: {module.refusal}"
    # A module with a map has both macs.
    factory, user = cast(int, module.factory_mac), cast(int, module.user_mac)
    offset = FLAG_DEFAULTS.get((device.typ, device.pcb))
    if offset is None:
        return "the place of its power-on flags is not known for this board"
    params = base64_bytes(row.get("params"))
    if params is None or len(params) < offset + 4:
        return "the params field does not hold its power-on flags"
    raw = base64_bytes(row.get("descriptions", ""))
    if raw is None:
        return DESCRIPTIONS_NOT_BASE64
    try:
        placed = placed_flags(raw)
    except CompileError as err:
        return str(err)
    blocked = _blocking_rule(written_mac(factory), written_mac(user), document)
    if blocked is not None:
        return (), blocked
    powered = int.from_bytes(params[offset : offset + 4], "little")
    names = module_names(raw)
    used = {slot for slot in range(_FLAG_COUNT) if powered >> slot & 1}
    used |= {slot for slot in range(_FLAG_COUNT) if names.get((_FLAG_NAME, slot))}
    used |= placed
    # Every leaf that a trigger, a link, a target or an object names.
    for key, leaf in document["leaves"].items():
        address = parse_leaf_key(key)
        if (
            address.group == CAN_GROUP
            and address.mac == user
            and leaf["function"] == _FLAG_FUNCTION
        ):
            used.add(address.io)
    # An integration names a flag number and no module, counted from 0 or 1.
    for integration in document["integrations"]:
        trigger = integration["trigger"]
        if trigger["kind"] in _FLAG_TRIGGERS:
            used |= {trigger["number"], trigger["number"] - 1}
    return tuple(slot for slot in range(_FLAG_COUNT) if slot not in used), None


def _blocking_rule(
    factory_mac: str, user_mac: str, document: Mapping[str, Any]
) -> str | None:
    """Why the first rule that can use any flag of a module leaves none free, or
    None. A rule names the module that holds it by ``factory_mac`` and the
    source of a state by ``user_mac``."""
    for condition in document["conditions"]:
        rule = f"rule {condition['ref']}"
        trigger, link, action = (
            condition["trigger"],
            condition["link"],
            condition["action"],
        )
        if condition["module"] == factory_mac and action.get("unresolved"):
            return f"the action of {rule} did not decode"
        states = []
        if trigger.get("source") == user_mac:
            states = list(trigger["predicates"])
            if trigger["extra_types"]:
                return f"{rule} starts on more broadcast types than the graph reads"
            if trigger["broadcast_type"] == _FLAG_STATES and (
                not states or any(state.get("leaves") == [] for state in states)
            ):
                return f"{rule} starts on the module's flags and names no flag"
        if link is not None:
            states += [m for m in link["members"] if m.get("source") == user_mac]
        for state in states:
            if state.get("unresolved") and state["leaf"] is None:
                return f"{rule} holds an unresolved state of this module"
    return None


def placed_flags(descriptions: bytes) -> set[int]:
    """The flags whose frame gives a room or a device type.

    Raises :class:`CompileError` for a field that is not whole frames.
    """
    placed: set[int] = set()
    for frame in _frames(descriptions):
        kind, slot, location, device_type = (
            int.from_bytes(frame[at : at + 2], "little") for at in (2, 4, 6, 8)
        )
        if kind == _FLAG_NAME and (location not in (0, _NO_LOCATION) or device_type):
            placed.add(slot)
    return placed


def _frames(descriptions: bytes) -> list[bytes]:
    """The frames of a descriptions field: a u16 length that counts its 10-byte
    head, four u16 fields and the text.

    Raises :class:`CompileError` unless the frames take every byte.
    """
    frames: list[bytes] = []
    pos = 0
    while pos < len(descriptions):
        length = int.from_bytes(descriptions[pos : pos + 2], "little")
        if length < _HEAD or pos + length > len(descriptions):
            raise CompileError("the descriptions field is not whole frames")
        frames.append(descriptions[pos : pos + length])
        pos += length
    return frames


def name_differences(held: bytes, expected: bytes) -> list[str]:
    """Each channel whose entry in the descriptions field ``held`` is not the one in
    ``expected``, with the parts that differ and without their content.

    The order of the channels does not count, because a module gives back the entries
    of one class together, wherever they were in the write. A field that is not whole
    frames differs as a whole.
    """
    if held == expected:
        return []
    try:
        now, due = _entries(held), _entries(expected)
    except CompileError as err:
        return [str(err)]
    found = []
    for key in sorted(now.keys() | due.keys()):
        kind, io, _ = key
        entry, wanted = now.get(key), due.get(key)
        if entry == wanted:
            continue
        if entry is None:
            what = "missing"
        elif wanted is None:
            what = "not expected"
        else:
            parts = [name for name, at in _PARTS.items() if entry[at] != wanted[at]]
            what = f"other {' and '.join(parts)}"
        channel = f"channel {io} of class {kind}"
        if kind == _FLAG_NAME:
            channel = f"flag slot {io + 1}"
        found.append(f"{channel}: {what}")
    return found


def _entries(descriptions: bytes) -> dict[tuple[int, int, int], bytes]:
    """The frames of a descriptions field by class, channel and position among the
    frames of that channel. Raises :class:`CompileError` for a field that is not whole
    frames."""
    counts: Counter[tuple[int, int]] = Counter()
    entries: dict[tuple[int, int, int], bytes] = {}
    for frame in _frames(descriptions):
        kind, io = (int.from_bytes(frame[at : at + 2], "little") for at in (2, 4))
        entries[kind, io, counts[kind, io]] = frame
        counts[kind, io] += 1
    return entries


def _put(descriptions: bytes, slot: int, location: int, text: bytes) -> bytes:
    """``descriptions`` with one new frame for flag ``slot``: in the place of
    its first frame, or else at the end."""
    frames = _frames(descriptions)
    head = (_HEAD + len(text), _FLAG_NAME, slot, location, 0)
    frame = b"".join(value.to_bytes(2, "little") for value in head) + text
    key = frame[2:6]  # the class and the channel
    index = next((n for n, old in enumerate(frames) if old[2:6] == key), len(frames))
    frames[index : index + 1] = [frame]
    return b"".join(frames)
