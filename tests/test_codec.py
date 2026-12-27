"""The condition codec: the container, the link table, the condition record,
the builder and the description key."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ampio_mqtt.logic import load_snapshot
from ampio_mqtt.logic._codec import (
    BROADCAST_FUNCTION_NAMES,
    MIDDLE_FUNCTION_NAMES,
    MIDDLE_TAIL,
    OPERATOR_NAMES,
    CodecError,
    ConditionRecord,
    Container,
    Int32Value,
    LinkEntry,
    LinkTable,
    Stop,
    Term,
    TermSpec,
    TypeValue,
    build_record,
    decode_record,
    description_key,
    encode_record,
    join_container,
    link_table_from_entries,
    split_container,
    without_terminator,
)


def h(text: str) -> bytes:
    """Bytes from hex with spaces."""
    return bytes.fromhex(text.replace(" ", ""))


V1 = h("0f 0c 00 00 00 12 34 04 00 82 01 01 00 01 02")
TABLE = h("ef cd ab 00 0f 32 02 01 00 80 0c 03")


@pytest.mark.parametrize(
    ("tail", "stop", "remainder"),
    [
        (b"", Stop.END, b""),
        (h("ff"), Stop.TERMINATOR, h("ff")),
        (h("00"), Stop.TERMINATOR, h("00")),
        (h("ff 00 00"), Stop.TERMINATOR, h("ff 00 00")),
        (h("05"), Stop.BOUNDARY, h("05")),
        (h("05 00 00 00 00"), Stop.BOUNDARY, h("05 00 00 00 00")),
        (h("05 06 00 00 00"), Stop.BOUNDARY, h("05 06 00 00 00")),
        (h("20 05 00"), Stop.BOUNDARY, h("20 05 00")),
    ],
)
def test_the_container_splits_and_joins(
    tail: bytes, stop: Stop, remainder: bytes
) -> None:
    blob = V1 + tail
    container = split_container(blob)
    assert container == Container(
        records=(V1,), remainder=remainder, stop=stop, stop_offset=len(V1)
    )
    assert join_container(container) == blob


@pytest.mark.parametrize(
    ("tail", "kept"),
    [
        (b"", b""),
        (h("ff"), b""),
        (h("00"), b""),
        (h("ff 01"), h("ff 01")),
        (h("ff ff"), h("ff ff")),
        (h("05"), h("05")),
    ],
)
def test_only_a_terminator_at_the_end_is_taken_off(tail: bytes, kept: bytes) -> None:
    for records in (b"", V1):
        assert without_terminator(records + tail) == records + kept


def test_an_empty_blob_has_no_records() -> None:
    assert split_container(b"") == Container((), b"", Stop.END, 0)


def test_two_records_split_in_order() -> None:
    second = h("0a 09 00 41 10 00 82 ff 05 00")
    container = split_container(V1 + second)
    assert container.records == (V1, second)
    assert container.stop is Stop.END


def test_an_action_offset_equal_to_the_length_passes_the_container() -> None:
    record = h("09 09 00 41 10 00 82 ff 05")
    assert split_container(record).records == (record,)


def test_a_one_byte_record_reads_its_offset_from_the_next_byte() -> None:
    container = split_container(h("01 01"))
    assert container.records == (h("01"),)
    assert container.remainder == h("01")
    assert container.stop is Stop.BOUNDARY


def test_the_link_table_splits_into_entries() -> None:
    entries = LinkTable(TABLE).entries
    assert entries is not None
    first, second = entries
    assert (first.address, first.broadcast_type, first.byte_number, first.bit) == (
        0xABCDEF,
        15,
        2,
        3,
    )
    assert not first.negated
    assert (second.address, second.broadcast_type, second.byte_number, second.bit) == (
        0x102,
        12,
        3,
        0,
    )
    assert second.negated
    assert link_table_from_entries(entries).raw == TABLE


def test_the_address_masks_bits_five_and_six_of_byte_three() -> None:
    entries = LinkTable(h("ef cd ab 60 0f 32")).entries
    assert entries is not None
    (entry,) = entries
    assert entry.address == 0xABCDEF
    assert entry.raw == h("ef cd ab 60 0f 32")


def test_a_table_of_another_length_keeps_its_bytes_and_has_no_entries() -> None:
    malformed = LinkTable(TABLE[:7])
    assert (malformed.raw, malformed.well_formed, malformed.entries) == (
        TABLE[:7],
        False,
        None,
    )
    assert LinkTable(h("01")) != LinkTable(h("02"))
    assert LinkTable(b"").entries == ()


def test_a_link_entry_is_six_bytes() -> None:
    with pytest.raises(CodecError):
        LinkEntry(h("01 02 03"))


VECTORS = {
    "V1": h("0f 0c 00 00 00 12 34 04 00 82 01 01 00 01 02"),
    "V2": h("13 0f 16 c0 10 05 04 02 82 ff ff 2c 01 00 19 f0 01 03 00"),
    "V3": h(
        "1c 1a 87 00 ab cd ef 0f 07 00 12 00 01 01 23 ff 0a 85 04 04 00 00 00 70 17 00 90 2a"
    ),
    "V4": h("18 15 28 02 00 00 01 02 20 21 22 04 94 ff ff fb ff 00 00 0a 03 51 00 ff"),
    "V5": h("11 0f 90 00 00 01 02 20 02 c2 00 00 00 00 02 70 01"),
    "V6": h("12 0f 00 00 00 01 02 13 06 03 01 00 02 9c ff 00 05 01"),
    "V7": h("12 10 30 00 00 01 02 14 07 00 05 a0 86 01 00 00 00 05"),
    "E1": h("0f 0c 01 00 00 12 34 04 00 82 01 01 00 01 02"),
    "E2": h("0a 09 00 41 10 00 82 ff 05 00"),
    "E3": h("0f 0c 00 20 00 12 34 04 00 82 01 01 00 01 02"),
    "E4": h("0f 0e 05 00 00 12 34 04 31 00 00 82 01 01 00"),
    "E5": h("0f 0c 00 00 00 12 34 04 00 02 01 01 00 01 02"),
    "E6": h("10 0d 00 00 00 12 34 04 00 82 01 01 00 00 01 02"),
    "E7": h("11 0e 00 00 00 01 02 13 06 03 01 00 02 9c 00 05 01"),
    "E8": h("0f 0d 90 00 00 01 02 20 00 82 00 00 07 70 01"),
    "E9": h("11 10 70 00 00 01 02 20 00 82 00 00 00 00 01 02 00"),
    "E10": h("0f 0c c0 00 00 12 34 04 00 82 01 01 00 01 02"),
    "E11": h("10 0f 08 03 00 00 12 34 04 05 06 00 82 01 01 00"),
}


@pytest.mark.parametrize("name", sorted(VECTORS))
def test_every_vector_round_trips(name: str) -> None:
    raw = VECTORS[name]
    assert encode_record(decode_record(raw)) == raw


def test_a_mac_trigger_record_reads_its_fields() -> None:
    record = decode_record(VECTORS["V1"])
    assert record.address == 0x1234
    assert not record.is_event and not record.disabled
    assert record.broadcast_type == 4
    assert record.function == 0
    assert record.terms == (
        Term(operator=0, byte_number=2, last=True, mask=1, value=1),
    )
    assert record.middle_function == 0 and record.tail == b""
    assert (record.destination, record.action_function, record.action_data) == (
        0,
        0,
        h("01 02"),
    )
    assert record.id is None and record.group is None and record.link_byte is None
    assert (record.action_offset, record.length) == (12, 15)


def test_an_event_trigger_with_id_and_escaped_action_reads_its_fields() -> None:
    record = decode_record(VECTORS["V2"])
    assert record.is_event and record.disabled and record.address is None
    assert record.event_number == 300
    assert (record.id, record.group) == (0x0405, 0x0405 & 1023)
    assert record.terms == (Term(0, 2, True, 0xFFFF, 300),)
    assert (record.middle_function, record.middle_seconds) == (1, 2.5)
    assert (record.destination, record.action_function, record.action_data) == (
        0x101,
        0,
        h("03 00"),
    )


def test_links_or_terms_and_a_long_time_read() -> None:
    record = decode_record(VECTORS["V3"])
    assert record.address == 0xABCDEF and record.id == 7
    assert record.links_or and record.link_indices == h("00 01")
    assert record.terms == (Term(2, 3, False, 0xFF, 10), Term(0, 5, True, 4, 4))
    assert record.middle_seconds == 60.0
    assert record.destination == 0x90 and record.action_data == h("2a")


def test_extra_types_a_counter_and_a_signed_value_read() -> None:
    record = decode_record(VECTORS["V4"])
    assert (record.extra_count, record.extra_types) == (2, h("21 22"))
    assert record.terms == (Term(1, 4, True, 0xFFFF, -5),)
    assert (record.middle_seconds, record.middle_count) == (1.0, 3)
    assert (record.destination, record.action_function) == (0x50, 1)


def test_different_prev_keeps_its_width_byte() -> None:
    record = decode_record(VECTORS["V5"])
    assert record.middle_function == 9 and record.middle_values == h("02")
    assert record.terms == (Term(4, 2, True, 0, 0),)


def test_type_value_and_int32_blocks_read() -> None:
    assert decode_record(VECTORS["V6"]).type_value == TypeValue(3, 1, 0, 2, -100)
    record = decode_record(VECTORS["V7"])
    assert record.int32_value == Int32Value(0, 5, 100000)
    assert (
        record.middle_function == 3
        and record.tail == h("00")
        and record.middle_values == b""
    )


def test_edges_keep_what_designer_drops() -> None:
    assert decode_record(VECTORS["E1"]).flags == 0x01
    assert decode_record(VECTORS["E1"]).link_byte is None
    event = decode_record(VECTORS["E2"])
    assert event.head == h("41") and event.event_number == 5
    assert decode_record(VECTORS["E3"]).address == 0x1234
    links = decode_record(VECTORS["E4"])
    assert (links.link_byte, links.links_or, links.link_indices) == (
        0x31,
        True,
        h("00"),
    )
    assert decode_record(VECTORS["E5"]).terms[0].last is False
    assert decode_record(VECTORS["E6"]).terms == ()
    assert decode_record(VECTORS["E7"]).type_value is None
    assert decode_record(VECTORS["E8"]).middle_values == h("07")
    event_count = decode_record(VECTORS["E9"])
    assert (
        event_count.middle_values == h("01 02") and event_count.middle_seconds is None
    )
    assert event_count.middle_unverified
    assert not decode_record(VECTORS["V1"]).middle_unverified
    unknown = decode_record(VECTORS["E10"])
    assert unknown.middle_function == 12 and unknown.tail == b""
    extra = decode_record(VECTORS["E11"])
    assert (extra.extra_count, extra.extra_types) == (3, h("05 06"))


def test_a_mac_trigger_has_no_event_number() -> None:
    assert decode_record(VECTORS["V1"]).event_number is None


def test_an_event_trigger_without_terms_reads_minus_one() -> None:
    record = decode_record(h("0e 0d 00 40 10 06 03 01 00 02 9c ff 00 00"))
    assert record.event_number == -1


@pytest.mark.parametrize(
    ("raw", "cause"),
    [
        (h("09 09 00 41 10 00 82 ff 05"), "no action head"),
        (h("0b 0a 00 41 10 00 82 ff 05 00 f0"), "cut action head"),
        (h("0a 08 80 41 10 00 82 ff 05 00"), "trigger past the tail"),
        (h("02 01"), "short"),
        (h("05 04 00 41 10 00"), "length"),
    ],
)
def test_a_record_the_reader_cannot_place_is_refused(raw: bytes, cause: str) -> None:
    with pytest.raises(CodecError, match=cause):
        decode_record(raw)


@pytest.mark.parametrize(
    ("change", "cause"),
    [
        ({"flags": 0x08}, "extra-type count must be present"),  # no count
        ({"extra_count": 1}, "extra-type count must be present"),  # no flag
        ({"head": h("41 00")}, "the head must be 1 byte"),
        ({"head": h("00 12")}, "the head must be 1 byte"),
        ({"tail": h("00")}, "tail width"),  # simple has no tail
        ({"action_head": h("f0")}, "the action head must be 2 bytes"),
        ({"action_head": h("00 01")}, "the action head must be 2 bytes"),
        ({"function": 256}, "function must be 0-255"),
        ({"action_data": bytes(250)}, "at most 254 bytes"),
    ],
)
def test_a_hand_built_record_must_agree_with_its_flags(
    change: dict[str, Any], cause: str
) -> None:
    good = decode_record(VECTORS["V1"])
    fields = {f: getattr(good, f) for f in ConditionRecord.__dataclass_fields__}
    with pytest.raises(CodecError, match=cause):
        ConditionRecord(**{**fields, **change})


def test_a_field_that_runs_past_the_tail_is_refused() -> None:
    with pytest.raises(CodecError, match="trigger past the tail"):
        decode_record(h("06 04 00 41 10 00"))


@pytest.mark.parametrize(
    ("change", "cause"),
    [
        ({"extra_count": 2, "flags": 0x8F}, "extra types must be"),
        ({"id_bytes": h("07")}, "the id must be 2 bytes"),
        ({"link_indices": h("00")}, "link indices must be"),
        ({"link_byte": None}, "link byte must be present"),
    ],
)
def test_hand_built_widths_must_match_their_counts(
    change: dict[str, Any], cause: str
) -> None:
    good = decode_record(VECTORS["V3"])
    fields = {f: getattr(good, f) for f in ConditionRecord.__dataclass_fields__}
    with pytest.raises(CodecError, match=cause):
        ConditionRecord(**{**fields, **change})


def _built(base: str = "V1", **change: object) -> ConditionRecord:
    good = decode_record(VECTORS[base])
    fields = {f: getattr(good, f) for f in ConditionRecord.__dataclass_fields__}
    return ConditionRecord(**{**fields, **change})


def test_a_block_function_with_the_wrong_length_has_no_view() -> None:
    for size in (5, 7):
        assert _built(function=6, data=bytes(size)).type_value is None
        assert _built(function=7, data=bytes(size)).int32_value is None
    assert _built(function=6, data=bytes(6)).type_value is not None
    assert _built(function=7, data=bytes(6)).int32_value is not None
    assert decode_record(VECTORS["V6"]).int32_value is None
    assert decode_record(VECTORS["V7"]).type_value is None


@pytest.mark.parametrize(
    ("head", "address", "disabled"),
    [
        ("1f ff ff ff", 0x1FFFFFFF, False),
        ("3f ff ff ff", 0x1FFFFFFF, False),
        ("81 00 00 02", 0x01000002, True),
    ],
)
def test_the_address_is_29_bits(head: str, address: int, disabled: bool) -> None:
    record = _built(head=h(head))
    assert record.address == address
    assert record.disabled is disabled


def test_a_record_is_at_most_254_bytes() -> None:
    base = decode_record(VECTORS["V1"])
    fill = 254 - base.length
    record = _built(action_data=base.action_data + bytes(fill))
    assert record.length == 254
    assert decode_record(encode_record(record)) == record
    with pytest.raises(CodecError, match="254"):
        _built(action_data=base.action_data + bytes(fill + 1))


def test_term_values_read_with_their_signedness() -> None:
    wide = h("00 ff ff ff ff")
    for function in (2, 3):
        assert _built(function=function, data=wide).terms[0].value == 65535
        assert _built(function=function, data=wide).terms[0].mask == 0xFFFF
    assert _built(function=5, data=wide).terms[0].value == -1
    narrow = h("80 ff 80")
    for function in (0, 1):
        term = _built(function=function, data=narrow).terms[0]
        assert (term.mask, term.value, term.last) == (255, 128, True)


def test_middle_function_5_reads_seconds() -> None:
    record = _built(flags=0x50, tail=h("00 19"))
    assert record.middle_seconds == 2.5
    assert record.middle_count is None


@pytest.mark.parametrize(
    "field", ["flags", "extra_count", "broadcast_type", "link_byte", "function"]
)
@pytest.mark.parametrize("number", [256, -1])
def test_an_int_field_out_of_range_is_refused(field: str, number: int) -> None:
    with pytest.raises(CodecError):
        _built("V3", **{field: number})


BUILT: dict[str, dict[str, Any]] = {
    "V1": {
        "trigger": 0x1234,
        "broadcast_type": 4,
        "function": 0,
        "terms": [TermSpec(0, 2, 1, 1)],
        "destination": 0x00,
        "action_function": 0,
        "action_data": h("01 02"),
    },
    "V2": {
        "trigger": None,
        "disabled": True,
        "broadcast_type": 0x10,
        "id": 0x0405,
        "function": 2,
        "terms": [TermSpec(0, 2, 0xFFFF, 300)],
        "middle_function": 1,
        "middle_seconds": 2.5,
        "destination": 0x101,
        "action_function": 0,
        "action_data": h("03 00"),
    },
    "V3": {
        "trigger": 0xABCDEF,
        "broadcast_type": 15,
        "id": 7,
        "links": h("00 01"),
        "links_or": True,
        "function": 1,
        "terms": [TermSpec(2, 3, 0xFF, 10), TermSpec(0, 5, 4, 4)],
        "middle_function": 8,
        "middle_seconds": 60.0,
        "destination": 0x90,
        "action_function": 0,
        "action_data": h("2a"),
    },
    "V4": {
        "trigger": 0x102,
        "broadcast_type": 0x20,
        "extra_types": h("21 22"),
        "function": 4,
        "terms": [TermSpec(1, 4, 0xFFFF, -5)],
        "middle_function": 2,
        "middle_seconds": 1.0,
        "middle_count": 3,
        "destination": 0x50,
        "action_function": 1,
        "action_data": h("00 ff"),
    },
    "V5": {
        "trigger": 0x102,
        "broadcast_type": 0x20,
        "function": 2,
        "terms": [TermSpec(4, 2, 0, 0)],
        "middle_function": 9,
        "destination": 0x70,
        "action_function": 0,
        "action_data": h("01"),
    },
    "V6": {
        "trigger": 0x102,
        "broadcast_type": 0x13,
        "function": 6,
        "type_value": TypeValue(3, 1, 0, 2, -100),
        "destination": 0x00,
        "action_function": 0,
        "action_data": h("05 01"),
    },
    "V7": {
        "trigger": 0x102,
        "broadcast_type": 0x14,
        "function": 7,
        "int32_value": Int32Value(0, 5, 100000),
        "middle_function": 3,
        "destination": 0x00,
        "action_function": 0,
        "action_data": h("05"),
    },
}


@pytest.mark.parametrize("name", sorted(BUILT))
def test_the_builder_writes_designers_bytes(name: str) -> None:
    assert encode_record(build_record(**BUILT[name])) == VECTORS[name]


@pytest.mark.parametrize(
    "change",
    [
        {"middle_function": 7},
        {"extra_types": h("01 02 03")},
        {"links": bytes(16)},
        {"links": b""},
        {"terms": [TermSpec(0, 16, 1, 1)]},
        {"terms": [TermSpec(8, 2, 1, 1)]},
        {"destination": 0xF0},
        {"trigger": 0x20000000},
        {"trigger": -1},
        {"id": 65536},
        {"id": -1},
        {"middle_function": 2, "middle_seconds": 1.0, "middle_count": 256},
        {"middle_function": 2, "middle_seconds": 1.0, "middle_count": -1},
        {"middle_function": 1, "middle_seconds": -0.1},
        {"middle_function": 1, "middle_seconds": float("nan")},
        {"middle_function": 1, "middle_seconds": float("inf")},
        {"middle_function": 1, "middle_seconds": 1e308},
        {"middle_function": 8, "middle_seconds": -0.01},
        {"middle_function": 1, "middle_seconds": 25.6},
        {"middle_function": 5, "middle_seconds": 25.6},
        {"middle_function": 2, "middle_seconds": 25.6, "middle_count": 1},
        {"middle_function": 8, "middle_seconds": 167772.16},
        {"destination": 0x05},
        {"terms": [TermSpec(0, 2, 256, 1)]},
        {"terms": [TermSpec(0, 2, 1, 256)]},
        {"terms": [TermSpec(0, 2, -1, 1)]},
        {"terms": [TermSpec(0, 2, 1, -1)]},
        {"function": 2, "terms": [TermSpec(0, 2, 65536, 1)]},
        {"function": 3, "terms": [TermSpec(0, 2, 1, 65536)]},
        {"function": 4, "terms": [TermSpec(0, 2, 1, 32768)]},
        {"function": 5, "terms": [TermSpec(0, 2, 1, -32769)]},
        {"middle_seconds": 1.0},
        {"middle_function": 3, "middle_seconds": 1.0},
        {"middle_function": 1, "middle_seconds": 1.0, "middle_count": 1},
        {"middle_count": 1},
        {"type_value": TypeValue(0, 0, 0, 0, 0)},
        {"int32_value": Int32Value(0, 0, 0)},
        {"function": 6, "type_value": TypeValue(0, 0, 0, 0, 0)},
        {"function": 9},
        {"links_or": True},
        *[
            {"function": 6, "terms": [], "type_value": TypeValue(*fields)}
            for fields in (
                (256, 0, 0, 0, 0),
                (-1, 0, 0, 0, 0),
                (0, 256, 0, 0, 0),
                (0, 0, 256, 0, 0),
                (0, 0, 0, 256, 0),
                (0, 0, 0, 0, 32768),
                (0, 0, 0, 0, -32769),
            )
        ],
        *[
            {"function": 7, "terms": [], "int32_value": Int32Value(*fields)}
            for fields in (
                (256, 0, 0),
                (-1, 0, 0),
                (0, 256, 0),
                (0, 0, 2**31),
                (0, 0, -(2**31) - 1),
            )
        ],
    ],
)
def test_the_builder_refuses_what_designer_cannot_read_back(
    change: dict[str, Any],
) -> None:
    with pytest.raises(CodecError):
        build_record(**{**BUILT["V1"], **change})


@pytest.mark.parametrize(
    "change",
    [
        {"middle_function": 1},
        {"middle_function": 2, "middle_seconds": 1.0},
        {"function": 6, "terms": []},
        {"function": 7, "terms": []},
    ],
)
def test_the_builder_refuses_a_missing_value(change: dict[str, Any]) -> None:
    with pytest.raises(CodecError):
        build_record(**{**BUILT["V1"], **change})


@pytest.mark.parametrize(
    "change",
    [
        {"middle_function": 16},
        {"action_function": 16},
        {"destination": 512},
        {"destination": -1},
    ],
)
def test_the_builder_refuses_a_field_out_of_range(change: dict[str, Any]) -> None:
    with pytest.raises(CodecError):
        build_record(**{**BUILT["V1"], **change})


def test_a_function_above_seven_has_no_data() -> None:
    record = build_record(**{**BUILT["V1"], "function": 9, "terms": []})
    assert record.data == b""
    assert record.terms == ()


def _record_bytes(**change: Any) -> bytes:
    return encode_record(build_record(**{**BUILT["V1"], **change}))


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        (0, h("10 0d 90 00 00 12 34 04 00 82 01 01 01 00 01 02")),
        (1, h("10 0d 90 00 00 12 34 04 01 82 01 01 01 00 01 02")),
    ],
)
def test_middle_9_writes_the_term_width(function: int, expected: bytes) -> None:
    assert _record_bytes(function=function, middle_function=9) == expected


def test_middle_5_writes_below_time() -> None:
    raw = _record_bytes(middle_function=5, middle_seconds=1.5)
    assert raw == h("11 0e 50 00 00 12 34 04 00 82 01 01 00 0f 00 01 02")


def test_an_enabled_event_head() -> None:
    raw = _record_bytes(trigger=None)
    assert raw == h("0c 09 00 40 04 00 82 01 01 00 01 02")


def test_a_disabled_mac_head() -> None:
    raw = _record_bytes(disabled=True)
    assert raw == h("0f 0c 00 80 00 12 34 04 00 82 01 01 00 01 02")


def test_an_escaped_head_keeps_its_action_function() -> None:
    raw = _record_bytes(destination=0x1A5, action_function=3, action_data=h("01 02"))
    assert raw == h("10 0c 00 00 00 12 34 04 00 82 01 01 f3 a5 01 02")


def test_the_builder_stops_at_254_bytes() -> None:
    base = len(_record_bytes())
    assert len(_record_bytes(action_data=bytes(254 - base + 2))) == 254
    with pytest.raises(CodecError):
        _record_bytes(action_data=bytes(255 - base + 2))


@pytest.mark.parametrize("value", [-32768, 32767])
def test_type_value_edges_round_trip(value: int) -> None:
    given = TypeValue(255, 0, 255, 255, value)
    record = build_record(
        **{**BUILT["V1"], "function": 6, "terms": [], "type_value": given}
    )
    assert decode_record(encode_record(record)).type_value == given


@pytest.mark.parametrize("value", [-(2**31), 2**31 - 1])
def test_int32_edges_round_trip(value: int) -> None:
    given = Int32Value(255, 255, value)
    record = build_record(
        **{**BUILT["V1"], "function": 7, "terms": [], "int32_value": given}
    )
    assert decode_record(encode_record(record)).int32_value == given


KEYS = {
    "V1": "0|AAAAEjQEAIIBAQ==|AAEC",
    "V2": "0|FsAQAAACgv//LAEAGQ==|8AEDAA==",
    "V3": "0|hwCrze8PAAASAAABI/8KhQQEAAAAcBcA|kCo=|782rAA8y|AgEAgAwD",
    "V4": "0|KAIAAAECICEiBJT///v/AAAKAw==|UQD/",
    "V5": "0|kAAAAQIgAsIAAAAAAg==|cAE=",
    "V6": "0|AAAAAQITBgMBAAKc/w==|AAUB",
    "V7": "0|MAAAAQIUBwAFoIYBAAA=|AAU=",
    "E4": "0|BQAAEjQEMQAAggEB|AA==|782rAA8y",
}
E15 = h("0f 0e 05 00 00 12 34 04 01 05 00 82 01 01 00")


@pytest.mark.parametrize("name", sorted(KEYS))
def test_the_key_matches_designers(name: str) -> None:
    assert description_key(decode_record(VECTORS[name]), LinkTable(TABLE)) == KEYS[name]


def test_an_index_past_the_table_adds_nothing() -> None:
    assert (
        description_key(decode_record(E15), LinkTable(TABLE))
        == "0|BQAAEjQEAQAAggEB|AA=="
    )


def test_an_index_past_the_table_does_not_drop_the_next_one() -> None:
    record = decode_record(h("10 0f 05 00 00 12 34 04 02 05 00 00 82 01 01 00"))
    assert (
        description_key(record, LinkTable(TABLE))
        == "0|BQAAEjQEAgAAAIIBAQ==|AA==|782rAA8y"
    )


def test_no_table_or_a_malformed_one_adds_no_link_parts() -> None:
    bare = "0|hwCrze8PAAASAAABI/8KhQQEAAAAcBcA|kCo="
    assert description_key(decode_record(VECTORS["V3"]), None) == bare
    assert (
        description_key(decode_record(VECTORS["V3"]), LinkTable(TABLE + h("00")))
        == bare
    )


def test_the_name_tables_key_every_wire_value() -> None:
    assert list(BROADCAST_FUNCTION_NAMES) == list(range(256))
    assert list(MIDDLE_FUNCTION_NAMES) == list(MIDDLE_TAIL)
    assert list(OPERATOR_NAMES) == list(range(256))


def test_the_name_tables_use_designer_names_and_unknown_otherwise() -> None:
    functions = [BROADCAST_FUNCTION_NAMES[n] for n in (0, 1, 2, 3, 4, 5, 6, 7, 8, 255)]
    assert functions == [
        "and1byte",
        "or1byte",
        "and2ubyte",
        "or2ubyte",
        "and2byte",
        "or2byte",
        "typeVal",
        "i32",
        "unknown_8",
        "unknown_255",
    ]
    assert [MIDDLE_FUNCTION_NAMES[n] for n in range(16)] == [
        "simple",
        "aboveTime",
        "counter",
        "differentPrevState",
        "negation",
        "belowTime",
        "event",
        "eventCnt",
        "aboveTimeLong",
        "differentPrev",
        *(f"unknown_{n}" for n in range(10, 16)),
    ]
    assert [OPERATOR_NAMES[n] for n in (0, 1, 2, 3, 4, 5, 6, 7, 200)] == [
        "equal",
        "less",
        "greater",
        "notEqual",
        "any",
        "greaterEqual",
        "lessEqual",
        "unknown_7",
        "unknown_200",
    ]


@pytest.mark.parametrize(
    ("function", "combine"),
    [
        (0, "and"),
        (1, "or"),
        (2, "and"),
        (3, "or"),
        (4, "and"),
        (5, "or"),
        (6, "and"),
        (7, "and"),
        (8, "and"),
        (255, "and"),
    ],
)
def test_combine_follows_the_broadcast_function(function: int, combine: str) -> None:
    record = replace(decode_record(V1), function=function, data=b"")
    assert record.combine == combine


@pytest.mark.parametrize("function", [0, 1, 2, 3, 4, 5, 6, 7, 8, 255])
def test_only_functions_4_and_5_have_signed_terms(function: int) -> None:
    record = replace(decode_record(V1), function=function, data=b"")
    assert record.signed_terms == (function in (4, 5))


_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")


@pytest.mark.skipif(
    _SNAPSHOT is None, reason="set AMPIO_TEST_SNAPSHOT to a snapshot file"
)
def test_the_codec_reads_a_real_capture() -> None:
    assert _SNAPSHOT is not None
    snapshot = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    stored = {
        str(row["key"])
        for row in snapshot.data["List"]
        if str(row.get("key", "")).startswith("0|")
    }
    records = matched = 0
    for device in snapshot.device_list["devices"]:
        if int(device.get("protocol", 0)) >= 25:
            continue
        blob = base64.b64decode(device.get("conditions") or "")
        table = LinkTable(base64.b64decode(device.get("linkedConditions") or ""))
        container = split_container(blob)
        assert join_container(container) == blob
        entries = table.entries
        assert entries is None or link_table_from_entries(entries).raw == table.raw
        keys = []
        for raw in container.records:
            record = decode_record(raw)
            assert encode_record(record) == raw
            keys.append(description_key(record, table))
        assert len(keys) == len(set(keys))
        records += len(keys)
        matched += sum(key in stored for key in keys)
    assert records > 0
    assert matched > 0


# tools/sanitize_logic_records.py writes this fixture: real record shapes with
# invented addresses. The pinned counts are the ones the tool prints for it.
_FIXTURE = Path(__file__).parent / "data" / "logic_records.json"
_REMAPPED = 27  # the tool's count of remapped addresses
_INVENTED = range(0x1000, 0x1000 + _REMAPPED)


def _fixture() -> tuple[list[tuple[bytes, LinkTable]], list[dict[str, Any]]]:
    document = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    modules = [
        (
            base64.b64decode(module["conditions"], validate=True),
            LinkTable(base64.b64decode(module["links"], validate=True)),
        )
        for module in document["modules"]
    ]
    return modules, document["keys"]


def _fixture_records(blob: bytes) -> list[ConditionRecord]:
    return [decode_record(raw) for raw in split_container(blob).records]


def _fixture_key(text: str) -> tuple[ConditionRecord, list[LinkEntry]]:
    """A key's two record parts as one record, and its link entries."""
    trigger, action, *links = [
        base64.b64decode(part, validate=True) for part in text.split("|")[1:]
    ]
    prefix = bytes([2 + len(trigger) + len(action), 2 + len(trigger)])
    return decode_record(prefix + trigger + action), [LinkEntry(raw) for raw in links]


def _check_sanitized_record(record: ConditionRecord) -> None:
    assert record.action_data == bytes(len(record.action_data))
    assert record.action_function == 0
    unread = record.tail[: len(record.tail) - len(record.middle_values)]
    assert unread == bytes(len(unread))
    assert record.link_byte is None or record.link_byte & 0xE0 == 0
    if record.address is None:
        assert record.head[0] & 0x3F == 0
    else:
        assert record.head[0] & 0x20 == 0
        assert record.address in (0, 1) or record.address in _INVENTED


def _check_sanitized_entry(entry: LinkEntry) -> None:
    assert entry.raw[3] & 0x60 == 0
    assert entry.address in (0, 1) or entry.address in _INVENTED


def _check_sanitized_blob(blob: bytes) -> None:
    container = split_container(blob)
    assert container.remainder == bytes(len(container.remainder))
    assert join_container(container) == blob
    for raw in container.records:
        _check_sanitized_record(decode_record(raw))


_CLEAN = replace(decode_record(V1), head=h("00 00 10 00"), action_data=bytes(2))
_CLEAN_ENTRY = h("00 10 00 80 0f 32")


@pytest.mark.parametrize(
    "change",
    [
        {"action_data": h("00 01")},
        {"action_head": h("05")},
        {"action_head": h("f5 01")},
        {"flags": 0x10, "tail": h("01 05")},
        {"flags": 0x80, "tail": h("00 00 07 01 02 03")},
        {"head": h("20 00 10 00")},
        {"head": h("41")},
        {"head": h("e0")},
        {"flags": 0x05, "link_byte": 0x21, "link_indices": h("00")},
        {"flags": 0x05, "link_byte": 0x81, "link_indices": h("00")},
        {"head": h("00 00 20 00")},
        {"head": (0x1000 + _REMAPPED).to_bytes(4, "big")},
    ],
)
def test_the_record_check_refuses_unsanitized_bytes(change: dict[str, Any]) -> None:
    _check_sanitized_record(_CLEAN)
    _check_sanitized_record(replace(_CLEAN, head=h("c0")))
    _check_sanitized_record(
        replace(_CLEAN, flags=0x05, link_byte=0x11, link_indices=h("00"))
    )
    with pytest.raises(AssertionError):
        _check_sanitized_record(replace(_CLEAN, **change))


@pytest.mark.parametrize(
    "raw",
    [h("00 10 00 a0 0f 32"), h("00 10 00 c0 0f 32"), h("00 20 00 80 0f 32")],
)
def test_the_link_entry_check_refuses_unsanitized_bytes(raw: bytes) -> None:
    _check_sanitized_entry(LinkEntry(_CLEAN_ENTRY))
    with pytest.raises(AssertionError):
        _check_sanitized_entry(LinkEntry(raw))


@pytest.mark.parametrize("remainder", [h("05"), h("00 07"), h("ff 00")])
def test_the_blob_check_refuses_a_remainder_that_is_not_zero(remainder: bytes) -> None:
    _check_sanitized_blob(encode_record(_CLEAN) + h("00 00"))
    with pytest.raises(AssertionError):
        _check_sanitized_blob(encode_record(_CLEAN) + remainder)


def test_each_fixture_blob_is_sanitized() -> None:
    modules, _ = _fixture()
    for blob, _table in modules:
        _check_sanitized_blob(blob)


def test_each_fixture_link_entry_is_sanitized() -> None:
    modules, _ = _fixture()
    for _blob, table in modules:
        for entry in table.entries or ():
            _check_sanitized_entry(entry)


def test_each_fixture_key_is_sanitized() -> None:
    _, keys = _fixture()
    for key in keys:
        record, entries = _fixture_key(key["key"])
        _check_sanitized_record(record)
        for entry in entries:
            _check_sanitized_entry(entry)


def test_each_fixture_record_and_link_table_round_trips() -> None:
    modules, _ = _fixture()
    for blob, table in modules:
        for raw in split_container(blob).records:
            assert encode_record(decode_record(raw)) == raw
        entries = table.entries
        assert entries is not None
        assert link_table_from_entries(entries).raw == table.raw


def test_each_matched_fixture_key_equals_its_records_key() -> None:
    modules, keys = _fixture()
    matched = [key for key in keys if key["module"] is not None]
    for key in matched:
        blob, table = modules[key["module"]]
        record = _fixture_records(blob)[key["ordinal"]]
        assert key["key"] == description_key(record, table)


def test_no_fixture_record_gives_an_unmatched_key() -> None:
    modules, keys = _fixture()
    unmatched = {key["key"] for key in keys if key["module"] is None}
    assert all(key["ordinal"] is None for key in keys if key["module"] is None)
    for blob, table in modules:
        for record in _fixture_records(blob):
            assert description_key(record, table) not in unmatched


def test_the_fixture_counts_equal_the_sanitizer_report() -> None:
    modules, keys = _fixture()
    records = sum(len(split_container(blob).records) for blob, _ in modules)
    entries = sum(len(table.entries or ()) for _, table in modules)
    matched = sum(key["module"] is not None for key in keys)
    assert (len(modules), records, entries, len(keys), matched) == (27, 182, 16, 20, 8)
    addresses = {
        record.address
        for blob, _ in modules
        for record in _fixture_records(blob)
        if record.address is not None
    }
    addresses |= {
        entry.address for _, table in modules for entry in table.entries or ()
    }
    for key in keys:
        record, entries = _fixture_key(key["key"])
        addresses |= {entry.address for entry in entries}
        if record.address is not None:
            addresses.add(record.address)
    assert addresses - {0, 1} == set(_INVENTED)
