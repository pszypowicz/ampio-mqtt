"""Checks on the values of a change file that every part of a rule shares."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from ._link_table import CompileError


def stored_number(
    value: float, path: str, low: int, high: int, per_unit: int = 1, offset: int = 0
) -> int:
    """The number that stores ``value``: ``value * per_unit + offset``.

    Raises :class:`CompileError`, which names the field ``path``, when that is
    not a whole number from ``low`` to ``high``.
    """
    steps = Decimal(str(value)) * per_unit
    if steps == steps.to_integral_value() and low <= int(steps) + offset <= high:
        return int(steps) + offset
    if per_unit == 1:
        allowed = f"a whole number from {low - offset} to {high - offset}"
    else:
        lowest, highest = (low - offset) / per_unit, (high - offset) / per_unit
        allowed = f"a number from {lowest} to {highest} in steps of {1 / per_unit}"
    raise CompileError(f"{path} {value} is not {allowed}")


def refuse_repeated(leaves: Sequence[str], path: str) -> None:
    """Raise :class:`CompileError` when ``leaves`` holds one leaf twice."""
    for index, leaf in enumerate(leaves):
        if leaf in leaves[:index]:
            raise CompileError(f"{path} names {leaf} twice")
