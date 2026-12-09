"""AmpioAdminClient.capture_logic(): the replies it keeps and how it fails."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import UTC
from typing import Any

import pytest
from conftest import (
    ADMIN_DATA_DEVICES_TOPIC,
    ADMIN_DEVICES_TOPIC,
    ADMIN_INFO_TOPIC,
    ADMIN_PARAMS_DEVICES_TOPIC,
    ADMIN_USER,
    FakeBroker,
    details,
    devices,
    feed,
    info,
    params_of,
)

import ampio_mqtt
from ampio_mqtt import AmpioAdminClient, AmpioConnectionError, AmpioTimeoutError
from ampio_mqtt._protocol import (
    DEVICE_API_LIST_PAYLOAD,
    DEVICE_API_LIST_REQUEST,
    DEVICE_API_LIST_TOPIC,
)
from ampio_mqtt.logic import SnapshotObject, dump_snapshot, load_snapshot

_CONFIG = f"ampio/control/{ADMIN_USER}/config"
_LIST_REQUEST = (DEVICE_API_LIST_REQUEST, DEVICE_API_LIST_PAYLOAD)
_REPLIES: dict[str, dict[str, Any]] = {
    "data": {
        "List": [{"id": 1, "key": "conditionGroup_1", "type": 0, "value": "e30="}],
        "Status": "OK",
        "Time": 1,
    },
    "flag_conditions": {
        "List": [
            {
                "id": 7,
                "nrFlagi": 60003,
                "wymuszenie": "zdarzenie",
                "akcja": "url_execute",
                "ipAddr": "http://example.invalid/hook",
                "wartosc": "",
                "value1": "",
            }
        ],
        "Status": "OK",
        "Time": 1,
    },
    "scenes": {
        "List": [
            {
                "id": 1,
                "parentId": -1,
                "sceneName": "Evening",
                "sceneIdent": "",
                "userName": "user",
                "active": 1,
                "lp": 0,
                "Actions": [],
                "Infos": [],
                "Schedules": [],
            }
        ]
    },
}
_LIST: dict[str, Any] = {
    "devices": [
        {
            "macProd": 0xCB89,
            "macUser": 0xCB89,
            "protocol": 23,
            "conditions": "AA==",
            "linkedConditions": "",
        }
    ]
}
_ROWS = (
    {
        "id": 70,
        "typ_komponentu": "roleta_procenty",
        "leafId": "0_cb89_5_0_0",
        "opis_menu": "Blind",
    },
    {
        "id": 64,
        "typ_komponentu": "przekaznik",
        "leafId": "0_cb89_257_2_0",
        "opis_menu": "Lamp",
    },
)


async def _client() -> tuple[AmpioAdminClient, FakeBroker]:
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of(*_ROWS))
    feed(client, ADMIN_DATA_DEVICES_TOPIC, details(*_ROWS))
    feed(client, ADMIN_DEVICES_TOPIC, devices({"id": 16, "mac": 0xCB89}))
    feed(client, ADMIN_INFO_TOPIC, info(serverVersion="4.1.2"))
    broker.published.clear()
    return client, broker


async def _published(
    broker: FakeBroker, request: tuple[str, bytes], count: int
) -> None:
    async with asyncio.timeout(1.0):
        while broker.published.count(request) < count:
            await asyncio.sleep(0)


async def _answer(
    client: AmpioAdminClient,
    broker: FakeBroker,
    *,
    table_callers: int = 1,
    list_callers: int = 1,
    tables: dict[str, dict[str, Any]] | None = None,
    device_list: bool = True,
) -> None:
    """Feed each reply once every caller has published its request.

    ``table_callers`` callers publish each table request and
    ``list_callers`` callers publish the device-list request.
    """
    for keyword, reply in (_REPLIES if tables is None else tables).items():
        await _published(broker, (_CONFIG, keyword.encode()), table_callers)
        feed(client, f"ampio/fromDB/{ADMIN_USER}/config/{keyword}", json.dumps(reply))
    if device_list:
        await _published(broker, _LIST_REQUEST, list_callers)
        feed(client, DEVICE_API_LIST_TOPIC, json.dumps(_LIST))


async def test_capture_logic_keeps_every_reply_verbatim() -> None:
    client, broker = await _client()
    try:
        answer = asyncio.create_task(_answer(client, broker))
        try:
            snapshot = await client.capture_logic(timeout=1.0)
        finally:
            await answer
        assert snapshot.data == _REPLIES["data"]
        assert snapshot.flag_conditions == _REPLIES["flag_conditions"]
        assert snapshot.scenes == _REPLIES["scenes"]
        assert snapshot.device_list == _LIST
        assert broker.published == [
            (_CONFIG, b"data"),
            (_CONFIG, b"flag_conditions"),
            (_CONFIG, b"scenes"),
            _LIST_REQUEST,
        ]
    finally:
        await client.disconnect()


async def test_capture_logic_records_the_catalogue_and_the_metadata() -> None:
    client, broker = await _client()
    try:
        answer = asyncio.create_task(_answer(client, broker))
        try:
            snapshot = await client.capture_logic(timeout=1.0)
        finally:
            await answer
        assert snapshot.objects == (
            SnapshotObject(
                id=64,
                name="Lamp",
                kind="przekaznik",
                leaf="leaf_0_cb89_257_2_0",
            ),
            SnapshotObject(
                id=70,
                name="Blind",
                kind="roleta_procenty",
                leaf="leaf_0_cb89_5_0_0",
            ),
        )
        assert snapshot.server_version == "4.1.2"
        assert snapshot.library == ampio_mqtt.__version__
        assert snapshot.bundle is None
        assert snapshot.captured_at.tzinfo is UTC
        assert snapshot.captured_at.microsecond == 0
        assert load_snapshot(dump_snapshot(snapshot)) == snapshot
    finally:
        await client.disconnect()


async def test_capture_logic_changes_nothing_the_client_holds() -> None:
    client, broker = await _client()
    try:
        events: list[Any] = []
        client.subscribe(events.append)
        objects_before = dict(client.objects)
        answer = asyncio.create_task(_answer(client, broker))
        try:
            await client.capture_logic(timeout=1.0)
        finally:
            await answer
        assert events == []
        assert client.last_sweep is None
        assert client.records == {}
        assert client.objects == objects_before
    finally:
        await client.disconnect()


def test_importing_the_client_does_not_load_the_logic_package() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, ampio_mqtt; print('ampio_mqtt.logic' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


async def test_capture_logic_without_server_info_records_no_version() -> None:
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        answer = asyncio.create_task(_answer(client, broker))
        try:
            snapshot = await client.capture_logic(timeout=1.0)
        finally:
            await answer
        assert snapshot.server_version is None
        assert snapshot.objects == ()
    finally:
        await client.disconnect()


async def test_two_captures_of_one_reply_share_no_state() -> None:
    client, broker = await _client()
    try:
        answer = asyncio.create_task(
            _answer(client, broker, table_callers=2, list_callers=2)
        )
        try:
            first, second = await asyncio.gather(
                client.capture_logic(timeout=1.0), client.capture_logic(timeout=1.0)
            )
        finally:
            await answer
        assert first.flag_conditions == second.flag_conditions
        first.flag_conditions["List"][0]["ipAddr"] = "changed"
        first.device_list["devices"].clear()
        assert second.flag_conditions == _REPLIES["flag_conditions"]
        assert second.device_list == _LIST
    finally:
        await client.disconnect()


async def test_a_capture_and_a_sweep_share_one_device_list_reply() -> None:
    client, broker = await _client()
    try:

        async def answer() -> None:
            await _published(broker, (_CONFIG, b"locations"), 1)
            feed(
                client,
                f"ampio/fromDB/{ADMIN_USER}/config/locations",
                json.dumps({"List": [{"id": 1, "opis_menu": "Hall"}]}),
            )
            # One caller publishes the table requests, and both publish
            # the device-list request.
            await _answer(client, broker, table_callers=1, list_callers=2)

        task = asyncio.create_task(answer())
        try:
            sweep, snapshot = await asyncio.gather(
                client.resolve_records(timeout=1.0), client.capture_logic(timeout=1.0)
            )
        finally:
            await task
        assert sweep.answered_macs == frozenset({0xCB89})
        assert snapshot.device_list == _LIST
    finally:
        await client.disconnect()


async def test_capture_logic_times_out_without_a_table_reply() -> None:
    client, _broker = await _client()
    try:
        with pytest.raises(AmpioTimeoutError, match="logic tables"):
            await client.capture_logic(timeout=0.05)
    finally:
        await client.disconnect()


async def test_capture_logic_times_out_without_the_device_list() -> None:
    client, broker = await _client()
    try:
        answer = asyncio.create_task(_answer(client, broker, device_list=False))
        try:
            with pytest.raises(AmpioTimeoutError, match="device list"):
                await client.capture_logic(timeout=0.2)
        finally:
            await answer
    finally:
        await client.disconnect()


async def test_a_refused_table_reply_ends_in_the_timeout() -> None:
    client, broker = await _client()
    try:
        refused = {**_REPLIES, "flag_conditions": {"Status": "OK"}}
        answer = asyncio.create_task(
            _answer(client, broker, tables=refused, device_list=False)
        )
        try:
            with pytest.raises(AmpioTimeoutError, match="logic tables"):
                await client.capture_logic(timeout=0.2)
        finally:
            await answer
    finally:
        await client.disconnect()


async def test_capture_logic_requires_a_connection() -> None:
    client = AmpioAdminClient("host")
    with pytest.raises(AmpioConnectionError):
        await client.capture_logic(timeout=0.05)
