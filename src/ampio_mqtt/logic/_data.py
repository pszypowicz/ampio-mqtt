"""Condition descriptions and group names from Designer's data table."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_GROUP = re.compile(r"conditionGroup_([1-9][0-9]*)")


@dataclass(frozen=True, slots=True)
class DescriptionRow:
    """One condition description row, at its index in the data reply."""

    position: int
    id: int
    key: str
    created: int | None
    description: str | None


@dataclass(frozen=True, slots=True)
class DataTable:
    """The data reply read for the logic graph.

    ``descriptions`` holds the later row of each key, ``shadowed`` the earlier
    ones in reply order. ``groups`` maps a group id to its name. ``refused``
    holds a row's position and a reason that never quotes the row.
    """

    descriptions: Mapping[str, DescriptionRow]
    shadowed: tuple[DescriptionRow, ...]
    groups: Mapping[int, str | None]
    refused: tuple[tuple[int, str], ...]


def iso_created(ms: int) -> str:
    """Write epoch milliseconds as ``YYYY-MM-DDTHH:MM:SS.mmmZ`` in UTC.

    Raises :class:`OverflowError` for a time ISO 8601 cannot write.
    """
    moment = _EPOCH + timedelta(milliseconds=ms)
    return (
        f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T"
        f"{moment.hour:02d}:{moment.minute:02d}:{moment.second:02d}"
        f".{moment.microsecond // 1000:03d}Z"
    )


def _is_description_key(key: str) -> bool:
    # A `_tmp` row starts like its base key and keeps its own key, so it is a
    # description row that never matches a record.
    return key.startswith("0|")


def _holds_lone_surrogate(body: object) -> bool:
    """Whether UTF-8 cannot write ``body``'s JSON text, because a JSON escape
    gave a lone surrogate."""
    try:
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return True
    return False


def _read_value(value: object) -> tuple[int | None, str | None, str | None]:
    """Return ``(created, description, refusal)`` for a row's value."""
    if value is None:
        return None, None, None
    if not isinstance(value, str):
        return None, None, "the value is not a string"
    try:
        text = base64.b64decode(value, validate=True).decode("utf-8")
    except ValueError:
        return None, None, "the value is not base64 of UTF-8 text"
    try:
        body: Any = json.loads(text)
    except ValueError:
        return None, None, "the value is not a JSON object"
    if not isinstance(body, dict):
        return None, None, "the value is not a JSON object"
    if _holds_lone_surrogate(body):
        return None, None, "the value holds a lone surrogate"
    created = body.get("created")
    if "created" in body:
        if not isinstance(created, int) or isinstance(created, bool):
            return None, None, "created is not an integer"
        try:
            iso_created(created)
        except OverflowError:
            return None, None, "created is out of range"
    description = body.get("description")
    if "description" in body and not isinstance(description, str):
        return None, None, "the description is not a string"
    return created, description or None, None


def read_data(reply: Mapping[str, Any]) -> DataTable:
    """Read the data reply's rows into a :class:`DataTable`.

    A row that breaks the schema, or whose value cannot be read, is refused
    alone. A row that is not condition data is skipped unread.
    """
    descriptions: dict[str, DescriptionRow] = {}
    shadowed: list[DescriptionRow] = []
    groups: dict[int, str | None] = {}
    refused: list[tuple[int, str]] = []
    for position, row in enumerate(reply["List"]):
        if not isinstance(row, dict):
            refused.append((position, "not an object"))
            continue
        row_id = row.get("id")
        if not isinstance(row_id, int) or isinstance(row_id, bool):
            refused.append((position, "the id is not an integer"))
            continue
        key = row.get("key")
        if not isinstance(key, str):
            refused.append((position, "the key is not a string"))
            continue
        group = _GROUP.fullmatch(key)
        if group is None and not _is_description_key(key):
            continue
        created, description, refusal = _read_value(row.get("value"))
        if refusal is not None:
            refused.append((position, refusal))
        elif group is not None:
            groups[int(group[1])] = description
        else:
            found = DescriptionRow(position, row_id, key, created, description)
            if key in descriptions:
                shadowed.append(descriptions[key])
            descriptions[key] = found
    return DataTable(descriptions, tuple(shadowed), groups, tuple(refused))
