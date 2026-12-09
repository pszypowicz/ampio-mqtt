"""Public client behavior over real MQTT sockets with synthetic M-SERV replies."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import shutil
import socket
import stat
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import aiomqtt
import pytest
from conftest import decodable, details, devices, info, params_table, snapshot

from ampio_mqtt import (
    AmpioAdminClient,
    AmpioAuthError,
    AmpioClient,
    AuthFailed,
    AvailabilityChanged,
    ObjectUpdated,
)
from ampio_mqtt._protocol import (
    DEVICE_API_LIST_PAYLOAD,
    DEVICE_API_LIST_REQUEST,
    DEVICE_API_LIST_TOPIC,
)
from ampio_mqtt.cli import _logic, build_parser
from ampio_mqtt.cli._bundle import FetchedBundle
from ampio_mqtt.cli._common import Connection
from ampio_mqtt.logic import (
    BundleRef,
    extract_catalogue,
    load_graph,
    load_snapshot,
    store_catalogue,
)

pytestmark = pytest.mark.mqtt
_HOST = "127.0.0.1"
_PASSWORD = "synthetic-test-password"
# The logic the admin capture reads: two modules that share the user mac of the
# configured module, and an integration with a URL to mask.
_DEVICE_LIST: dict[str, Any] = {
    "devices": [
        {"macProd": 0xC0DE, "macUser": 10, "protocol": 23, "conditions": "AA=="},
        {"macProd": 0xC0DF, "macUser": 10, "protocol": 23, "conditions": "AA=="},
    ]
}
_LOGIC_TABLES: dict[str, dict[str, Any]] = {
    "data": {"List": [{"id": 1, "key": "conditionGroup_1", "type": 0, "value": None}]},
    "flag_conditions": {
        "List": [
            {
                "id": 7,
                "nrFlagi": 60003,
                "wymuszenie": "zdarzenie",
                "akcja": "url_execute",
                "ipAddr": "http://example.invalid/hook",
                "wartosc": 0,
                "value1": "",
            }
        ]
    },
    "scenes": {"List": []},
}


class Broker:
    def __init__(self, directory: Path, executable: str, password_tool: str) -> None:
        self.directory = directory
        self.executable = executable
        self.password_tool = password_tool
        self.process: asyncio.subprocess.Process | None = None
        # Held open until the broker is spawned. A bind-then-close reservation
        # leaves the port free for any other process between the two, and the
        # loser of that race is a failed required check.
        self._reservation: socket.socket | None = socket.socket()
        self._reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._reservation.bind((_HOST, 0))
        self.port = self._reservation.getsockname()[1]
        self.password_file = directory / "passwords"
        self.configuration = directory / "mosquitto.conf"
        self.configuration.write_text(
            f"listener {self.port} {_HOST}\n"
            "allow_anonymous false\n"
            f"password_file {self.password_file}\n"
            "persistence false\n"
        )

    async def set_password(self, username: str, password: str) -> None:
        flags = ["-b"]
        if not self.password_file.exists():
            flags.append("-c")
        process = await asyncio.create_subprocess_exec(
            self.password_tool, *flags, str(self.password_file), username, password
        )
        assert await process.wait() == 0

    async def release_port(self) -> None:
        if self._reservation is not None:
            self._reservation.close()
            self._reservation = None

    async def start(self) -> None:
        await self.release_port()
        log_path = self.directory / "broker.log"
        with log_path.open("ab") as log:
            self.process = await asyncio.create_subprocess_exec(
                self.executable,
                "-c",
                str(self.configuration),
                stdout=log,
                stderr=log,
            )
        async with asyncio.timeout(5):
            while True:
                if self.process.returncode is not None:
                    pytest.fail(log_path.read_text())
                try:
                    _, writer = await asyncio.open_connection(_HOST, self.port)
                except OSError:
                    await asyncio.sleep(0.01)
                else:
                    writer.close()
                    await writer.wait_closed()
                    return

    async def stop(self) -> None:
        if self.process is not None and self.process.returncode is None:
            self.process.terminate()
            try:
                async with asyncio.timeout(5):
                    await self.process.wait()
            except TimeoutError:
                self.process.kill()
                await self.process.wait()

    def session(self, username: str = "u") -> aiomqtt.Client:
        return aiomqtt.Client(
            _HOST, port=self.port, username=username, password=_PASSWORD, timeout=3
        )

    def client(self, username: str = "u", password: str = _PASSWORD) -> AmpioClient:
        """The client class the account gets, as a consumer would pick it."""
        if username == "admin":
            return AmpioAdminClient(
                _HOST, password, port=self.port, reconnect_interval=0.1
            )
        return AmpioClient(
            _HOST,
            username,
            password,
            port=self.port,
            reconnect_interval=0.1,
        )


@pytest.fixture
async def broker(
    request: pytest.FixtureRequest, tmp_path: Path
) -> AsyncIterator[Broker]:
    if not request.config.getoption("--mqtt"):
        pytest.skip("Pass --mqtt to run local broker integration tests")
    executable = shutil.which("mosquitto")
    password_tool = shutil.which("mosquitto_passwd")
    if executable is None or password_tool is None:
        pytest.fail("--mqtt requires mosquitto and mosquitto_passwd on PATH")
    instance = Broker(tmp_path, executable, password_tool)
    try:
        await instance.set_password("u", _PASSWORD)
        await instance.set_password("admin", _PASSWORD)
        await instance.start()
        yield instance
    finally:
        await instance.stop()
        await instance.release_port()


@contextlib.asynccontextmanager
async def responding(
    broker: Broker, username: str = "u", *, state: str | None = "0"
) -> AsyncIterator[aiomqtt.Client]:
    row = {
        "id": 5,
        "typ_komponentu": "flaga",
        "leafId": "0_a_76_0_0",
        "funkcja": 1,
    }
    control, replies = f"ampio/control/{username}", f"ampio/fromDB/{username}"
    table = {
        (f"{control}/info", ""): (
            f"{replies}/data/info",
            info(userId=-1 if username == "admin" else 7, serverVersion="1865"),
        ),
        (f"{control}/states", ""): (
            f"{replies}/data/states",
            snapshot()
            if state is None
            else snapshot(
                {
                    "id": 5,
                    "stan_json": json.dumps(
                        {"state": state, "on": 1000 if state == "0" else 2000}
                    ),
                }
            ),
        ),
        (f"{control}/config", "devices"): (
            f"{replies}/config/devices",
            devices({"id": 2, "mac": 10}),
        ),
        (f"{control}/data", "devices"): (f"{replies}/data/devices", details(row)),
        (f"{control}/data", "params_devices"): (
            f"{replies}/data/params_devices",
            params_table({"id": 5}),
        ),
        **{
            (f"{control}/config", name): (
                f"{replies}/config/{name}",
                json.dumps(reply),
            )
            for name, reply in _LOGIC_TABLES.items()
        },
        (DEVICE_API_LIST_REQUEST, DEVICE_API_LIST_PAYLOAD.decode()): (
            DEVICE_API_LIST_TOPIC,
            json.dumps(_DEVICE_LIST),
        ),
    }
    async with broker.session(username) as session:
        await session.subscribe(f"{control}/+", qos=1)
        await session.subscribe(DEVICE_API_LIST_REQUEST, qos=1)

        async def respond() -> None:
            async for message in session.messages:
                key = (str(message.topic), message.payload.decode())
                if key in table:
                    topic, payload = table[key]
                    await session.publish(topic, payload, qos=1)

        task = asyncio.create_task(respond())
        try:
            yield session
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


@pytest.mark.parametrize("username", ["u", "admin"])
async def test_discovery_and_live_updates(broker: Broker, username: str) -> None:
    client = broker.client(username)
    changed = asyncio.Event()

    def on_object(event: ObjectUpdated) -> None:
        if event.object.state == "1":
            changed.set()

    client.subscribe(on_object, of=ObjectUpdated)
    try:
        async with responding(broker, username) as session:
            assert await client.connect(timeout=3, discovery_timeout=3)
            assert client.objects[5].state == "0"
            assert client.server_info is not None
            assert client.server_info.mac == 1
            assert (
                client.diagnostics_snapshot()["connection"]["subscribe_failures"] == {}
            )
            if username == "admin":
                assert client.modules[2].mac == 10
            await session.publish(
                f"ampio/fromDB/{username}/ob/5/state",
                json.dumps({"state": "1", "on": 1789000000000}),
                qos=1,
            )
            await asyncio.wait_for(changed.wait(), 3)
            assert client.objects[5].is_on
    finally:
        await client.disconnect()


async def test_reconnect_after_broker_restart(broker: Broker) -> None:
    client = broker.client()
    offline, online, changed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    def on_availability(event: AvailabilityChanged) -> None:
        (online if event.available else offline).set()

    def on_object(event: ObjectUpdated) -> None:
        if event.object.state == "1":
            changed.set()

    client.subscribe(on_availability, of=AvailabilityChanged)
    client.subscribe(on_object, of=ObjectUpdated)
    try:
        async with responding(broker):
            assert await client.connect(timeout=3, discovery_timeout=3)
        await broker.stop()
        await asyncio.wait_for(offline.wait(), 3)
        assert not client.available
        online.clear()
        await broker.start()
        async with responding(broker) as session:
            await asyncio.wait_for(online.wait(), 3)
            await session.publish(
                "ampio/fromDB/u/ob/5/state",
                json.dumps({"state": "1", "on": 1789000000000}),
                qos=1,
            )
            await asyncio.wait_for(changed.wait(), 3)
            assert client.available
            assert client.diagnostics_snapshot()["connection"]["reconnect_count"] >= 1
    finally:
        await client.disconnect()


async def test_initial_auth_rejection(broker: Broker) -> None:
    client = broker.client(password="incorrect-test-password")
    try:
        with pytest.raises(AmpioAuthError):
            await client.connect(timeout=3, discovery_timeout=3)
        assert not client.available
    finally:
        await client.disconnect()


async def test_auth_rejection_after_broker_restart(broker: Broker) -> None:
    client = broker.client()
    rejected = asyncio.Event()
    transitions: list[bool | str] = []
    client.subscribe(
        lambda event: transitions.append(event.available), of=AvailabilityChanged
    )

    def on_auth(event: AuthFailed) -> None:
        transitions.append("auth")
        rejected.set()

    client.subscribe(on_auth, of=AuthFailed)
    try:
        async with responding(broker):
            assert await client.connect(timeout=3, discovery_timeout=3)
        await broker.stop()
        await broker.set_password("u", "replacement-test-password")
        await broker.start()
        await asyncio.wait_for(rejected.wait(), 3)
        # The order is the point, not the count: the session came up, went
        # down with the broker, and ended on the rejection. A reconnect that
        # flaps twice on the way is not a failure of this behavior.
        assert transitions[0] is True
        assert transitions[-1] == "auth"
        assert transitions.count("auth") == 1
        assert False in transitions
        assert not client.available
    finally:
        await client.disconnect()


async def test_retained_raw_state_is_replayed_without_live_health(
    broker: Broker,
) -> None:
    client = broker.client("admin")
    try:
        async with responding(broker, "admin", state=None) as session:
            await session.publish("ampio/from/A/state/f/1", "1", qos=1, retain=True)
            assert await client.connect(timeout=3, discovery_timeout=3)
            assert client.objects[5].is_on
            assert client.modules[2].last_seen is None
    finally:
        await client.disconnect()


async def test_logic_snapshot_writes_a_snapshot_over_a_real_broker(
    broker: Broker, tmp_path: Path
) -> None:
    bundle = (Path(__file__).parent / "data" / "mini_bundle.js").read_bytes()
    fetched = FetchedBundle(
        asset="index-Ab12_c.js", data=bundle, sha256=hashlib.sha256(bundle).hexdigest()
    )
    out = tmp_path / "snapshot.json"
    args = build_parser().parse_args(
        ["logic", "snapshot", "--out", str(out), "--cache-dir", str(tmp_path / "cache")]
    )
    conn = Connection(host=_HOST, port=broker.port, username=None, password=_PASSWORD)
    async with responding(broker, "admin"):
        code = await asyncio.to_thread(
            _logic.run_snapshot, args, conn, {}, fetch=lambda _host: fetched
        )
    assert code == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    captured = load_snapshot(out.read_text(encoding="utf-8"))
    assert captured.bundle == BundleRef(asset=fetched.asset, sha256=fetched.sha256)
    assert captured.device_list == _DEVICE_LIST
    assert captured.flag_conditions == _LOGIC_TABLES["flag_conditions"]
    assert [obj.id for obj in captured.objects] == [5]


async def test_logic_analyze_writes_its_three_files(
    broker: Broker, tmp_path: Path
) -> None:
    bundle = (Path(__file__).parent / "data" / "mini_bundle.js").read_bytes()
    fetched = FetchedBundle(
        asset="index-Ab12_c.js", data=bundle, sha256=hashlib.sha256(bundle).hexdigest()
    )
    cache, out_dir = tmp_path / "cache", tmp_path / "analysis"
    store_catalogue(cache, decodable(extract_catalogue(bundle)))
    args = build_parser().parse_args(
        ["logic", "analyze", "--out-dir", str(out_dir), "--cache-dir", str(cache)]
    )
    conn = Connection(host=_HOST, port=broker.port, username=None, password=_PASSWORD)
    async with responding(broker, "admin"):
        code = await asyncio.to_thread(
            _logic.run_analyze, args, conn, {}, fetch=lambda _host: fetched
        )
    assert code == 0
    names = ("findings.json", "graph.json", "snapshot.json")
    assert sorted(path.name for path in out_dir.iterdir()) == list(names)
    for name in names:
        assert stat.S_IMODE((out_dir / name).stat().st_mode) == 0o600
    captured = load_snapshot((out_dir / "snapshot.json").read_text(encoding="utf-8"))
    assert captured.bundle == BundleRef(asset=fetched.asset, sha256=fetched.sha256)
    assert captured.device_list == _DEVICE_LIST
    assert captured.flag_conditions == _LOGIC_TABLES["flag_conditions"]
    assert [obj.id for obj in captured.objects] == [5]
    graph = load_graph((out_dir / "graph.json").read_text(encoding="utf-8")).document
    assert graph["revealed"] is False
    assert [module["mac"] for module in graph["modules"]] == ["0xC0DE", "0xC0DF"]
    (integration,) = graph["integrations"]
    assert integration["fields"] == {"url": "http://example.invalid/***"}
    findings = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    assert (findings["schema"], findings["graph"]) == (
        "ampio-logic-findings/1",
        {"revealed": False},
    )
    codes = {finding["code"] for finding in findings["findings"]}
    assert {"mac-collision", "orphan-integration"} <= codes
