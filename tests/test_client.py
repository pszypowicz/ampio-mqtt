"""Tests for the AmpioClient surface: listener wiring, lifecycle entry
points, diagnostics retention, and stats. The store's message semantics are
covered in test_store.py; the pure model properties in test_models.py."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from collections.abc import Iterator

import aiomqtt
import pytest
from conftest import (
    ADMIN_PARAMS_DEVICES_TOPIC,
    ADMIN_USER,
    INFO_TOPIC,
    PARAMS_DEVICES_TOPIC,
    STATES_TOPIC,
    USER,
    FakeBroker,
    catalogue,
    details,
    devices,
    feed,
    info,
    make_admin_client,
    params_of,
    params_table,
    rows,
    snapshot,
)

from ampio_mqtt import (
    AmpioAdminClient,
    AmpioClient,
    AmpioConnectionError,
    AvailabilityChanged,
    ModuleFunction,
    ModuleRemoved,
    ObjectRemoved,
    ObjectUpdated,
    _protocol,
)
from ampio_mqtt._protocol import ACCOUNT_PLACEHOLDER, MODULE_STATES_TOPIC, REDACTED


def _flaga(oid: int, funkcja: int) -> dict:
    return {
        "id": oid,
        "typ_komponentu": "flaga",
        "interpretacja": 1,
        "funkcja": funkcja,
        "opis_menu": "Flag",
    }


def _client() -> AmpioClient:
    return AmpioClient("host", username=USER)


def _admin_client() -> AmpioAdminClient:
    """For the module-catalogue machinery, which the admin client alone holds."""
    return AmpioAdminClient("host")


@pytest.fixture
def admin_client() -> Iterator[tuple[AmpioAdminClient, FakeBroker]]:
    broker = FakeBroker()
    client = make_admin_client(broker)
    yield client, broker


def test_mserv_is_the_row_on_the_override_mac() -> None:
    """mserv reads None until the module list lands, then the row on
    override mac 1, with no server info."""
    client = _admin_client()
    assert client.mserv is None
    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/config/devices",
        devices(
            {
                "id": 1,
                "mac": 1,
                "mac_global": 47846,
                "typ_urzadzenia": 10,
                "nazwa_urzadzenia": "MSERV",
            },
            {
                "id": 2,
                "mac": 2,
                "mac_global": 1000,
                "typ_urzadzenia": 4,
                "nazwa_urzadzenia": "MREL",
            },
        ),
    )
    mserv = client.mserv
    assert mserv is not None and mserv.id == 1 and mserv.nazwa_urzadzenia == "MSERV"


def test_mserv_holds_across_a_replaced_unit() -> None:
    """The row on override mac 1 stays the M-SERV when the server reports a
    factory id the row does not carry."""
    client = _admin_client()
    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/config/devices",
        devices({"id": 5, "mac": 1, "mac_global": 47846, "typ_urzadzenia": 10}),
    )
    feed(client, f"ampio/fromDB/{ADMIN_USER}/data/info", info(mac="51234"))
    assert client.mserv is not None and client.mserv.id == 5


def test_mserv_reads_none_without_a_row_on_the_override_mac() -> None:
    """A row whose own mac equals the server's factory id is not the
    M-SERV, and nothing else in the list stands in for it."""
    client = _admin_client()
    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/config/devices",
        devices(
            {"id": 4, "mac": 47846, "mac_global": 999, "typ_urzadzenia": 4},
            {"id": 6, "mac": 2, "mac_global": 67890, "typ_urzadzenia": 10},
        ),
    )
    feed(client, f"ampio/fromDB/{ADMIN_USER}/data/info", info(mac="47846"))
    assert client.mserv is None


# --- module_for: the leaf-mac join -------------------------------------------


ADMIN_DEVICES = f"ampio/fromDB/{ADMIN_USER}/config/devices"


def _module_row(mid: int, mac: int | None, name: str = "MREL") -> dict:
    row: dict = {
        "id": mid,
        "mac_global": 1000 + mid,
        "typ_urzadzenia": 4,
        "nazwa_urzadzenia": name,
    }
    if mac is not None:
        row["mac"] = mac
    return row


def _object_row(oid: int, mac_hex: str | None) -> dict:
    row: dict = {"id": oid, "typ_komponentu": "flaga", "opis_menu": "Flag"}
    if mac_hex is not None:
        row["leafId"] = f"0_{mac_hex}_1_0_0"
    return row


def test_module_for_joins_on_the_leaf_mac() -> None:
    client = _admin_client()
    feed(client, ADMIN_DEVICES, devices(_module_row(7, 0xCAFE)))
    catalogue(
        client,
        {"id": 10, "leafId": "0_cafe_3_0_0"},
        {"id": 11, "leafId": "0_beef_3_0_0"},
    )
    assert client.module_for(client.objects[10]).id == 7
    assert client.module_for(client.objects[11]) is None


def test_unclaimed_channels_are_the_outputs_and_flags_without_an_object() -> None:
    client = _admin_client()

    def channel(path: str, state: str, *, retain: bool = False) -> None:
        feed(client, f"ampio/from/{path}", state, retain=retain)

    # The broker replays the channels before the catalogue arrives.
    for path in ("CAFE/state/f/3", "CAFE/state/f/4", "CAFE/state/o/2"):
        channel(path, "1", retain=True)
    catalogue(client, _flaga(10, 3) | {"leafId": "0_cafe_1_0_2"})
    assert client.unclaimed_channels(0xCAFE) == {("f", 4): "1", ("o", 2): "1"}

    channel("CAFE/state/o/2", "0")
    channel("CAFE/state/o/7", "1")
    channel("CAFE/state/i/1", "1")
    channel("CAFE/state/a/1", "100")
    channel("BEEF/state/o/1", "1")
    held = {("f", 4): "1", ("o", 2): "0", ("o", 7): "1"}
    assert client.unclaimed_channels(0xCAFE) == held

    # An object that arrives later claims its channel, and one that leaves
    # releases it.
    catalogue(client, _flaga(11, 4) | {"leafId": "0_cafe_1_0_3"})
    held = {("f", 3): "1", ("o", 2): "0", ("o", 7): "1"}
    assert client.unclaimed_channels(0xCAFE) == held

    channel("CAFE/state/o/7", "")  # a retained clear
    assert client.unclaimed_channels(0xCAFE) == {("f", 3): "1", ("o", 2): "0"}


def test_read_surface_is_immutable() -> None:
    """Neither the mappings, the maps they hold, nor the frozen instances
    in them can be mutated from consumer code - the promise core builds
    its entity layer on."""
    client = _admin_client()
    feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of(_flaga(41, 3)))
    catalogue(client, _flaga(41, 3))
    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/config/devices",
        devices({"id": 7, "mac": 1}),
    )
    client._store.apply_sweep(
        frozenset({1}), {}, {}, {}, {1: {ModuleFunction.ROLLER: 4}}, {}
    )
    with pytest.raises(TypeError):
        client.objects[99] = client.objects[41]  # type: ignore[index]
    with pytest.raises(TypeError):
        del client.objects[41]  # type: ignore[attr-defined]
    with pytest.raises(dataclasses.FrozenInstanceError):
        client.objects[41].name = "TAMPERED"  # type: ignore[misc]
    with pytest.raises(TypeError):
        client.modules[99] = client.modules[7]  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        client.modules[7].nazwa_urzadzenia = "TAMPERED"  # type: ignore[misc]
    for view in (
        client.records,
        client.cover_parameters,
        client.module_records,
        client.capabilities,
        client.panel_settings,
    ):
        with pytest.raises(TypeError):
            view[99] = None  # type: ignore[index]
    with pytest.raises(TypeError):
        client.capabilities[1][ModuleFunction.ROLLER] = 0  # type: ignore[index]


def test_state_updates_object_and_notifies() -> None:
    client = _client()
    catalogue(
        client,
        {
            "id": 41,
            "typ_komponentu": "temp",
            "interpretacja": 1,
            "opis_menu": "Salon",
        },
    )
    received: list = []
    client.subscribe(lambda e: received.append(e.object), of=ObjectUpdated)

    feed(
        client,
        f"ampio/fromDB/{USER}/ob/41/state",
        b'{ "state": "22.5","desc": "22.5 C" , "on": 1779555459594} ',
    )
    obj = client.objects[41]
    assert obj.state == "22.5"
    assert received == [obj]


def test_object_removal_listener_fires_after_eviction() -> None:
    client = _client()
    removed: list[int] = []
    unsubscribe = client.subscribe(
        lambda e: removed.append(e.object.id), of=ObjectRemoved
    )
    catalogue(client, _flaga(41, 3), _flaga(42, 4))
    catalogue(client, _flaga(41, 3))
    assert removed == [42]
    assert 42 not in client.objects

    unsubscribe()
    catalogue(client, _flaga(41, 3), _flaga(42, 4))
    catalogue(client, _flaga(41, 3))
    assert removed == [42]


def test_unsubscribe_is_idempotent() -> None:
    """Consumer teardown lists routinely invoke a cleanup callback twice;
    the second call must be a no-op, not a ValueError."""
    client = _client()
    unsubscribe = client.subscribe(lambda e: None, of=ObjectRemoved)
    unsubscribe()
    unsubscribe()


def test_unsubscribe_removes_only_its_own_registration() -> None:
    """The same listener registered twice is dispatched twice; either
    unsubscribe drops exactly its own registration, however often called."""
    client = _client()
    seen: list[int] = []

    def listener(e: ObjectUpdated) -> None:
        seen.append(e.object.id)

    first = client.subscribe(listener, of=ObjectUpdated)
    client.subscribe(listener, of=ObjectUpdated)
    catalogue(client, _flaga(41, 3))
    assert seen == [41, 41]

    first()
    first()  # repeat must not touch the surviving registration
    catalogue(client, _flaga(41, 4))
    assert seen == [41, 41, 41]


def test_module_removal_dispatches_module_removed() -> None:
    client = _admin_client()
    removed: list[int] = []
    client.subscribe(lambda e: removed.append(e.module.id), of=ModuleRemoved)
    topic = f"ampio/fromDB/{ADMIN_USER}/config/devices"
    feed(client, topic, devices({"id": 1, "mac": 1}, {"id": 2, "mac": 2}))
    feed(client, topic, devices({"id": 1, "mac": 1}))
    assert removed == [2]
    assert 2 not in client.modules


def test_subscribe_filters_and_preserves_order() -> None:
    """One stream, processing order; `of` narrows to the named classes."""
    client = _client()
    everything: list[object] = []
    only_updates: list[object] = []
    client.subscribe(everything.append)
    client.subscribe(only_updates.append, of=ObjectUpdated)
    catalogue(client, _flaga(41, 3), _flaga(42, 4))
    catalogue(client, _flaga(41, 3))
    assert [type(e).__name__ for e in everything] == [
        "ObjectAdded",
        "ObjectAdded",
        "ObjectRemoved",
    ]
    assert [type(e).__name__ for e in only_updates] == [
        "ObjectAdded",
        "ObjectAdded",
    ]


def test_subscribe_object_id_dispatches_only_matching_object() -> None:
    """An object_id-filtered listener runs for its own object's events
    and never enters for any other object's (#99)."""
    client = _client()
    mine: list[int] = []
    other: list[int] = []
    client.subscribe(lambda e: mine.append(e.object.id), of=ObjectUpdated, object_id=41)
    client.subscribe(
        lambda e: other.append(e.object.id), of=ObjectUpdated, object_id=42
    )
    catalogue(client, _flaga(41, 3), _flaga(42, 4))
    assert mine == [41]
    assert other == [42]


def test_subscribe_object_id_tuple_covers_update_and_removal() -> None:
    """One registration with of=(ObjectUpdated, ObjectRemoved) follows a
    single object across update and removal, in production order."""
    client = _client()
    seen: list[str] = []
    client.subscribe(
        lambda e: seen.append(type(e).__name__),
        of=(ObjectUpdated, ObjectRemoved),
        object_id=42,
    )
    catalogue(client, _flaga(41, 3), _flaga(42, 4))
    catalogue(client, _flaga(41, 3))
    assert seen == ["ObjectAdded", "ObjectRemoved"]


def test_subscribe_object_id_requires_object_bearing_classes() -> None:
    """object_id is meaningful only for events that carry .object; any
    other combination - a missing of included - is a registration-time
    ValueError, so a listener that can never fire is never registered."""
    client = _client()
    with pytest.raises(ValueError):
        client.subscribe(
            lambda e: None,
            of=AvailabilityChanged,  # type: ignore[arg-type]
            object_id=1,
        )
    with pytest.raises(ValueError):
        client.subscribe(
            lambda e: None,
            of=(ObjectUpdated, ModuleRemoved),  # type: ignore[arg-type]
            object_id=1,
        )
    with pytest.raises(ValueError):
        client.subscribe(lambda e: None, object_id=1)  # type: ignore[call-overload]


def test_subscribe_object_id_unsubscribe_contract() -> None:
    """The same listener registered twice on one object id is dispatched
    twice; either unsubscribe drops exactly its own registration and is
    idempotent, like the class-only path."""
    client = _client()
    seen: list[int] = []

    def listener(e: ObjectUpdated) -> None:
        seen.append(e.object.id)

    first = client.subscribe(listener, of=ObjectUpdated, object_id=41)
    client.subscribe(listener, of=ObjectUpdated, object_id=41)
    catalogue(client, _flaga(41, 3))
    assert seen == [41, 41]

    first()
    first()  # repeat must not touch the surviving registration
    catalogue(client, _flaga(41, 4))
    assert seen == [41, 41, 41]


def test_subscribe_object_id_last_unsubscribe_drops_the_bucket() -> None:
    """Entity churn must not grow the per-object index without bound: the
    last unsubscribe for an id removes its bucket entirely."""
    client = _client()
    unsub_a = client.subscribe(lambda e: None, of=ObjectUpdated, object_id=7)
    unsub_b = client.subscribe(lambda e: None, of=ObjectUpdated, object_id=7)
    unsub_a()
    assert 7 in client._by_object
    unsub_b()
    assert 7 not in client._by_object


def test_subscribe_object_id_listener_can_unsubscribe_mid_dispatch() -> None:
    """A listener that unsubscribes itself while its own event is being
    dispatched neither breaks the walk nor silences its neighbours."""
    client = _client()
    calls: list[str] = []

    def one_shot(e: ObjectUpdated) -> None:
        calls.append("one_shot")
        unsub()

    unsub = client.subscribe(one_shot, of=ObjectUpdated, object_id=41)
    client.subscribe(lambda e: calls.append("steady"), of=ObjectUpdated, object_id=41)
    catalogue(client, _flaga(41, 3))
    catalogue(client, _flaga(41, 4))
    assert calls == ["one_shot", "steady", "steady"]


def test_subscribe_object_id_listener_exception_is_isolated() -> None:
    """A raising ID-filtered listener is logged and the remaining
    listeners for the same object still run, like the class-only path."""
    client = _client()
    seen: list[int] = []

    def broken(e: ObjectUpdated) -> None:
        raise RuntimeError("listener bug")

    client.subscribe(broken, of=ObjectUpdated, object_id=41)
    client.subscribe(lambda e: seen.append(e.object.id), of=ObjectUpdated, object_id=41)
    catalogue(client, _flaga(41, 3))
    assert seen == [41]


async def test_connect_times_out_without_auth_error() -> None:
    """A connection that simply never comes up still raises AmpioConnectionError."""
    broker = FakeBroker()
    broker.enter_delay = 10.0
    client = AmpioClient(
        "host",
        username=USER,
        password="p",
        reconnect_interval=0.001,
        mqtt_client_factory=broker.factory,
    )
    with pytest.raises(AmpioConnectionError):
        await client.connect(timeout=0.1, discovery_timeout=0.05)


@pytest.mark.parametrize(
    ("topic", "payload_of"),
    [
        ("config/devices", lambda: devices({"id": 1, "mac": 1, "typ_urzadzenia": 10})),
        ("data/scenes", lambda: json.dumps({"List": []})),
        ("data/info", lambda: info(mac=1, userId=-1)),
    ],
)
def test_a_table_reply_is_decoded_once(
    monkeypatch: pytest.MonkeyPatch, topic: str, payload_of
) -> None:
    """The dispatcher runs on the event loop and the largest replies run to
    megabytes, so the retained summary, the store handler and the fetch
    parser all read one decode (#235)."""
    calls = 0
    real = json.loads

    def counting(payload: str) -> object:
        nonlocal calls
        calls += 1
        return real(payload)

    monkeypatch.setattr(_protocol.json, "loads", counting)
    client = AmpioAdminClient("host")
    feed(client, f"ampio/fromDB/admin/{topic}", payload_of())
    assert calls == 1


def test_last_payloads_retained_for_each_handler() -> None:
    """Each served endpoint retains a summary of its last reply."""
    admin = AmpioAdminClient("host")
    devices_payload = devices({"id": 1, "mac": 1, "typ_urzadzenia": 10})
    admin_details_payload = details(
        {"id": 5, "typ_komponentu": "temp", "interpretacja": 1}
    )
    admin_params_payload = params_table({"id": 5, "params": 17})
    feed(admin, "ampio/fromDB/admin/config/devices", devices_payload)
    feed(admin, "ampio/fromDB/admin/data/devices", admin_details_payload)
    feed(admin, "ampio/fromDB/admin/data/params_devices", admin_params_payload)
    assert admin.diagnostics_snapshot()["last_payloads"]["devices"] == json.dumps(
        {"row_count": 1}
    )
    assert admin.diagnostics_snapshot()["last_payloads"]["data_devices"] == json.dumps(
        {"row_count": 1}
    )
    assert admin.diagnostics_snapshot()["last_payloads"][
        "params_devices"
    ] == json.dumps({"row_count": 1})

    client = _client()
    info_payload = info(mac=12345, userId=4, serverVersion="2025")
    states_payload = snapshot(
        {"id": 5, "stan_json": '{"state":"1","on":1789000000000}'}
    )
    data_devices_payload = details({"id": 5, "typ_komponentu": "temp"})
    params_payload = params_table({"id": 5, "params": 17})
    scenes_payload = rows({"id": 3, "sceneName": "Evening"})
    groups_payload = rows({"id": 1, "opis_menu": "Salon"})
    group_devices_payload = rows({"id_grupy": 1, "id_obiektu": 5})
    feed(client, f"ampio/fromDB/{USER}/data/info", info_payload)
    feed(client, f"ampio/fromDB/{USER}/data/states", states_payload)
    feed(client, f"ampio/fromDB/{USER}/data/devices", data_devices_payload)
    feed(client, f"ampio/fromDB/{USER}/data/params_devices", params_payload)
    feed(client, f"ampio/fromDB/{USER}/data/scenes", scenes_payload)
    feed(client, f"ampio/fromDB/{USER}/data/groups", groups_payload)
    feed(client, f"ampio/fromDB/{USER}/data/group_devices", group_devices_payload)
    assert client.diagnostics_snapshot()["last_payloads"]["info"] == info_payload
    assert client.diagnostics_snapshot()["last_payloads"]["states"] == json.dumps(
        {"row_count": 1}
    )
    assert client.diagnostics_snapshot()["last_payloads"]["data_devices"] == json.dumps(
        {"row_count": 1}
    )
    assert client.diagnostics_snapshot()["last_payloads"][
        "params_devices"
    ] == json.dumps({"row_count": 1})
    assert client.diagnostics_snapshot()["last_payloads"]["scenes"] == json.dumps(
        {"row_count": 1}
    )
    assert client.diagnostics_snapshot()["last_payloads"]["groups"] == json.dumps(
        {"row_count": 1}
    )
    assert client.diagnostics_snapshot()["last_payloads"][
        "group_devices"
    ] == json.dumps({"row_count": 1})

    # An admin-surface topic on a restricted client is unroutable: the
    # tier is not served that surface, so nothing is retained for it.
    feed(client, f"ampio/fromDB/{USER}/config/devices", devices_payload)
    assert "devices" not in client.diagnostics_snapshot()["last_payloads"]


def test_snapshot_retains_the_info_payload_redacted() -> None:
    """The retained info entry leaves out every field it does not parse, so a
    snapshot attached verbatim to a bug report carries no address or
    coordinates; the store still parses the raw reply (#137)."""
    client = _client()
    payload = info(
        mac=12345,
        userId=4,
        serverVersion="1865",
        city="Example Street 1, Springfield",
        lat="52.1000",
        lon="21.0000",
        local_ip="192.168.1.10",
        device_id="hw-0042",
        publicKey="PEMPEMPEM",
    )
    feed(client, f"ampio/fromDB/{USER}/data/info", payload)
    snap = client.diagnostics_snapshot()
    retained = snap["last_payloads"]["info"]
    for secret in ("Springfield", "52.1000", "21.0000", "192.168.1.10", "hw-0042"):
        assert secret not in retained
    assert json.loads(retained)["Results"]["mac"] == 12345


def test_snapshot_masks_the_host_identifiers_of_server_info() -> None:
    """`local_ip` and `device_id` read as the redaction marker, and `mac`
    stays, because `server_key` is built from it (#289)."""
    client = _client()
    payload = info(mac=12345, userId=4, local_ip="192.168.1.10", device_id="hw-0042")
    feed(client, f"ampio/fromDB/{USER}/data/info", payload)
    server_info = client.diagnostics_snapshot()["server_info"]
    assert server_info["local_ip"] == REDACTED
    assert server_info["device_id"] == REDACTED
    assert server_info["mac"] == 12345
    assert client.server_info is not None
    assert client.server_info.local_ip == "192.168.1.10"


def test_snapshot_keeps_a_free_text_version_out() -> None:
    """A version field outside the dotted-number form appears nowhere in the
    snapshot (#311)."""
    client = _client()
    marker = "private-host.example.invalid"
    payload = info(
        mac=12345,
        userId=4,
        serverVersion=marker,
        serverRevision=marker,
        mqttVersion=marker,
    )
    feed(client, f"ampio/fromDB/{USER}/data/info", payload)
    snap = client.diagnostics_snapshot()
    assert marker not in json.dumps(snap)
    assert snap["connection"]["protocol_violations"] == {}
    assert client.server_info is not None
    assert client.server_info.mac == 12345
    assert client.server_info.server_version is None
    assert client.server_info.server_revision is None
    assert client.server_info.mqtt_version is None


def test_snapshot_masks_the_account_in_the_last_error() -> None:
    """A publish timeout names the account's control topic. The snapshot
    masks the account segment and keeps the rest of the text (#289)."""
    client = AmpioClient("broker.lan", username="alice")
    client._stats.last_error = (
        "Broker did not acknowledge publish to ampio/control/alice/config within 5.0s"
    )
    assert client.diagnostics_snapshot()["connection"]["last_error"] == (
        f"Broker did not acknowledge publish to ampio/control/{ACCOUNT_PLACEHOLDER}"
        "/config within 5.0s"
    )


def test_snapshot_masks_the_host_in_the_last_error() -> None:
    """A connect error that names the broker host reads the redaction marker
    in its place (#289)."""
    client = AmpioClient("broker.lan", username="alice")
    client._stats.last_error = "[Errno 111] Connect call failed ('broker.lan', 1883)"
    last_error = client.diagnostics_snapshot()["connection"]["last_error"]
    assert "broker.lan" not in last_error
    assert last_error == f"[Errno 111] Connect call failed ('{REDACTED}', 1883)"


def test_snapshot_keeps_a_short_username_out_of_other_words() -> None:
    """The mask touches the account segment of a topic alone, so a one-letter
    username leaves the rest of the text intact (#289)."""
    client = AmpioClient("broker.lan", username="u")
    client._stats.last_error = "publish to ampio/control/u/config timed out"
    assert client.diagnostics_snapshot()["connection"]["last_error"] == (
        f"publish to ampio/control/{ACCOUNT_PLACEHOLDER}/config timed out"
    )


def test_snapshot_withholds_unparseable_info_bytes() -> None:
    """A truncated info reply is withheld from diagnostics."""
    client = _client()
    feed(client, f"ampio/fromDB/{USER}/data/info", '{"Results": {"city": "Example Str')
    assert client.diagnostics_snapshot()["last_payloads"]["info"] == REDACTED


def test_the_base_client_never_inspects_the_username() -> None:
    """The reserved login through the base class gets the standard view:
    a valid least-privilege choice, not an admin session."""
    filters = {
        topic for topic, _ in AmpioClient("host", username="admin")._subscriptions()
    }
    assert not any(
        t.startswith("ampio/from/") or "/config/" in t or "/md5/" in t for t in filters
    )


def test_the_admin_client_subscribes_to_the_raw_tree_and_the_digests() -> None:
    """The admin class widens the base filter set with the shapes the
    M-SERV serves the reserved login alone."""
    filters = {topic for topic, _ in AmpioAdminClient("host")._subscriptions()}
    assert "ampio/from/+/state/f/+" in filters
    assert "ampio/fromDB/admin/config/devices" in filters
    assert "ampio/fromDB/admin/md5/devices" in filters
    assert "device_api/from/list" in filters
    assert "device_api/from/+/info" in filters
    assert "ampio/fromDB/admin/config/data" in filters
    assert "ampio/fromDB/admin/config/flag_conditions" in filters
    assert "ampio/fromDB/admin/config/scenes" in filters


def test_diagnostics_keep_only_the_row_count_of_a_logic_table() -> None:
    """An integration row can carry a webhook URL, so no row content stays."""
    client = _admin_client()
    feed(
        client,
        "ampio/fromDB/admin/config/flag_conditions",
        json.dumps(
            {
                "List": [{"id": 1, "ipAddr": "http://example.invalid/hook"}],
                "Status": "OK",
                "Time": 1,
            }
        ),
    )
    summary = client.diagnostics_snapshot()["last_payloads"]["flag_conditions"]
    assert summary == json.dumps({"row_count": 1})


async def test_the_logic_tables_stay_out_of_discovery_and_refresh() -> None:
    """A retained table reply updates only its summary, and a refresh asks
    for none of the three tables."""
    broker = FakeBroker()
    client = make_admin_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        feed(
            client,
            "ampio/fromDB/admin/config/scenes",
            json.dumps({"List": []}),
            retain=True,
        )
        summaries = client.diagnostics_snapshot()["last_payloads"]
        assert summaries["config_scenes"] == json.dumps({"row_count": 0})
        broker.published.clear()
        await client.refresh()
        asked = {
            payload
            for topic, payload in broker.published
            if topic == "ampio/control/admin/config"
        }
        assert asked == {b"devices"}
    finally:
        await client.disconnect()


def test_dispatch_updates_last_message_at() -> None:
    """Every dispatched MQTT message advances the connection stats clock."""
    client = _client()
    assert client.diagnostics_snapshot()["connection"]["last_message_at"] is None
    feed(client, f"ampio/fromDB/{USER}/data/info", info(mac=1))
    assert client.diagnostics_snapshot()["connection"]["last_message_at"] is not None
    first = client.diagnostics_snapshot()["connection"]["last_message_at"]
    feed(client, f"ampio/fromDB/{USER}/data/info", info(mac=1))
    assert client.diagnostics_snapshot()["connection"]["last_message_at"] >= first


async def test_reconnect_count_increments_on_reconnect() -> None:
    """A poison-then-recover cycle bumps reconnect_count and captures the error."""
    broker = FakeBroker()
    # First connection: the stream drops so the runner reconnects. The
    # availability listener below clears the poison synchronously inside that
    # drop, so the second connection stays up and the count lands at exactly 1.
    broker.stream_error = aiomqtt.MqttError("simulated drop")
    client = AmpioClient(
        "host",
        username=USER,
        password="p",
        reconnect_interval=0.001,
        mqtt_client_factory=broker.factory,
    )

    def _recover(event: AvailabilityChanged) -> None:
        if not event.available:
            broker.stream_error = None

    client.subscribe(_recover, of=AvailabilityChanged)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    try:
        # Wait for the second connection to land (reconnect_count incremented).
        async with asyncio.timeout(2.0):
            while client.diagnostics_snapshot()["connection"]["reconnect_count"] < 1:
                await asyncio.sleep(0.01)
    finally:
        await client.disconnect()

    assert client.diagnostics_snapshot()["connection"]["reconnect_count"] == 1
    assert client.diagnostics_snapshot()["connection"]["started_at"] is not None
    assert client.diagnostics_snapshot()["connection"]["last_error"] == "simulated drop"


async def test_discovery_stays_incomplete_without_server_identity(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """An info reply without a mac must not complete discovery: a True
    wait promises the server key a consumer stores (#78)."""
    client, _broker = connected
    feed(client, STATES_TOPIC, devices())
    feed(client, INFO_TOPIC, info(mac=None, userId=4))  # carries no identity
    catalogue(client)
    feed(client, PARAMS_DEVICES_TOPIC, devices())
    assert await client.wait_for_initial_discovery(timeout=0.05) is False
    assert client.server_info is None

    feed(client, INFO_TOPIC, info(mac=555, userId=4, serverVersion="1865"))
    assert await client.wait_for_initial_discovery(timeout=1.0) is True
    assert client.server_info.server_key == "555"


@pytest.mark.parametrize("username", [None, ""])
async def test_username_is_required(username: str | None) -> None:
    """Every topic is namespaced by account; without one the client would
    subscribe to `ampio/fromDB//...` - a namespace no M-SERV serves - and
    fail minutes later as discovery that never completes."""
    with pytest.raises(ValueError):
        AmpioClient("host", username=username)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        await AmpioClient.check_connection("host", username, None)  # type: ignore[arg-type]


def test_subscribe_rejects_an_empty_of_tuple() -> None:
    """An empty tuple would register a listener no event can ever match;
    the mistake surfaces at registration, like the object_id misuse."""
    client = _client()
    with pytest.raises(ValueError):
        client.subscribe(lambda event: None, of=())


def test_reconnect_interval_must_be_positive() -> None:
    """Zero would hot-spin the reconnect loop against a down broker."""
    with pytest.raises(ValueError):
        AmpioClient("host", username=USER, reconnect_interval=0)


async def test_fetch_rejects_a_store_gated_endpoint() -> None:
    """A store-gated reply produces no fetchable value, so a fetch over
    one is a programming error surfaced loudly, not a silent hang."""
    client = _client()
    with pytest.raises(RuntimeError):
        await client._fetch(("states",), 0.1, "unreachable")


def test_diagnostics_snapshot_is_credential_free_and_complete() -> None:
    """The one dict a consumer diagnostics platform emits as-is: every
    documented key present, no trace of host or password."""
    client = AmpioAdminClient(
        "secret-host.local",
        "s3cr3t-pw",  # betterleaks:allow
    )
    feed(client, ADMIN_DEVICES, devices(_module_row(7, 0xCAFE)))
    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/data/info",
        info(mac="555", userId=-1, serverVersion="1865"),
    )
    snap = client.diagnostics_snapshot()
    assert snap["available"] is False
    assert snap["auth_failure"] is None
    assert snap["server_info"]["mac"] == 555
    assert snap["mac_collisions"] == []
    assert snap["params_gap"] == []
    (module_row,) = snap["modules"]
    assert set(module_row) == {
        "id",
        "mac",
        "typ_urzadzenia",
        "model",
        "last_seen",
        "supply_voltage",
        "temperature",
        "mac_group",
        "parent",
        "online",
    }
    assert module_row["id"] == 7
    assert set(snap["connection"]) == {
        "started_at",
        "reconnect_count",
        "last_message_at",
        "last_error",
        "subscribe_failures",
        "protocol_violations",
    }
    assert "devices" in snap["last_payloads"]
    flat = json.dumps(snap)
    assert "secret-host" not in flat
    assert "s3cr3t-pw" not in flat


def test_diagnostics_keys_carry_no_account() -> None:
    """The topic-keyed entries mask the account segment, so a consumer
    publishes the snapshot without rewriting keys of its own (#221). The
    surface stays readable, and a global topic keeps its whole form."""
    client = AmpioClient("h", username="acct-9f2")
    feed(client, "ampio/fromDB/acct-9f2/data/devices", '{"List": [{"id": 5}]}')
    snap = client.diagnostics_snapshot()
    violations = snap["connection"]["protocol_violations"]
    assert list(violations) == ["ampio/fromDB/<account>/data/devices"]
    assert "acct-9f2" not in json.dumps(snap)


def test_diagnostics_snapshot_module_rows_mirror_liveness() -> None:
    """One row per module sorted by id, copying the store's liveness and
    health fields: a live push for the module's object moves the row's
    ``last_seen``, and its ``b/4F`` broadcast fills the health pair."""
    client = _admin_client()
    feed(
        client,
        ADMIN_DEVICES,
        devices(_module_row(9, 0xBEEF), _module_row(7, 0xCAFE)),
    )
    feed(client, ADMIN_PARAMS_DEVICES_TOPIC, params_of(_object_row(10, "cafe")))
    catalogue(client, _object_row(10, "cafe"))
    rows = client.diagnostics_snapshot()["modules"]
    assert [row["id"] for row in rows] == [7, 9]
    assert rows[0]["last_seen"] is None

    feed(
        client,
        f"ampio/fromDB/{ADMIN_USER}/ob/10/state",
        '{"state": "1", "on": 1779565263813}',
    )
    feed(client, "ampio/from/CAFE/b/4F", '{"d":[254,79,63,142],"m":51966}')
    states = '{"method":"devices_status","params":[{"macProd":1007,"state":-1}]}'
    feed(client, MODULE_STATES_TOPIC, states)
    module = client.modules[7]
    assert module.last_seen is not None
    assert module.supply_voltage is not None
    assert client.diagnostics_snapshot()["modules"][0] == {
        "id": 7,
        "mac": "0xCAFE",
        "typ_urzadzenia": 4,
        "model": module.model,
        "last_seen": module.last_seen,
        "supply_voltage": module.supply_voltage,
        "temperature": module.temperature,
        "mac_group": 0,
        "parent": "",
        "online": False,
    }


def test_diagnostics_snapshot_module_rows_carry_the_group_and_parent() -> None:
    """A device behind a CAN module reports the link to it as served (#325)."""
    client = _admin_client()
    feed(
        client,
        ADMIN_DEVICES,
        devices(
            _module_row(7, 0xCAFE),
            {**_module_row(9, 0x09), "macGroup": 1, "parent": "0_cafe"},
        ),
    )
    rows = client.diagnostics_snapshot()["modules"]
    assert [(row["id"], row["mac_group"], row["parent"]) for row in rows] == [
        (7, 0, ""),
        (9, 1, "0_cafe"),
    ]


@pytest.mark.parametrize(
    ("username", "host", "text", "expected"),
    [
        # Two topics in one message: each account segment masks on its own.
        (
            "alice",
            "broker.lan",
            "ampio/control/alice/config,ampio/fromDB/alice/data/info",
            (
                f"ampio/control/{ACCOUNT_PLACEHOLDER}/config,"
                f"ampio/fromDB/{ACCOUNT_PLACEHOLDER}/data/info"
            ),
        ),
        # Punctuation after a topic stays.
        (
            "alice",
            "broker.lan",
            "(ampio/control/alice)",
            f"(ampio/control/{ACCOUNT_PLACEHOLDER})",
        ),
        # A username with a quote or a space masks whole.
        (
            "'al ice'",
            "broker.lan",
            "publish to ampio/control/'al ice'/states timed out",
            f"publish to ampio/control/{ACCOUNT_PLACEHOLDER}/states timed out",
        ),
        # A host at the end of a sentence, and in another letter case.
        (
            "alice",
            "broker.lan",
            "Cannot connect to broker.lan.",
            f"Cannot connect to {REDACTED}.",
        ),
        (
            "alice",
            "broker.lan",
            "Cannot connect to BROKER.LAN",
            f"Cannot connect to {REDACTED}",
        ),
        # A host with a port.
        ("alice", "broker.lan", "broker.lan:1883 refused", f"{REDACTED}:1883 refused"),
        # An IPv6 host leaves a longer address alone.
        ("alice", "2001:db8::1", "reached 2001:db8::1:2", "reached 2001:db8::1:2"),
        (
            "alice",
            "2001:db8::1",
            "reached 2001:db8::1 once",
            f"reached {REDACTED} once",
        ),
        # A host that equals a topic word leaves the topic and the placeholder alone.
        (
            "alice",
            "control",
            "publish to ampio/control/alice/config timed out",
            f"publish to ampio/control/{ACCOUNT_PLACEHOLDER}/config timed out",
        ),
        (
            "alice",
            "account",
            "ampio/control/alice/x",
            f"ampio/control/{ACCOUNT_PLACEHOLDER}/x",
        ),
    ],
)
def test_the_last_error_mask_keeps_the_rest_of_the_text(
    username: str, host: str, text: str, expected: str
) -> None:
    """The mask covers each account segment and each whole host token, and
    nothing else (#289)."""
    client = AmpioClient(host, username=username)
    client._stats.last_error = text
    assert client.diagnostics_snapshot()["connection"]["last_error"] == expected


def test_the_retained_info_reply_keeps_only_parsed_values() -> None:
    """An unknown key leaves no trace, and a version field that is not a
    dotted number reads the redaction marker (#297, #308)."""
    client = _client()
    payload = json.dumps(
        {
            "Status": "ok",
            "Extra": "hidden",
            "Results": {
                "mac": 12345,
                "userId": 4,
                "serverVersion": {"password": "secret-pass"},
                "alice": 0,
                "city": "Springfield",
            },
        }
    )
    feed(client, f"ampio/fromDB/{USER}/data/info", payload)
    retained = json.loads(client.diagnostics_snapshot()["last_payloads"]["info"])
    assert retained == {
        "Results": {"mac": 12345, "userId": 4, "serverVersion": REDACTED},
    }


def test_a_leaf_id_that_is_not_text_names_its_row_and_not_its_value() -> None:
    """A protocol violation names the row that carried the `leafId`, and the
    value stays out of the report (#297)."""
    client = _client()
    feed(client, PARAMS_DEVICES_TOPIC, params_table({"id": 5, "params": 0}))
    feed(
        client,
        f"ampio/fromDB/{USER}/data/devices",
        details({"id": 5, "leafId": {"password": "secret-pass"}}),
    )
    violations = client.diagnostics_snapshot()["connection"]["protocol_violations"]
    (reason,) = violations.values()
    assert "secret-pass" not in reason
    assert "row id 5" in reason


def test_an_unrecognized_leaf_is_reported_with_its_classifying_columns() -> None:
    """The report carries the raw leaf and the columns that classify the
    row, and leaves the Designer name out (#325)."""
    client = _client()
    row = {
        "id": 5,
        "leafId": "1_11000209_257_2_0",
        "typ_komponentu": "przekaznik",
        "interpretacja": 1,
        "funkcja": 3,
        "type": "256",
        "format": "%d",
        "opis_menu": "private-relay-name",
    }
    feed(client, PARAMS_DEVICES_TOPIC, params_of(row, {"id": 6}))
    feed(client, f"ampio/fromDB/{USER}/data/devices", details(row, {"id": 6}))
    snap = client.diagnostics_snapshot()
    assert snap["unrecognized"] == [
        {
            "id": 5,
            "leafId": "1_11000209_257_2_0",
            "typ_komponentu": "przekaznik",
            "interpretacja": 1,
            "funkcja": 3,
            "type": 256,
            "format": "%d",
        }
    ]
    assert snap["leafless"] == []
    assert snap["connection"]["protocol_violations"] == {}
    assert list(client.objects) == [6]
    assert "private-relay-name" not in json.dumps(snap)


def test_a_nested_server_version_reads_as_none() -> None:
    """A version field that is not a scalar never becomes text in
    `server_info`, so a nested value stays out of the report (#297)."""
    client = _client()
    payload = json.dumps(
        {"Results": {"mac": 1, "userId": 4, "serverVersion": {"password": "SECRET"}}}
    )
    feed(client, f"ampio/fromDB/{USER}/data/info", payload)
    assert client.server_info is not None
    assert client.server_info.server_version is None
    assert "SECRET" not in json.dumps(client.diagnostics_snapshot())
