"""A decoded condition action, its views and its head bytes."""

from __future__ import annotations

from dataclasses import dataclass

from ._layout import ActionError, Context, Layout, Target, Value, View, fields_of

# The two forms of an action head: one byte (a destination on a multiple of
# 16 below 0xF0, plus the func nibble), or the escape byte and the
# destination's low byte for 256-511.
_ESCAPE = 0xF0


def action_head(destination: int, func: int) -> bytes:
    """The head bytes of a destination and a func nibble.

    Raises ActionError for a pair no head writes.
    """
    if not 0 <= func <= 15:
        raise ActionError(f"no action head writes the func {func}")
    if 0 <= destination < _ESCAPE and destination % 16 == 0:
        return bytes([destination | func])
    if 256 <= destination <= 511:
        return bytes([_ESCAPE | func, destination & 255])
    raise ActionError(f"no action head writes the destination {destination}")


@dataclass(frozen=True, slots=True)
class Action:
    """One record's action, decoded through a layout, or undecoded with the
    reason. An undecoded action keeps every data byte in ``extra``."""

    destination: int
    # The func nibble, or the whole func byte of a protocol-25 action.
    func: int
    # The action type the destination resolves to, or None when no action type
    # names the destination.
    dispatch_type: str | None
    # None when no action type names the destination, or when the holder has
    # no user mac.
    context: Context | None
    layout: Layout | None  # None when undecoded
    values: tuple[Value, ...] = ()  # one per layout segment
    extra: bytes = b""  # the data past the layout; all of it when undecoded
    reason: str | None = None  # why the action is undecoded
    function: str | None = None  # the function label
    sub_function: str | None = None  # the sub-function name

    @property
    def type(self) -> str | None:
        """The semantic action type, or the dispatch type when undecoded."""
        return self.dispatch_type if self.layout is None else self.layout.type

    @property
    def fields(self) -> dict[str, int]:
        """The named integer values, by name."""
        return {} if self.layout is None else fields_of(self.layout, self.values)

    def id_of(self, source: int | str) -> int:
        """The id that a layout's id source gives: the constant, or the value
        of the field it names."""
        return self.fields[source] if isinstance(source, str) else source

    @property
    def function_id(self) -> int | None:
        """The semantic function id, or None when undecoded."""
        return None if self.layout is None else self.id_of(self.layout.function)

    @property
    def sub_function_id(self) -> int | None:
        """The sub-function id, or None."""
        if self.layout is None or self.layout.sub_function is None:
            return None
        return self.id_of(self.layout.sub_function)

    def _views(self) -> tuple[View, ...]:
        if self.layout is None or self.context is None:
            return ()
        fields = self.fields
        pairs = zip(self.layout.segments, self.values, strict=True)
        return tuple(s.view(v, self.context, fields) for s, v in pairs)

    @property
    def targets(self) -> tuple[Target, ...]:
        """Every target, in segment order."""
        return tuple(t for view in self._views() for t in view.targets)

    @property
    def params(self) -> dict[str, int | float]:
        """The scalar parameters, by name."""
        return {k: v for view in self._views() for k, v in view.params.items()}

    @property
    def arrays(self) -> dict[str, bytes]:
        """The array parameters, by name."""
        return {k: v for view in self._views() for k, v in view.arrays.items()}

    @property
    def opaque(self) -> frozenset[str]:
        """The names of the params and arrays that carry user payload, plus
        ``data`` for an undecoded action's bytes."""
        if self.layout is None:
            return frozenset({"data"})
        return frozenset(name for view in self._views() for name in view.opaque)

    @property
    def secret(self) -> bool:
        """True when the function id and its names are a PIN digit."""
        return self.layout is not None and self.layout.secret

    @property
    def event(self) -> int | None:
        """The event number of an event action, else None."""
        if self.layout is None or self.layout.type != "event":
            return None
        return self.fields["event"]

    @property
    def unverified(self) -> bool:
        """True unless the reference install has a record of this layout."""
        return self.layout is None or not self.layout.proven
