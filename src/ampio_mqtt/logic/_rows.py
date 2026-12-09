"""The type tests of a table row's columns, and the rows a table admits.

The integration and scene sections read their rows through these. A refused
row gives an unsupported entry that names its table and position, never its
content.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from ._catalogue import is_kind
from ._graph_modules import Report

REPEATED_ID = "the id repeats an earlier row"

# A column's name, its test, and the name of what passes the test.
type Column = tuple[str, Callable[[object], bool], str]


def integer(value: object) -> bool:
    """Whether ``value`` is an int, where a bool is not one."""
    return is_kind(value, int)


def string(value: object) -> bool:
    return isinstance(value, str)


def finite_number(value: object) -> bool:
    """Whether ``value`` is an int or a finite float, where a bool is not one."""
    return is_kind(value, int) or (isinstance(value, float) and math.isfinite(value))


def column_refusal(row: Mapping[str, Any], columns: Sequence[Column]) -> str | None:
    """Why the first of ``columns`` that fails its test refuses ``row``, or None
    when every column passes. An absent column reads as null."""
    for column, fits, kind in columns:
        if not fits(row.get(column)):
            return f"the {column} field is not {kind}"
    return None


def admitted(
    rows: Sequence[Mapping[str, Any]],
    refusal: Callable[[Mapping[str, Any]], str | None],
    report: Report,
    table: str,
) -> Iterator[Mapping[str, Any]]:
    """Each row that ``refusal`` passes and whose id no earlier admitted row
    has, in order. Each other row is reported as ``<table> row <position>``
    with its reason."""
    ids: set[int] = set()
    for position, row in enumerate(rows):
        reason = refusal(row)
        if reason is None and row["id"] in ids:
            reason = REPEATED_ID
        if reason is not None:
            report(None, None, None, f"{table} row {position}: {reason}")
            continue
        ids.add(row["id"])
        yield row
