#!/usr/bin/env python3
"""Write the codec fixture: a sanitized copy of a snapshot's condition records.

The output keeps the conditions blob and the link table of each module, and
the key of each condition description row. Nothing else of the snapshot
reaches it. Each address other than 0 and 1 in a trigger head, a link entry
or a key becomes an invented one. The action function, the action data, the
tail bytes outside the middle values, the undefined flag bits and the container
remainder become 0. The undefined flag bits are every bit of a head, a link
byte or a link entry that the codec does not read.

The tool refuses a capture it cannot sanitize whole, and it stops on a device
without an integer factory mac and user mac. It checks its output and writes
nothing when a check fails. The output replaces the destination only once it is
written whole. The tool prints counts only.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from ampio_mqtt.logic import LogicSnapshot, load_snapshot
from ampio_mqtt.logic._codec import (
    _FUNCTION_INT32,
    _FUNCTION_TYPE_VALUE,
    CodecError,
    ConditionRecord,
    LinkEntry,
    LinkTable,
    decode_record,
    description_key,
    encode_record,
    join_container,
    link_table_from_entries,
    split_container,
)

KEPT = frozenset({0, 1})  # the addresses the output keeps as they are
FIRST_INVENTED = 0x1000  # the n-th other address, from 0, becomes this + n
_ADDRESS_BITS = 0x1FFFFFFF
# The defined flag bits: a head's disabled and event bits, a link byte's count
# and OR bit, and a link entry's negation bit. Every other flag bit becomes 0.
_HEAD_FLAGS = 0xC0
_LINK_BYTE_BITS = 0x1F
_LINK_FLAGS = 0x80

# The refusals.
PROTOCOL = "a module with protocol 25 or later holds conditions"
RECORD = "a record does not decode"
DATA = "trigger data does not parse into its terms or its value"
LINKS = "a link table is not well formed"
KEY = "a key part does not parse"

# The checks.
RECORD_ROUND_TRIP = "a record does not round-trip"
TABLE_ROUND_TRIP = "a link table does not round-trip"
CONTAINER = "a container does not join back to its blob"
MATCHED_KEY = "a matched key differs from its record's key"
UNMATCHED_KEY = "a record gives an unmatched key"
LEAK = "an address in the output is real, or not 0, 1 or invented"


class Refusal(Exception):
    """One part of the capture that the fixture cannot carry."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class Refused(Exception):
    """The capture holds parts the fixture cannot carry, counted by kind."""

    def __init__(self, counts: Mapping[str, int]) -> None:
        super().__init__(dict(counts))
        self.counts = dict(counts)


class CheckFailed(Exception):
    """The sanitized output fails a self-check or the leak check."""


@dataclass(frozen=True, slots=True)
class Source:
    """The stored logic bytes of one device entry."""

    protocol: int
    blob: bytes
    table: bytes


@dataclass(frozen=True, slots=True)
class Module:
    """A module's records, the byte count after them, and its link entries."""

    protocol: int
    records: tuple[ConditionRecord, ...]
    remainder: int
    links: tuple[LinkEntry, ...]


@dataclass(frozen=True, slots=True)
class Key:
    """A description key: its two record parts as one record, and one link
    entry per link part."""

    record: ConditionRecord
    links: tuple[LinkEntry, ...]
    match: tuple[int, int] | None = None  # the module and ordinal it keys


@dataclass(frozen=True, slots=True)
class Capture:
    modules: tuple[Module, ...]
    keys: tuple[Key, ...]


@dataclass(frozen=True, slots=True)
class Report:
    """The counts the tool prints."""

    modules: int
    records: int
    link_entries: int
    keys: int
    matched_keys: int
    addresses: int  # the remapped addresses
    real: int  # the remapped addresses and the device macs, other than 0 and 1
    windows: int  # 4-byte windows of the output that hold a real address

    def lines(self) -> list[str]:
        return [
            f"modules: {self.modules}",
            f"records: {self.records}",
            f"link entries: {self.link_entries}",
            (
                f"keys: {self.keys} ({self.matched_keys} matched, "
                f"{self.keys - self.matched_keys} unmatched)"
            ),
            f"addresses remapped: {self.addresses}",
            f"real addresses and macs checked: {self.real}",
            "leak check: passed",
            f"real-address windows: {self.windows}",
        ]


def read_snapshot(snapshot: LogicSnapshot) -> tuple[list[Source], list[str]]:
    """The device entries with a conditions blob or a link table, in
    device-list order, and the data-table keys that start with ``0|``."""
    sources: list[Source] = []
    for device in snapshot.device_list["devices"]:
        blob = base64.b64decode(device.get("conditions") or "", validate=True)
        table = base64.b64decode(device.get("linkedConditions") or "", validate=True)
        if blob or table:
            sources.append(Source(device["protocol"], blob, table))
    keys = [
        row["key"]
        for row in snapshot.data["List"]
        if isinstance(row.get("key"), str) and row["key"].startswith("0|")
    ]
    return sources, keys


def device_macs(snapshot: LogicSnapshot) -> set[int]:
    """Every factory and user mac in the device list, cut to 29 bits.

    Raises :class:`KeyError` for a device without a mac field and
    :class:`TypeError` for a mac that is not an integer.
    """
    return {
        device[field] & _ADDRESS_BITS
        for device in snapshot.device_list["devices"]
        for field in ("macProd", "macUser")
    }


def _check_data(record: ConditionRecord) -> None:
    """Raise :class:`Refusal` unless the views read every data byte and a
    function that carries a value yields it. A view reads all of the data or
    none of it."""
    if record.function == _FUNCTION_TYPE_VALUE:
        parsed = record.type_value is not None
    elif record.function == _FUNCTION_INT32:
        parsed = record.int32_value is not None
    else:
        parsed = not record.data or bool(record.terms)
    if not parsed:
        raise Refusal(DATA)


def parse_record(raw: bytes) -> ConditionRecord:
    """One record of a container. Raises :class:`Refusal`."""
    try:
        record = decode_record(raw)
    except CodecError:
        raise Refusal(RECORD) from None
    _check_data(record)
    return record


def parse_links(raw: bytes) -> tuple[LinkEntry, ...]:
    """The entries of a link table. Raises :class:`Refusal`."""
    entries = LinkTable(raw).entries
    if entries is None:
        raise Refusal(LINKS)
    return entries


def parse_key(text: str) -> Key:
    """A description key. Raises :class:`Refusal`."""
    try:
        trigger, action, *links = [
            base64.b64decode(part, validate=True) for part in text.split("|")[1:]
        ]
        prefix = bytes([2 + len(trigger) + len(action), 2 + len(trigger)])
        record = decode_record(prefix + trigger + action)
        entries = tuple(LinkEntry(link) for link in links)
    except (ValueError, CodecError):
        raise Refusal(KEY) from None
    _check_data(record)
    return Key(record, entries)


def read_capture(sources: Sequence[Source], texts: Sequence[str]) -> Capture:
    """Parse the modules and the keys, and match each key to the first record
    whose description key it is.

    Raises :class:`Refused` with the count of each refusal when any part does
    not parse.
    """
    refused: Counter[str] = Counter()
    modules: list[Module] = []
    for source in sources:
        if source.protocol >= 25 and source.blob:
            refused[PROTOCOL] += 1
            continue
        container = split_container(source.blob)
        records: list[ConditionRecord] = []
        for raw in container.records:
            try:
                records.append(parse_record(raw))
            except Refusal as err:
                refused[err.kind] += 1
        links: tuple[LinkEntry, ...] = ()
        try:
            links = parse_links(source.table)
        except Refusal as err:
            refused[err.kind] += 1
        modules.append(
            Module(source.protocol, tuple(records), len(container.remainder), links)
        )
    keys: list[tuple[str, Key]] = []
    for text in texts:
        try:
            keys.append((text, parse_key(text)))
        except Refusal as err:
            refused[err.kind] += 1
    if refused:
        raise Refused(refused)
    first: dict[str, tuple[int, int]] = {}
    for index, module in enumerate(modules):
        table = link_table_from_entries(module.links)
        for ordinal, record in enumerate(module.records):
            first.setdefault(description_key(record, table), (index, ordinal))
    return Capture(
        tuple(modules),
        tuple(replace(key, match=first.get(text)) for text, key in keys),
    )


def addresses_of(capture: Capture) -> Iterator[int]:
    """Every address, without its flag bits: the trigger heads and then the
    link entries, each in module order, and then the keys in row order."""
    for module in capture.modules:
        for record in module.records:
            if record.address is not None:
                yield record.address
    for module in capture.modules:
        for entry in module.links:
            yield entry.address
    for key in capture.keys:
        if key.record.address is not None:
            yield key.record.address
        for entry in key.links:
            yield entry.address


def address_map(capture: Capture) -> dict[int, int]:
    """Each address to its sanitized address, 0 and 1 to themselves."""
    addresses = {address: address for address in KEPT}
    for address in addresses_of(capture):
        if address not in addresses:
            addresses[address] = FIRST_INVENTED + len(addresses) - len(KEPT)
    return addresses


def sanitize_record(
    record: ConditionRecord, addresses: Mapping[int, int]
) -> ConditionRecord:
    """The record with its address remapped, and its undefined flag bits, its
    action function, its action data and the tail bytes outside the middle
    values set to 0."""
    flags = record.head[0] & _HEAD_FLAGS
    if record.address is None:
        head = bytes([flags])
    else:
        new = addresses[record.address]
        head = bytes([flags | new >> 24]) + (new & 0xFFFFFF).to_bytes(3, "big")
    kept = record.middle_values
    return replace(
        record,
        head=head,
        link_byte=None
        if record.link_byte is None
        else record.link_byte & _LINK_BYTE_BITS,
        tail=bytes(len(record.tail) - len(kept)) + kept,
        action_head=bytes([record.action_head[0] & 0xF0]) + record.action_head[1:],
        action_data=bytes(len(record.action_data)),
    )


def sanitize_entry(entry: LinkEntry, addresses: Mapping[int, int]) -> LinkEntry:
    """The entry with its address remapped and its undefined bits set to 0."""
    new = addresses[entry.address]
    raw = entry.raw
    return LinkEntry(
        (new & 0xFFFFFF).to_bytes(3, "little")
        + bytes([raw[3] & _LINK_FLAGS | new >> 24])
        + raw[4:]
    )


def sanitize_key(key: Key, addresses: Mapping[int, int]) -> Key:
    """The key with its record and its link entries sanitized."""
    return replace(
        key,
        record=sanitize_record(key.record, addresses),
        links=tuple(sanitize_entry(entry, addresses) for entry in key.links),
    )


def sanitize(capture: Capture, addresses: Mapping[int, int]) -> Capture:
    return Capture(
        tuple(
            replace(
                module,
                records=tuple(
                    sanitize_record(record, addresses) for record in module.records
                ),
                links=tuple(sanitize_entry(entry, addresses) for entry in module.links),
            )
            for module in capture.modules
        ),
        tuple(sanitize_key(key, addresses) for key in capture.keys),
    )


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def module_blob(module: Module) -> bytes:
    """The conditions blob: the records, then a zero for each remainder byte."""
    return b"".join(encode_record(record) for record in module.records) + bytes(
        module.remainder
    )


def key_text(key: Key) -> str:
    raw = encode_record(key.record)
    offset = key.record.action_offset
    parts = [raw[2:offset], raw[offset:], *(entry.raw for entry in key.links)]
    return "|".join(["0", *map(_b64, parts)])


def self_check(capture: Capture) -> None:
    """Raise :class:`CheckFailed` unless every record and link table
    round-trips, every container joins back to its blob, every matched key
    equals its record's key, and no record's key equals an unmatched key."""
    for record in (
        *(record for module in capture.modules for record in module.records),
        *(key.record for key in capture.keys),
    ):
        raw = encode_record(record)
        if decode_record(raw) != record or encode_record(decode_record(raw)) != raw:
            raise CheckFailed(RECORD_ROUND_TRIP)
    tables = [link_table_from_entries(module.links) for module in capture.modules]
    for module, table in zip(capture.modules, tables, strict=True):
        if table.entries != module.links:
            raise CheckFailed(TABLE_ROUND_TRIP)
        blob = module_blob(module)
        container = split_container(blob)
        raws = tuple(encode_record(record) for record in module.records)
        if container.records != raws or join_container(container) != blob:
            raise CheckFailed(CONTAINER)
    unmatched: set[str] = set()
    for key in capture.keys:
        if key.match is None:
            unmatched.add(key_text(key))
            continue
        index, ordinal = key.match
        record = capture.modules[index].records[ordinal]
        if key_text(key) != description_key(record, tables[index]):
            raise CheckFailed(MATCHED_KEY)
    for module, table in zip(capture.modules, tables, strict=True):
        for record in module.records:
            if description_key(record, table) in unmatched:
                raise CheckFailed(UNMATCHED_KEY)


def dump_fixture(capture: Capture) -> str:
    document = {
        "modules": [
            {
                "protocol": module.protocol,
                "conditions": _b64(module_blob(module)),
                "links": _b64(link_table_from_entries(module.links).raw),
            }
            for module in capture.modules
        ],
        "keys": [
            {
                "key": key_text(key),
                "module": None if key.match is None else key.match[0],
                "ordinal": None if key.match is None else key.match[1],
            }
            for key in capture.keys
        ],
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def _holds_real(window: bytes, real: set[int]) -> bool:
    return (
        int.from_bytes(window, "big") & _ADDRESS_BITS in real
        or int.from_bytes(window, "little") & _ADDRESS_BITS in real
    )


def leak_check(text: str, addresses: Mapping[int, int], macs: Iterable[int]) -> int:
    """Decode the fixture text again and raise :class:`CheckFailed` unless
    every address in it is 0, 1 or invented, and none is real. The real
    addresses are the remapped ones and ``macs``, other than 0 and 1.

    Returns the count of 4-byte windows in the fixture's bytes that hold a
    real address in either byte order, with the bits above it masked.
    """
    document: dict[str, Any] = json.loads(text)
    sources = [
        Source(
            module["protocol"],
            base64.b64decode(module["conditions"], validate=True),
            base64.b64decode(module["links"], validate=True),
        )
        for module in document["modules"]
    ]
    texts = [key["key"] for key in document["keys"]]
    found = set(addresses_of(read_capture(sources, texts)))
    invented = {addresses[address] for address in set(addresses) - KEPT}
    real = (set(addresses) | set(macs)) - KEPT
    if not found <= KEPT | invented or found & real:
        raise CheckFailed(LEAK)
    chunks = [
        *(source.blob for source in sources),
        *(source.table for source in sources),
        *(base64.b64decode(part) for text in texts for part in text.split("|")[1:]),
    ]
    return sum(
        _holds_real(chunk[start : start + 4], real)
        for chunk in chunks
        for start in range(len(chunk) - 3)
    )


def build(snapshot: LogicSnapshot) -> tuple[str, Report]:
    """The fixture text and its counts.

    Raises :class:`Refused` for a capture the fixture cannot carry, and
    :class:`CheckFailed` when the sanitized output fails a check.
    """
    macs = device_macs(snapshot)
    capture = read_capture(*read_snapshot(snapshot))
    addresses = address_map(capture)
    clean = sanitize(capture, addresses)
    self_check(clean)
    text = dump_fixture(clean)
    windows = leak_check(text, addresses, macs)
    return text, Report(
        modules=len(clean.modules),
        records=sum(len(module.records) for module in clean.modules),
        link_entries=sum(len(module.links) for module in clean.modules),
        keys=len(clean.keys),
        matched_keys=sum(key.match is not None for key in clean.keys),
        addresses=len(addresses) - len(KEPT),
        real=len((set(addresses) | macs) - KEPT),
        windows=windows,
    )


def write_atomically(path: Path, text: str) -> None:
    """Write ``text`` to a temporary file beside ``path``, then move it over
    ``path``. On any failure the temporary file is removed and ``path`` stays
    as it was."""
    handle, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Build the command line."""
    p = argparse.ArgumentParser(
        description=(
            "Write a sanitized copy of the condition records, the link tables\n"
            "and the description keys of a logic snapshot, for the codec tests.\n"
            "Every address other than 0 and 1 becomes an invented one. The\n"
            "action function, the action data, the tail bytes outside the\n"
            "middle values, the undefined flag bits and the container\n"
            "remainder become 0. The tool refuses a capture it cannot sanitize\n"
            "whole, stops on a device without an integer factory mac and user\n"
            "mac, checks its output before it writes it, and prints counts\n"
            "only."
        ),
        epilog=(
            "Example:\n"
            "  uv run python tools/sanitize_logic_records.py "
            "--snapshot snapshot.json --out tests/data/logic_records.json\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument(
        "--snapshot",
        type=Path,
        required=True,
        metavar="PATH",
        help="the snapshot file that 'ampio-mqtt logic snapshot' wrote",
    )
    p.add_argument(
        "--out",
        type=Path,
        required=True,
        metavar="PATH",
        help="the fixture file to write",
    )
    return p.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    args = parse_args(argv)
    snapshot = load_snapshot(args.snapshot.read_text(encoding="utf-8"))
    try:
        text, report = build(snapshot)
    except Refused as err:
        for kind, count in sorted(err.counts.items()):
            print(f"refused: {kind}: {count}", file=sys.stderr)
        return 1
    except CheckFailed as err:
        print(f"check failed: {err}", file=sys.stderr)
        return 1
    write_atomically(args.out, text)
    for line in report.lines():
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
