"""The graph's integrations section, from the integration table's rows.

A row gives one entry: its trigger, its kind's fields and the conditions that
fire it. Unless revealed, each field reads in its kind's masked form, and a
kind the graph does not name masks every column. A row with a field of the
wrong type gives an unsupported entry instead, which never quotes the row.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from ipaddress import IPv6Address
from typing import Any
from urllib.parse import urlsplit

from ._catalogue import is_kind
from ._graph_conditions import JsonObject
from ._graph_modules import Report
from ._mask import MASKED, masked_text

_TRIGGERS = {
    "zdarzenie": "event",
    "zbocze_narastajace": "flag_rising",
    "zbocze_opadajace": "flag_falling",
    "": "detached",
}
_MODES = {0: "name_contains", 1: "ident", 2: "exact_name"}
REPEATED_ID = "the id repeats an earlier row"
_DNS_NAME = re.compile(r"[A-Za-z0-9.-]+")
_OUTPUT_IDS = re.compile(r"[0-9]+(?:,[0-9]+)*")
_OBJECT_ID = re.compile(r"[0-9]+")


def _integer(value: object) -> bool:
    return is_kind(value, int)


def _number(value: object) -> bool:
    return is_kind(value, int) or (isinstance(value, float) and math.isfinite(value))


def _string(value: object) -> bool:
    return isinstance(value, str)


# Each field of a row, in the table's order, with its test and its type's name.
_COLUMNS: tuple[tuple[str, Callable[[object], bool], str], ...] = (
    ("id", _integer, "an integer"),
    ("nrFlagi", _integer, "an integer"),
    ("wymuszenie", _string, "a string"),
    ("akcja", _string, "a string"),
    ("ipAddr", _string, "a string"),
    ("wartosc", _number, "a number"),
    ("value1", _string, "a string"),
)


def masked_url(text: str) -> str:
    """A URL's masked form: its scheme, ``***@`` for any userinfo, its host,
    its port, and ``/***`` when anything follows the authority.

    Text the parser refuses reads as masked text. So does text that lacks a
    scheme or a host, holds a ``%`` in its authority or an ``@`` past it,
    holds a backslash, whitespace or a character that is not printable
    anywhere, or names a host that is neither a DNS name nor a bracketed IPv6
    literal.
    """
    try:
        parts = urlsplit(text)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return masked_text(text)
    netloc = parts.netloc
    hostinfo = netloc.rpartition("@")[2]
    # Another parser can end the authority at a backslash, or at an `@` past
    # it, and then read part of a password as the host. This parser deletes a
    # tab, a CR and an LF, which joins the text after one to the host. It also
    # lowercases the host, which can turn a character outside ASCII into a
    # letter of a DNS name. Every whitespace character but the space is not
    # printable.
    if (
        not parts.scheme
        or host is None
        or "%" in netloc
        or "@" in parts.path + parts.query + parts.fragment
        or "\\" in text
        or " " in text
        or not text.isprintable()
        or not hostinfo.isascii()
    ):
        return masked_text(text)
    if hostinfo.startswith("["):
        try:
            IPv6Address(host)
        except ValueError:
            return masked_text(text)
        host = f"[{host}]"
    elif not _DNS_NAME.fullmatch(host):
        return masked_text(text)
    userinfo = f"{MASKED}@" if "@" in netloc else ""
    written = f"{parts.scheme}://{userinfo}{host}"
    if port is not None:
        written += f":{port}"
    # An empty query or fragment shows only by its mark, which the authority
    # cannot hold.
    if parts.path or "?" in text or "#" in text:
        written += f"/{MASKED}"
    return written


def _kept(value: object, reveal: bool) -> object:
    return value


def _text(value: str, reveal: bool) -> str:
    return value if reveal else masked_text(value)


def _hidden(value: object, reveal: bool) -> object:
    return value if reveal else MASKED


def _url(value: str, reveal: bool) -> str:
    return value if reveal else masked_url(value)


def _outputs(value: str, reveal: bool) -> str:
    """A list of output ids is kept, and other text is masked."""
    return value if reveal or _OUTPUT_IDS.fullmatch(value) else masked_text(value)


def _object_id(value: str, reveal: bool) -> str:
    """An object id is kept, and other text is masked."""
    return value if reveal or _OBJECT_ID.fullmatch(value) else masked_text(value)


def _mode(value: Any, reveal: bool) -> object:
    """A scene selection mode's name, or its number when it has none."""
    return _MODES.get(value, value)


# A field's name, its column, and its written value from the column's value
# and the reveal setting.
type _Field = tuple[str, str, Callable[[Any, bool], object]]

_SPEAKER: _Field = ("speaker_ip", "ipAddr", _text)
_RADIO: _Field = ("radio", "ipAddr", _object_id)
_FAMILIES: tuple[tuple[tuple[str, ...], tuple[_Field, ...]], ...] = (
    (("url_execute",), (("url", "ipAddr", _url),)),
    (("bash_function",), (("command", "ipAddr", _text),)),
    (
        ("run_scene", "undo_scene", "off_scene"),
        (("selector", "ipAddr", _kept), ("mode", "wartosc", _mode)),
    ),
    (
        ("tedee_lock", "tedee_unlock", "tedee_pull"),
        (
            ("bridge_ip", "ipAddr", _text),
            ("device_id", "wartosc", _hidden),
            ("token", "value1", _text),
        ),
    ),
    (
        (
            "sonos_partymode",
            "sonos_stop",
            "sonos_play",
            "sonos_pause",
            "sonos_next",
            "sonos_previous",
            "sonos_nextRadio",
            "sonos_prevRadio",
            "sonos_prevRadio_no_stop",
            "sonos_nextRadio_no_stop",
        ),
        (_SPEAKER,),
    ),
    (
        ("sonos_setVolume", "sonos_volumeUp", "sonos_volumeDown"),
        (_SPEAKER, ("step", "wartosc", _kept)),
    ),
    (("sonos_playFavorite",), (_SPEAKER, ("favorite", "value1", _text))),
    (
        (
            "ipradio_prev",
            "ipradio_pause",
            "ipradio_mute",
            "ipradio_unmute",
            "ipradio_resume",
            "ipradio_next",
        ),
        (_RADIO,),
    ),
    (("ipradio_preset",), (_RADIO, ("preset", "wartosc", _kept))),
    (
        ("ipradio_volumeUp", "ipradio_volumeDown"),
        (_RADIO, ("step", "wartosc", _kept)),
    ),
    (("ipradio_volume",), (_RADIO, ("volume", "wartosc", _kept))),
    (
        ("tts",),
        (
            ("outputs", "ipAddr", _outputs),
            ("volume", "wartosc", _kept),
            ("text", "value1", _text),
        ),
    ),
    (
        ("push", "message", "call", "2way_sms"),
        (("payload", "value1", _text), ("legacy", "ipAddr", _text)),
    ),
)
_FIELDS = {kind: fields for kinds, fields in _FAMILIES for kind in kinds}
# Any other kind writes each column under its own name, masked.
_OTHER: tuple[_Field, ...] = (
    ("ipAddr", "ipAddr", _text),
    ("wartosc", "wartosc", _hidden),
    ("value1", "value1", _text),
)


@dataclass(frozen=True, slots=True)
class Integrations:
    """The integrations section, and the id of the first ``event`` row with
    each number."""

    entries: list[JsonObject]
    event_rows: Mapping[int, int]


def _refusal(row: Mapping[str, Any]) -> str | None:
    """Why a row cannot give an entry, or None when it can."""
    for column, fits, kind in _COLUMNS:
        if not fits(row.get(column)):
            return f"the {column} field is not {kind}"
    return None


def read_integrations(
    rows: Sequence[Mapping[str, Any]],
    fired: Mapping[int, Sequence[str]],
    report: Report,
    *,
    reveal: bool,
) -> Integrations:
    """The entries of the integration table's ``rows``, in reply order.

    ``fired`` holds the refs of the conditions that fire each event number,
    which an ``event`` row lists. Each refused row is reported, and the rest
    give entries. A row whose id an earlier entry has is refused, so each id
    names one entry.
    """
    entries: list[JsonObject] = []
    event_rows: dict[int, int] = {}
    ids: set[int] = set()
    for position, row in enumerate(rows):
        refusal = _refusal(row)
        if refusal is None and row["id"] in ids:
            refusal = REPEATED_ID
        if refusal is not None:
            report(None, None, None, f"integration row {position}: {refusal}")
            continue
        ids.add(row["id"])
        number = row["nrFlagi"]
        trigger = _TRIGGERS.get(row["wymuszenie"], "unknown")
        fired_by: list[str] = []
        if trigger == "event":
            event_rows.setdefault(number, row["id"])
            fired_by = list(fired.get(number, ()))
        kind = row["akcja"]
        fields = _FIELDS.get(kind, _OTHER)
        entries.append(
            {
                "id": row["id"],
                "kind": kind,
                "trigger": {"kind": trigger, "number": number},
                "fields": {
                    name: form(row[column], reveal) for name, column, form in fields
                },
                "fired_by": fired_by,
            }
        )
    return Integrations(entries, event_rows)
