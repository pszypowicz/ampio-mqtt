"""A rule's action packed into a raw destination, a function and data bytes.

An action goes through the layout that decodes it: the params fill the
layout's values, and the bytes must decode to the same action.
:data:`WRITABLE_ACTIONS` lists the actions that a rule can take.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from itertools import count
from typing import cast

from ._actions import Action, ActionDecoder, encode_action, function_entry
from ._actions._action import action_head
from ._actions._decode import REGISTRY
from ._actions._layout import SUB_FUNCTION_ID, Bits, Context, Layout, Mask, Scalar
from ._catalogue import ActionFallback, Catalogue
from ._change import ActionSpec
from ._codec import CodecError, ConditionRecord, build_record
from ._leaves import CAN_GROUP, leaf_key, leaf_tree, parse_leaf_key
from ._legacy import check_names
from ._link_table import CompileError
from ._modulemap import ModuleAction, ModuleMap
from ._pack_values import refuse_repeated, stored_number


@dataclass(frozen=True, slots=True)
class ActionForm:
    """One function of an action type, and its writable sub-functions."""

    type: str
    function: str
    sub_functions: tuple[str | None, ...]
    func: int  # the func nibble that picks the layout
    on_off: tuple[str, ...] = ()  # the params that are 0 or 1


WRITABLE_ACTIONS = (
    ActionForm("bin", "BASIC", ("OFF", "ON", "TOGGLE", "REWRITE"), 0),
    ActionForm("bin", "TIME", ("SET", "OFF_IF_ON"), 1, ("value", "value_after")),
    ActionForm("u8", "TIME", ("TOGGLE", "OFF_SET_ON_TIME"), 0),
    ActionForm("rgbw", "BASIC", ("SET", "TOGGLE"), 6),
    ActionForm("rgbw", "TIME", ("SET", "TOGGLE"), 0),
    ActionForm(
        "rol",
        "TIME",
        (
            "START_STOP_START",
            "OPEN_ON_HOLD",
            "CLOSE_ON_HOLD",
            "CLOSE_ABSOLUTELY",
            "OPEN_ABSOLUTELY",
            "CLOSE_STOP",
            "OPEN_STOP",
        ),
        0,
    ),
    # A number above 255 takes func 1 and a second byte.
    ActionForm("event", "SEND", (None,), 0),
)


@dataclass(frozen=True, slots=True)
class PackedAction:
    """An action in the values that a record stores."""

    destination: int
    function: int  # the func nibble
    data: bytes

    def record(self) -> ConditionRecord:
        """A record with this action and an empty trigger."""
        return build_record(
            trigger=None,
            broadcast_type=0,
            function=0,
            destination=self.destination,
            action_function=self.function,
            action_data=self.data,
        )


def pack_action(
    spec: ActionSpec, holder: ModuleMap, catalogue: Catalogue
) -> PackedAction:
    """The destination, the func and the data bytes that run ``spec`` on
    ``holder``.

    ``spec`` names leaf keys only. The destination comes from the holder's own
    action map, or else from the catalogue's fallback, as
    :class:`ActionDecoder` reads it back.

    Raises :class:`CompileError` for a module without a map, for an action that
    :data:`WRITABLE_ACTIONS` does not list, for params that are missing, unknown
    or not exact, and for targets that the module cannot drive with one action.
    """
    form = _form(spec)
    if holder.refusal is not None:
        raise CompileError(f"the rule's module has no map: {holder.refusal}")
    if spec.event is None:
        packed = _targets(spec, form, holder, catalogue)
    else:
        _refuse_other_params(spec.params, ())
        number = stored_number(spec.event, "action.event", 1, 0xFFFF)
        func, width = (form.func, 1) if number <= 0xFF else (1, 2)
        destination = _destination(spec, None, holder, catalogue)
        packed = PackedAction(destination, func, number.to_bytes(width, "little"))
    if not acts_as(packed.record(), spec, holder, ActionDecoder(catalogue)):
        raise _no_action(spec)
    return packed


def drives(leaf: str, holder: ModuleMap, catalogue: Catalogue) -> bool:
    """Whether an action of ``holder`` can drive ``leaf``."""
    sf_id = parse_leaf_key(leaf).sf_id
    for form in WRITABLE_ACTIONS:
        if form.type == "event":  # it has no target
            continue
        spec = ActionSpec(form.type, form.function, None, (leaf,), {}, None, None)
        try:
            _destination(spec, sf_id, holder, catalogue)
        except CompileError:
            continue
        _, layout = _layout(form, holder, sf_id, catalogue)
        # Each param with the value that is stored as 0.
        params = {str(s.name): s.offset / (s.divisor or 1) for s in _params(layout)}
        for sub_function in form.sub_functions:
            asked = replace(spec, sub_function=sub_function, params=params)
            try:
                pack_action(asked, holder, catalogue)
            except (CompileError, CodecError):
                continue
            return True
    return False


def acts_as(
    record: ConditionRecord, spec: ActionSpec, holder: ModuleMap, decoder: ActionDecoder
) -> bool:
    """Whether a record of ``holder`` runs the action of ``spec``. Bytes that a
    spec has no name for, such as an array or bytes past the layout, do not
    count."""
    action = decoder.decode(record, holder)
    return (
        (action.type, action.function, action.sub_function)
        == (spec.type, spec.function, spec.sub_function)
        and Counter(action.targets) == Counter(spec.targets)
        and action.params == spec.params
        and action.event == spec.event
    )


def _form(spec: ActionSpec) -> ActionForm:
    """The form that lists the function and the sub-function of ``spec``.

    The refusal of a type without a form quotes no function, because the
    function of a secret action names a PIN digit.
    """
    forms = [form for form in WRITABLE_ACTIONS if form.type == spec.type]
    if not forms:
        raise CompileError(f"action.type {spec.type} is not writable")
    allowed = ""
    for form in forms:
        if form.function == spec.function:
            if spec.sub_function in form.sub_functions:
                return form
            names = ", ".join(name or "none" for name in form.sub_functions)
            allowed = f". The writable values of action.sub_function are: {names}"
    raise CompileError(f"action: {_name(spec)} is not writable{allowed}")


def _name(spec: ActionSpec) -> str:
    return " ".join(filter(None, (spec.type, spec.function, spec.sub_function)))


def _no_action(spec: ActionSpec) -> CompileError:
    what = f"drives {spec.targets[0]}" if spec.targets else "sends an event"
    return CompileError(
        f"action: the rule's module has no {spec.type} action that {what}"
    )


def _targets(
    spec: ActionSpec, form: ActionForm, holder: ModuleMap, catalogue: Catalogue
) -> PackedAction:
    """An action on leaves of ``holder``, packed through its layout."""
    leaves = [str(target) for target in spec.targets]
    refuse_repeated(leaves, "action.targets")
    mac = cast(int, holder.user_mac)  # a module with a map has one
    tree = leaf_tree(mac, holder.supported, catalogue)
    for leaf in leaves:
        if leaf not in tree:
            raise CompileError(
                f"action.targets: {leaf} is not a leaf of the rule's module"
            )
    addresses = [parse_leaf_key(leaf) for leaf in leaves]
    if len({(address.sf_id, address.sub_sf_id) for address in addresses}) > 1:
        raise CompileError(
            "action.targets are leaves of more than one function. One action drives "
            "one function, so write a rule for each"
        )
    sf_id, sub_sf_id = addresses[0].sf_id, addresses[0].sub_sf_id
    ios = next(
        io
        for io in count()
        if leaf_key(CAN_GROUP, mac, sf_id, sub_sf_id, io) not in tree
    )
    mask = Bits((ios + 7) // 8, tuple(sorted(address.io for address in addresses)))
    destination = _destination(spec, sf_id, holder, catalogue)
    context, layout = _layout(form, holder, sf_id, catalogue)
    scalars = _params(layout)
    _refuse_other_params(spec.params, [scalar.name for scalar in scalars])
    numbers = {scalar.name: _number(scalar, spec, form) for scalar in scalars}
    numbers[SUB_FUNCTION_ID.name] = _sub_function_id(spec, layout, catalogue)
    values = tuple(
        mask if isinstance(segment, Mask) else numbers[str(segment.name)]
        for segment in layout.segments
    )
    action = Action(destination, form.func, spec.type, context, layout, values)
    head = action_head(destination, form.func)
    return PackedAction(destination, form.func, encode_action(action)[len(head) :])


def _layout(
    form: ActionForm, holder: ModuleMap, sf_id: int, catalogue: Catalogue
) -> tuple[Context, Layout]:
    """The layout of an action of ``form`` on the function ``sf_id``, and what
    it is read with."""
    context = Context(
        cast(int, holder.user_mac),  # a module with a map has one
        sf_id,
        None if holder.device is None else holder.device.typ,
        check_names(catalogue, REGISTRY.catalogue_members()),
    )
    # The func of a writable form always picks a layout.
    return context, cast(Layout, REGISTRY.selectors[form.type](form.func, b"", context))


def _params(layout: Layout) -> list[Scalar]:
    """The values of a layout that an action's params give."""
    return [s for s in layout.segments if isinstance(s, Scalar) and s.param]


def _destination(
    spec: ActionSpec, sf_id: int | None, holder: ModuleMap, catalogue: Catalogue
) -> int:
    """The first raw destination of the action type of ``spec`` for the function
    ``sf_id``, or for any function when that is None. A destination in the
    holder's own map hides the same one in the fallback."""
    found: dict[int, ModuleAction | ActionFallback] = {**holder.actions}
    for destination, fallback in catalogue.action_fallback.items():
        found.setdefault(destination, fallback)
    for destination, entry in found.items():
        if entry.action_type == spec.type and sf_id in (None, entry.sf_id):
            return destination
    raise _no_action(spec)


def _refuse_other_params(params: Mapping[str, object], names: Collection[str]) -> None:
    for name in params:
        if name not in names:
            takes = ", ".join(names) or "no param"
            raise CompileError(
                f"action.params holds {name}, and the action takes {takes}"
            )


def _number(scalar: Scalar, spec: ActionSpec, form: ActionForm) -> int:
    """The raw value of one param."""
    if scalar.name not in spec.params:
        raise CompileError(f"action.params lacks {scalar.name}")
    top = 1 if scalar.name in form.on_off else (1 << 8 * scalar.width) - 1
    return stored_number(
        spec.params[scalar.name],
        f"action.params.{scalar.name}",
        0,
        top,
        scalar.divisor or 1,
        -scalar.offset,
    )


def _sub_function_id(spec: ActionSpec, layout: Layout, catalogue: Catalogue) -> int:
    """The id that the catalogue gives the sub-function of ``spec``."""
    for function_id, label in catalogue.function_labels.get(spec.type, {}).items():
        entry = function_entry(catalogue, layout, function_id)
        if label == spec.function and entry is not None:
            for name, sub_id in zip(entry.sub_names, entry.f_no, strict=False):
                if name == spec.sub_function:
                    return sub_id
    raise CompileError(f"action: the catalogue has no {_name(spec)}")
