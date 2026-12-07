"""The condition codec: the container and the link table."""

from __future__ import annotations

import pytest

from ampio_mqtt.logic._codec import (
    CodecError,
    Container,
    LinkEntry,
    LinkTable,
    Stop,
    join_container,
    link_table_from_entries,
    split_container,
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
