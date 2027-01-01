"""Tests covering the AmpioClient connection lifecycle.

These tests inject a scripted FakeBroker through the ``mqtt_client_factory``
transport seam so the connect/subscribe/publish/messages path can be
exercised without a real broker. They cover:
- the ``AmpioClient.check_connection`` config-flow helper,
- ``refresh()`` / ``fetch_*`` raising when disconnected,
- ``disconnect()`` cancelling the runner cleanly,
- ``connect()`` driving a successful discovery via scripted broker messages,
- a runtime credential rejection reaching the auth-failure listener while a
  transient outage does not.
"""

from __future__ import annotations

import asyncio
import gc
import json
import logging
import sys
import threading
from typing import Self

import aiomqtt
import pytest
from conftest import (
    ADMIN_DATA_DEVICES_TOPIC,
    ADMIN_DEVICES_TOPIC,
    ADMIN_INFO_TOPIC,
    ADMIN_MD5_DEVICES_TOPIC,
    ADMIN_MD5_PARAMS_DEVICES_TOPIC,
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
    catalogue,
    details,
    devices,
    feed,
    info,
    make_admin_client,
    make_client,
    params_of,
    params_table,
    snapshot,
)
from paho.mqtt.enums import MQTTErrorCode
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.reasoncodes import ReasonCode

from ampio_mqtt import (
    AccessTier,
    AmpioAdminClient,
    AmpioClient,
    AmpioConnectionError,
    AmpioNotConfigured,
    AmpioTimeoutError,
    AuthFailed,
    AvailabilityChanged,
    ClientEvent,
    ConnectionDied,
    ModuleUpdated,
    NotConfigured,
    ObjectAdded,
    ObjectRemoved,
    ObjectUpdated,
)
from ampio_mqtt._connection import _is_auth_error, _mqtt_client
from ampio_mqtt._protocol import MODULE_STATES_TOPIC
from ampio_mqtt.errors import AmpioAuthError

# The retained raw state tree, hardcoded so the QoS split cannot recompute
# its own expectation from the wildcard constants.
RAW_STATE_FILTERS = {
    "ampio/from/+/state/f/+",
    "ampio/from/+/state/i/+",
    "ampio/from/+/state/o/+",
    "ampio/from/+/state/a/+",
    # The color-temperature broadcast is retained too, so it joins the
    # QoS 0 group rather than the acknowledged live leg.
    "ampio/from/+/b/62",
    "ampio/from/+/b/63",
}


def _auth_rejection(name: str = "Not authorized") -> aiomqtt.MqttCodeError:
    """A CONNACK rejection the way aiomqtt >= 2.2 raises it: a coded error
    carrying the v5 ReasonCode paho's VERSION2 callbacks normalize to."""
    return aiomqtt.MqttCodeError(ReasonCode(PacketTypes.CONNACK, name))


# --- AmpioClient.check_connection ------------------------------------------


async def test_check_connection_returns_server_info_on_happy_path() -> None:
    """Messages on other topics are skipped until the info topic arrives."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message("unrelated/topic", b"junk"),
        Message(
            INFO_TOPIC, json.dumps({"Results": {"mac": 42, "userId": "-1"}}).encode()
        ),
    ]
    info = await AmpioClient.check_connection(
        "h", USER, "p", info_timeout=1, mqtt_client_factory=broker.factory
    )
    assert info.mac == 42
    assert info.access_tier is AccessTier.ADMIN
    assert INFO_TOPIC in broker.subscribed
    # The M-SERV publishes at QoS 1; a QoS 0 subscription would let the
    # broker downgrade its delivery leg to at-most-once (#65).
    assert broker.subscribed_qos == [1]
    # The info request publish was sent with an empty body, acknowledged by
    # the broker (QoS 1, #68).
    assert (f"ampio/control/{USER}/info", b"") in broker.published
    assert broker.published_qos == [1]


async def test_check_connection_reports_a_restricted_account_before_setup() -> None:
    """A config flow can reject a non-admin account at validation time (#59).

    An app-created user carries its positive users-table row id; only the
    reserved `admin` login reports the pseudo-user -1.
    """
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(
            INFO_TOPIC, json.dumps({"Results": {"mac": 42, "userId": "4"}}).encode()
        )
    ]
    info = await AmpioClient.check_connection(
        "h", USER, "p", info_timeout=1, mqtt_client_factory=broker.factory
    )
    assert info.user_id == 4
    assert info.access_tier is AccessTier.RESTRICTED


async def test_check_connection_raises_timeout_when_info_never_arrives() -> None:
    """A broker that connects but never replies raises AmpioTimeoutError.

    The timeout error subclasses AmpioConnectionError, so a consumer that
    lumps all connection problems together keeps working while one that wants
    "try again" semantics can catch the subclass first (#54).
    """
    broker = FakeBroker()
    with pytest.raises(AmpioTimeoutError):
        await AmpioClient.check_connection(
            "h", USER, "p", info_timeout=0.1, mqtt_client_factory=broker.factory
        )


async def test_check_connection_maps_identityless_info_reply_to_timeout() -> None:
    """A reply without the server identity is unparseable: the config flow
    needs `server_key` for its unique id, so it gets the retryable shape
    instead of an info it cannot scope by."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(INFO_TOPIC, json.dumps({"Results": {}}).encode())
    ]
    with pytest.raises(AmpioTimeoutError):
        await AmpioClient.check_connection(
            "h", USER, "p", info_timeout=1, mqtt_client_factory=broker.factory
        )


async def test_check_connection_maps_unparseable_info_reply_to_timeout() -> None:
    """A corrupt reply gets the same retryable shape as silence."""
    broker = FakeBroker()
    broker.scripted_messages = [Message(INFO_TOPIC, b"not json at all")]
    with pytest.raises(AmpioTimeoutError):
        await AmpioClient.check_connection(
            "h", USER, "p", info_timeout=1, mqtt_client_factory=broker.factory
        )


async def test_check_connection_raises_auth_error_on_bad_credentials() -> None:
    broker = FakeBroker()
    broker.enter_errors = [_auth_rejection()]
    with pytest.raises(AmpioAuthError):
        await AmpioClient.check_connection(
            "h", USER, "bad", info_timeout=0.1, mqtt_client_factory=broker.factory
        )


async def test_check_connection_raises_connection_error_on_transport_failure() -> None:
    broker = FakeBroker()
    broker.enter_errors = [aiomqtt.MqttError("Connection refused")]
    with pytest.raises(AmpioConnectionError):
        await AmpioClient.check_connection(
            "h", USER, "p", info_timeout=0.1, mqtt_client_factory=broker.factory
        )


# --- discovery requests when disconnected ---------------------------------


async def test_refresh_raises_when_disconnected() -> None:
    client = AmpioClient("h", username=USER)
    with pytest.raises(AmpioConnectionError):
        await client.refresh()


async def test_a_restricted_client_requests_only_its_pair() -> None:
    """A non-admin login never publishes the config requests the M-SERV
    would not answer for it - from the first connect, not after a
    tier-settling round trip."""
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        assert sorted(p for _t, p in broker.published) == [
            b"",  # info
            b"",  # states
            b"devices",  # data catalogue
            b"params_devices",
        ]
        assert all(
            t.endswith(("/data", "/states", "/info")) for t, _p in broker.published
        )
        broker.published.clear()
        await client.refresh()
        assert sorted(p for _t, p in broker.published) == [
            b"",
            b"",
            b"devices",
            b"params_devices",
        ]
    finally:
        await client.disconnect()


async def test_an_admin_client_requests_the_module_list_and_the_data_pair() -> None:
    """The admin login requests its own module list alongside the object
    catalogue pair. Neither reaches the client without a request at
    connect time. Every refresh must re-request both."""
    broker = FakeBroker()
    client = make_admin_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        broker.published.clear()
        await client.refresh()
        assert sorted(p for _t, p in broker.published) == [
            b"",  # info
            b"",  # states
            b"devices",  # module list
            b"devices",  # object catalogue
            b"params_devices",
        ]
        assert all(
            t.endswith(("/config", "/data", "/states", "/info"))
            for t, _p in broker.published
        )
    finally:
        await client.disconnect()


def test_initial_endpoints_follow_the_endpoint_tables_order() -> None:
    """The admin login's initial-discovery set is the five served endpoints
    in the endpoint table's order, and a standard account's is the four it
    is served, in the same order."""
    broker = FakeBroker()
    admin = make_admin_client(broker)
    client = make_client(broker)
    assert admin._initial_endpoints == (
        "devices",
        "states",
        "info",
        "data_devices",
        "params_devices",
    )
    assert client._initial_endpoints == (
        "states",
        "info",
        "data_devices",
        "params_devices",
    )


# --- disconnect() and connect() lifecycle -----------------------------------------


async def test_disconnect_cancels_a_runner_sleeping_in_backoff() -> None:
    """disconnect() returns promptly while the loop sleeps in reconnect backoff."""
    broker = FakeBroker()
    broker.stream_error = aiomqtt.MqttError("connection lost")
    client = make_client(broker, reconnect_interval=3600)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    await asyncio.sleep(0.05)  # the drop has happened; the loop is in backoff
    async with asyncio.timeout(1.0):
        await client.disconnect()
    assert client.available is False


async def test_second_connect_recycles_the_connection_loop() -> None:
    """connect() on a running client closes the previous loop first - two
    loops would share one client id and steal the session from each other
    on every reconnect."""
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    first_session_subscribes = len(broker.subscribed)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        # Exactly one more session's worth of subscribes: the first loop
        # was closed, not left reconnecting alongside the second.
        assert len(broker.subscribed) == 2 * first_session_subscribes
        assert client.available is True
    finally:
        await client.disconnect()
    assert client._connection._runner is None


async def test_stats_cover_the_current_run_only() -> None:
    """A deliberate disconnect()/connect() is not a reconnect: the counters restart
    with the run, so a diagnostics blob never reads a consumer-initiated
    restart as flapping."""
    broker = FakeBroker()
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    first_started_at = client.diagnostics_snapshot()["connection"]["started_at"]
    assert first_started_at is not None
    assert client.diagnostics_snapshot()["connection"]["reconnect_count"] == 0
    await client.disconnect()
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        assert client.diagnostics_snapshot()["connection"]["reconnect_count"] == 0
        assert client.diagnostics_snapshot()["connection"]["started_at"] is not None
        assert (
            client.diagnostics_snapshot()["connection"]["started_at"]
            >= first_started_at
        )
    finally:
        await client.disconnect()


async def test_concurrent_connects_serialize_and_the_survivor_stays_up() -> None:
    """Overlapping connect() calls run one after another. Unserialized, the
    first caller's connect-timeout teardown would kill the runner the
    second caller had just successfully started, returning success on a
    dead connection."""
    broker = FakeBroker()
    broker.enter_delay = 0.2
    client = make_client(broker)
    first = asyncio.create_task(client.connect(timeout=0.05, discovery_timeout=0.01))
    await asyncio.sleep(0)  # let the first call take the lifecycle lock
    second = asyncio.create_task(client.connect(timeout=2.0, discovery_timeout=0.01))
    results = await asyncio.gather(first, second, return_exceptions=True)
    try:
        # The first call's 0.05 s budget cannot cover the 0.2 s connect;
        # the second call's can, and its session must survive the first
        # call's teardown.
        assert isinstance(results[0], AmpioConnectionError)
        assert results[1] is False  # connected; only discovery timed out
        assert client.available is True
    finally:
        await client.disconnect()


async def test_canceled_connect_stops_the_attempt_and_allows_a_fresh_connect() -> None:
    """Canceling the first connection stops transport work before returning."""
    entered = asyncio.Event()
    released = asyncio.Event()
    exited = asyncio.Event()

    class GatedBroker(FakeBroker):
        async def __aenter__(self) -> Self:
            entered.set()
            try:
                await released.wait()
                return await super().__aenter__()
            finally:
                exited.set()

    broker = GatedBroker()
    client = make_client(broker)
    task = asyncio.create_task(client.connect(timeout=30.0))
    try:
        async with asyncio.timeout(2.0):
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert exited.is_set()
        assert client.available is False
        assert broker.subscribed == []
        assert broker.published == []

        released.set()
        await client.connect(timeout=2.0, discovery_timeout=0.01)
        assert client.available is True
        assert broker.published
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_a_connect_after_one_canceled_at_the_close_stays_connected() -> None:
    """The session that follows is up, and the old one closes undisturbed."""
    broker = FakeBroker()
    broker.exit_delay = 0.05
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    changes: list[AvailabilityChanged] = []
    client.subscribe(changes.append, of=AvailabilityChanged)
    try:
        second = asyncio.create_task(client.connect(timeout=2.0))
        await asyncio.sleep(0.01)  # the old session closes now
        second.cancel()
        with pytest.raises(asyncio.CancelledError):
            await second
        await client.connect(timeout=2.0, discovery_timeout=0.01)
        await asyncio.sleep(1)
        assert client.available is True
        assert [change.available for change in changes] == [True]
        await client.refresh()
        assert broker.clean_exits == 1
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_a_disconnect_after_a_canceled_one_waits_for_the_close() -> None:
    broker = FakeBroker()
    broker.exit_delay = 0.05
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    first = asyncio.create_task(client.disconnect())
    await asyncio.sleep(0.01)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await client.disconnect()
    assert broker.clean_exits == 1
    assert client.available is False


async def test_canceled_discovery_wait_stops_the_session_and_the_refresh() -> None:
    """Canceling connect() while discovery is filling stops the session and the
    periodic refresh, neither of which the caller still holds a handle on."""
    broker = FakeBroker()
    client = make_client(broker, refresh_interval=0.01)
    waiting = asyncio.Event()

    async def never_completes(*, timeout: float = 8.0) -> bool:
        # Pins the cancel to the window after open() returned and after the
        # refresh task was created, which no timing loop can hit reliably.
        waiting.set()
        await asyncio.Event().wait()
        return True

    client.wait_for_initial_discovery = never_completes  # type: ignore[method-assign]
    task = asyncio.create_task(client.connect(timeout=2.0, discovery_timeout=30.0))
    try:
        async with asyncio.timeout(2.0):
            await waiting.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert client.available is False
        settled = len(broker.published)
        await asyncio.sleep(0.1)
        assert len(broker.published) == settled
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.disconnect()


async def test_disconnect_during_connect_aborts_the_connect_promptly() -> None:
    """disconnect() while connect() is mid-connect wakes the connect wait instead
    of leaving it to run out its full timeout budget."""
    broker = FakeBroker()
    broker.enter_delay = 30.0
    client = make_client(broker)
    task = asyncio.create_task(client.connect(timeout=30.0))
    await asyncio.sleep(0.05)
    loop = asyncio.get_running_loop()
    stopping = loop.time()
    await client.disconnect()
    with pytest.raises(AmpioConnectionError):
        await task
    assert loop.time() - stopping < 1.0
    assert client.available is False


async def test_connect_drives_full_discovery_through_mocked_broker() -> None:
    """A scripted broker drives connect() through connect + discovery to completion."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(ADMIN_DEVICES_TOPIC, json.dumps({"List": []}).encode()),
        Message(ADMIN_DATA_DEVICES_TOPIC, json.dumps({"List": []}).encode()),
        Message(ADMIN_PARAMS_DEVICES_TOPIC, json.dumps({"List": []}).encode()),
        Message(ADMIN_STATES_TOPIC, json.dumps({"List": []}).encode()),
        Message(
            ADMIN_INFO_TOPIC,
            json.dumps({"Results": {"mac": 99, "userId": "-1"}}).encode(),
        ),
    ]
    client = make_admin_client(broker, reconnect_interval=0.001)
    completed = await client.connect(timeout=2.0, discovery_timeout=1.0)
    try:
        assert completed is True
        assert client.available is True
        assert client.server_info is not None and client.server_info.mac == 99
        assert {
            ADMIN_DATA_DEVICES_TOPIC,
            ADMIN_PARAMS_DEVICES_TOPIC,
            ADMIN_DEVICES_TOPIC,
            ADMIN_STATES_TOPIC,
            ADMIN_INFO_TOPIC,
            f"ampio/fromDB/{ADMIN_USER}/ob/+/state",
        }.issubset(set(broker.subscribed))
        # Every runtime subscription asks for QoS 1 (#65) except the raw
        # state tree, which is retained and subscribes at QoS 0 (#168);
        # every discovery request publish goes out at QoS 1 (#68).
        qos_by_filter = dict(zip(broker.subscribed, broker.subscribed_qos, strict=True))
        assert {t for t, q in qos_by_filter.items() if q == 0} == RAW_STATE_FILTERS
        assert set(broker.published_qos) == {1}
        # connect() publishes exactly the tier's initial request set, once -
        # hardcoded so a wrong tier/initial flag in the endpoint table
        # cannot recompute its own expectation.
        assert sorted(broker.published) == [
            (f"ampio/control/{ADMIN_USER}/config", b"devices"),
            (f"ampio/control/{ADMIN_USER}/data", b"devices"),
            (f"ampio/control/{ADMIN_USER}/data", b"params_devices"),
            (f"ampio/control/{ADMIN_USER}/info", b""),
            (f"ampio/control/{ADMIN_USER}/states", b""),
        ]
    finally:
        await client.disconnect()


async def test_wait_for_initial_discovery_returns_true_when_all_arrive() -> None:
    """All five discovery messages populate the client and the wait returns True."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(
            ADMIN_DEVICES_TOPIC,
            devices({"id": 17, "mac": 52111, "typ_urzadzenia": 44}).encode(),
        ),
        Message(
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 41,
                    "typ_komponentu": "temp",
                    "interpretacja": 1,
                    "opis_menu": "Salon",
                }
            ).encode(),
        ),
        Message(ADMIN_PARAMS_DEVICES_TOPIC, json.dumps({"List": []}).encode()),
        Message(ADMIN_STATES_TOPIC, snapshot().encode()),
        Message(
            ADMIN_INFO_TOPIC,
            json.dumps({"Results": {"mac": 99, "userId": "-1"}}).encode(),
        ),
    ]
    client = make_admin_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=1.0)
    try:
        assert await client.wait_for_initial_discovery(timeout=1.0) is True
        assert 17 in client.modules
        assert 41 in client.objects
        assert client.server_info is not None and client.server_info.mac == 99
        # The signals latch: a repeat call returns True immediately, and a
        # reconnect (whose refresh replays the scripted set) keeps it True.
        assert await client.wait_for_initial_discovery(timeout=0.01) is True
        broker.stream_error = aiomqtt.MqttError("connection lost")
        await asyncio.sleep(0.05)
        broker.stream_error = None
        assert await client.wait_for_initial_discovery(timeout=0.01) is True
    finally:
        await client.disconnect()


def _feed_initial(client: AmpioClient, *rows: dict) -> None:
    feed(client, INFO_TOPIC, info(mac=555, userId=4, serverVersion="1865"))
    feed(client, STATES_TOPIC, snapshot())
    feed(client, PARAMS_DEVICES_TOPIC, params_of(*rows))
    feed(client, DATA_DEVICES_TOPIC, details(*rows))


async def test_wait_for_initial_discovery_raises_on_a_leafless_row() -> None:
    broker = FakeBroker()
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        _feed_initial(client, {"id": 10, "leafId": "", "opis_menu": "Lamp"}, {"id": 11})
        with pytest.raises(AmpioNotConfigured) as caught:
            await client.wait_for_initial_discovery(timeout=1.0)
        assert caught.value.leafless == ((10, "Lamp"),)
        assert list(client.objects) == [11]
        # The report keeps the id and leaves the Designer name out (#297).
        assert client.diagnostics_snapshot()["leafless"] == [10]
        feed(client, PARAMS_DEVICES_TOPIC, params_of({"id": 10}, {"id": 11}))
        feed(client, DATA_DEVICES_TOPIC, details({"id": 10}, {"id": 11}))
        assert await client.wait_for_initial_discovery(timeout=1.0) is True
        assert sorted(client.objects) == [10, 11]
    finally:
        await client.disconnect()


async def test_an_unrecognized_leaf_raises_and_serves_every_other_row() -> None:
    """One leaf the parse does not read leaves every other row served (#325)."""
    broker = FakeBroker()
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        lora = {"id": 10, "leafId": "1_11000209_257_2_0", "opis_menu": "Relay"}
        _feed_initial(client, lora, {"id": 11})
        with pytest.raises(AmpioNotConfigured) as caught:
            await client.wait_for_initial_discovery(timeout=1.0)
        assert caught.value.unrecognized == ((10, "Relay"),)
        assert caught.value.leafless == ()
        assert list(client.objects) == [11]
    finally:
        await client.disconnect()


async def test_wait_for_initial_discovery_raises_on_a_mac_collision() -> None:
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        feed(client, ADMIN_INFO_TOPIC, info(mac=555, userId=-1, serverVersion="1865"))
        feed(client, ADMIN_STATES_TOPIC, snapshot())
        feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 10}))
        feed(client, ADMIN_DATA_DEVICES_TOPIC, details({"id": 10}))
        feed(
            client,
            ADMIN_DEVICES_TOPIC,
            devices({"id": 1, "mac": 7}, {"id": 2, "mac": 7}),
        )
        with pytest.raises(AmpioNotConfigured) as caught:
            await client.wait_for_initial_discovery(timeout=1.0)
        assert caught.value.collisions == ((7, (1, 2)),)
        assert client.diagnostics_snapshot()["mac_collisions"] == [["0x7", [1, 2]]]
    finally:
        await client.disconnect()


async def test_a_later_failure_is_not_hidden_by_a_latched_success() -> None:
    broker = FakeBroker()
    client = make_client(broker)
    events: list[ClientEvent] = []
    client.subscribe(events.append)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        _feed_initial(client, {"id": 10})
        assert await client.wait_for_initial_discovery(timeout=1.0) is True
        events.clear()
        feed(client, PARAMS_DEVICES_TOPIC, params_of({"id": 10}))
        feed(client, DATA_DEVICES_TOPIC, details({"id": 10, "leafId": ""}))
        assert [type(e) for e in events] == [ObjectRemoved, NotConfigured]
        with pytest.raises(AmpioNotConfigured):
            await client.wait_for_initial_discovery(timeout=1.0)
    finally:
        await client.disconnect()


async def test_restricted_account_completes_via_data_surface_fallback() -> None:
    """With the config surface silent, the app-sync pair completes discovery.

    This is the non-admin shape: `config/devices` never answers, while
    `data/devices` (grant-filtered, with full metadata) and
    `data/params_devices` do.
    """
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(
            DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 24,
                    "typ_komponentu": "lin_wej",
                    "interpretacja": 7,
                    "funkcja": 7,
                    "leafId": "0_cb9b_75_0_0",
                    "opis_menu": "CO2",
                }
            ).encode(),
        ),
        Message(PARAMS_DEVICES_TOPIC, params_table({"id": 24, "params": 1}).encode()),
        Message(STATES_TOPIC, snapshot().encode()),
        Message(
            INFO_TOPIC, json.dumps({"Results": {"mac": 99, "userId": "4"}}).encode()
        ),
    ]
    client = make_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=1.0)
    try:
        assert await client.wait_for_initial_discovery(timeout=1.0) is True
        obj = client.objects[24]
        assert obj.name == "CO2"
        assert obj.kind is not None and obj.kind.device_class == "carbon_dioxide"
        assert obj.leaf_key == "leaf_0_cb9b_75_0_0"
        assert client.server_info is not None and client.server_info.mac == 99
    finally:
        await client.disconnect()


async def test_an_auth_rejection_before_discovery_completes_raises_from_connect() -> (
    None
):
    """The session came up, then a reconnect was rejected while discovery
    was still waiting. connect() raises at once rather than waiting out its
    discovery timeout, and a listener registered before it still gets the
    event."""
    broker = FakeBroker()
    broker.stream_error = aiomqtt.MqttError("connection lost")
    broker.enter_errors = [None, _auth_rejection()]
    client = make_client(broker, reconnect_interval=0.0015)
    failures: list[AuthFailed] = []
    client.subscribe(failures.append, of=AuthFailed)
    try:
        async with asyncio.timeout(2.0):
            with pytest.raises(AmpioAuthError, match="not authorized"):
                await client.connect(timeout=2.0, discovery_timeout=30.0)
        assert len(failures) == 1
        assert client.available is False
    finally:
        await client.disconnect()


async def test_a_loop_crash_before_discovery_completes_raises_from_connect() -> None:
    broker = FakeBroker()
    broker.stream_error = RuntimeError("injected bug")
    client = make_client(broker, reconnect_interval=0.0015)
    try:
        async with asyncio.timeout(2.0):
            with pytest.raises(AmpioConnectionError, match="injected bug"):
                await client.connect(timeout=2.0, discovery_timeout=30.0)
    finally:
        await client.disconnect()


@pytest.mark.parametrize(
    ("enter_errors", "stream_error", "raised"),
    [
        pytest.param(
            [None, _auth_rejection()],
            aiomqtt.MqttError("connection lost"),
            AmpioAuthError,
            id="rejected-reconnect",
        ),
        pytest.param(
            [], RuntimeError("injected bug"), AmpioConnectionError, id="crash"
        ),
    ],
)
async def test_a_stop_during_discovery_leaves_no_periodic_refresh(
    enter_errors: list[BaseException | None],
    stream_error: BaseException,
    raised: type[Exception],
) -> None:
    """The loop is gone, so the refresh task connect() started goes with it,
    even for a caller that never calls disconnect()."""
    broker = FakeBroker()
    broker.enter_errors = enter_errors
    broker.stream_error = stream_error
    client = make_client(broker, reconnect_interval=0.0015, refresh_interval=0.01)
    async with asyncio.timeout(2.0):
        with pytest.raises(raised):
            await client.connect(timeout=2.0, discovery_timeout=30.0)
    assert client._refresh_task is None


async def test_a_later_discovery_wait_raises_once_the_loop_stopped() -> None:
    """A consumer that checks again after an await reads the stop from the
    client, not only from an event it may have subscribed to too late."""
    broker = FakeBroker()
    broker.enter_errors = [None, _auth_rejection()]
    client = make_client(broker, reconnect_interval=0.0015)
    try:
        await client.connect(timeout=2.0, discovery_timeout=0.01)
        broker.drop(aiomqtt.MqttError("connection lost"))
        async with asyncio.timeout(2.0):
            while client.diagnostics_snapshot()["auth_failure"] is None:
                await asyncio.sleep(0.01)
        with pytest.raises(AmpioAuthError):
            await client.wait_for_initial_discovery(timeout=0.01)
    finally:
        await client.disconnect()


async def test_a_deliberate_disconnect_during_discovery_does_not_raise() -> None:
    """A disconnect() is not a stop for good, so the wait times out as before."""
    broker = FakeBroker()
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    await client.disconnect()
    assert await client.wait_for_initial_discovery(timeout=0.01) is False


async def test_runtime_auth_rejection_fires_listener_and_stops() -> None:
    """A credential rejection on reconnect reaches the auth-failure listener.

    Sequence: connect fine, the broker drops the link, the reconnect attempt
    is rejected as unauthorized - the shape a credential change on the broker
    produces. The consumer must learn the loop stopped for good rather than
    seeing only the availability drop a transient outage also produces (#53).
    """
    broker = FakeBroker()
    broker.enter_errors = [None, _auth_rejection()]
    client = make_client(broker, reconnect_interval=0.0015)
    availability: list[bool] = []
    failures: list[str] = []
    client.subscribe(lambda e: availability.append(e.available), of=AvailabilityChanged)
    client.subscribe(lambda e: failures.append(e.reason), of=AuthFailed)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    broker.drop(aiomqtt.MqttError("connection lost"))
    try:
        async with asyncio.timeout(2.0):
            while client.diagnostics_snapshot()["auth_failure"] is None:
                await asyncio.sleep(0.01)
    finally:
        await client.disconnect()
    assert len(failures) == 1 and "authorized" in failures[0].lower()
    assert client.diagnostics_snapshot()["auth_failure"] == failures[0]
    assert availability == [True, False]


async def test_fresh_connect_clears_a_runtime_auth_failure() -> None:
    """auth_failure is terminal for one run, not for the client: a new
    connect() - presumably with accepted credentials - clears it and the
    connection comes back up."""
    broker = FakeBroker()
    broker.enter_errors = [None, _auth_rejection()]
    client = make_client(broker, reconnect_interval=0.0015)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    broker.drop(aiomqtt.MqttError("connection lost"))
    async with asyncio.timeout(2.0):
        while client.diagnostics_snapshot()["auth_failure"] is None:
            await asyncio.sleep(0.01)

    # The broker accepts the credentials again.
    broker.enter_errors = []
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        assert client.diagnostics_snapshot()["auth_failure"] is None
        assert client.available is True
    finally:
        await client.disconnect()


async def test_the_auth_failure_reads_the_reason_code_alone() -> None:
    """The rejection text of the MQTT stack can carry any value, so the
    failure message names the reason code and nothing else (#297)."""
    broker = FakeBroker()
    broker.enter_errors = [aiomqtt.MqttCodeError(135, "Rejected alice:secret-pass")]
    client = make_client(broker)
    with pytest.raises(AmpioAuthError) as raised:
        await client.connect(timeout=2.0, discovery_timeout=0.05)
    expected = (
        "Authentication rejected by Ampio broker: not authorized (reason code 135)"
    )
    assert str(raised.value) == expected
    assert client.diagnostics_snapshot()["auth_failure"] == expected


async def test_initial_auth_rejection_raises_without_firing_listener() -> None:
    """A rejection during connect() raises AmpioAuthError; the listener is for
    the runtime path only, so a config flow does not get a double signal."""
    broker = FakeBroker()
    broker.enter_errors = [_auth_rejection()]
    client = make_client(broker)
    failures: list[str] = []
    client.subscribe(lambda e: failures.append(e.reason), of=AuthFailed)
    with pytest.raises(AmpioAuthError):
        await client.connect(timeout=2.0, discovery_timeout=0.05)
    assert failures == []
    assert client.diagnostics_snapshot()["auth_failure"] is not None
    assert "authorized" in client.diagnostics_snapshot()["auth_failure"].lower()
    assert client.available is False


async def test_transient_outage_leaves_auth_failure_unset() -> None:
    """An outage with recovery keeps auth_failure None while the loop retries."""
    broker = FakeBroker()
    broker.stream_error = aiomqtt.MqttError("connection lost")
    client = make_client(broker, reconnect_interval=0.0015)
    availability: list[bool] = []
    client.subscribe(lambda e: availability.append(e.available), of=AvailabilityChanged)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        async with asyncio.timeout(2.0):
            while availability.count(True) < 2:
                await asyncio.sleep(0.01)
        assert client.diagnostics_snapshot()["auth_failure"] is None
    finally:
        await client.disconnect()


async def test_loop_crash_dispatches_connection_died_and_stops() -> None:
    """An unexpected exception is terminal: availability drops first, then
    ConnectionDied, and nothing retries - the broker being fine is exactly
    what made the dead loop indistinguishable from an outage before."""
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.0015)
    order: list[object] = []
    client.subscribe(order.append, of=(AvailabilityChanged, ConnectionDied))
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    broker.drop(RuntimeError("injected bug"))
    async with asyncio.timeout(2.0):
        while not any(isinstance(e, ConnectionDied) for e in order):
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)  # nothing further may retry or dispatch
    try:
        assert order == [
            AvailabilityChanged(True),
            AvailabilityChanged(False),
            ConnectionDied("Connection loop died: injected bug"),
        ]
        assert client.available is False
        assert client.diagnostics_snapshot()["connection"]["reconnect_count"] == 0
        assert (
            client.diagnostics_snapshot()["connection"]["last_error"] == "injected bug"
        )
    finally:
        await client.disconnect()


async def test_crash_during_connect_raises_connection_error() -> None:
    """A loop crash before the first connect surfaces from connect() itself,
    promptly, and dispatches nothing."""
    broker = FakeBroker()
    broker.enter_errors = [RuntimeError("boom at connect")]
    client = make_client(broker, reconnect_interval=0.0015)
    events: list[object] = []
    client.subscribe(events.append)
    with pytest.raises(AmpioConnectionError, match="Connection loop died"):
        await client.connect(timeout=5.0, discovery_timeout=0.05)
    assert events == []


async def test_publish_failure_during_refresh_recycles_the_session() -> None:
    """A broker failure inside the on-connect refresh reconnects instead of
    killing the loop: publish() wraps aiomqtt errors, and the runner treats
    the wrapped form like any transport drop."""
    broker = FakeBroker()
    broker.publish_errors = [aiomqtt.MqttError("broken pipe")]
    client = make_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        async with asyncio.timeout(2.0):
            while not (
                client.available
                and client.diagnostics_snapshot()["connection"]["reconnect_count"] >= 1
            ):
                await asyncio.sleep(0.01)
        assert (
            client.diagnostics_snapshot()["connection"]["last_error"] == "broken pipe"
        )
        assert client.diagnostics_snapshot()["auth_failure"] is None
    finally:
        await client.disconnect()


async def test_unacknowledged_publish_raises_timeout(
    monkeypatch: pytest.MonkeyPatch,
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """A PUBACK that never arrives surfaces as the retryable AmpioTimeoutError."""
    client, broker = connected

    async def _hang(topic: str, payload: bytes = b"", qos: int = 0) -> None:
        await asyncio.sleep(3600)

    broker.publish = _hang  # type: ignore[method-assign]
    monkeypatch.setattr("ampio_mqtt._connection._PUBLISH_TIMEOUT", 0.05)
    with pytest.raises(AmpioTimeoutError):
        await client.set_event(9)


async def test_consumer_disconnect_is_not_an_availability_event() -> None:
    """disconnect() must not report the drop it causes itself (#56): every
    consumer reacting to availability would otherwise see a deliberate
    shutdown as a lost connection."""
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.0015)
    availability: list[bool] = []
    client.subscribe(lambda e: availability.append(e.available), of=AvailabilityChanged)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    assert availability == [True]
    await client.disconnect()
    assert availability == [True]
    assert client.available is False


async def test_availability_notifies_again_after_restart() -> None:
    """A disconnect() suppression must not leak into the next connect()."""
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.0015)
    availability: list[bool] = []
    client.subscribe(lambda e: availability.append(e.available), of=AvailabilityChanged)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    await client.disconnect()
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        assert availability == [True, True]
    finally:
        await client.disconnect()


async def test_reconnect_reissues_the_full_subscribe_set() -> None:
    """Every (re)connect subscribes the whole tier set again - the recovery
    an outage depends on."""
    broker = FakeBroker()
    broker.stream_error = aiomqtt.MqttError("connection lost")
    client = make_client(broker, reconnect_interval=0.0015)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    first_session = list(broker.subscribed)
    try:
        async with asyncio.timeout(2.0):
            while len(broker.subscribed) < 2 * len(first_session):
                await asyncio.sleep(0.01)
        assert broker.subscribed[len(first_session) : 2 * len(first_session)] == (
            first_session
        )
    finally:
        await client.disconnect()


async def test_wait_for_initial_discovery_returns_false_on_timeout() -> None:
    """A partial discovery set leaves the wait returning False without raising."""
    # No info message scripted -> the info endpoint's reply channel never
    # latches, so the discovery wait cannot complete.
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(STATES_TOPIC, snapshot().encode()),
    ]
    client = make_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.1)
    try:
        assert await client.wait_for_initial_discovery(timeout=0.1) is False
    finally:
        await client.disconnect()


# --- session object --------------------------------------------------------


async def test_session_object_turns_off_the_pending_calls_warning() -> None:
    """The real aiomqtt client comes out with its pending-calls warning off,
    so a burst of concurrent publishes logs nothing."""
    client = _mqtt_client("h", 1883, "u", None, "id")
    assert client.pending_calls_threshold == sys.maxsize


# --- subscription verdicts -------------------------------------------------


async def test_a_rejected_raw_filter_warns_on_the_admin_client(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The subscribe set is class-shaped, so a rejection of any filter the
    client asked for - the admin's raw tree included - is a fault: it lands
    in the stats and warns while the connection stays up."""
    denied = "ampio/from/+/state/f/+"
    broker = FakeBroker()
    broker.suback_codes = {denied: 0x87}
    client = make_admin_client(broker, reconnect_interval=0.0015)
    with caplog.at_level(logging.WARNING, logger="ampio_mqtt._connection"):
        await client.connect(timeout=2.0, discovery_timeout=0.05)
        try:
            assert client.available is True
            assert client.diagnostics_snapshot()["connection"][
                "subscribe_failures"
            ] == {denied: 0x87}
        finally:
            await client.disconnect()
    assert any(denied in r.getMessage() for r in caplog.records)


async def test_granted_subscriptions_leave_no_failures() -> None:
    broker = FakeBroker()
    client = make_client(broker, reconnect_interval=0.0015)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        assert client.diagnostics_snapshot()["connection"]["subscribe_failures"] == {}
    finally:
        await client.disconnect()


async def test_the_raw_state_replay_survives_the_broker_queue_cap() -> None:
    """The broker replays retained values filter by filter through a QoS 1
    queue capped per client, and the raw state tree alone exceeds the cap on
    a full install. Its four wildcards subscribe at QoS 0, which the queue
    never holds, so every retained raw value lands (#168)."""
    broker = FakeBroker()
    broker.max_queued_messages = 4
    broker.scripted_messages = [
        Message(
            ADMIN_DEVICES_TOPIC,
            devices(
                {
                    "id": 7,
                    "mac": 0xCAFE,
                    "typ_urzadzenia": 11,
                    "nazwa_urzadzenia": "panel",
                }
            ).encode(),
        ),
        Message(
            ADMIN_PARAMS_DEVICES_TOPIC,
            params_of(
                *(
                    {
                        "id": 10 + n,
                        "typ_komponentu": "flaga",
                        "interpretacja": 1,
                        "funkcja": n,
                        "opis_menu": f"Flag {n}",
                    }
                    for n in range(1, 7)
                )
            ).encode(),
        ),
        Message(
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                *(
                    {
                        "id": 10 + n,
                        "typ_komponentu": "flaga",
                        "interpretacja": 1,
                        "funkcja": n,
                        "opis_menu": f"Flag {n}",
                    }
                    for n in range(1, 7)
                )
            ).encode(),
        ),
    ]
    broker.retained = {f"ampio/from/CAFE/state/f/{n}": b"1" for n in range(1, 7)}
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        async with asyncio.timeout(1.0):
            while [o.state for o in client.objects.values()] != ["1"] * 6:
                await asyncio.sleep(0)
        assert broker.dropped == 0
    finally:
        await client.disconnect()


async def test_a_retained_replay_never_stamps_last_seen() -> None:
    """The broker flags a replay from its retained store on the wire, and
    the flag rides the handler seam into the store: the replayed raw value
    and diagnostics land, but only a live frame is evidence that the
    module is alive (#174)."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(
            ADMIN_DEVICES_TOPIC,
            devices(
                {
                    "id": 7,
                    "mac": 0xCAFE,
                    "typ_urzadzenia": 11,
                    "nazwa_urzadzenia": "panel",
                }
            ).encode(),
        ),
        Message(
            ADMIN_PARAMS_DEVICES_TOPIC,
            params_of(
                {
                    "id": 10,
                    "typ_komponentu": "flaga",
                    "interpretacja": 1,
                    "funkcja": 3,
                    "opis_menu": "Flag",
                }
            ).encode(),
        ),
        Message(
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 10,
                    "typ_komponentu": "flaga",
                    "interpretacja": 1,
                    "funkcja": 3,
                    "opis_menu": "Flag",
                }
            ).encode(),
        ),
    ]
    broker.retained = {
        "ampio/from/CAFE/b/4F": b'{"d":[254,79,63,142],"m":51966}',
        "ampio/from/CAFE/state/f/3": b"1",
    }
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:

        def landed() -> bool:
            obj, module = client.objects.get(10), client.modules.get(7)
            return (
                obj is not None
                and obj.state == "1"
                and module is not None
                and module.supply_voltage is not None
            )

        async with asyncio.timeout(1.0):
            while not landed():
                await asyncio.sleep(0)
        assert client.modules[7].last_seen is None

        feed(client, "ampio/from/CAFE/b/4F", '{"d":[254,79,63,142],"m":51966}')
        assert client.modules[7].last_seen is not None
    finally:
        await client.disconnect()


# --- auth-failure classification ------------------------------------------


@pytest.mark.parametrize("name", ["Not authorized", "Bad user name or password"])
def test_is_auth_error_matches_the_v5_reason_codes(name: str) -> None:
    assert _is_auth_error(_auth_rejection(name))


def test_is_auth_error_accepts_a_plain_int_code() -> None:
    assert _is_auth_error(aiomqtt.MqttCodeError(135, "rejected"))


def test_is_auth_error_walks_the_cause_chain() -> None:
    """The mid-iteration drop shape: aiomqtt raises a bare MqttError with the
    coded disconnect error attached as its ``__cause__``. The error text alone
    carries no code, so only the chain walk can classify it."""
    outer = aiomqtt.MqttError("Disconnected during message iteration")
    outer.__cause__ = aiomqtt.MqttCodeError(
        ReasonCode(PacketTypes.DISCONNECT, "Not authorized"),
        "Unexpected disconnection",
    )
    assert _is_auth_error(outer)


def test_is_auth_error_rejects_transport_failures() -> None:
    # MQTTErrorCode.MQTT_ERR_CONN_REFUSED is 5 - an auth code in raw MQTT
    # 3.1.1 CONNACK numbering, a plain transport failure in paho's own enum.
    # Matching only the v5 codes keeps the two namespaces apart.
    assert not _is_auth_error(
        aiomqtt.MqttCodeError(MQTTErrorCode.MQTT_ERR_CONN_REFUSED)
    )
    assert not _is_auth_error(aiomqtt.MqttCodeError(None, "no code at all"))
    assert not _is_auth_error(aiomqtt.MqttError("Not authorized"))
    assert not _is_auth_error(
        aiomqtt.MqttCodeError(ReasonCode(PacketTypes.CONNACK, "Server unavailable"))
    )


async def test_a_rejected_namespace_filter_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A rejected fromDB filter means a broken broker or ACL - loud on any
    tier. The stats key masks the account segment, while the warning keeps
    the real topic for the operator reading the log (#221)."""
    denied = STATES_TOPIC
    broker = FakeBroker()
    broker.suback_codes = {denied: 0x87}
    client = make_client(broker, reconnect_interval=0.0015)
    with caplog.at_level(logging.WARNING, logger="ampio_mqtt._connection"):
        await client.connect(timeout=2.0, discovery_timeout=0.05)
        try:
            assert client.diagnostics_snapshot()["connection"][
                "subscribe_failures"
            ] == {"ampio/fromDB/<account>/data/states": 0x87}
        finally:
            await client.disconnect()
    assert any(denied in r.getMessage() for r in caplog.records)


# --- listener delivery context --------------------------------------------


async def test_listeners_run_on_the_connect_loop_in_the_main_thread() -> None:
    """Transport-driven dispatch invokes listeners synchronously on the
    event loop that ran connect(), never from another thread (#81)."""
    broker = FakeBroker()
    broker.scripted_messages = [
        Message(ADMIN_DEVICES_TOPIC, json.dumps({"List": []}).encode()),
        Message(ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 41}).encode()),
        Message(ADMIN_DATA_DEVICES_TOPIC, details({"id": 41}).encode()),
        Message(ADMIN_STATES_TOPIC, json.dumps({"List": []}).encode()),
        Message(
            ADMIN_INFO_TOPIC,
            json.dumps({"Results": {"mac": 99, "userId": "-1"}}).encode(),
        ),
        Message(
            f"ampio/fromDB/{ADMIN_USER}/ob/41/state",
            b'{"state":"1","on":1789000000000}',
        ),
    ]
    client = make_admin_client(broker, reconnect_interval=0.001)
    contexts: list[tuple[asyncio.AbstractEventLoop, threading.Thread]] = []
    got_object = asyncio.Event()

    def listener(event: ClientEvent) -> None:
        contexts.append((asyncio.get_running_loop(), threading.current_thread()))
        if isinstance(event, ObjectUpdated):
            got_object.set()

    client.subscribe(listener)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        await asyncio.wait_for(got_object.wait(), timeout=2.0)
    finally:
        await client.disconnect()
    # AvailabilityChanged from the connect plus the scripted ObjectUpdated,
    # every one delivered on this loop's main thread.
    assert contexts
    here = (asyncio.get_running_loop(), threading.main_thread())
    assert all(ctx == here for ctx in contexts)


# --- periodic refresh cadence (#80) ----------------------------------------


async def test_refresh_interval_republishes_discovery() -> None:
    broker = FakeBroker()
    client = AmpioClient(
        "host", username="u", mqtt_client_factory=broker.factory, refresh_interval=0.05
    )
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        broker.published.clear()
        await asyncio.sleep(0.12)
        # At least one full cycle re-published the discovery set.
        assert ("ampio/control/u/states", b"") in broker.published
    finally:
        await client.disconnect()
    broker.published.clear()
    await asyncio.sleep(0.12)
    assert broker.published == []


async def test_refresh_interval_defaults_off() -> None:
    broker = FakeBroker()
    client = AmpioClient("host", username="u", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        broker.published.clear()
        await asyncio.sleep(0.12)
        assert broker.published == []
    finally:
        await client.disconnect()


def test_refresh_interval_must_be_positive() -> None:
    for bad in (0, -1, -0.5):
        with pytest.raises(ValueError):
            AmpioClient("host", username="u", refresh_interval=bad)


async def test_refresh_interval_skips_an_offline_tick() -> None:
    """An offline tick publishes nothing and the loop survives to the next
    tick - mirrors the connection-drop pattern the backoff test uses."""
    broker = FakeBroker()
    broker.stream_error = aiomqtt.MqttError("connection lost")
    client = make_client(broker, refresh_interval=0.05, reconnect_interval=3600)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    await asyncio.sleep(0.05)  # the drop has happened; the loop is in backoff
    assert client.available is False
    broker.published.clear()
    await asyncio.sleep(0.12)  # a tick lands while still offline
    assert broker.published == []
    async with asyncio.timeout(1.0):
        await client.disconnect()


async def test_refresh_interval_survives_a_publish_error_on_tick() -> None:
    """A publish failure on a periodic tick is swallowed - unlike the same
    failure during the on-connect refresh (see
    test_publish_failure_during_refresh_recycles_the_session), a tick runs
    outside the connection loop, so the session is never recycled and a
    later tick still republishes."""
    broker = FakeBroker()
    client = make_client(broker, refresh_interval=0.05)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        broker.published.clear()
        # One scripted failure: the next tick's first publish raises and
        # is caught, publishing nothing for that cycle; the tick after it
        # finds no more scripted errors and republishes normally.
        broker.publish_errors = [aiomqtt.MqttError("broken pipe")]
        await asyncio.sleep(0.12)
        assert client.available is True
        assert ("ampio/control/u/states", b"") in broker.published
    finally:
        await client.disconnect()


# --- Designer-save digest trigger -------------------------------------------


async def test_only_the_admin_client_subscribes_to_the_md5_digests() -> None:
    """The M-SERV pushes the app-sync tables themselves into a restricted
    namespace, so that tier needs no digest. The admin catalogues are never
    pushed, so the digest is what tells an admin session to re-ask."""
    admin_broker, broker = FakeBroker(), FakeBroker()
    admin = make_admin_client(admin_broker)
    client = make_client(broker)
    await admin.connect(timeout=2.0, discovery_timeout=0.01)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        assert {ADMIN_MD5_DEVICES_TOPIC, ADMIN_MD5_PARAMS_DEVICES_TOPIC} <= set(
            admin_broker.subscribed
        )
        assert not any("/md5/" in t for t in broker.subscribed)
    finally:
        await admin.disconnect()
        await client.disconnect()


async def _published(broker: FakeBroker, count: int) -> None:
    """Wait until `count` publishes landed; the trigger runs as a task."""
    async with asyncio.timeout(1.0):
        while len(broker.published) < count:
            await asyncio.sleep(0.005)


@pytest.mark.parametrize(
    "topic", [ADMIN_MD5_DEVICES_TOPIC, ADMIN_MD5_PARAMS_DEVICES_TOPIC]
)
async def test_a_changed_digest_re_requests_the_module_list(topic: str) -> None:
    """The first digest per table seeds and a repeat says nothing. A change
    re-requests the module list and nothing else."""
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        broker.published.clear()
        feed(client, topic, "a" * 32)
        feed(client, topic, "a" * 32)
        await asyncio.sleep(0.01)
        assert broker.published == []
        feed(client, topic, "b" * 32)
        await _published(broker, 1)
        assert sorted(broker.published) == [
            (f"ampio/control/{ADMIN_USER}/config", b"devices"),
        ]
    finally:
        await client.disconnect()


async def test_a_digest_trigger_keeps_the_live_value_guard() -> None:
    """Unlike refresh(), the trigger opens no snapshot cycle: a locally
    stamped value stays guarded across it, and only a refresh()-driven
    snapshot may correct it.

    A raw-owned value is immune to a states snapshot outright, guard or no
    guard, so the guard itself only comes into play once the object leaves
    the raw index. Retyping the `wej` object to a kind the raw tree does
    not carry does that without touching the guard - the digest trigger
    only re-requests the module list, which the raw-channel index no
    longer needs to route on the object's own leaf mac.
    """
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        feed(client, ADMIN_DEVICES_TOPIC, devices({"id": 1, "mac": 0xCAFE}))
        feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 10}))
        feed(
            client,
            ADMIN_DATA_DEVICES_TOPIC,
            details({"id": 10, "funkcja": 1, "typ_komponentu": "wej"}),
        )
        feed(client, "ampio/from/CAFE/state/i/1", "1")
        assert client.objects[10].state == "1"

        broker.published.clear()
        feed(client, ADMIN_MD5_DEVICES_TOPIC, "a" * 32)
        feed(client, ADMIN_MD5_DEVICES_TOPIC, "b" * 32)
        await _published(broker, 1)
        assert broker.published == [
            (f"ampio/control/{ADMIN_USER}/config", b"devices"),
        ]
        # Retyping the object to a kind the raw tree does not bridge frees
        # it from raw suppression while leaving the guard untouched.
        feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 10}))
        feed(
            client,
            ADMIN_DATA_DEVICES_TOPIC,
            details({"id": 10, "typ_komponentu": "temp"}),
        )

        stan = json.dumps({"state": "0", "on": 1786700900000})
        feed(client, ADMIN_STATES_TOPIC, snapshot({"id": 10, "stan_json": stan}))
        assert client.objects[10].state == "1"

        await client.refresh()
        feed(client, ADMIN_STATES_TOPIC, snapshot({"id": 10, "stan_json": stan}))
        assert client.objects[10].state == "0"
    finally:
        await client.disconnect()


async def test_a_channel_cleared_during_an_outage_is_gone_after_the_reconnect() -> None:
    broker = FakeBroker()
    broker.retained = {
        "ampio/from/CAFE/state/f/1": b"1",
        "ampio/from/CAFE/state/o/2": b"1",
    }
    client = make_admin_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        await asyncio.sleep(0.01)
        assert client.unclaimed_channels(0xCAFE) == {("f", 1): "1", ("o", 2): "1"}
        del broker.retained["ampio/from/CAFE/state/f/1"]
        announced = []

        def on_event(event: AvailabilityChanged) -> None:
            if event.available:
                announced.append(client.unclaimed_channels(0xCAFE))

        client.subscribe(on_event, of=AvailabilityChanged)
        await client.connect(timeout=2.0, discovery_timeout=0.01)
        await asyncio.sleep(0.01)
        assert announced == [{}]
        assert client.unclaimed_channels(0xCAFE) == {("o", 2): "1"}
        # An object that claims the channel now does not get the old value.
        catalogue(
            client, {"id": 10, "typ_komponentu": "flaga", "leafId": "0_cafe_1_0_0"}
        )
        assert client.objects[10].state is None
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_an_object_whose_channel_left_during_an_outage_takes_reports() -> None:
    """The replay no longer carries the channel, so the raw path lets go."""
    broker = FakeBroker()
    client = make_admin_client(broker, reconnect_interval=0.001)
    topic = "ampio/from/CAFE/state/f/3"
    broker.retained = {topic: b"1"}
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        catalogue(
            client,
            {
                "id": 10,
                "typ_komponentu": "flaga",
                "funkcja": 3,
                "leafId": "0_cafe_1_0_2",
            },
        )
        await asyncio.sleep(0.01)
        assert client.objects[10].state == "1"
        del broker.retained[topic]
        await _reconnect(client, broker)
        report = json.dumps({"state": "0", "on": 1_700_000_000_000})
        broker.deliver(f"ampio/fromDB/{ADMIN_USER}/ob/10/state", report)
        await asyncio.sleep(0.01)
        assert client.objects[10].state == "0"
    finally:
        await client.disconnect()


async def test_the_retained_replay_seeds_again_after_a_reconnect() -> None:
    """A (re)connect refreshes the catalogues itself, and the broker then
    replays the retained digest. That replay seeds a fresh comparison
    rather than counting as a change against what the previous session
    saw, so a save made during an outage costs one fetch, not two."""
    broker = FakeBroker()
    broker.scripted_messages = [Message(ADMIN_MD5_DEVICES_TOPIC, b"a" * 32)]
    client = make_admin_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        await asyncio.sleep(0.01)  # the first session consumed its replay
        broker.scripted_messages = [Message(ADMIN_MD5_DEVICES_TOPIC, b"b" * 32)]
        broker.published.clear()
        await client.connect(timeout=2.0, discovery_timeout=0.01)
        await asyncio.sleep(0.02)
        assert sorted(p for _t, p in broker.published) == [
            b"",  # info
            b"",  # states
            b"devices",  # module list
            b"devices",  # object catalogue
            b"params_devices",
        ]
    finally:
        await client.disconnect()


async def test_a_digest_trigger_survives_a_publish_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A publish failure inside a trigger ends that request quietly. The
    task runs outside the connection loop, so the session is never
    recycled and nothing surfaces as an unretrieved task exception."""
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        broker.publish_errors = [aiomqtt.MqttError("broken pipe")]
        with caplog.at_level(logging.ERROR, logger="asyncio"):
            feed(client, ADMIN_MD5_DEVICES_TOPIC, "a" * 32)
            feed(client, ADMIN_MD5_DEVICES_TOPIC, "b" * 32)
            await asyncio.sleep(0.02)
            gc.collect()  # a never-retrieved task exception logs on collection
            await asyncio.sleep(0)
        assert client.available is True
        assert [r.getMessage() for r in caplog.records] == []
    finally:
        await client.disconnect()


async def test_disconnect_cancels_a_pending_digest_trigger() -> None:
    """A trigger still waiting on its PUBACK goes down with the session
    rather than publishing into a connection the consumer closed."""
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    broker.published.clear()
    broker.publish_delay = 0.05
    feed(client, ADMIN_MD5_DEVICES_TOPIC, "a" * 32)
    feed(client, ADMIN_MD5_DEVICES_TOPIC, "b" * 32)
    await asyncio.sleep(0)  # the trigger is now stalled in its publish
    async with asyncio.timeout(1.0):
        await client.disconnect()
    await asyncio.sleep(0.1)
    assert broker.published == []


async def test_a_designer_save_surfaces_as_object_added_on_the_admin_tier() -> None:
    """The pushed `data/devices` and `data/params_devices` pair surfaces a
    Designer save as ObjectAdded on an admin session, with no reconnect,
    no refresh() call, and no re-request."""
    broker = FakeBroker()
    client = make_admin_client(broker)
    events: list[ClientEvent] = []
    client.subscribe(events.append, of=ObjectAdded)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 10}))
        feed(client, ADMIN_DATA_DEVICES_TOPIC, details({"id": 10}))
        broker.published.clear()
        events.clear()
        feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of({"id": 10}, {"id": 11}))
        feed(client, ADMIN_DATA_DEVICES_TOPIC, details({"id": 10}, {"id": 11}))
        assert [e.object.id for e in events] == [11]  # type: ignore[attr-defined]
    finally:
        await client.disconnect()


def test_diagnostics_keys_follow_the_client_class() -> None:
    """The snapshot reports what the class holds: the module catalogue and
    the mac collisions it implies are the admin client's alone."""
    base = set(make_client(FakeBroker()).diagnostics_snapshot())
    admin = set(make_admin_client(FakeBroker()).diagnostics_snapshot())
    assert "access_tier" not in base and "access_tier" not in admin
    assert admin - base == {"mac_collisions", "modules"}


# --- module states ----------------------------------------------------------


async def _client_with_two_modules(broker: FakeBroker) -> AmpioAdminClient:
    client = make_admin_client(broker, reconnect_interval=0.001)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    broker.deliver(
        ADMIN_DEVICES_TOPIC,
        devices(
            {"id": 1, "mac": 0xA, "mac_global": 101},
            {"id": 2, "mac": 0xB, "mac_global": 102},
        ),
    )
    await asyncio.sleep(0.01)
    return client


async def _report(broker: FakeBroker, states: dict[int, int]) -> None:
    """Deliver one state message and let the client read it."""
    params = [{"macProd": mac, "state": state} for mac, state in states.items()]
    payload = {"jsonrpc": "2.0", "method": "devices_status", "params": params}
    broker.deliver(MODULE_STATES_TOPIC, json.dumps(payload))
    await asyncio.sleep(0.01)


def _online(client: AmpioAdminClient) -> list[bool | None]:
    return [client.modules[mid].online for mid in (1, 2)]


@pytest.mark.virtual_clock
async def test_a_message_behind_an_overdue_timer_applies_after_the_silence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: 0})
        for _ in range(11):
            await _report(broker, {101: 0})
        updates: list[ModuleUpdated] = []
        client.subscribe(updates.append, of=ModuleUpdated)
        # The clock passes the deadline with no turn of the loop, as in a stall.
        loop = asyncio.get_running_loop()
        later = loop.time() + 36
        monkeypatch.setattr(loop, "time", lambda: later)
        payload = {
            "method": "devices_status",
            "params": [{"macProd": 101, "state": 0}],
        }
        feed(client, MODULE_STATES_TOPIC, json.dumps(payload))
        monkeypatch.undo()
        assert _online(client) == [True, None]
        assert [(e.module.id, e.module.online) for e in updates] == [
            (1, None),
            (2, None),
            (1, True),
        ]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_an_outage_keeps_the_module_states() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: -1})
        broker.enter_delay = 60
        broker.drop(aiomqtt.MqttError("dropped"))
        await asyncio.sleep(40)
        assert client.available is False
        assert _online(client) == [True, False]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_a_rejected_second_connect_sends_no_late_module_update() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    await _report(broker, {101: 0, 102: -1})
    broker.enter_errors = [_auth_rejection()]
    with pytest.raises(AmpioAuthError):
        await client.connect(timeout=2.0, discovery_timeout=0.01)
    updates: list[ModuleUpdated] = []
    client.subscribe(updates.append, of=ModuleUpdated)
    await asyncio.sleep(60)
    assert updates == []
    assert _online(client) == [True, False]


@pytest.mark.virtual_clock
async def test_silence_forgets_the_module_states() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: -1})
        await asyncio.sleep(34)
        assert _online(client) == [True, False]
        await _report(broker, {101: 0, 102: -1})
        await asyncio.sleep(34)
        assert _online(client) == [True, False]
        updates: list[ModuleUpdated] = []
        client.subscribe(updates.append, of=ModuleUpdated)
        await asyncio.sleep(2)
        assert _online(client) == [None, None]
        assert [(e.module.id, e.module.online) for e in updates] == [
            (1, None),
            (2, None),
        ]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_silence_restarts_the_absence_count() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        for _ in range(11):
            await _report(broker, {101: 0})
        await asyncio.sleep(36)
        await _report(broker, {101: 0})
        assert _online(client) == [True, None]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_another_message_on_the_topic_does_not_hold_off_the_silence() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    other = json.dumps({"jsonrpc": "2.0", "method": "device_info", "params": []})
    try:
        await _report(broker, {101: 0, 102: -1})
        for _ in range(3):
            await asyncio.sleep(10)
            broker.deliver(MODULE_STATES_TOPIC, other)
        await asyncio.sleep(6)
        assert _online(client) == [None, None]
    finally:
        await client.disconnect()


async def _reconnect(client: AmpioAdminClient, broker: FakeBroker) -> None:
    seen: list[bool] = []
    unsubscribe = client.subscribe(
        lambda e: seen.append(e.available), of=AvailabilityChanged
    )
    broker.drop(aiomqtt.MqttError("dropped"))
    await asyncio.sleep(1)
    unsubscribe()
    assert seen == [False, True]


@pytest.mark.virtual_clock
async def test_a_reconnect_keeps_the_states_and_restarts_the_counts() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: 0})
        for _ in range(11):
            await _report(broker, {101: 0})
        assert _online(client) == [True, True]
        await _reconnect(client, broker)
        assert _online(client) == [True, True]
        for _ in range(11):
            await _report(broker, {101: 0})
        assert _online(client) == [True, True]
        await _report(broker, {101: 0})
        assert _online(client) == [True, False]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_a_reconnect_restarts_the_silence() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: -1})
        await asyncio.sleep(30)
        await _reconnect(client, broker)
        await asyncio.sleep(30)
        assert _online(client) == [True, False]
        await asyncio.sleep(6)
        assert _online(client) == [None, None]
    finally:
        await client.disconnect()


@pytest.mark.virtual_clock
async def test_disconnect_cancels_the_silence_timer() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    await _report(broker, {101: 0, 102: -1})
    await client.disconnect()
    updates: list[ModuleUpdated] = []
    client.subscribe(updates.append, of=ModuleUpdated)
    await asyncio.sleep(60)
    assert updates == []
    assert _online(client) == [True, False]


async def test_the_admin_client_alone_asks_for_the_module_states() -> None:
    admin_broker = FakeBroker()
    standard_broker = FakeBroker()
    admin = make_admin_client(admin_broker)
    standard = make_client(standard_broker)
    await admin.connect(timeout=2.0, discovery_timeout=0.01)
    await standard.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        assert MODULE_STATES_TOPIC in admin_broker.subscribed
        assert MODULE_STATES_TOPIC not in standard_broker.subscribed
    finally:
        await admin.disconnect()
        await standard.disconnect()


@pytest.mark.virtual_clock
@pytest.mark.parametrize("turns", range(1, 10))
async def test_a_connect_canceled_mid_way_sends_no_late_module_update(
    turns: int,
) -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    await _report(broker, {101: 0, 102: -1})
    second = asyncio.create_task(client.connect(timeout=2.0, discovery_timeout=1.0))
    for _ in range(turns):
        await asyncio.sleep(0)
    second.cancel()
    with pytest.raises(asyncio.CancelledError):
        await second
    assert client.available is False
    updates: list[ModuleUpdated] = []
    client.subscribe(updates.append, of=ModuleUpdated)
    await asyncio.sleep(60)
    assert updates == []
    assert _online(client) == [True, False]


@pytest.mark.virtual_clock
async def test_a_connect_canceled_before_its_turn_keeps_the_silence_rule() -> None:
    broker = FakeBroker()
    client = await _client_with_two_modules(broker)
    try:
        await _report(broker, {101: 0, 102: -1})
        # Another lifecycle call holds the lock, so the second connect waits.
        async with client._connection._lifecycle:
            second = asyncio.create_task(client.connect())
            await asyncio.sleep(0)
            second.cancel()
            with pytest.raises(asyncio.CancelledError):
                await second
        assert client.available is True
        await asyncio.sleep(36)
        assert _online(client) == [None, None]
    finally:
        await client.disconnect()
