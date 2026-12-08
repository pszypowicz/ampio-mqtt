"""Action layouts: the segments that read and write an action's data bytes.

A layout names every byte of an action's data, so reading the bytes and
writing the values back gives the same bytes.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from .._leaves import CAN_GROUP, leaf_key
from .._legacy import Member, Names, SubId


class ActionError(Exception):
    """An action whose values do not write back to bytes that read as them."""


@dataclass(frozen=True, slots=True)
class Context:
    """What a layout reads besides the action's bytes."""

    user_mac: int  # the holder module's user mac
    sf_id: int  # the special function the destination resolves to
    typ: int | None  # the holder module's type; None when its entry has none
    # The catalogue's member values. They take no part in the repr, the
    # equality or the hash, so a context and its action hash, and their repr
    # stays short.
    names: Names = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Group:
    """A group target, numbered as the module counts groups."""

    number: int


type Target = str | Group  # a leaf key, or a group


@dataclass(frozen=True, slots=True)
class Bits:
    """A target mask: its width in bytes and its set bits, LSB first."""

    width: int
    bits: tuple[int, ...]  # ascending

    @classmethod
    def read(cls, raw: bytes) -> Bits:
        number = int.from_bytes(raw, "little")
        set_bits = tuple(bit for bit in range(len(raw) * 8) if number >> bit & 1)
        return cls(len(raw), set_bits)

    def write(self) -> bytes:
        if self.width < 0 or any(not 0 <= b < self.width * 8 for b in self.bits):
            raise ActionError(f"the bits {self.bits} do not fit {self.width} bytes")
        return sum(1 << bit for bit in set(self.bits)).to_bytes(self.width, "little")


type Value = int | bytes | Bits | None
# A byte count, the name of an earlier field that holds the count, or None for
# every byte the other segments leave.
type Width = int | str | None
# A special-function member name, or None for the function the destination
# resolves to.
type SfRef = str | None


@dataclass(frozen=True, slots=True)
class View:
    """What one segment's value shows."""

    targets: tuple[Target, ...] = ()
    params: Mapping[str, int | float] = field(default_factory=dict)
    arrays: Mapping[str, bytes] = field(default_factory=dict)
    opaque: frozenset[str] = frozenset()


class Segment(Protocol):
    """One run of an action's data bytes."""

    @property
    def width(self) -> Width:
        """The run's width."""

    @property
    def name(self) -> str | None:
        """The name later segments and the layout use for an integer value."""

    def read(self, raw: bytes) -> Value:
        """The value of the run's bytes."""

    def write(self, value: Value) -> bytes:
        """The bytes of a value. Raises ActionError for a value they cannot hold."""
        ...

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        """What the value shows."""
        ...


def _order(big_endian: bool) -> Literal["big", "little"]:
    return "big" if big_endian else "little"


def integer(value: Value, what: str) -> int:
    """``value`` when it is an integer. Raises ActionError for any other value."""
    if not isinstance(value, int):
        raise ActionError(f"{what} needs an integer, not {value!r}")
    return value


def unsigned(value: Value, width: int, what: str) -> bytes:
    """The ``width`` bytes of an unsigned integer, big-endian. Raises
    ActionError for any other value or a number they cannot hold."""
    number = integer(value, what)
    top = (1 << 8 * width) - 1
    if not 0 <= number <= top:
        raise ActionError(f"{what} needs a number from 0 to {top}, not {number}")
    return number.to_bytes(width, "big")


def _bytes(value: Value, what: str) -> bytes:
    if not isinstance(value, bytes):
        raise ActionError(f"{what} needs bytes, not {value!r}")
    return value


def _sf(context: Context, sf: SfRef) -> int:
    return context.sf_id if sf is None else context.names.special_function[sf]


def _sub(context: Context, sub: SubId) -> int:
    return sub if isinstance(sub, int) else context.names.sub_function(sub)


def leaf(context: Context, sf: SfRef, sub: SubId, io: int) -> str:
    """The leaf key of one io on the holder module."""
    return leaf_key(
        CAN_GROUP, context.user_mac, _sf(context, sf), _sub(context, sub), io
    )


@dataclass(frozen=True, slots=True)
class Scalar:
    """An integer field. Its param is the raw value plus ``offset``, divided by
    ``divisor`` when one is given."""

    name: str
    width: int = 1
    big_endian: bool = False
    signed: bool = False
    divisor: int | None = None
    offset: int = 0
    opaque: bool = False
    param: bool = True  # False for an id the layout reports elsewhere

    def read(self, raw: bytes) -> Value:
        return int.from_bytes(raw, _order(self.big_endian), signed=self.signed)

    def write(self, value: Value) -> bytes:
        number = integer(value, self.name)
        try:
            return number.to_bytes(
                self.width, _order(self.big_endian), signed=self.signed
            )
        except OverflowError as err:
            raise ActionError(f"{self.name} {number} does not fit") from err

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        if not self.param:
            return View()
        number = integer(value, self.name) + self.offset
        shown = number if self.divisor is None else number / self.divisor
        opaque = frozenset({self.name}) if self.opaque else frozenset()
        return View(params={self.name: shown}, opaque=opaque)


def temperature(name: str, offset: int = -1000) -> Scalar:
    """A temperature: two bytes, signed little-endian. Its param in degrees is
    the raw value plus ``offset``, divided by 10."""
    return Scalar(name, 2, signed=True, divisor=10, offset=offset)


@dataclass(frozen=True, slots=True)
class Constant:
    """A byte whose value the layout fixes, such as a selector byte.

    Its value is the byte as read, so a byte that differs still writes back.
    """

    value: int
    width: int = 1
    name: None = None

    def read(self, raw: bytes) -> Value:
        return raw[0]

    def write(self, value: Value) -> bytes:
        return unsigned(value, 1, "a constant")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        return View()


@dataclass(frozen=True, slots=True)
class Mask:
    """A target mask, LSB first. Bit ``b`` names the leaf at io ``b +
    io_offset``, plus ``io_step`` times the field ``io_field`` when one is named."""

    sf: SfRef
    sub: SubId
    width: Width = None
    io_offset: int = 0
    io_field: str | None = None
    io_step: int = 0
    name: None = None

    def read(self, raw: bytes) -> Value:
        return Bits.read(raw)

    def write(self, value: Value) -> bytes:
        if not isinstance(value, Bits):
            raise ActionError(f"a mask needs bits, not {value!r}")
        return value.write()

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        if not isinstance(value, Bits):
            raise ActionError(f"a mask needs bits, not {value!r}")
        base = self.io_offset
        if self.io_field is not None:
            base += fields[self.io_field] * self.io_step
        targets = tuple(leaf(context, self.sf, self.sub, b + base) for b in value.bits)
        return View(targets=targets)


@dataclass(frozen=True, slots=True)
class Index:
    """One byte that names one target, the leaf at io ``byte + io_offset``."""

    sf: SfRef
    sub: SubId
    io_offset: int = 0
    width: int = 1
    name: None = None

    def read(self, raw: bytes) -> Value:
        return raw[0]

    def write(self, value: Value) -> bytes:
        return unsigned(value, 1, "an index")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        io = integer(value, "an index") + self.io_offset
        return View(targets=(leaf(context, self.sf, self.sub, io),))


@dataclass(frozen=True, slots=True)
class Leaf:
    """A target that no byte names."""

    sf: SfRef
    sub: SubId
    io: int
    width: int = 0
    name: None = None

    def read(self, raw: bytes) -> Value:
        return None

    def write(self, value: Value) -> bytes:
        return b""

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        return View(targets=(leaf(context, self.sf, self.sub, self.io),))


@dataclass(frozen=True, slots=True)
class Implied:
    """A param that the layout implies and no byte holds."""

    param_name: str
    value: int
    width: int = 0
    name: None = None

    def read(self, raw: bytes) -> Value:
        return None

    def write(self, value: Value) -> bytes:
        return b""

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        return View(params={self.param_name: self.value})


@dataclass(frozen=True, slots=True)
class Data:
    """An array parameter."""

    name: str
    width: Width = None
    opaque: bool = False

    def read(self, raw: bytes) -> Value:
        return bytes(raw)

    def write(self, value: Value) -> bytes:
        return _bytes(value, self.name)

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        opaque = frozenset({self.name}) if self.opaque else frozenset()
        return View(arrays={self.name: _bytes(value, self.name)}, opaque=opaque)


@dataclass(frozen=True, slots=True)
class Reserved:
    """Bytes that no reader names, kept as read."""

    width: int
    name: None = None

    def read(self, raw: bytes) -> Value:
        return bytes(raw)

    def write(self, value: Value) -> bytes:
        return _bytes(value, "a reserved run")

    def view(self, value: Value, context: Context, fields: Mapping[str, int]) -> View:
        return View()


@dataclass(frozen=True, slots=True)
class Layout:
    """One action shape: its key, its semantic type, its segments and the
    sources of its function and sub-function ids.

    An id source is a constant or the name of the field that holds it. A
    layout without a sub-function id has None as its source.
    """

    key: str
    type: str  # the semantic action-type member name
    segments: tuple[Segment, ...]
    function: int | str
    sub_function: int | str | None = None
    proven: bool = False  # a record on the reference install decodes to it
    secret: bool = False  # the function id is a PIN digit


# The byte that a layout reports as its sub-function id.
SUB_FUNCTION_ID = Scalar("sub_function_id", param=False)


def keyed_layout(
    key: str,
    segments: tuple[Segment, ...],
    function: int | str,
    sub_function: int | str | None = SUB_FUNCTION_ID.name,
    *,
    proven: Collection[str],
    secret: bool = False,
) -> Layout:
    """A layout whose semantic type is the first part of its key. It is proven
    when ``proven`` holds its key."""
    kind = key.split("/", 1)[0]
    return Layout(
        key,
        kind,
        segments,
        function,
        sub_function,
        proven=key in proven,
        secret=secret,
    )


# A selector picks the layout of one dispatch type from the func, the data and
# the context, or gives the reason there is none. The func is the func nibble,
# or the whole func byte of a protocol-25 action.
type Selector = Callable[[int, bytes, Context], Layout | str]


@dataclass(frozen=True, slots=True)
class Variants:
    """Layouts picked by the first data byte, and the layout for any other
    byte or no byte."""

    layouts: Mapping[int, Layout]
    other: Layout

    def pick(self, data: bytes) -> Layout:
        return self.layouts.get(data[0], self.other) if data else self.other


def by_func(kind: str, table: Mapping[int, Layout | Variants]) -> Selector:
    """A selector that picks by the func nibble, then by a variant byte."""

    def select(func: int, data: bytes, context: Context) -> Layout | str:
        choice = table.get(func)
        if choice is None:
            return f"no {kind} layout for func {func}"
        return choice.pick(data) if isinstance(choice, Variants) else choice

    return select


@dataclass(frozen=True, slots=True)
class Registry:
    """Selectors by dispatch type, and the catalogue members their layouts name."""

    selectors: Mapping[str, Selector]
    members: tuple[Member, ...] = ()  # the special functions the layouts name
    semantic: frozenset[str] = frozenset()  # returned types that are not dispatch types

    def catalogue_members(self) -> list[Member]:
        """Every catalogue member the registry names, sorted."""
        kinds = sorted({*self.selectors, *self.semantic})
        return [("action_type", kind) for kind in kinds] + sorted(set(self.members))


def merged(*parts: Registry) -> Registry:
    """One registry with every part's selectors, members and semantic types."""
    return Registry(
        {kind: selector for part in parts for kind, selector in part.selectors.items()},
        tuple(member for part in parts for member in part.members),
        frozenset(kind for part in parts for kind in part.semantic),
    )


def fields_of(layout: Layout, values: Sequence[Value]) -> dict[str, int]:
    """The named integer values of a layout, by name."""
    return {
        segment.name: value
        for segment, value in zip(layout.segments, values, strict=True)
        if segment.name is not None and isinstance(value, int)
    }


def _width(layout: Layout, index: int, fields: Mapping[str, int], left: int) -> int:
    width = layout.segments[index].width
    if isinstance(width, int):
        return width
    if isinstance(width, str):
        return fields[width]
    later = layout.segments[index + 1 :]
    return left - sum(w for s in later if isinstance(w := s.width, int))


def read_layout(layout: Layout, data: bytes) -> tuple[tuple[Value, ...], bytes] | None:
    """The layout's values and the bytes past it, or None when the data is
    too short for it."""
    values: list[Value] = []
    fields: dict[str, int] = {}
    position = 0
    for index, segment in enumerate(layout.segments):
        width = _width(layout, index, fields, len(data) - position)
        if not 0 <= width <= len(data) - position:
            return None
        value = segment.read(data[position : position + width])
        if segment.name is not None and isinstance(value, int):
            fields[segment.name] = value
        values.append(value)
        position += width
    return tuple(values), data[position:]


def write_layout(layout: Layout, values: Sequence[Value], extra: bytes) -> bytes:
    """The data bytes of a layout's values, then ``extra``."""
    if len(values) != len(layout.segments):
        raise ActionError(f"{layout.key} needs {len(layout.segments)} values")
    written = (s.write(v) for s, v in zip(layout.segments, values, strict=True))
    return b"".join(written) + extra
