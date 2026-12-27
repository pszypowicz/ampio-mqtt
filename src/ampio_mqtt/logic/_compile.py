"""A rule compiled to a condition record, or some parts of a stored record
changed.

A part that an edit does not name keeps its stored bytes, and so does a part
that the record already has as asked. A new rule is an edit of an empty record
that names every part.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import fields, replace
from typing import cast

from ._actions import ActionDecoder
from ._catalogue import Catalogue
from ._change import ActionSpec, LinkSpec, MiddleSpec, RuleSpec, TriggerSpec
from ._codec import (
    MIDDLE_FUNCTION_NAMES,
    CodecError,
    ConditionRecord,
    LinkTable,
    build_record,
    decode_record,
    encode_record,
)
from ._graph_conditions import written_mac
from ._leaves import parse_leaf_key
from ._link_table import CompileError, extend, link_entry
from ._modulemap import LeafTrees, ModuleMap, ModuleMaps
from ._pack_action import acts_as, pack_action
from ._pack_trigger import pack_trigger, reads_as
from ._pack_values import refuse_repeated, stored_number
from ._triggers import LinkMember, Predicate, TriggerResolver

# The writable middle functions, and their lowest and highest time in tenths of
# a second. None marks a function without a time.
WRITABLE_MIDDLES: Mapping[str, tuple[int, int] | None] = {
    "aboveTime": (1, 1677721),
    "aboveTimeLong": (256, 1677721),
    "belowTime": (1, 255),
    "counter": (1, 255),
    "negation": None,
}
_SHORT_TIME = 25.5  # the longest time of aboveTime, in seconds
_MIDDLES = {name: function for function, name in MIDDLE_FUNCTION_NAMES.items()}

_MAX_LINKS = 15
# The bits of a record's flag byte.
_LINKS, _ID, _LINKS_OR_ID, _EXTRA_TYPES = 1, 2, 4, 8
# The bits of a head's first byte.
_DISABLED, _UNREAD = 0x80, 0x20

_EMPTY = encode_record(
    build_record(
        trigger=None, broadcast_type=0, function=0, destination=0, action_function=0
    )
)


class RuleCompiler:
    """Compiles the rules of one installation.

    ``trees`` holds the leaf trees of ``maps``' modules, built with
    ``catalogue``. ``groups`` holds every id that a rule or a group row has. A
    spec names leaf keys only, as :func:`resolve_flags` leaves it.

    Every method raises :class:`CompileError` for a rule that cannot be stored
    as asked.
    """

    def __init__(
        self,
        maps: ModuleMaps,
        trees: LeafTrees,
        catalogue: Catalogue,
        *,
        groups: Collection[int],
    ) -> None:
        self._maps = maps
        self._trees = trees
        self._catalogue = catalogue
        self._groups = groups
        self._resolver = TriggerResolver(maps, catalogue, trees)
        self._decoder = ActionDecoder(catalogue)

    def holder(self, action: ActionSpec) -> ModuleMap:
        """The module that holds a rule with ``action``: the one that has its
        targets, or the one that an event action names."""
        return self._maps.by_factory_mac[self._holder_mac(action)]

    def build(
        self, rule: RuleSpec, holder: ModuleMap, table: LinkTable
    ) -> tuple[bytes, LinkTable]:
        """The record of a new rule of ``holder``, and ``table`` with the
        entries that the rule links."""
        parts = {part.name: getattr(rule, part.name) for part in fields(rule)}
        return self.edit(_EMPTY, parts, holder, table)

    def edit(
        self,
        raw: bytes,
        parts: Mapping[str, object],
        holder: ModuleMap,
        table: LinkTable,
    ) -> tuple[bytes, LinkTable]:
        """A stored record of ``holder`` with new ``parts``, and ``table`` with
        the entries that they link.

        ``parts`` is that of an :class:`Edit`. The record has no description, so
        that part changes nothing. The caller checks first that ``raw`` decodes
        and that ``table`` can grow.

        A part that the record already has as asked keeps its bytes. The extra
        broadcast types of a trigger have no name in ``parts``, so they stay
        with a trigger that is as asked, and a new trigger has none.
        """
        record = decode_record(raw)
        new_trigger = False
        try:
            if "action" in parts:
                action = cast(ActionSpec, parts["action"])
                record = self._with_action(record, action, holder)
            if "trigger" in parts:
                trigger = cast(TriggerSpec, parts["trigger"])
                new_trigger = not reads_as(record, trigger, self._resolver)
                if new_trigger:
                    record = self._with_trigger(record, trigger)
            if "middle" in parts:
                middle = cast(MiddleSpec | None, parts["middle"])
                record = _with_middle(record, middle)
            if new_trigger:
                _refuse_old_middle(record)
            if "link" in parts:
                link = cast(LinkSpec | None, parts["link"])
                record, table = self._with_link(record, link, table)
            if "disabled" in parts:
                record = _with_disabled(record, cast(bool, parts["disabled"]))
            if "group" in parts:
                group = cast(int | None, parts["group"])
                record = self._with_group(record, group, holder)
        except CodecError as err:  # the record is too long
            raise CompileError(str(err)) from err
        if record.flags & _EXTRA_TYPES and record.link_byte is not None:
            raise CompileError(
                "the rule would have extra broadcast types and links together, and "
                "Designer damages such a rule when it saves it"
            )
        return encode_record(record), table

    def _holder_mac(self, action: ActionSpec) -> int:
        """The factory mac of the module that holds a rule with ``action``."""
        if action.module is not None:
            if action.module not in self._maps.by_factory_mac:
                name = written_mac(action.module)
                raise CompileError(f"action.module {name} is not in the installation")
            return action.module
        macs: list[int] = []
        for target in action.targets:
            module = self._maps.source(parse_leaf_key(str(target)).mac)
            if module is None or module.factory_mac is None:
                raise CompileError(f"action.targets: no module has the mac of {target}")
            if module.factory_mac not in macs:
                macs.append(module.factory_mac)
        if len(macs) > 1:
            raise CompileError(
                f"action.targets are on {' and '.join(map(written_mac, macs))}. A "
                "module drives its own leaves only, so write a rule for each module"
            )
        return macs[0]

    def _with_action(
        self, record: ConditionRecord, spec: ActionSpec, holder: ModuleMap
    ) -> ConditionRecord:
        mac = cast(int, holder.factory_mac)  # a rule's module has one
        if (asked := self._holder_mac(spec)) != mac:
            raise CompileError(
                f"action is on {written_mac(asked)}, and the rule is on "
                f"{written_mac(mac)}. Delete the rule and add one on the other module"
            )
        if acts_as(record, spec, holder, self._decoder):
            return record
        new = pack_action(spec, holder, self._catalogue).record()
        return replace(record, action_head=new.action_head, action_data=new.action_data)

    def _with_trigger(
        self, record: ConditionRecord, spec: TriggerSpec
    ) -> ConditionRecord:
        new = pack_trigger(spec, self._maps, self._trees, self._catalogue).record()
        first = new.head[0] | record.head[0] & (_DISABLED | _UNREAD)
        return replace(
            record,
            flags=record.flags & ~_EXTRA_TYPES,
            extra_count=None,
            extra_types=b"",
            head=bytes([first]) + new.head[1:],
            broadcast_type=new.broadcast_type,
            function=new.function,
            data=new.data,
        )

    def _with_link(
        self, record: ConditionRecord, spec: LinkSpec | None, table: LinkTable
    ) -> tuple[ConditionRecord, LinkTable]:
        if spec is None:
            if record.link_byte is None:
                return record, table
            flags = _announced(record.flags, record.id is not None, False)
            return replace(record, flags=flags, link_byte=None, link_indices=b""), table
        if self._links_as(record, spec, table):
            return record, table
        leaves = [str(member.leaf) for member in spec.members]
        refuse_repeated(leaves, "link.members")
        if len(leaves) > _MAX_LINKS:
            raise CompileError(
                f"link.members has {len(leaves)} leaves, and a rule can link "
                f"{_MAX_LINKS}"
            )
        entries = [
            link_entry(leaf, member.negated, self._maps, self._trees, self._catalogue)
            for leaf, member in zip(leaves, spec.members, strict=True)
        ]
        table, indices = extend(table, entries)
        record = replace(
            record,
            flags=_announced(record.flags, record.id is not None, True),
            link_byte=len(indices) | (0x10 if spec.op == "or" else 0),
            link_indices=indices,
        )
        return record, table

    def _links_as(
        self, record: ConditionRecord, spec: LinkSpec, table: LinkTable
    ) -> bool:
        """Whether a record tests the links of ``spec`` and no other."""
        found: list[tuple[str, bool]] = []
        for member in self._resolver.links(record, table):
            if not isinstance(member, LinkMember) or not isinstance(
                member.state, Predicate
            ):
                return False
            found.append((member.state.leaf, member.negated))
        wanted = [(str(member.leaf), member.negated) for member in spec.members]
        op = "or" if record.links_or else "and"
        return op == spec.op and sorted(found) == sorted(wanted)

    def _with_group(
        self, record: ConditionRecord, group: int | None, holder: ModuleMap
    ) -> ConditionRecord:
        if group == record.id:
            return record
        links = record.link_byte is not None
        if group is None:
            flags = _announced(record.flags, False, links)
            return replace(record, flags=flags, id_bytes=b"")
        if group not in self._groups or group > 0xFFFF:
            raise CompileError(
                f"group {group} is not the id of a group. A rule can take an id that "
                "a rule or a group already has"
            )
        if not _supports_groups(holder):
            raise CompileError("group: the rule's module does not support groups")
        flags = _announced(record.flags, True, links)
        return replace(record, flags=flags, id_bytes=group.to_bytes(2, "little"))


def _with_middle(record: ConditionRecord, spec: MiddleSpec | None) -> ConditionRecord:
    """``record`` with the middle function ``spec``, or with none."""
    if (
        spec is not None
        and spec.function == "aboveTime"
        and spec.time_s is not None
        and spec.time_s > _SHORT_TIME
    ):
        spec = replace(spec, function="aboveTimeLong")
    if spec == _middle(record):
        return record
    if record.is_event:
        raise CompileError(
            "middle: the rule starts on an event, and the middle function of such a "
            "rule cannot change"
        )
    if spec is None:
        return replace(record, flags=record.flags & 0x0F, tail=b"")
    new = _middle_record(spec)
    return replace(
        record,
        flags=record.flags & 0x0F | new.middle_function << 4,
        tail=new.tail,
    )


def _middle_record(spec: MiddleSpec) -> ConditionRecord:
    """A record with the middle function ``spec``, an empty trigger and an empty
    action."""
    if spec.function not in WRITABLE_MIDDLES:
        raise CompileError(f"middle.function {spec.function} is not writable")
    times = WRITABLE_MIDDLES[spec.function]
    for name, value, takes in (
        ("time_s", spec.time_s, times is not None),
        ("count", spec.count, spec.function == "counter"),
    ):
        if value is None and takes:
            raise CompileError(f"middle lacks {name}, which {spec.function} needs")
        if value is not None and not takes:
            raise CompileError(
                f"middle holds {name}, which {spec.function} does not take"
            )
    seconds = count = None
    if times is not None and spec.time_s is not None:
        tenths = stored_number(spec.time_s, "middle.time_s", *times, per_unit=10)
        # The record's time is cut to whole ticks, so a little more than the
        # time gives exactly its tick.
        seconds = tenths / 10 + 0.001
    if spec.count is not None:
        count = stored_number(spec.count, "middle.count", 1, 255)
    return build_record(
        trigger=None,
        broadcast_type=0,
        function=0,
        middle_function=_MIDDLES[spec.function],
        middle_seconds=seconds,
        middle_count=count,
        destination=0,
        action_function=0,
    )


def _middle(record: ConditionRecord) -> MiddleSpec | None:
    """The middle function of a record, or None for the simple one."""
    if record.middle_function == 0:
        return None
    name = MIDDLE_FUNCTION_NAMES[record.middle_function]
    return MiddleSpec(name, record.middle_seconds, record.middle_count)


def _refuse_old_middle(record: ConditionRecord) -> None:
    """Raise :class:`CompileError` for a record whose trigger is new and whose
    middle function is not writable.

    Such a function came with the old trigger: ``event`` needs an event, and
    ``differentPrev`` stores the width of the trigger's values.
    """
    name = MIDDLE_FUNCTION_NAMES[record.middle_function]
    if record.middle_function != 0 and name not in WRITABLE_MIDDLES:
        raise CompileError(
            f"trigger: the rule's middle function {name} cannot stay with a new "
            "trigger. Set middle to a writable function, or to null for none"
        )


def _with_disabled(record: ConditionRecord, disabled: bool) -> ConditionRecord:
    first = record.head[0] & ~_DISABLED | (_DISABLED if disabled else 0)
    return replace(record, head=bytes([first]) + record.head[1:])


def _announced(flags: int, has_id: bool, has_links: bool) -> int:
    """``flags`` with the bits that announce an id and links."""
    flags &= ~(_LINKS | _ID | _LINKS_OR_ID)
    if has_id:
        flags |= _ID | _LINKS_OR_ID
    if has_links:
        flags |= _LINKS | _LINKS_OR_ID
    return flags


def _supports_groups(holder: ModuleMap) -> bool:
    """Whether Designer offers groups for the module."""
    device = holder.device
    if device is None:
        return False
    if device.typ == 25 and device.pcb >= 6:
        return True
    return device.protocol >= 23 and device.soft >= 10500
