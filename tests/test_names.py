"""The CAN names of a module's leaves."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ampio_mqtt.logic._catalogue import Catalogue
from ampio_mqtt.logic._extract import extract_catalogue
from ampio_mqtt.logic._leaves import LeafAddress
from ampio_mqtt.logic._names import can_name, module_names

_MINI = (Path(__file__).parent / "data" / "mini_bundle.js").read_bytes()


def _record(desc_type: int, io: int, text: bytes | str) -> bytes:
    body = text.encode() if isinstance(text, str) else text
    head = [len(body) + 10, desc_type, io, 0, 0]
    return b"".join(v.to_bytes(2, "little") for v in head) + body


def test_two_records() -> None:
    raw = _record(12, 0, "Lamp") + _record(10, 3, "Door")
    assert module_names(raw) == {(12, 0): "Lamp", (10, 3): "Door"}


def test_dot_reads_none() -> None:
    assert module_names(_record(12, 0, ".")) == {(12, 0): None}


def test_dot_blocks_a_later_duplicate() -> None:
    raw = _record(12, 0, ".") + _record(12, 0, "Late")
    assert module_names(raw) == {(12, 0): None}


def test_first_duplicate_wins() -> None:
    raw = _record(12, 0, "First") + _record(12, 0, "Second")
    assert module_names(raw) == {(12, 0): "First"}


def test_empty_text_reads_none() -> None:
    assert module_names(_record(12, 0, "")) == {(12, 0): None}


def test_nul_is_kept() -> None:
    assert module_names(_record(12, 0, "a\x00b")) == {(12, 0): "a\x00b"}


def test_one_byte_tail_stops() -> None:
    assert module_names(_record(12, 0, "A") + b"\x0b") == {(12, 0): "A"}


def test_length_below_head_stops() -> None:
    raw = _record(12, 0, "A") + b"\x09\x00" + _record(12, 1, "B")
    assert module_names(raw) == {(12, 0): "A"}


def test_overrun_is_dropped_and_stops() -> None:
    raw = _record(12, 0, "A") + _record(12, 1, "Long")[:-1]
    assert module_names(raw) == {(12, 0): "A"}


def test_empty_field() -> None:
    assert module_names(b"") == {}


def test_invalid_utf8_is_replaced() -> None:
    assert module_names(_record(12, 0, b"a\xffb")) == {(12, 0): "a\ufffdb"}


def _catalogue() -> Catalogue:
    base = extract_catalogue(_MINI)
    sf = base.special_functions[5]
    sub = replace(sf.sub_functions[0], desc_id=12)
    functions = dict(base.special_functions)
    functions[5] = replace(sf, sub_functions={**sf.sub_functions, 0: sub})
    return replace(base, special_functions=functions)


def test_can_name_looks_up_the_description_type_and_io() -> None:
    names = {(12, 2): "Lamp"}
    catalogue = _catalogue()
    assert can_name(names, catalogue, LeafAddress(0, 1, 5, 0, 2)) == "Lamp"
    assert can_name(names, catalogue, LeafAddress(0, 1, 5, 0, 3)) is None


def test_can_name_without_a_description_type() -> None:
    names = {(12, 2): "Lamp"}
    assert can_name(names, _catalogue(), LeafAddress(0, 1, 5, 9, 2)) is None
    assert can_name(names, _catalogue(), LeafAddress(0, 1, 9999, 0, 2)) is None
