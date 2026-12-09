"""The graph's integrations section, over invented rows."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from ampio_mqtt.logic._graph_integrations import (
    Integrations,
    masked_url,
    read_integrations,
)

ABSENT = object()  # a column that the row leaves out


def same_form(found: object, expected: object) -> None:
    """``found`` is ``expected`` key for key, in order and type, as JSON text."""
    assert json.dumps(found, allow_nan=False) == json.dumps(expected, allow_nan=False)
    assert repr(found) == repr(expected)


def row(
    kind: str,
    ip: object = "",
    value: object = 0,
    text: object = "",
    *,
    row_id: object = 2,
    number: object = 60002,
    trigger: object = "zdarzenie",
) -> dict[str, object]:
    """An integration row. A column given as ABSENT is left out."""
    found = {
        "id": row_id,
        "nrFlagi": number,
        "wymuszenie": trigger,
        "akcja": kind,
        "ipAddr": ip,
        "wartosc": value,
        "value1": text,
    }
    return {key: item for key, item in found.items() if item is not ABSENT}


def read(
    *rows: Mapping[str, Any],
    fired: Mapping[int, Sequence[str]] | None = None,
    reveal: bool = False,
) -> tuple[Integrations, list[str]]:
    """The section of ``rows``, and the reasons it reports."""
    reasons: list[str] = []

    def report(
        module: str | None, ordinal: int | None, offset: int | None, reason: str
    ) -> None:
        assert (module, ordinal, offset) == (None, None, None)
        reasons.append(reason)

    found = read_integrations(rows, fired or {}, report, reveal=reveal)
    return found, reasons


def fields_of(found: Mapping[str, Any], *, reveal: bool = False) -> Any:
    """The fields of the one entry ``found`` gives."""
    section, reasons = read(found, reveal=reveal)
    assert reasons == []
    (entry,) = section.entries
    return entry["fields"]


# --- the fields of each kind --------------------------------------------------

# The kinds Designer's kind picker offers, in its order.
PICKER_KINDS = (
    "call",
    "push",
    "message",
    "tts",
    "url_execute",
    "bash_function",
    "2way_sms",
    "run_scene",
    "undo_scene",
    "off_scene",
    "tedee_lock",
    "tedee_unlock",
    "tedee_pull",
    "ipradio_volumeDown",
    "ipradio_volumeUp",
    "ipradio_prev",
    "ipradio_pause",
    "ipradio_mute",
    "ipradio_unmute",
    "ipradio_resume",
    "ipradio_next",
    "ipradio_preset",
    "ipradio_volume",
    "sonos_setVolume",
    "sonos_partymode",
    "sonos_stop",
    "sonos_play",
    "sonos_pause",
    "sonos_next",
    "sonos_previous",
    "sonos_volumeUp",
    "sonos_volumeDown",
    "sonos_nextRadio",
    "sonos_prevRadio",
    "sonos_prevRadio_no_stop",
    "sonos_nextRadio_no_stop",
    "sonos_playFavorite",
)

SPEAKER = "10.0.0.8"
# Each family: its kinds, its row's ipAddr, wartosc and value1, and its fields
# masked and revealed. Every row fills every column, so a column the kind does
# not use shows by its absence.
FAMILIES: list[
    tuple[tuple[str, ...], tuple[object, object, object], object, object]
] = [
    (
        ("url_execute",),
        ("http://cam.example.com/snap?u=a", 9, "spare"),
        {"url": "http://cam.example.com/***"},
        {"url": "http://cam.example.com/snap?u=a"},
    ),
    (
        ("bash_function",),
        ("/opt/gate open", 9, "spare"),
        {"command": "*** (14 chars)"},
        {"command": "/opt/gate open"},
    ),
    (
        ("run_scene", "undo_scene", "off_scene"),
        ("Evening", 1, "spare"),
        {"selector": "Evening", "mode": "ident"},
        {"selector": "Evening", "mode": "ident"},
    ),
    (
        ("tedee_lock", "tedee_unlock", "tedee_pull"),
        ("10.0.0.7", 4411, "tok-1234-secret"),
        {"bridge_ip": "*** (8 chars)", "device_id": "***", "token": "*** (15 chars)"},
        {"bridge_ip": "10.0.0.7", "device_id": 4411, "token": "tok-1234-secret"},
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
        (SPEAKER, 9, "Old favorite"),
        {"speaker_ip": "*** (8 chars)"},
        {"speaker_ip": SPEAKER},
    ),
    (
        ("sonos_setVolume", "sonos_volumeUp", "sonos_volumeDown"),
        (SPEAKER, 5, "spare"),
        {"speaker_ip": "*** (8 chars)", "step": 5},
        {"speaker_ip": SPEAKER, "step": 5},
    ),
    (
        ("sonos_playFavorite",),
        (SPEAKER, 9, "Morning Jazz"),
        {"speaker_ip": "*** (8 chars)", "favorite": "*** (12 chars)"},
        {"speaker_ip": SPEAKER, "favorite": "Morning Jazz"},
    ),
    (
        (
            "ipradio_prev",
            "ipradio_pause",
            "ipradio_mute",
            "ipradio_unmute",
            "ipradio_resume",
            "ipradio_next",
        ),
        ("73", 9, "spare"),
        {"radio": "73"},
        {"radio": "73"},
    ),
    (
        ("ipradio_preset",),
        ("73", 3, "spare"),
        {"radio": "73", "preset": 3},
        {"radio": "73", "preset": 3},
    ),
    (
        ("ipradio_volumeUp", "ipradio_volumeDown"),
        ("73", 10, "spare"),
        {"radio": "73", "step": 10},
        {"radio": "73", "step": 10},
    ),
    (
        ("ipradio_volume",),
        ("73", 40, "spare"),
        {"radio": "73", "volume": 40},
        {"radio": "73", "volume": 40},
    ),
    (
        ("tts",),
        ("12,15", 60, "Door open"),
        {"outputs": "12,15", "volume": 60, "text": "*** (9 chars)"},
        {"outputs": "12,15", "volume": 60, "text": "Door open"},
    ),
    (
        ("push", "message", "call", "2way_sms"),
        ("ann;bob,Hi&There", 9, '{"body":"Hi"}'),
        {"payload": "*** (13 chars)", "legacy": "*** (16 chars)"},
        {"payload": '{"body":"Hi"}', "legacy": "ann;bob,Hi&There"},
    ),
    (
        ("ipradio_input", "garage_open", ""),
        ("73", 7, "spare"),
        {"ipAddr": "*** (2 chars)", "wartosc": "***", "value1": "*** (5 chars)"},
        {"ipAddr": "73", "wartosc": 7, "value1": "spare"},
    ),
]
KIND_CASES = [
    (kind, columns, masked, revealed)
    for kinds, columns, masked, revealed in FAMILIES
    for kind in kinds
]


def test_the_cases_cover_every_kind_the_picker_offers() -> None:
    kinds = [kind for kind, *_ in KIND_CASES]
    assert len(kinds) == len(set(kinds))
    assert set(PICKER_KINDS) <= set(kinds)
    assert len(PICKER_KINDS) == 37


@pytest.mark.parametrize(("kind", "columns", "masked", "revealed"), KIND_CASES)
def test_each_kind_writes_its_fields_masked_and_revealed(
    kind: str,
    columns: tuple[object, object, object],
    masked: object,
    revealed: object,
) -> None:
    found = row(kind, *columns)
    same_form(fields_of(found), masked)
    same_form(fields_of(found, reveal=True), revealed)


@pytest.mark.parametrize(
    ("value", "mode"),
    [
        (0, "name_contains"),
        (1, "ident"),
        (2, "exact_name"),
        (3, 3),
        (-1, -1),
        (1.5, 1.5),
    ],
)
def test_a_scene_mode_reads_its_name_or_its_number(value: object, mode: object) -> None:
    for reveal in (False, True):
        same_form(
            fields_of(row("run_scene", "Evening", value), reveal=reveal),
            {"selector": "Evening", "mode": mode},
        )


def test_a_fractional_number_is_kept_or_masked_by_its_field() -> None:
    same_form(
        fields_of(row("sonos_volumeUp", SPEAKER, 2.5)),
        {"speaker_ip": "*** (8 chars)", "step": 2.5},
    )
    same_form(
        fields_of(row("garage_open", "", 2.5)),
        {"ipAddr": "*** (0 chars)", "wartosc": "***", "value1": "*** (0 chars)"},
    )


@pytest.mark.parametrize(
    ("outputs", "masked"),
    [
        ("7", "7"),
        ("12,15,3", "12,15,3"),
        ("", "*** (0 chars)"),
        ("12, 15", "*** (6 chars)"),
        ("12,,15", "*** (6 chars)"),
        ("12,15,", "*** (6 chars)"),
        (",12", "*** (3 chars)"),
        ("kitchen", "*** (7 chars)"),
        ("12\n", "*** (3 chars)"),
        ("\u0661\u0662", "*** (2 chars)"),
    ],
)
def test_tts_outputs_are_kept_only_as_a_list_of_ids(outputs: str, masked: str) -> None:
    found = row("tts", outputs, 60, "Door open")
    assert fields_of(found)["outputs"] == masked
    assert fields_of(found, reveal=True)["outputs"] == outputs


@pytest.mark.parametrize(
    ("radio", "masked"),
    [
        ("73", "73"),
        ("0073", "0073"),
        ("", "*** (0 chars)"),
        ("73,74", "*** (5 chars)"),
        ("-73", "*** (3 chars)"),
        (" 73", "*** (3 chars)"),
        ("73\n", "*** (3 chars)"),
        ("Kitchen", "*** (7 chars)"),
        ("\u0661\u0662", "*** (2 chars)"),
    ],
)
@pytest.mark.parametrize(
    "kind", ["ipradio_next", "ipradio_preset", "ipradio_volumeUp", "ipradio_volume"]
)
def test_a_radio_is_kept_only_as_an_object_id(
    kind: str, radio: str, masked: str
) -> None:
    found = row(kind, radio, 3, "spare")
    assert fields_of(found)["radio"] == masked
    assert fields_of(found, reveal=True)["radio"] == radio


# --- the URL rule -------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        ("http://user:pw@cam.example.com/snap", "http://***@cam.example.com/***"),
        ("http://@cam.example.com", "http://***@cam.example.com"),
        ("http://cam.example.com:8080", "http://cam.example.com:8080"),
        ("http://cam.example.com:0080/x", "http://cam.example.com:80/***"),
        ("http://cam.example.com:/x", "http://cam.example.com/***"),
        ("https://cam.example.com/a/b", "https://cam.example.com/***"),
        ("http://cam.example.com/", "http://cam.example.com/***"),
        ("http://cam.example.com?token=abc", "http://cam.example.com/***"),
        ("http://cam.example.com#part", "http://cam.example.com/***"),
        ("http://cam.example.com?", "http://cam.example.com/***"),
        ("http://cam.example.com#", "http://cam.example.com/***"),
        ("http://cam.example.com", "http://cam.example.com"),
        ("HTTP://Cam.Example.COM/x", "http://cam.example.com/***"),
        ("http://192.168.1.20/cgi", "http://192.168.1.20/***"),
        ("http://[fe80::1]:8080/x", "http://[fe80::1]:8080/***"),
        ("http://[FE80::A]", "http://[fe80::a]"),
        ("http://u:p@[::1]/", "http://***@[::1]/***"),
        ("http://us\u00e9r@cam.example.com/", "http://***@cam.example.com/***"),
        (
            "http://user:pw@cam.example.com:8080/a?b=c#d",
            "http://***@cam.example.com:8080/***",
        ),
        ("http://u@v@cam.example.com/", "http://***@cam.example.com/***"),
        ("ftp+ssh://cam.example.com/x", "ftp+ssh://cam.example.com/***"),
    ],
)
def test_a_url_keeps_its_scheme_host_and_port(url: str, masked: str) -> None:
    assert masked_url(url) == masked


@pytest.mark.parametrize(
    ("url", "masked"),
    [
        ("http://us%40er:pw@cam.example.com/", "*** (34 chars)"),
        ("http://cam%2Eexample.com/", "*** (25 chars)"),
        ("http://cam.example.com:http/", "*** (28 chars)"),
        ("http://cam.example.com:70000/", "*** (29 chars)"),
        ("http://cam.example.com:80:90/", "*** (29 chars)"),
        ("http://[fe80::zz]/", "*** (18 chars)"),
        ("http://[fe80::1/", "*** (16 chars)"),
        ("http://[10.0.0.1]/", "*** (18 chars)"),
        ("http://[v1.cam]/", "*** (16 chars)"),
        ("http://[fe80::1%25en0]/", "*** (23 chars)"),
        ("http://admin:1234/x@cam/", "*** (24 chars)"),
        ("http://cam.example.com/a?to=x@y", "*** (31 chars)"),
        ("http://cam.example.com/#x@y", "*** (27 chars)"),
        ("http://cam.example.com\\@evil.example/", "*** (37 chars)"),
        ("http://cam.example.com/a\\b", "*** (26 chars)"),
        ("user:pw@cam.example.com/x", "*** (25 chars)"),
        ("//user:pw@cam.example.com/x", "*** (27 chars)"),
        ("cam.example.com/x", "*** (17 chars)"),
        ("open the gate", "*** (13 chars)"),
        ("", "*** (0 chars)"),
        ("ht tp://cam.example.com/", "*** (24 chars)"),
        ("1http://cam.example.com/", "*** (24 chars)"),
        ("mailto:someone@example.com", "*** (26 chars)"),
        ("http:///x", "*** (9 chars)"),
        ("http://:80/", "*** (11 chars)"),
        ("http://cam_1.example.com/", "*** (25 chars)"),
        ("http://kamera\u0142.example.com/", "*** (27 chars)"),
        # A Kelvin sign, which lowercases to an ASCII k.
        ("http://\u212aam.example.com/", "*** (23 chars)"),
    ],
)
def test_a_url_the_rule_cannot_read_is_masked_whole(url: str, masked: str) -> None:
    assert masked_url(url) == masked
    same_form(fields_of(row("url_execute", url)), {"url": masked})
    same_form(fields_of(row("url_execute", url), reveal=True), {"url": url})


@pytest.mark.parametrize(
    ("url", "character"),
    [
        ("http://h\tunter2.example/x", "\t"),
        ("http://cam.example.com\r\nsecret.example/x", "\r\n"),
        ("http://pw\nsecret.example/x", "\n"),
        ("http://cam.example.com/ secret", " "),
        ("http://cam.example.com/\x00secret", "\x00"),
        ("http://cam.example.com/x?\x7fsecret", "\x7f"),
        ("http://cam.example.com/\u00a0secret", "\u00a0"),
        ("ht\ttp://secret.example/x", "\t"),
        ("http://cam\x1bsecret.example/x", "\x1b"),
        ("http://cam.example.com:80\n80/secret", "\n"),
        ("http://cam.example.com/a\rsecret", "\r"),
    ],
    ids=[
        "tab",
        "crlf",
        "lf",
        "space",
        "nul",
        "del",
        "no-break-space",
        "in-the-scheme",
        "in-the-host",
        "in-the-port",
        "in-the-path",
    ],
)
def test_a_url_with_whitespace_or_a_control_character_is_masked_whole(
    url: str, character: str
) -> None:
    masked = masked_url(url)
    assert masked == f"*** ({len(url)} chars)"
    assert url.partition(character)[2] not in masked
    same_form(fields_of(row("url_execute", url)), {"url": masked})
    same_form(fields_of(row("url_execute", url), reveal=True), {"url": url})


# --- triggers and the conditions that fire a row ------------------------------


@pytest.mark.parametrize(
    ("trigger", "kind"),
    [
        ("zdarzenie", "event"),
        ("zbocze_narastajace", "flag_rising"),
        ("zbocze_opadajace", "flag_falling"),
        ("", "detached"),
        ("Zdarzenie", "unknown"),
        ("manual", "unknown"),
    ],
)
def test_each_trigger_kind_and_who_fires_it(trigger: str, kind: str) -> None:
    fired = {60002: ["0xD00D#4", "0xC0DE#1"], 7: ["0xD00D#2"]}
    section, _ = read(row("bash_function", "ls", trigger=trigger), fired=fired)
    (entry,) = section.entries
    same_form(entry["trigger"], {"kind": kind, "number": 60002})
    if kind == "event":
        assert entry["fired_by"] == ["0xD00D#4", "0xC0DE#1"]
        assert section.event_rows == {60002: 2}
    else:
        assert entry["fired_by"] == []
        assert section.event_rows == {}


def test_an_entry_is_the_row_in_order_and_a_detached_row_is_masked() -> None:
    section, _ = read(
        row("url_execute", "http://u:p@cam.example.com/x", row_id=3, trigger="")
    )
    same_form(
        section.entries,
        [
            {
                "id": 3,
                "kind": "url_execute",
                "trigger": {"kind": "detached", "number": 60002},
                "fields": {"url": "http://***@cam.example.com/***"},
                "fired_by": [],
            }
        ],
    )


def test_an_event_row_no_condition_fires_lists_none() -> None:
    section, _ = read(row("bash_function", "ls", number=61000), fired={7: ["a#0"]})
    assert section.entries[0]["fired_by"] == []
    assert section.event_rows == {61000: 2}


def test_the_first_event_row_of_each_number_is_its_link() -> None:
    section, _ = read(
        row("bash_function", "ls", row_id=1, trigger="zbocze_narastajace"),
        row("bash_function", "ls", row_id=4),
        row("bash_function", "ls", row_id=3),
        row("bash_function", "ls", row_id=5, number=300),
        row("bash_function", "ls", row_id=6, trigger=""),
    )
    assert [entry["id"] for entry in section.entries] == [1, 4, 3, 5, 6]
    assert section.event_rows == {60002: 4, 300: 5}


# --- rows with a field of the wrong type --------------------------------------


@pytest.mark.parametrize(
    ("columns", "reason"),
    [
        ({"row_id": "2"}, "the id field is not an integer"),
        ({"row_id": True}, "the id field is not an integer"),
        ({"row_id": 2.0}, "the id field is not an integer"),
        ({"row_id": ABSENT}, "the id field is not an integer"),
        ({"number": None}, "the nrFlagi field is not an integer"),
        ({"number": "60002"}, "the nrFlagi field is not an integer"),
        ({"trigger": 0}, "the wymuszenie field is not a string"),
        ({"trigger": ABSENT}, "the wymuszenie field is not a string"),
        ({"kind": None}, "the akcja field is not a string"),
        ({"ip": 73}, "the ipAddr field is not a string"),
        ({"value": "5"}, "the wartosc field is not a number"),
        ({"value": False}, "the wartosc field is not a number"),
        ({"value": None}, "the wartosc field is not a number"),
        ({"value": float("nan")}, "the wartosc field is not a number"),
        ({"value": float("inf")}, "the wartosc field is not a number"),
        ({"text": None}, "the value1 field is not a string"),
        ({"text": ABSENT}, "the value1 field is not a string"),
        ({"trigger": 0, "row_id": None}, "the id field is not an integer"),
        ({"text": 5, "ip": 5}, "the ipAddr field is not a string"),
    ],
)
def test_a_bad_row_is_reported_and_the_rest_decode(
    columns: dict[str, object], reason: str
) -> None:
    fields: dict[str, Any] = {"kind": "url_execute", "ip": "http://cam.example.com/"}
    fields.update(columns)
    kind = fields.pop("kind")
    bad = row(kind, **fields)
    section, reasons = read(
        row("bash_function", "ls", row_id=1),
        bad,
        row("bash_function", "ls", row_id=3),
    )
    assert [entry["id"] for entry in section.entries] == [1, 3]
    assert reasons == [f"integration row 1: {reason}"]


def test_a_bad_row_is_never_quoted() -> None:
    secret = "http://admin:hunter2@cam.example.com/open"
    bad = row("url_execute", secret, "7", "hunter2", row_id=9, number=60009)
    section, reasons = read(bad, reveal=True)
    assert section.entries == []
    assert section.event_rows == {}
    assert reasons == ["integration row 0: the wartosc field is not a number"]
    assert all(part not in reasons[0] for part in ("hunter2", "admin", "60009"))


# --- repeated ids -------------------------------------------------------------


def test_a_repeated_id_is_reported_and_the_first_row_wins() -> None:
    section, reasons = read(
        row("bash_function", "ls", row_id=2),
        row("bash_function", "ls", row_id=4, trigger="zbocze_narastajace"),
        row("url_execute", "http://cam.example.com/", row_id=2, number=300),
        row("bash_function", "ls", row_id=4),
    )
    assert [entry["id"] for entry in section.entries] == [2, 4]
    assert [entry["kind"] for entry in section.entries] == [
        "bash_function",
        "bash_function",
    ]
    assert section.entries[1]["trigger"]["kind"] == "flag_rising"
    assert section.event_rows == {60002: 2}
    assert reasons == [
        "integration row 2: the id repeats an earlier row",
        "integration row 3: the id repeats an earlier row",
    ]


def test_a_refused_row_holds_no_id() -> None:
    section, reasons = read(
        row("bash_function", "ls", "x", row_id=2),
        row("url_execute", "http://cam.example.com/", row_id=2),
    )
    assert [entry["kind"] for entry in section.entries] == ["url_execute"]
    assert section.event_rows == {60002: 2}
    assert reasons == ["integration row 0: the wartosc field is not a number"]
