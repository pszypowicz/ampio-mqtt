"""The fixture seam: build a store, apply a reply, read the events."""

import json

import pytest
from conftest import details, devices, params_of, params_table

from ampio_mqtt import (
    AmpioAdminClient,
    AmpioClient,
    ModuleAddress,
    NotConfigured,
    ObjectAdded,
    parse_module_address,
)
from ampio_mqtt.testing import AdminStore, AmpioStore, apply_reply, build_store

# Live object-group rows from an M-SERV (serverVersion 1967). Designer offers
# no unit field for a group, so `url` is null. One such row used to refuse the
# whole params_devices reply. The matching data/devices row is leafless
# (`leafId` empty, `typ_komponentu` "custom"); every group id shares that
# shape aside from `id`.
_OBJECT_GROUP_IDS = (245, 255, 264, 273, 335, 344, 353, 354, 363)
_OBJECT_GROUP_DEVICES = {
    "typ_komponentu": "custom",
    "leafId": "",
    "type": "",
    "interpretacja": 1,
    "funkcja": 1,
}
_OBJECT_GROUP_PARAMS = (
    {
        "id": 245,
        "params": 137438953473,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "17:246,18:247,19:248,20:249,21:250,22:251,23:252,24:253",
    },
    {
        "id": 255,
        "params": 137438953473,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "44:256,45:257,46:258,47:259,48:260,49:261,50:262,51:263",
    },
    {
        "id": 264,
        "params": 137438953473,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "52:265,53:266,55:268,56:269,57:270,59:272",
    },
    {
        "id": 273,
        "params": 137438953473,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "60:274,61:275,63:277,64:278,65:279,67:281",
    },
    {
        "id": 335,
        "params": 1,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "84:336,85:337,87:339,88:340,89:341,91:343",
    },
    {
        "id": 344,
        "params": 1,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "92:345,93:346,95:348,96:349,97:350,99:352",
    },
    {
        "id": 353,
        "params": 1,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "100:45,101:46,103:48,104:49,105:50,107:52",
    },
    {
        "id": 354,
        "params": 1,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "108:355,109:356,111:358,112:359,113:360,115:362",
    },
    {
        "id": 363,
        "params": 1,
        "param1": 1.0,
        "url": None,
        "czas": 0,
        "powiazane": "116:364,117:365,119:367,120:368,121:369,123:371",
    },
)


def _catalogue(*items: dict) -> tuple[dict, dict]:
    """The decoded pair one catalogue reply is carried by."""
    return json.loads(params_of(*items)), json.loads(details(*items))


def test_build_store_follows_the_client_class() -> None:
    assert type(build_store(AmpioClient)) is AmpioStore
    assert type(build_store(AmpioAdminClient)) is AdminStore


def test_apply_reply_admits_a_row_through_the_real_door() -> None:
    store = build_store(AmpioClient)
    params, catalogue = _catalogue({"id": 41, "opis_menu": "Lamp"})
    assert apply_reply(store, "params_devices", params) == []
    added = apply_reply(store, "data_devices", catalogue)
    assert [type(e) for e in added] == [ObjectAdded]
    assert store.objects[41].name == "Lamp"


def test_apply_reply_loads_object_group_rows_with_a_null_url_as_leafless() -> None:
    """A null url on an object group must not refuse the params table.

    Ordinary objects with no unit carry a single space. Groups carry null,
    and one null used to refuse the whole reply so discovery never finished.
    The matching data/devices row is a leafless custom object, so the door
    records it on ``leafless`` and leaves it out of ``objects``.
    """
    store = build_store(AmpioClient)
    params = json.loads(params_table(*_OBJECT_GROUP_PARAMS))
    assert apply_reply(store, "params_devices", params) == []
    catalogue = json.loads(
        details(*({"id": oid, **_OBJECT_GROUP_DEVICES} for oid in _OBJECT_GROUP_IDS))
    )
    events = apply_reply(store, "data_devices", catalogue)
    expected_leafless = tuple((oid, None) for oid in _OBJECT_GROUP_IDS)
    assert events == [NotConfigured(leafless=expected_leafless)]
    assert store.leafless == expected_leafless
    assert store.objects == {}
    assert store.unrecognized == ()


def test_apply_reply_refuses_a_leafless_row_the_way_the_wire_does() -> None:
    store = build_store(AmpioClient)
    params, catalogue = _catalogue({"id": 41, "leafId": "", "opis_menu": "Lamp"})
    apply_reply(store, "params_devices", params)
    events = apply_reply(store, "data_devices", catalogue)
    assert events == [NotConfigured(leafless=((41, "Lamp"),))]
    assert store.leafless == ((41, "Lamp"),)
    assert store.objects == {}


def test_apply_reply_refuses_an_unrecognized_leaf_the_way_the_wire_does() -> None:
    store = build_store(AmpioClient)
    params, catalogue = _catalogue(
        {"id": 41, "leafId": "1_11000209_257_2_0", "opis_menu": "Relay"}, {"id": 42}
    )
    apply_reply(store, "params_devices", params)
    events = apply_reply(store, "data_devices", catalogue)
    assert events[-1] == NotConfigured(unrecognized=((41, "Relay"),))
    assert store.unrecognized == ((41, "Relay"),)
    assert list(store.objects) == [42]


def test_apply_reply_reaches_the_admin_module_list() -> None:
    store = build_store(AmpioAdminClient)
    row = {"id": 2, "mac": 0xB, "mac_global": 102}
    payload = json.loads(devices(row, {**row, "id": 3}))
    assert apply_reply(store, "devices", payload) == [
        NotConfigured(collisions=((0xB, (2, 3)),))
    ]
    assert store.modules == {}


def test_apply_reply_names_an_endpoint_the_library_does_not_serve() -> None:
    with pytest.raises(KeyError):
        apply_reply(build_store(AmpioClient), "no_such_endpoint", {})


def test_apply_reply_names_an_endpoint_this_store_applies_no_reply_for() -> None:
    """Two boundaries, two errors: an unknown name and a known one the
    store holds no handler for."""
    store = build_store(AmpioClient)
    with pytest.raises(RuntimeError, match="devices"):
        apply_reply(store, "devices", {})
    with pytest.raises(RuntimeError, match="groups"):
        apply_reply(store, "groups", {})


def test_parse_module_address_reads_a_leaf_token() -> None:
    assert parse_module_address("0_cb8f_76_0_3") == ModuleAddress(
        mac=0xCB8F, channel=3, sf_id=76, sub_sf_id=0
    )
