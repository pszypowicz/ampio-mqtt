"""Tests for the scripts in tools/.

Each script's ``run()`` takes a client factory, so the shared FakeBroker
drives it end to end without a broker. The scripts import as top-level
modules through the ``pythonpath`` entry in the pytest configuration.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import resource
import signal
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import modules
import pytest
import sanitize_logic_records
import set_object
import smoke_test
from conftest import (
    ADMIN_DATA_DEVICES_TOPIC,
    ADMIN_DEVICES_TOPIC,
    ADMIN_INFO_TOPIC,
    ADMIN_PARAMS_DEVICES_TOPIC,
    ADMIN_STATES_TOPIC,
    ADMIN_USER,
    DATA_DEVICES_TOPIC,
    INFO_TOPIC,
    PARAMS_DEVICES_TOPIC,
    STATES_TOPIC,
    USER,
    FakeBroker,
    Message,
    details,
    devices,
    info,
    params_of,
    params_table,
    snapshot,
)

from ampio_mqtt import AmpioClient, ModuleFunction
from ampio_mqtt._protocol import (
    DEVICE_API_LIST_PAYLOAD,
    DEVICE_API_LIST_REQUEST,
    DEVICE_API_LIST_TOPIC,
)
from ampio_mqtt.logic import LogicSnapshot, SnapshotObject, dump_snapshot
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkEntry,
    LinkTable,
    TermSpec,
    build_record,
    decode_record,
    description_key,
    encode_record,
    link_table_from_entries,
    split_container,
)

API_TOPIC = f"ampio/control/{USER}/api"
ADMIN_CONFIG_REQUEST = f"ampio/control/{ADMIN_USER}/config"
LOCATIONS_TOPIC = f"ampio/fromDB/{ADMIN_USER}/config/locations"


def _parse(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    *argv: str,
    user: str = USER,
) -> argparse.Namespace:
    """The script's own ``parse_args`` over ``argv``, credentials filled."""
    monkeypatch.setattr(
        sys,
        "argv",
        [module.__name__, "--host", "h", "--username", user, "--password", "p", *argv],
    )
    return module.parse_args()


def _discovery(*rows: dict) -> list[Message]:
    """The restricted tier's four initial replies, so ``connect()`` completes."""
    return [
        Message(DATA_DEVICES_TOPIC, details(*rows).encode()),
        Message(
            PARAMS_DEVICES_TOPIC,
            params_table(*({"id": r["id"]} for r in rows)).encode(),
        ),
        Message(STATES_TOPIC, snapshot().encode()),
        Message(INFO_TOPIC, info(mac=1, userId="7").encode()),
    ]


# --- set_object.py ----------------------------------------------------------


async def test_set_object_sends_the_command_and_reports_the_state(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [
        *_discovery({"id": 64, "typ_komponentu": "flaga", "opis_menu": "Flag"}),
        Message(
            f"ampio/fromDB/{USER}/ob/64/state", b'{"state":"0","on":1789000000000}'
        ),
    ]
    a = _parse(monkeypatch, set_object, "--object-id", "64", "--on", "--watch", "0.01")
    assert await set_object.run(a, client_factory=broker.factory) == 0
    assert (API_TOPIC, b"/api/set/64/turnOn") in broker.published
    printed = capsys.readouterr().out
    assert "  state  ob/64 = 0" in printed
    assert "before: ob/64 = 0" in printed
    assert "after:  ob/64 = 0" in printed


async def test_set_object_reports_the_refusal_for_an_unknown_id(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = _discovery()
    a = _parse(monkeypatch, set_object, "--object-id", "999", "--on", "--watch", "0.01")
    assert await set_object.run(a, client_factory=broker.factory) == 1
    assert (API_TOPIC, b"/api/set/999/turnOn") not in broker.published
    printed = capsys.readouterr().out
    assert "refused: object 999 is not in the catalogue" in printed


async def test_set_object_reports_the_refused_object_rows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = _discovery(
        {"id": 10, "leafId": "", "opis_menu": "Lamp"},
        {"id": 11, "leafId": "1_11000209_257_2_0", "opis_menu": "Relay"},
    )
    a = _parse(monkeypatch, set_object, "--object-id", "10", "--on", "--watch", "0.01")
    assert await set_object.run(a, client_factory=broker.factory) == 1
    out = capsys.readouterr().out
    assert "no leaf: ob/10 Lamp" in out
    assert "unrecognized leaf: ob/11 Relay" in out


async def test_set_object_reports_a_mac_collision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reserved login gets the admin client from the shared session
    helper, so this tool meets the module door like the other two. The door
    refuses before the tool looks the object up, so the id does not matter."""
    broker = FakeBroker()
    broker.scripted_messages = _admin_discovery(
        {"id": 4, "mac": 0xBE82}, {"id": 5, "mac": 0xBE82}
    )
    a = _parse(
        monkeypatch,
        set_object,
        "--object-id",
        "10",
        "--on",
        "--watch",
        "0.01",
        user=ADMIN_USER,
    )
    assert await set_object.run(a, client_factory=broker.factory) == 1
    assert "mac collision: 0xBE82 on modules 4, 5" in capsys.readouterr().out


async def test_set_object_passes_a_raw_verb_and_its_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = _discovery({"id": 135})
    a = _parse(
        monkeypatch,
        set_object,
        "--object-id",
        "135",
        "--verb",
        "setValue",
        "--arg",
        "255",
        "--watch",
        "0.01",
    )
    assert await set_object.run(a, client_factory=broker.factory) == 0
    assert (API_TOPIC, b"/api/set/135/setValue/255") in broker.published


async def test_set_object_rejects_a_color_without_four_channels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = _parse(monkeypatch, set_object, "--object-id", "50", "--color", "1,2,3")
    with pytest.raises(SystemExit):
        await set_object.send(AmpioClient("h", username=USER), a)


@pytest.mark.parametrize(
    ("flag", "value", "expected"),
    [
        ("--ww", "200,64", b"/api/set/72/setWW/16584"),
        ("--ww-power", "0", b"/api/set/72/setWWPower/0"),
        ("--ww-coldness", "150", b"/api/set/72/setWWColdness/150"),
    ],
)
async def test_set_object_drives_a_cct_light(
    monkeypatch: pytest.MonkeyPatch, flag: str, value: str, expected: bytes
) -> None:
    """The two axes travel packed, so the flag takes them apart and the
    client packs them - the caller never writes `power | coldness<<8`."""
    broker = FakeBroker()
    broker.scripted_messages = _discovery({"id": 72, "typ_komponentu": "ledww"})
    a = _parse(
        monkeypatch, set_object, "--object-id", "72", flag, value, "--watch", "0.01"
    )
    assert await set_object.run(a, client_factory=broker.factory) == 0
    assert (API_TOPIC, expected) in broker.published


async def test_set_object_rejects_a_ww_without_both_axes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = _parse(monkeypatch, set_object, "--object-id", "72", "--ww", "200")
    with pytest.raises(SystemExit):
        await set_object.send(AmpioClient("h", username=USER), a)


# --- smoke_test.py ----------------------------------------------------------


async def test_smoke_test_prints_the_discovery_summary(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [
        *_discovery(
            {
                "id": 41,
                "typ_komponentu": "temp",
                "interpretacja": 1,
                "opis_menu": "Salon",
            }
        ),
        Message(
            f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"22.5","on":1789000000000}'
        ),
    ]
    a = _parse(monkeypatch, smoke_test, "--duration", "0.01")
    assert await smoke_test.run(a, client_factory=broker.factory) == 0
    printed = capsys.readouterr().out
    assert "  state  ob/41" in printed and "= 22.5" in printed
    assert "=== Client: AmpioClient ===" in printed
    assert "=== Objects: 1 (sensors: 1), modules: 0 ===" in printed
    assert "Salon" in printed


async def test_smoke_test_on_the_admin_account_counts_the_modules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reserved login gets the admin client, so the summary reports a
    module catalogue the same run on any other account cannot read."""
    broker = FakeBroker()
    broker.scripted_messages = _admin_discovery(PANEL)
    a = _parse(monkeypatch, smoke_test, "--duration", "0.01", user=ADMIN_USER)
    assert await smoke_test.run(a, client_factory=broker.factory) == 0
    printed = capsys.readouterr().out
    assert "=== Client: AmpioAdminClient ===" in printed
    assert "modules: 1 ===" in printed


async def test_smoke_test_reports_a_failed_connect(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.enter_errors = [RuntimeError("boom")]
    a = _parse(monkeypatch, smoke_test, "--duration", "0.01")
    assert await smoke_test.run(a, client_factory=broker.factory) == 1
    assert "FAILED to connect: Connection loop died: boom" in capsys.readouterr().out


async def test_smoke_test_reports_the_refused_object_rows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = _discovery(
        {"id": 10, "leafId": "", "opis_menu": "Lamp"},
        {"id": 11, "leafId": "1_11000209_257_2_0", "opis_menu": "Relay"},
    )
    a = _parse(monkeypatch, smoke_test, "--duration", "0.01")
    assert await smoke_test.run(a, client_factory=broker.factory) == 1
    out = capsys.readouterr().out
    assert "no leaf: ob/10 Lamp" in out
    assert "unrecognized leaf: ob/11 Relay" in out


async def test_smoke_test_reports_a_mac_collision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only the reserved login reads the module catalogue, so only that run
    can meet the door that refuses two rows on one mac."""
    broker = FakeBroker()
    broker.scripted_messages = _admin_discovery(
        {"id": 4, "mac": 0xBE82}, {"id": 5, "mac": 0xBE82}
    )
    a = _parse(monkeypatch, smoke_test, "--duration", "0.01", user=ADMIN_USER)
    assert await smoke_test.run(a, client_factory=broker.factory) == 1
    assert "mac collision: 0xBE82 on modules 4, 5" in capsys.readouterr().out


# --- modules.py -------------------------------------------------------------

PANEL = {
    "id": 16,
    "mac": 0xCB89,
    "typ_urzadzenia": 8,  # M-DOT-4
    "wersja_softu": 42,
    "nazwa_urzadzenia": "Sypialnia",
}
RELAY = {"id": 17, "mac": 0xBEEF, "typ_urzadzenia": 15}  # M-IN-8s


def _admin_discovery(*rows: dict) -> list[Message]:
    """The admin tier's five initial replies, so ``connect()`` completes."""
    return [
        Message(ADMIN_PARAMS_DEVICES_TOPIC, params_of().encode()),
        Message(ADMIN_DATA_DEVICES_TOPIC, details().encode()),
        Message(ADMIN_DEVICES_TOPIC, devices(*rows).encode()),
        Message(ADMIN_STATES_TOPIC, snapshot().encode()),
        Message(ADMIN_INFO_TOPIC, info(mac=1, userId="-1").encode()),
    ]


def _caps(*pairs: tuple[int, int]) -> str:
    """A ``supportedFunctions`` blob: 2 bytes per (function id, channel count)."""
    return base64.b64encode(bytes(b for pair in pairs for b in pair)).decode()


def _device_list(*devices_caps: tuple[int, str]) -> str:
    """A ``device_api/from/list`` reply carrying one entry per (mac, blob)."""
    return json.dumps(
        {
            "devices": [
                {"macProd": mac, "macUser": mac, "supportedFunctions": blob}
                for mac, blob in devices_caps
            ]
        }
    )


async def _answer_the_sweep(broker: FakeBroker, list_payload: str) -> None:
    """Feed each sweep reply after its request was published, as the broker would."""
    async with asyncio.timeout(1.0):
        while (ADMIN_CONFIG_REQUEST, b"locations") not in broker.published:
            await asyncio.sleep(0)
        broker.deliver(LOCATIONS_TOPIC, devices())
        while (
            DEVICE_API_LIST_REQUEST,
            DEVICE_API_LIST_PAYLOAD,
        ) not in broker.published:
            await asyncio.sleep(0)
        broker.deliver(DEVICE_API_LIST_TOPIC, list_payload)


async def _sweep(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict],
    list_payload: str,
    *argv: str,
) -> int:
    """Run the tool over ``rows`` with the sweep answered by ``list_payload``."""
    broker = FakeBroker()
    broker.scripted_messages = _admin_discovery(*rows)
    a = _parse(monkeypatch, modules, "--timeout", "1", *argv, user=ADMIN_USER)
    answer = asyncio.create_task(_answer_the_sweep(broker, list_payload))
    try:
        return await modules.run(a, client_factory=broker.factory)
    finally:
        await answer


def test_modules_list_functions_needs_no_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The name list is a local read, so it runs without a host."""
    monkeypatch.setattr(sys, "argv", ["modules", "--list-functions"])
    assert modules.main() == 0
    assert "BUZZER               9" in capsys.readouterr().out


async def test_modules_refuses_a_restricted_account(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No connection is made: the tier is decided by the username alone."""
    broker = FakeBroker()
    a = _parse(monkeypatch, modules, user=USER)
    assert await modules.run(a, client_factory=broker.factory) == 2
    assert "is not the admin account" in capsys.readouterr().out
    assert broker.published == []


async def test_modules_reports_the_refused_object_rows(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(
            ADMIN_PARAMS_DEVICES_TOPIC, params_table({"id": 10}, {"id": 11}).encode()
        ),
        Message(
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {"id": 10, "leafId": "", "opis_menu": "Lamp"},
                {"id": 11, "leafId": "1_11000209_257_2_0", "opis_menu": "Relay"},
            ).encode(),
        ),
        Message(ADMIN_DEVICES_TOPIC, devices().encode()),
        Message(ADMIN_STATES_TOPIC, snapshot().encode()),
        Message(ADMIN_INFO_TOPIC, info(mac=1, userId="-1").encode()),
    ]
    a = _parse(monkeypatch, modules, user=ADMIN_USER)
    assert await modules.run(a, client_factory=broker.factory) == 1
    out = capsys.readouterr().out
    assert "no leaf: ob/10 Lamp" in out
    assert "unrecognized leaf: ob/11 Relay" in out


async def test_modules_reports_a_mac_collision(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    broker = FakeBroker()
    broker.scripted_messages = _admin_discovery(
        {"id": 4, "mac": 0xBE82}, {"id": 5, "mac": 0xBE82}
    )
    a = _parse(monkeypatch, modules, user=ADMIN_USER)
    assert await modules.run(a, client_factory=broker.factory) == 1
    assert "mac collision: 0xBE82 on modules 4, 5" in capsys.readouterr().out


async def test_modules_prints_a_row_per_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await _sweep(
        monkeypatch,
        [PANEL],
        _device_list((0xCB89, _caps((ModuleFunction.BUZZER, 1)))),
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "sweep: 1 answered, 0 silent" in printed
    assert "  16  M-DOT-4        42      -      -   1" in printed
    assert "1 of 1 modules" in printed
    # The installer's module names are private until asked for.
    assert "Sypialnia" not in printed


async def test_modules_prints_the_module_name_on_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await _sweep(
        monkeypatch,
        [PANEL],
        _device_list((0xCB89, _caps((ModuleFunction.BUZZER, 1)))),
        "--show-names",
    )
    assert code == 0
    assert "Sypialnia" in capsys.readouterr().out


async def test_modules_filters_by_capability(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await _sweep(
        monkeypatch,
        [PANEL, RELAY],
        _device_list(
            (0xCB89, _caps((ModuleFunction.BUZZER, 1))),
            (0xBEEF, _caps((ModuleFunction.IN_BIN, 8))),
        ),
        "--function",
        "buzzer",
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "M-DOT-4" in printed
    assert "M-IN-8s" not in printed
    assert "1 of 2 modules" in printed


async def test_modules_rejects_an_unknown_capability_name(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await _sweep(
        monkeypatch, [PANEL], _device_list((0xCB89, _caps())), "--function", "nope"
    )
    assert code == 2
    assert "unknown function 'nope'; try --list-functions" in capsys.readouterr().out


async def test_modules_prints_one_capability_map(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An id the enum does not name still reads through under its number."""
    code = await _sweep(
        monkeypatch,
        [PANEL],
        _device_list((0xCB89, _caps((ModuleFunction.BUZZER, 1), (200, 3)))),
        "--module",
        "16",
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "row 16: M-DOT-4" in printed
    assert "  BUZZER               1" in printed
    assert "  unknown(200)         3" in printed


async def test_modules_reports_an_empty_row(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = await _sweep(
        monkeypatch, [PANEL], _device_list((0xCB89, _caps())), "--module", "99"
    )
    assert code == 1
    assert "no module on row 99" in capsys.readouterr().out


async def test_modules_watch_counts_the_modules_that_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fresh connection sees no reading: the server replays no such frame."""
    code = await _sweep(
        monkeypatch,
        [PANEL],
        _device_list((0xCB89, _caps())),
        "--watch",
        "0.01",
    )
    assert code == 0
    printed = capsys.readouterr().out
    assert "after  voltage  temperature  of 1" in printed
    assert "     0s        0            0" in printed


# --- sanitize_logic_records ----------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _record(**change: Any) -> ConditionRecord:
    """An invented record: a mac trigger with one term and a short action."""
    fields: dict[str, Any] = {
        "trigger": 0x0A0B0C,
        "broadcast_type": 0x37,
        "function": 0,
        "terms": [TermSpec(2, 3, 0x5A, 0x6B)],
        "destination": 0x40,
        "action_function": 5,
        "action_data": bytes([0x11, 0x22, 0x33]),
    }
    return build_record(**{**fields, **change})


def _entry(address: int, flags: int = 0, broadcast_type: int = 0x37) -> LinkEntry:
    """A link entry on ``address``, ``flags`` over bits 5-7 of byte 3."""
    return LinkEntry(
        address.to_bytes(4, "little")[:3]
        + bytes([flags | address >> 24, broadcast_type, 0x52])
    )


def _table(*entries: LinkEntry) -> bytes:
    return link_table_from_entries(entries).raw


def _device(
    *records: ConditionRecord,
    links: bytes = b"",
    protocol: int = 24,
    remainder: bytes = b"",
    mac: int = 0x3C4D,
) -> dict[str, object]:
    """A device entry with the fields a capture carries beside the logic."""
    blob = b"".join(encode_record(record) for record in records) + remainder
    return {
        "macProd": mac,
        "macUser": mac + 1,
        "typ": 7,
        "protocol": protocol,
        "name": _b64(b"Kuchnia"),
        "conditions": _b64(blob),
        "linkedConditions": _b64(links),
        "descriptions": _b64(b"\x0e\x00\x0b\x00\x01\x00\x00\x00\x00\x00Lamp"),
    }


def _row(key: str, row_id: int = 1) -> dict[str, object]:
    """A data table row with a description value."""
    body = json.dumps({"created": 1700000000000, "description": "Front door"})
    return {"id": row_id, "key": key, "type": 0, "value": _b64(body.encode())}


def _capture(
    *devices: dict[str, object], rows: Sequence[dict[str, object]] = ()
) -> LogicSnapshot:
    return LogicSnapshot(
        captured_at=datetime(2026, 12, 8, 9, 30, tzinfo=UTC),
        library="0.81.0",
        server_version="4.1.2",
        bundle=None,
        device_list={"devices": list(devices)},
        data={"List": list(rows), "Status": "OK", "Time": 1},
        flag_conditions={"List": [], "Status": "OK", "Time": 1},
        scenes={"List": []},
        objects=(SnapshotObject(5, "Hall light", "przekaznik", "leaf_0_3c4d_8_0_1"),),
    )


def _fixture(capture: LogicSnapshot) -> dict[str, Any]:
    text, _ = sanitize_logic_records.build(capture)
    document: dict[str, Any] = json.loads(text)
    return document


def _module_records(document: dict[str, Any], index: int) -> list[ConditionRecord]:
    blob = base64.b64decode(document["modules"][index]["conditions"])
    return [decode_record(raw) for raw in split_container(blob).records]


def _module_table(document: dict[str, Any], index: int) -> LinkTable:
    return LinkTable(base64.b64decode(document["modules"][index]["links"]))


ADDRESSES = {0: 0, 1: 1, 0x0A0B0C: 0x1000, 0x1A0B0C0D: 0x1001}


def test_the_sanitizer_keeps_the_flags_counts_and_types() -> None:
    record = _record(
        broadcast_type=0x99, extra_types=bytes([0x21, 0x22]), middle_function=9
    )
    record = replace(record, flags=record.flags | 0x08, extra_count=0x05)
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert (clean.flags, clean.extra_count) == (0x98, 0x05)
    assert (clean.broadcast_type, clean.extra_types) == (0x99, bytes([0x21, 0x22]))


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (bytes([0x00, 0x0A, 0x0B, 0x0C]), bytes([0x00, 0x00, 0x10, 0x00])),
        (bytes([0xBA, 0x0B, 0x0C, 0x0D]), bytes([0x80, 0x00, 0x10, 0x01])),
        (bytes([0x80, 0x00, 0x00, 0x01]), bytes([0x80, 0x00, 0x00, 0x01])),
        (bytes([0x20, 0x00, 0x00, 0x00]), bytes([0x00, 0x00, 0x00, 0x00])),
        (bytes([0xA0, 0x00, 0x00, 0x01]), bytes([0x80, 0x00, 0x00, 0x01])),
    ],
)
def test_the_sanitizer_remaps_a_mac_head_and_zeroes_its_undefined_bit(
    head: bytes, expected: bytes
) -> None:
    record = replace(_record(), head=head)
    assert sanitize_logic_records.sanitize_record(record, ADDRESSES).head == expected


@pytest.mark.parametrize(
    ("head", "expected"),
    [(0x40, 0x40), (0xC0, 0xC0), (0x7F, 0x40), (0xFF, 0xC0), (0x55, 0x40)],
)
def test_the_sanitizer_keeps_only_the_defined_bits_of_an_event_head(
    head: int, expected: int
) -> None:
    record = replace(_record(), head=bytes([head]))
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert clean.head == bytes([expected])


@pytest.mark.parametrize(
    ("link_byte", "expected"), [(0x13, 0x13), (0x03, 0x03), (0xF3, 0x13), (0x63, 0x03)]
)
def test_the_sanitizer_keeps_the_id_the_links_and_the_function(
    link_byte: int, expected: int
) -> None:
    record = _record(id=0xBEEF, links=bytes([3, 9, 14]), links_or=True, function=1)
    record = replace(record, link_byte=link_byte)
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert clean.id_bytes == bytes([0xEF, 0xBE])
    assert (clean.link_byte, clean.link_indices) == (expected, bytes([3, 9, 14]))
    assert clean.function == 1


@pytest.mark.parametrize(
    ("head", "function", "data"),
    [
        (b"", 0, bytes([0x23, 0x5A, 0x6B, 0x85, 0x7C, 0x8D])),
        (b"", 3, bytes([0x92, 0x34, 0x12, 0x78, 0x56])),
        (b"", 4, bytes([0x91, 0xFF, 0xFF, 0xFB, 0xFF])),
        (b"", 6, bytes([0x13, 0x24, 0x35, 0x46, 0x57, 0x68])),
        (b"", 7, bytes([0x19, 0x2A, 0x3B, 0x4C, 0x5D, 0x6E])),
        (b"", 0, b""),
        (b"", 5, b""),
        (b"", 8, b""),
        (b"", 9, b""),
        (bytes([0x40]), 2, bytes([0x82, 0xFF, 0xFF, 0x2C, 0x01])),
    ],
)
def test_the_sanitizer_keeps_the_trigger_data(
    head: bytes, function: int, data: bytes
) -> None:
    record = replace(
        _record(), head=head or _record().head, function=function, data=data
    )
    assert sanitize_logic_records.sanitize_record(record, ADDRESSES).data == data


@pytest.mark.parametrize(
    ("middle", "tail", "expected"),
    [
        (0, "", ""),
        (1, "a1 a2", "00 a2"),
        (2, "a1 a2 a3 a4", "00 00 a3 a4"),
        (3, "a1", "00"),
        (4, "", ""),
        (5, "a1 a2", "00 a2"),
        (7, "a1 a2 a3 a4", "00 00 a3 a4"),
        (8, "a1 a2 a3 a4 a5 a6", "00 00 00 a4 a5 a6"),
        (9, "a1", "a1"),
        (12, "", ""),
    ],
)
def test_the_sanitizer_keeps_the_middle_values_and_zeroes_the_rest_of_the_tail(
    middle: int, tail: str, expected: str
) -> None:
    record = replace(_record(), flags=middle << 4, tail=bytes.fromhex(tail))
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert clean.tail == bytes.fromhex(expected)


@pytest.mark.parametrize(
    ("action_head", "expected"),
    [
        (bytes([0x4A]), bytes([0x40])),
        (bytes([0x00]), bytes([0x00])),
        (bytes([0xE7]), bytes([0xE0])),
        (bytes([0xF7, 0x33]), bytes([0xF0, 0x33])),
        (bytes([0xF0, 0xC5]), bytes([0xF0, 0xC5])),
    ],
)
def test_the_sanitizer_zeroes_the_action_function_and_keeps_the_destination(
    action_head: bytes, expected: bytes
) -> None:
    record = replace(_record(), action_head=action_head)
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert clean.action_head == expected


@pytest.mark.parametrize("data", [b"", bytes([0x11]), bytes([0x11, 0x22, 0xFF] * 7)])
def test_the_sanitizer_zeroes_the_action_data(data: bytes) -> None:
    record = replace(_record(), action_data=data)
    clean = sanitize_logic_records.sanitize_record(record, ADDRESSES)
    assert clean.action_data == bytes(len(data))


def test_the_sanitizer_zeroes_the_container_remainder() -> None:
    record = _record()
    document = _fixture(_capture(_device(record, remainder=bytes([0x05, 0x99, 0xFF]))))
    blob = base64.b64decode(document["modules"][0]["conditions"])
    assert blob[len(encode_record(record)) :] == bytes(3)


@pytest.mark.parametrize(("flags", "kept"), [(0xE0, 0x80), (0x80, 0x80), (0x60, 0x00)])
def test_a_link_entry_keeps_its_negation_bit_broadcast_type_byte_and_bit(
    flags: int, kept: int
) -> None:
    entry = _entry(0x1A0B0C0D, flags=flags, broadcast_type=0x99)
    clean = sanitize_logic_records.sanitize_entry(entry, ADDRESSES)
    assert clean.raw == bytes([0x01, 0x10, 0x00, kept, 0x99, 0x52])
    assert (clean.address, clean.negated, clean.byte_number, clean.bit) == (
        0x1001,
        bool(kept),
        2,
        5,
    )


def test_a_key_loses_the_undefined_event_head_and_link_byte_bits() -> None:
    record = replace(_record(trigger=None, links=bytes([0])), head=bytes([0x7F]))
    record = replace(record, link_byte=0xE1)
    table = _table(_entry(0x0A0B0C, flags=0x80))
    key = description_key(record, LinkTable(table))
    document = _fixture(_capture(_device(record, links=table), rows=[_row(key)]))
    parsed = sanitize_logic_records.parse_key(document["keys"][0]["key"])
    assert (parsed.record.head, parsed.record.link_byte) == (bytes([0x40]), 0x01)
    found = _module_records(document, 0)[0]
    assert (found.head, found.link_byte) == (bytes([0x40]), 0x01)
    assert document["keys"][0]["key"] == description_key(
        found, _module_table(document, 0)
    )


def test_a_key_loses_the_undefined_bits_like_its_record() -> None:
    record = replace(_record(links=bytes([0])), head=bytes([0xA0, 0x0A, 0x0B, 0x0C]))
    table = _table(_entry(0x1A0B0C0D, flags=0xE0))
    key = description_key(record, LinkTable(table))
    document = _fixture(_capture(_device(record, links=table), rows=[_row(key)]))
    parsed = sanitize_logic_records.parse_key(document["keys"][0]["key"])
    assert parsed.record.head == bytes([0x80, 0x00, 0x10, 0x00])
    assert [entry.raw[3] for entry in parsed.links] == [0x80]
    found = _module_records(document, 0)[0]
    assert document["keys"][0]["key"] == description_key(
        found, _module_table(document, 0)
    )


def test_addresses_0_and_1_stay() -> None:
    zero, one = _record(trigger=0), _record(trigger=1)
    table = _table(_entry(0, flags=0x80), _entry(1))
    linked = _record(
        trigger=1, links=bytes([0, 1]), action_function=0, action_data=bytes(3)
    )
    key = description_key(linked, LinkTable(table))
    document = _fixture(_capture(_device(zero, one, links=table), rows=[_row(key)]))
    assert [r.address for r in _module_records(document, 0)] == [0, 1]
    assert _module_table(document, 0).raw == table
    assert document["keys"][0]["key"] == key


def test_one_address_maps_to_one_invented_address_in_heads_links_and_keys() -> None:
    record = _record(trigger=0x0A0B0C)
    table = _table(_entry(0x0A0B0C, flags=0x80))
    linked = _record(trigger=0x0A0B0C, links=bytes([0]), action_data=b"\x01")
    key = description_key(linked, LinkTable(table))
    document = _fixture(
        _capture(_device(record), _device(links=table), rows=[_row(key)])
    )
    assert _module_records(document, 0)[0].address == 0x1000
    entries = _module_table(document, 1).entries
    assert entries is not None and [e.address for e in entries] == [0x1000]
    parsed = sanitize_logic_records.parse_key(document["keys"][0]["key"])
    assert parsed.record.address == 0x1000
    assert [e.address for e in parsed.links] == [0x1000]


def test_addresses_are_numbered_heads_then_links_then_keys() -> None:
    first = _device(
        _record(trigger=0x0D0D0D), links=_table(_entry(0x0A0A0A), _entry(0x0D0D0D))
    )
    second = _device(
        _record(trigger=0x0B0B0B), links=_table(_entry(0x0E0E0E), _entry(1))
    )
    loose = _record(trigger=0x0C0C0C, links=bytes([0]))
    key = description_key(loose, LinkTable(_table(_entry(0x0F0F0F))))
    capture = sanitize_logic_records.read_capture(
        *sanitize_logic_records.read_snapshot(_capture(first, second, rows=[_row(key)]))
    )
    assert sanitize_logic_records.address_map(capture) == {
        0: 0,
        1: 1,
        0x0D0D0D: 0x1000,
        0x0B0B0B: 0x1001,
        0x0A0A0A: 0x1002,
        0x0E0E0E: 0x1003,
        0x0C0C0C: 0x1004,
        0x0F0F0F: 0x1005,
    }


def test_a_key_is_sanitized_exactly_like_its_record() -> None:
    record = _record(
        id=0x0405,
        links=bytes([1, 0]),
        middle_function=8,
        middle_seconds=60.0,
        destination=0x101,
        action_function=3,
    )
    record = replace(record, tail=bytes([0xA1, 0xA2, 0xA3]) + record.tail[3:])
    table = _table(_entry(0x1A0B0C0D, flags=0x80), _entry(0x0A0B0C))
    key = description_key(record, LinkTable(table))
    document = _fixture(_capture(_device(record, links=table), rows=[_row(key)]))
    found = _module_records(document, 0)[0]
    assert document["keys"] == [
        {
            "key": description_key(found, _module_table(document, 0)),
            "module": 0,
            "ordinal": 0,
        }
    ]
    addresses = {0: 0, 1: 1, 0x0A0B0C: 0x1000, 0x1A0B0C0D: 0x1001}
    clean = sanitize_logic_records.sanitize_record(record, addresses)
    entries = LinkTable(table).entries
    assert entries is not None
    clean_table = link_table_from_entries(
        [sanitize_logic_records.sanitize_entry(e, addresses) for e in entries]
    )
    assert document["keys"][0]["key"] == description_key(clean, clean_table)


def test_an_unmatched_key_is_sanitized_like_a_record() -> None:
    loose = _record(trigger=0x1A0B0C0D, id=9, links=bytes([0]), action_function=7)
    table = _table(_entry(0x0A0B0C))
    key = description_key(loose, LinkTable(table))
    document = _fixture(_capture(_device(_record()), rows=[_row(key)]))
    clean = sanitize_logic_records.sanitize_record(loose, ADDRESSES)
    clean_table = _table(
        sanitize_logic_records.sanitize_entry(_entry(0x0A0B0C), ADDRESSES)
    )
    assert document["keys"] == [
        {
            "key": description_key(clean, LinkTable(clean_table)),
            "module": None,
            "ordinal": None,
        }
    ]


def test_a_key_names_the_first_record_it_matched() -> None:
    record, other = _record(), _record(action_data=b"\x09")
    rows = [
        _row(description_key(other, LinkTable(b""))),
        _row("conditionGroup_2"),
        _row(description_key(record, LinkTable(b""))),
        _row(description_key(record, LinkTable(b"")), row_id=2),
    ]
    document = _fixture(
        _capture(_device(other), _device(), _device(record, record), rows=rows)
    )
    assert [(k["module"], k["ordinal"]) for k in document["keys"]] == [
        (0, 0),
        (1, 0),
        (1, 0),
    ]


def test_only_entries_with_conditions_or_links_become_modules() -> None:
    document = _fixture(
        _capture(
            _device(),
            _device(_record(), protocol=23),
            {"macProd": 9, "macUser": 9, "protocol": 24},
            _device(links=_table(_entry(0x0A0B0C)), protocol=25),
        )
    )
    assert [m["protocol"] for m in document["modules"]] == [23, 25]


def test_the_fixture_holds_only_blobs_links_protocols_and_keys() -> None:
    record = _record()
    key = description_key(record, LinkTable(b""))
    text, _ = sanitize_logic_records.build(
        _capture(_device(record), rows=[_row(key), _row("conditionGroup_1")])
    )
    document = json.loads(text)
    assert set(document) == {"modules", "keys"}
    assert set(document["modules"][0]) == {"protocol", "conditions", "links"}
    assert set(document["keys"][0]) == {"key", "module", "ordinal"}
    assert len(document["keys"]) == 1
    assert text == json.dumps(document, indent=2, sort_keys=True) + "\n"


@pytest.mark.parametrize(
    "raw",
    [
        bytes.fromhex("0a 08 80 41 10 00 82 ff 05 00"),  # a field past the tail
        bytes.fromhex("09 09 00 41 10 00 82 ff 05"),  # no action head
        bytes.fromhex("0b 0a 00 41 10 00 82 ff 05 00 f0"),  # a cut escaped head
    ],
)
def test_a_record_that_does_not_decode_is_refused(raw: bytes) -> None:
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(_capture(_device(remainder=raw)))
    assert caught.value.counts == {sanitize_logic_records.RECORD: 1}


@pytest.mark.parametrize(
    ("head", "function", "data"),
    [
        (b"", 0, bytes(4)),
        (b"", 1, bytes(5)),
        (b"", 2, bytes(3)),
        (b"", 5, bytes(7)),
        (b"", 6, bytes(5)),
        (b"", 7, bytes(7)),
        (b"", 6, b""),
        (b"", 7, b""),
        (b"", 6, bytes(6) + bytes(6)),
        (b"", 8, bytes(1)),
        (b"", 9, bytes(6)),
        (bytes([0x40]), 0, bytes(2)),
    ],
)
def test_trigger_data_that_does_not_parse_is_refused(
    head: bytes, function: int, data: bytes
) -> None:
    record = replace(
        _record(), head=head or _record().head, function=function, data=data
    )
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(_capture(_device(record)))
    assert caught.value.counts == {sanitize_logic_records.DATA: 1}


def test_a_protocol_25_module_with_conditions_is_refused() -> None:
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(_capture(_device(_record(), protocol=25)))
    assert caught.value.counts == {sanitize_logic_records.PROTOCOL: 1}


@pytest.mark.parametrize("size", [1, 5, 7, 13])
def test_a_link_table_that_is_not_well_formed_is_refused(size: int) -> None:
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(_capture(_device(links=bytes(size))))
    assert caught.value.counts == {sanitize_logic_records.LINKS: 1}


_TRIGGER = _b64(bytes.fromhex("00 00 0a 0b 0c 37 00 b2 5a 6b"))
_ACTION = _b64(bytes([0x40, 0, 0, 0]))


@pytest.mark.parametrize(
    "key",
    [
        f"0|{_TRIGGER}",  # no action part
        f"0|{_TRIGGER}|",  # an empty action part
        f"0|!!|{_ACTION}",  # not base64
        f"0|{_TRIGGER}|{_ACTION}_tmp",  # a suffix base64 does not hold
        f"0|{_TRIGGER}|{_ACTION}|{_b64(bytes(5))}",  # a short link part
        f"0|{_b64(bytes([0x80, 0x00]))}|{_ACTION}",  # a trigger past the tail
        f"0|{_TRIGGER}|{_b64(bytes(243))}",  # 255 bytes
        f"0|{_TRIGGER}|{_b64(bytes(260))}",  # past a length byte
    ],
)
def test_a_key_part_that_does_not_parse_is_refused(key: str) -> None:
    assert key.startswith("0|")
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(_capture(rows=[_row(key)]))
    assert caught.value.counts == {sanitize_logic_records.KEY: 1}


@pytest.mark.parametrize(
    ("function", "data"), [(0, bytes(4)), (6, b""), (7, b""), (7, bytes(5))]
)
def test_a_key_with_trigger_data_that_does_not_parse_is_refused(
    function: int, data: bytes
) -> None:
    bad = replace(_record(), function=function, data=data)
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(
            _capture(rows=[_row(description_key(bad, LinkTable(b"")))])
        )
    assert caught.value.counts == {sanitize_logic_records.DATA: 1}


def test_every_refusal_is_counted_by_kind() -> None:
    bad = replace(_record(), data=bytes(4))
    capture = _capture(
        _device(bad, bad, links=bytes(3)),
        _device(_record(), protocol=26),
        _device(_record(), links=bytes(7)),
        rows=[_row("0|!!|!!"), _row("0|")],
    )
    with pytest.raises(sanitize_logic_records.Refused) as caught:
        sanitize_logic_records.build(capture)
    assert caught.value.counts == {
        sanitize_logic_records.DATA: 2,
        sanitize_logic_records.LINKS: 2,
        sanitize_logic_records.PROTOCOL: 1,
        sanitize_logic_records.KEY: 2,
    }


def _run(tmp_path: Path, capture: LogicSnapshot) -> tuple[int, Path]:
    """Run the tool's ``main`` over ``capture`` and return its code and output path."""
    source = tmp_path / "snapshot.json"
    source.write_text(dump_snapshot(capture), encoding="utf-8")
    out = tmp_path / "logic_records.json"
    code = sanitize_logic_records.main(["--snapshot", str(source), "--out", str(out)])
    return code, out


def test_a_refusal_stops_the_tool_before_it_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = replace(_record(), data=bytes(4))
    code, out = _run(tmp_path, _capture(_device(bad, bad), rows=[_row("0|!!|!!")]))
    assert code == 1 and not out.exists()
    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines() == [
        f"refused: {sanitize_logic_records.KEY}: 1",
        f"refused: {sanitize_logic_records.DATA}: 2",
    ]


def test_a_key_that_meets_a_record_only_after_sanitizing_stops_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record = _record(action_data=b"\x05")
    stale = description_key(_record(action_data=b"\x06"), LinkTable(b""))
    code, out = _run(tmp_path, _capture(_device(record), rows=[_row(stale)]))
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (
        f"check failed: {sanitize_logic_records.UNMATCHED_KEY}\n"
    )


def test_a_key_that_misses_its_record_stops_the_tool(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def untouched(key: Any, addresses: Any) -> Any:
        return key

    monkeypatch.setattr(sanitize_logic_records, "sanitize_key", untouched)
    record = _record()
    key = description_key(record, LinkTable(b""))
    code, out = _run(tmp_path, _capture(_device(record), rows=[_row(key)]))
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (
        f"check failed: {sanitize_logic_records.MATCHED_KEY}\n"
    )


def test_the_leak_message_names_a_real_address_and_a_stray_one() -> None:
    assert sanitize_logic_records.LEAK == (
        "an address in the output is real, or not 0, 1 or invented"
    )


def test_a_real_address_in_the_output_stops_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capture = _capture(_device(_record(trigger=0x2000), _record(trigger=0x1000)))
    code, out = _run(tmp_path, capture)
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (f"check failed: {sanitize_logic_records.LEAK}\n")


def test_an_invented_address_that_is_a_device_mac_stops_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(tmp_path, _capture(_device(_record(trigger=0x2000), mac=0x1000)))
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (f"check failed: {sanitize_logic_records.LEAK}\n")


def test_an_address_neither_kept_nor_invented_stops_the_tool(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remap = sanitize_logic_records.sanitize_entry

    def stray(entry: LinkEntry, addresses: Any) -> LinkEntry:
        return LinkEntry(bytes([0x34, 0x12, 0x00]) + remap(entry, addresses).raw[3:])

    monkeypatch.setattr(sanitize_logic_records, "sanitize_entry", stray)
    capture = _capture(_device(_record(), links=_table(_entry(0x0A0B0C))))
    code, out = _run(tmp_path, capture)
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (f"check failed: {sanitize_logic_records.LEAK}\n")


def test_a_real_link_left_in_an_unmatched_key_stops_the_tool(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def record_only(key: Any, addresses: Any) -> Any:
        return replace(
            key, record=sanitize_logic_records.sanitize_record(key.record, addresses)
        )

    monkeypatch.setattr(sanitize_logic_records, "sanitize_key", record_only)
    loose = _record(trigger=0x0E0E0E, links=bytes([0]))
    key = description_key(loose, LinkTable(_table(_entry(0x0F0F0F))))
    code, out = _run(tmp_path, _capture(_device(_record()), rows=[_row(key)]))
    assert code == 1 and not out.exists()
    assert capsys.readouterr().err == (f"check failed: {sanitize_logic_records.LEAK}\n")


def _event(data: bytes, middle_function: int = 0) -> ConditionRecord:
    """An event record of broadcast function 2 holding ``data``."""
    record = _record(
        trigger=None, function=2, terms=[], middle_function=middle_function
    )
    return replace(record, data=data)


def _windows(
    *devices: dict[str, object], rows: Sequence[dict[str, object]] = ()
) -> int:
    _, report = sanitize_logic_records.build(_capture(*devices, rows=rows))
    return report.windows


def test_the_window_count_reads_the_little_endian_order() -> None:
    real = _record(trigger=0x0A0B0C0D)
    assert _windows(_device(real, _event(bytes([0x82, 0x0D, 0x0C, 0x0B, 0x0A])))) == 1


def test_the_window_count_reads_the_big_endian_order() -> None:
    real = _record(trigger=0x0A0B0C0D)
    assert _windows(_device(real, _event(bytes([0x82, 0x0A, 0x0B, 0x0C, 0x0D])))) == 1


@pytest.mark.parametrize(
    "data",
    [bytes([0x82, 0x0D, 0x0C, 0x0B, 0x2A]), bytes([0x82, 0x8A, 0x0B, 0x0C, 0x0D])],
)
def test_the_window_count_masks_the_flag_bits(data: bytes) -> None:
    real = _record(trigger=0x0A0B0C0D)
    assert _windows(_device(real, _event(data))) == 1


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"macProd": None}, TypeError),
        ({"macUser": None}, TypeError),
        ({"macUser": "3C4E"}, TypeError),
        ({"macUser": 15438.0}, TypeError),
    ],
)
def test_a_device_without_an_integer_mac_stops_the_tool(
    tmp_path: Path, change: dict[str, object], error: type[Exception]
) -> None:
    device = {**_device(_record()), **change}
    with pytest.raises(error):
        _run(tmp_path, _capture(device, {"macProd": 5, "macUser": 5}))
    assert not (tmp_path / "logic_records.json").exists()


@pytest.mark.parametrize("field", ["macProd", "macUser"])
def test_a_device_that_lacks_a_mac_stops_the_tool(tmp_path: Path, field: str) -> None:
    device = {key: value for key, value in _device().items() if key != field}
    with pytest.raises(KeyError, match=field):
        _run(tmp_path, _capture(_device(_record()), device))
    assert not (tmp_path / "logic_records.json").exists()


def test_the_window_count_reads_the_last_window_of_a_part() -> None:
    loose = _event(bytes([0x82, 0x0D, 0x0C, 0x0B, 0x0A]))
    key = description_key(loose, LinkTable(b""))
    device = _device(_record(), mac=0x0A0B0C0D)
    assert _windows(device, rows=[_row(key)]) == 1


def test_the_window_count_reads_the_key_parts() -> None:
    loose = _event(bytes([0x82, 0x0D, 0x0C, 0x0B, 0x0A]), middle_function=9)
    key = description_key(loose, LinkTable(b""))
    device = _device(_record(), mac=0x0A0B0C0D)
    assert _windows(device, rows=[_row(key)]) == 1


def test_the_window_count_reads_the_link_tables() -> None:
    table = _table(_entry(0x0A0B0C, flags=0x80))
    assert _windows(_device(links=table, mac=0x00100080)) == 1


def _failing_write(tmp_path: Path, old: str | None) -> subprocess.CompletedProcess[str]:
    """Run the tool in a child whose file size limit stops the fixture write."""
    source = tmp_path / "snapshot.json"
    source.write_text(dump_snapshot(_capture(_device(_record()))), encoding="utf-8")
    out = tmp_path / "logic_records.json"
    if old is not None:
        out.write_text(old, encoding="utf-8")

    def limit() -> None:
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (80, 80))

    tool = Path(sanitize_logic_records.__file__)
    return subprocess.run(
        [sys.executable, str(tool), "--snapshot", str(source), "--out", str(out)],
        preexec_fn=limit,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        check=False,
    )


@pytest.mark.parametrize("old", [None, "an earlier fixture\n"])
def test_a_failed_write_leaves_the_old_output_and_no_temporary_file(
    tmp_path: Path, old: str | None
) -> None:
    result = _failing_write(tmp_path, old)
    assert result.returncode != 0
    assert "File too large" in result.stderr
    out = tmp_path / "logic_records.json"
    assert (out.read_text(encoding="utf-8") if out.exists() else None) == old
    names = {"snapshot.json"} | (set() if old is None else {"logic_records.json"})
    assert {path.name for path in tmp_path.iterdir()} == names


def test_a_failed_replace_leaves_the_old_output_and_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "logic_records.json"
    out.write_text("an earlier fixture\n", encoding="utf-8")

    def refuse(source: object, target: object) -> None:
        raise OSError("no replace")

    monkeypatch.setattr(sanitize_logic_records.os, "replace", refuse)
    with pytest.raises(OSError, match="no replace"):
        _run(tmp_path, _capture(_device(_record())))
    assert out.read_text(encoding="utf-8") == "an earlier fixture\n"
    assert {path.name for path in tmp_path.iterdir()} == {
        "snapshot.json",
        "logic_records.json",
    }


def test_the_sanitizer_needs_both_flags(capsys: pytest.CaptureFixture[str]) -> None:
    for argv in ([], ["--snapshot", "s.json"], ["--out", "o.json"]):
        with pytest.raises(SystemExit) as caught:
            sanitize_logic_records.parse_args(argv)
        assert caught.value.code == 2
    assert "required" in capsys.readouterr().err


def test_the_sanitizer_help_gives_its_purpose_flags_and_an_example(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as caught:
        sanitize_logic_records.parse_args(["--help"])
    assert caught.value.code == 0
    printed = capsys.readouterr().out
    assert "sanitized copy" in printed
    zeroed = (
        "The action function, the action data, the tail bytes outside the middle "
        "values, the undefined flag bits and the container remainder become 0."
    )
    assert zeroed in " ".join(printed.split())
    assert sanitize_logic_records.__doc__ is not None
    assert zeroed in " ".join(sanitize_logic_records.__doc__.split())
    assert "--snapshot PATH" in printed and "--out PATH" in printed
    assert (
        "uv run python tools/sanitize_logic_records.py --snapshot snapshot.json "
        "--out tests/data/logic_records.json"
    ) in printed


def test_the_sanitizer_writes_the_fixture_and_prints_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    linked = _record(links=bytes([0]))
    table = _table(_entry(0x1A0B0C0D))
    rows = [
        _row(description_key(linked, LinkTable(table))),
        _row(description_key(_record(trigger=0x0F0F0F), LinkTable(b""))),
    ]
    capture = _capture(_device(_record(), linked, links=table), _device(), rows=rows)
    code, out = _run(tmp_path, capture)
    assert code == 0
    document = json.loads(out.read_text(encoding="utf-8"))
    assert [(k["module"], k["ordinal"]) for k in document["keys"]] == [
        (0, 1),
        (None, None),
    ]
    assert capsys.readouterr().out.splitlines() == [
        "modules: 1",
        "records: 2",
        "link entries: 1",
        "keys: 2 (1 matched, 1 unmatched)",
        "addresses remapped: 3",
        "real addresses and macs checked: 5",
        "leak check: passed",
        "real-address windows: 0",
    ]
