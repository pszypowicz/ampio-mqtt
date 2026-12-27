"""A rule's trigger packed into one broadcast's terms.

A trigger tests the leaves of one broadcast of one module. The on/off leaves
of one byte share a term, and every other leaf has a term of its own.
:data:`WRITABLE_TRIGGERS` lists the states that a trigger can test.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ._catalogue import Catalogue
from ._change import PredicateSpec, TriggerSpec
from ._codec import OPERATOR_NAMES, ConditionRecord, TermSpec, build_record
from ._leaves import LeafAddress, parse_leaf_key
from ._legacy import OUTPUTS
from ._link_table import CompileError, leaf_source, start_byte
from ._modulemap import LeafTrees, ModuleMaps
from ._pack_values import refuse_repeated, stored_number
from ._triggers import BroadcastTrigger, Layout, Predicate, TriggerResolver, lookup


@dataclass(frozen=True, slots=True)
class TriggerForm:
    """One kind of leaf state that a trigger can test."""

    type: str  # the trigger type
    function: str | None  # special-function member; None for every one of the type
    sub_function: str | None  # clock member; None for every sub-function
    operators: tuple[str, ...]
    top: int  # the highest stored number, where 0 is the lowest
    per_unit: int = 1  # the stored numbers that one unit of the value takes
    offset: int = 0  # the stored number of the value 0


WRITABLE_TRIGGERS = (
    TriggerForm("bin", None, None, ("equal",), 1),
    TriggerForm("binInOut", None, None, ("equal",), 1),
    TriggerForm("time", "IO_TYPE_SEND_TIME", "DayNight", ("equal",), 1),
    TriggerForm("time", "IO_TYPE_SEND_TIME", "Hour", ("equal",), 23),
    TriggerForm("time", "IO_TYPE_SEND_TIME", "Min", ("equal",), 59),
    TriggerForm("u8", "IO_TYPE_RGBW", None, ("greater",), 255),
    TriggerForm(
        "ampio16", "LUX_IAQ_PRESSURE", None, ("less", "greater"), 0xFFFF, 10, 10000
    ),
)

# The clock's byte and mask by sub-function member.
_CLOCK_FIELDS = {"DayNight": (6, 0x80), "Hour": (6, 0x7F), "Min": (7, 0xFF)}
_ON_OFF = ("bin", "binInOut")
# The broadcast function by whether a value takes 2 bytes, and by the join.
_FUNCTIONS = {
    (False, "and"): 0,
    (False, "or"): 1,
    (True, "and"): 2,
    (True, "or"): 3,
}
_OPERATORS = {name: operator for operator, name in OPERATOR_NAMES.items()}


@dataclass(frozen=True, slots=True)
class PackedTrigger:
    """A trigger in the values that a record stores."""

    source: int  # the source module's user mac
    broadcast_type: int
    function: int
    terms: tuple[TermSpec, ...]

    def record(self) -> ConditionRecord:
        """A record with this trigger and an empty action."""
        return build_record(
            trigger=self.source,
            broadcast_type=self.broadcast_type,
            function=self.function,
            terms=self.terms,
            destination=0,
            action_function=0,
        )


@dataclass(frozen=True, slots=True)
class _State:
    """One predicate, with its value as a term stores it."""

    address: LeafAddress
    form: TriggerForm
    operator: int
    stored: int


def pack_trigger(
    spec: TriggerSpec, maps: ModuleMaps, trees: LeafTrees, catalogue: Catalogue
) -> PackedTrigger:
    """The broadcast, the function and the terms that test ``spec``.

    ``spec`` names leaf keys only. The trigger uses the first broadcast type
    that carries every leaf, in the order of :func:`lookup`: the fixed set, then
    the module's map.

    Raises :class:`CompileError` for a leaf that no module has, for a state that
    :data:`WRITABLE_TRIGGERS` does not list, for a value that a term cannot
    store exactly, and for leaves that no one broadcast carries.
    """
    leaves = [str(predicate.leaf) for predicate in spec.predicates]
    refuse_repeated(leaves, "trigger.predicates")
    modules = [leaf_source(leaf, "start a rule", maps, trees) for leaf in leaves]
    states = [
        _state(predicate, f"trigger.predicates[{index}]", catalogue)
        for index, predicate in enumerate(spec.predicates)
    ]
    source, kind = states[0].address.mac, states[0].form.type
    all_of = spec.combine == "and"
    function = _FUNCTIONS[kind == "ampio16", spec.combine]
    resolver = TriggerResolver(maps, catalogue, trees)
    for broadcast_type in (*catalogue.fixed_broadcasts, *modules[0].broadcasts):
        layout = lookup(broadcast_type, modules[0], catalogue)
        if isinstance(layout, str) or not all(
            _carries(layout, state.address) for state in states
        ):
            continue
        if kind in _ON_OFF:
            terms = _on_off_terms(states, layout, all_of, catalogue)
        else:
            terms = [_value_term(state, layout) for state in states]
        packed = PackedTrigger(source, broadcast_type, function, tuple(terms))
        if reads_as(packed.record(), spec, resolver):
            return packed
    raise CompileError(
        "trigger.predicates name leaves that no one broadcast of one module "
        "carries. Keep the leaves of one broadcast, and link the others, or set a "
        "flag from them in another rule"
    )


def testable(
    leaf: str, maps: ModuleMaps, trees: LeafTrees, catalogue: Catalogue
) -> bool:
    """Whether a trigger can test a state of ``leaf``."""
    form = writable_form(parse_leaf_key(leaf), catalogue)
    if form is None:
        return False
    zero = -form.offset / form.per_unit  # the value that a term stores as 0
    state = PredicateSpec(leaf, form.operators[0], zero)
    try:
        pack_trigger(TriggerSpec("and", (state,)), maps, trees, catalogue)
    except CompileError:
        return False
    return True


def reads_as(
    record: ConditionRecord, spec: TriggerSpec, resolver: TriggerResolver
) -> bool:
    """Whether a record's trigger tests the leaf states of ``spec`` and no
    other. The record's extra broadcast types do not count."""
    trigger = resolver.trigger(record)
    if not isinstance(trigger, BroadcastTrigger) or record.combine != spec.combine:
        return False
    found = [
        (state.leaf, state.op, state.value)
        for state in trigger.states
        if isinstance(state, Predicate)
    ]
    wanted = [(str(p.leaf), p.op, p.value) for p in spec.predicates]
    return len(found) == len(trigger.states) and sorted(found) == sorted(wanted)


def _state(predicate: PredicateSpec, path: str, catalogue: Catalogue) -> _State:
    """One predicate with its form and its stored number."""
    address = parse_leaf_key(str(predicate.leaf))
    form = writable_form(address, catalogue)
    if form is None:
        functions = catalogue.enums["special_function"]
        names = {sf_id: name for name, sf_id in functions.items()}
        raise CompileError(
            f"{path}.leaf {predicate.leaf}: a trigger on the function "
            f"{names.get(address.sf_id)}, sub-function {address.sub_sf_id}, is not "
            "writable"
        )
    if predicate.op not in form.operators:
        raise CompileError(
            f"{path}.op {predicate.op} is not writable for {predicate.leaf}, "
            f"which takes {' or '.join(form.operators)}"
        )
    stored = stored_number(
        predicate.value, f"{path}.value", 0, form.top, form.per_unit, form.offset
    )
    return _State(address, form, _OPERATORS[predicate.op], stored)


def writable_form(address: LeafAddress, catalogue: Catalogue) -> TriggerForm | None:
    """The writable form of a leaf's states, or None."""
    trigger_type = catalogue.special_functions[address.sf_id].trigger_type
    functions = catalogue.enums["special_function"]
    clock = catalogue.enums["sub_function_time"]
    for form in WRITABLE_TRIGGERS:
        if (
            form.type == trigger_type
            and (form.function is None or functions.get(form.function) == address.sf_id)
            and (
                form.sub_function is None
                or clock[form.sub_function] == address.sub_sf_id
            )
        ):
            return form
    return None


def _carries(layout: Layout, address: LeafAddress) -> bool:
    """Whether a layout holds the function and the io of a leaf."""
    return layout.sf_id == address.sf_id and layout.io_offset <= address.io < layout.end


def _on_off_terms(
    states: Sequence[_State], layout: Layout, all_of: bool, catalogue: Catalogue
) -> list[TermSpec]:
    """One term per byte, bytes ascending.

    ``all_of`` tests that the masked bits equal the wanted-on bits. Otherwise
    the term tests that they differ from the wanted-off bits.
    """
    enum, name = OUTPUTS
    outputs = catalogue.enums[enum][name]
    masks: dict[int, int] = {}
    values: dict[int, int] = {}
    for state in states:
        place = state.address.io - layout.io_offset
        is_output = state.address.sub_sf_id == outputs
        byte, bit = start_byte(layout, is_output) + (place >> 3), 1 << (place & 7)
        masks[byte] = masks.get(byte, 0) | bit
        values[byte] = values.get(byte, 0) | (bit if state.stored == all_of else 0)
    operator = _OPERATORS["equal" if all_of else "notEqual"]
    return [
        TermSpec(operator, byte, masks[byte], values[byte]) for byte in sorted(masks)
    ]


def _value_term(state: _State, layout: Layout) -> TermSpec:
    """The term of one value: a field of the clock, a byte or a 2-byte number."""
    form, place = state.form, state.address.io - layout.io_offset
    if form.sub_function is not None:
        byte, mask = _CLOCK_FIELDS[form.sub_function]
        shift = (mask & -mask).bit_length() - 1
        return TermSpec(state.operator, byte, mask, state.stored << shift)
    if form.type == "u8":
        return TermSpec(state.operator, place + 2, 0xFF, state.stored)
    return TermSpec(state.operator, place * 2 + 2, 0xFFFF, state.stored)
