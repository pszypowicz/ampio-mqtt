"""Direct tests for the pure parsers in `ampio_mqtt._protocol`."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from ampio_mqtt import (
    AccessTier,
    AmpioModule,
    AmpioProtocolError,
    AmpioServerInfo,
    BusEventRaised,
    ModuleAddress,
    ThermostatState,
)
from ampio_mqtt._protocol import (
    ADMIN_ENDPOINTS,
    BASE_ENDPOINTS,
    CCT_PREFIX,
    ENDPOINT_BY_NAME,
    ENDPOINTS,
    RAW_BUZZER_OFF,
    RAW_BUZZER_SILENCE,
    RAW_IDENTIFY_OFF,
    RAW_IDENTIFY_ON,
    RAW_OUTPUT_FUNCTION_BY_SF,
    REDACTED,
    CatalogueDigest,
    ColorTempFrame,
    DiagnosticsReport,
    EndpointReply,
    ModuleInfo,
    ModuleStates,
    RawChannelEdge,
    Router,
    SnapshotEntry,
    StateUpdate,
    account_free_topic,
    decode_envelope,
    md5_topic,
    parse_app_sync_devices,
    parse_color_temp_frame,
    parse_devices,
    parse_diagnostics,
    parse_group_devices,
    parse_groups,
    parse_locations,
    parse_module_address,
    parse_params_devices,
    parse_scenes,
    parse_server_info,
    parse_snapshot_seed,
    parse_stan_json,
    parse_states_snapshot,
    raw_buzzer_pattern_payload,
    raw_buzzer_payload,
    raw_output_payload,
    raw_restart_payload,
    raw_write_topic,
    redact_info_reply,
    request_topic,
    response_topic,
    server_below_baseline,
    to_int,
)

# One router per suite: topic classification is stateless per account.
# The full endpoint table: these tests cover topic shapes, not tier scoping.
_route = Router("u", ENDPOINTS, admin=True).route


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, 1),
        ("2", 2),
        (3.7, 3),
        (None, None),
        ("not-a-number", None),
        ("", None),
        # `json.loads` reads `Infinity` and `NaN` as floats (#291).
        (float("inf"), None),
        (float("nan"), None),
    ],
)
def test_to_int(value: object, expected: int | None) -> None:
    assert to_int(value) == expected


# Every column the live M-SERV serves on every row of the object catalogue.
# A test that drops one is making a point about that column.
_APP_SYNC_COLUMNS = (
    "id",
    "typ_komponentu",
    "interpretacja",
    "funkcja",
    "leafId",
    "opis_menu",
    "type",
    "format",
)


def _app_row(**over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": 41,
        "typ_komponentu": "temp",
        "interpretacja": 1,
        "funkcja": 7,
        "leafId": "0_cb8f_76_0_0",
        "opis_menu": "Salon",
        "type": None,
        "format": "",
    }
    return {**row, **over}


def _rows(*items: dict[str, object]) -> str:
    return json.dumps({"Status": 0, "List": list(items)})


def test_parse_app_sync_devices_returns_the_shared_columns() -> None:
    """The app-sync catalogue serves no `params`, `czas`, or `url` column.
    `data/params_devices` carries the three on every tier."""
    items = parse_app_sync_devices(json.loads(_rows(_app_row())))
    assert [row.id for row in items] == [41]
    assert items[0].typ_komponentu == "temp"
    assert items[0].interpretacja == 1
    assert items[0].funkcja == 7
    assert items[0].leaf_id == "0_cb8f_76_0_0"
    assert items[0].name == "Salon"
    assert items[0].matter_device_type is None


@pytest.mark.parametrize("column", _APP_SYNC_COLUMNS)
def test_parse_app_sync_devices_refuses_a_row_without_a_served_column(
    column: str,
) -> None:
    row = _app_row()
    del row[column]
    with pytest.raises(AmpioProtocolError, match=column):
        parse_app_sync_devices(json.loads(_rows(row)))


@pytest.mark.parametrize("column", ["id", "interpretacja", "funkcja"])
def test_parse_app_sync_devices_refuses_a_column_that_is_not_an_integer(
    column: str,
) -> None:
    with pytest.raises(AmpioProtocolError, match=column):
        parse_app_sync_devices(json.loads(_rows(_app_row(**{column: "junk"}))))


def test_parse_app_sync_devices_refuses_a_typ_komponentu_that_is_not_text() -> None:
    with pytest.raises(AmpioProtocolError, match="typ_komponentu"):
        parse_app_sync_devices(json.loads(_rows(_app_row(typ_komponentu=7))))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("256", 256),  # 0x0100 On/Off Light, the tagged shape
        ("", None),  # untagged, the empty-string shape
        (None, None),  # untagged, the null shape
    ],
)
def test_parse_app_sync_devices_matter_device_type(
    raw: object, expected: int | None
) -> None:
    items = parse_app_sync_devices(json.loads(_rows(_app_row(type=raw))))
    assert items[0].matter_device_type == expected


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("%.1f V", "%.1f V"),
        ("%.3f A", "%.3f A"),  # the live shape
        ("", ""),
        (None, ""),  # a null format reads as empty
    ],
)
def test_parse_app_sync_devices_format(fmt: object, expected: str) -> None:
    items = parse_app_sync_devices(json.loads(_rows(_app_row(format=fmt))))
    assert items[0].format == expected


@pytest.mark.parametrize("value", [123, 1.5, True, [], {}])
def test_a_leaf_column_that_is_neither_string_nor_null_is_refused(
    value: object,
) -> None:
    with pytest.raises(AmpioProtocolError, match="expected text or null"):
        parse_app_sync_devices(json.loads(_rows(_app_row(leafId=value))))


def _params_row(**over: object) -> dict[str, object]:
    """A well-formed `data/params_devices` row."""
    row: dict[str, object] = {"id": 5, "params": 17, "czas": 500, "url": "kWh"}
    return {**row, **over}


def test_parse_params_devices_carries_the_config_columns() -> None:
    table = parse_params_devices(json.loads(_rows(_params_row())))
    assert table[5].params == 17
    assert table[5].czas == 500
    assert table[5].url == "kWh"


@pytest.mark.parametrize("column", ["id", "params", "czas", "url"])
def test_parse_params_devices_refuses_a_row_without_a_served_column(
    column: str,
) -> None:
    row = _params_row()
    del row[column]
    with pytest.raises(AmpioProtocolError, match=column):
        parse_params_devices(json.loads(_rows(row)))


@pytest.mark.parametrize("column", ["id", "params", "czas"])
def test_parse_params_devices_refuses_a_column_that_is_not_an_integer(
    column: str,
) -> None:
    with pytest.raises(AmpioProtocolError, match=column):
        parse_params_devices(json.loads(_rows(_params_row(**{column: "junk"}))))


@pytest.mark.parametrize(
    ("row", "reason"),
    [
        (
            _params_row(id="245", url=7),
            "row id 245: `url` is a number, expected text or null",
        ),
        (_params_row(url=True), "row id 5: `url` is a boolean, expected text or null"),
        (_params_row(url=[]), "row id 5: `url` is an array, expected text or null"),
        (_params_row(url={}), "row id 5: `url` is an object, expected text or null"),
        (_params_row(czas=""), "row id 5: `czas` is empty text, expected an integer"),
        (_params_row(czas="x"), "row id 5: `czas` is text, expected an integer"),
        ({"id": 5, "params": 0, "czas": 0}, "row id 5: `url` is missing"),
        (_params_row(id=None), "row at index 1: `id` is null, expected an integer"),
        ({"params": 0, "czas": 0, "url": ""}, "row at index 1: `id` is missing"),
    ],
)
def test_a_refused_row_is_named_with_the_type_it_holds(
    row: dict[str, object], reason: str
) -> None:
    """The reason names the row by id, or by its index in the list when the
    id is unreadable (#364)."""
    payload = json.loads(_rows(_params_row(id=1), row))
    with pytest.raises(AmpioProtocolError) as caught:
        parse_params_devices(payload)
    assert str(caught.value) == f"params_devices table {reason}"


def test_a_row_that_is_not_an_object_is_named_by_its_index() -> None:
    with pytest.raises(AmpioProtocolError) as caught:
        parse_params_devices({"List": [_params_row(), None]})
    assert str(caught.value) == (
        "params_devices table row at index 1 is null, expected an object"
    )


@pytest.mark.parametrize(
    ("parser", "row", "reason"),
    [
        (
            parse_app_sync_devices,
            _app_row(id=9, funkcja=None),
            "object catalogue row id 9: `funkcja` is null, expected an integer",
        ),
        (
            parse_app_sync_devices,
            _app_row(id=9, leafId=7),
            "object catalogue row id 9: `leafId` is a number, expected text or null",
        ),
        (
            parse_devices,
            {"id": 9},
            "module list row id 9: `mac` is missing",
        ),
        (
            parse_states_snapshot,
            {"id": 9, "stan_json": None},
            "states snapshot row id 9: `stan_json` is null, expected text",
        ),
        (
            parse_groups,
            {"id": 9, "opis_menu": ""},
            "room table row id 9: `opis_menu` is empty text, expected a name",
        ),
        (
            parse_locations,
            {"id": 9, "opis_menu": ""},
            "locations table row id 9: `opis_menu` is empty text, expected a name",
        ),
        (
            parse_group_devices,
            {"id_obiektu": 9, "id_grupy": None},
            (
                "room membership table row at index 0: `id_grupy` is null, "
                "expected an integer"
            ),
        ),
    ],
)
def test_every_table_names_its_refused_row(
    parser: Callable[[dict[str, object]], object], row: dict[str, object], reason: str
) -> None:
    with pytest.raises(AmpioProtocolError) as caught:
        parser(json.loads(_rows(row)))
    assert str(caught.value) == reason


@pytest.mark.parametrize(
    ("infos", "reason"),
    [
        (None, "`Infos` is null, expected an array"),
        ([{"id": 1}, 5], "`Infos` entry at index 1 is a number, expected an object"),
        ([{"id": 1}, {}], "`Infos` entry at index 1: `id` is missing"),
    ],
)
def test_a_refused_scene_names_the_row_and_the_entry(
    infos: object, reason: str
) -> None:
    row = {"id": 3, "parentId": -1, "sceneName": "x", "active": 0, "Infos": infos}
    with pytest.raises(AmpioProtocolError) as caught:
        parse_scenes(json.loads(_rows(row)))
    assert str(caught.value) == f"scene catalogue row id 3: {reason}"


@pytest.mark.parametrize(
    ("blob", "reason"),
    [
        ("junk", "`stan_json` is not JSON"),
        ("[1]", "`stan_json` holds an array, expected an object"),
        ('{"state": "1", "on": null}', "`on` is null, expected a number"),
        ('{"on": 1}', "`state` is missing"),
        ('{"on": 1, "state": null}', "`state` is null, expected a value"),
    ],
)
def test_a_refused_snapshot_blob_names_its_row(blob: str, reason: str) -> None:
    with pytest.raises(AmpioProtocolError) as caught:
        parse_snapshot_seed(SnapshotEntry(id=41, stan_json=blob))
    assert str(caught.value) == f"states snapshot row id 41: {reason}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (17, 17),  # bit0 + bit4 (the live phantom shape)
        ("16", 16),  # string coerced
        (137438953473, 137438953473),  # >32-bit matter-exposed value
    ],
)
def test_parse_params_devices_params(raw: object, expected: int) -> None:
    table = parse_params_devices(json.loads(_rows(_params_row(params=raw))))
    assert table[5].params == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (500, 500),  # the raw 10 ms ticks
        ("500", 500),  # string coerced
        (0, 0),  # configured off
    ],
)
def test_parse_params_devices_czas(raw: object, expected: int) -> None:
    table = parse_params_devices(json.loads(_rows(_params_row(czas=raw))))
    assert table[5].czas == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("V", "V"),
        ("", ""),  # the live shape: no unit configured
        (" ", " "),  # Designer's "without unit" sentinel
        (None, ""),  # an object group: Designer offers no unit field
    ],
)
def test_parse_params_devices_url(url: object, expected: str) -> None:
    table = parse_params_devices(json.loads(_rows(_params_row(url=url))))
    assert table[5].url == expected


@pytest.mark.parametrize(
    "parser",
    [
        parse_app_sync_devices,
        parse_devices,
        parse_params_devices,
        parse_scenes,
        parse_states_snapshot,
        parse_server_info,
    ],
)
def test_unparseable_payloads_are_refused(parser) -> None:
    """A reply that is not the surface's own document shape is a protocol
    break. Nothing downstream can tell a tolerated one from an empty one."""
    with pytest.raises(AmpioProtocolError):
        parser({})


@pytest.mark.parametrize("payload", ["not json", "null", "[1, 2, 3]", '"text"', ""])
def test_decode_envelope_refuses_a_reply_that_is_not_a_json_object(
    payload: str,
) -> None:
    """The envelope decode is the one gate on the reply's outer shape, so
    every parser below it reads a mapping or never runs."""
    with pytest.raises(AmpioProtocolError):
        decode_envelope(payload, "test")


def _module_row(**over: object) -> dict[str, object]:
    """A well-formed `devices` module row."""
    row: dict[str, object] = {
        "id": 5,
        "mac": 0xCAFE,
        "mac_global": 0xBEEF,
        "nazwa_urzadzenia": "M-DOT-9",
        "typ_urzadzenia": 11,
        "wersja_softu": 908,
        "wersja_pcb": 12,
        "macGroup": 0,
        "parent": "",
    }
    return {**row, **over}


def test_parse_devices_reads_the_module_row() -> None:
    modules = parse_devices(json.loads(_rows(_module_row())))
    assert [m.id for m in modules] == [5]
    assert modules[0].mac == 0xCAFE and modules[0].mac_global == 0xBEEF
    assert modules[0].wersja_softu == 908 and modules[0].wersja_pcb == 12


def test_parse_devices_reads_the_group_and_parent_as_served() -> None:
    row = _module_row(mac=9, macGroup=1, parent="0_cafe")
    (module,) = parse_devices(json.loads(_rows(row)))
    assert (module.mac_group, module.parent) == (1, "0_cafe")


@pytest.mark.parametrize("column", list(_module_row()))
def test_parse_devices_refuses_a_row_without_a_served_column(column: str) -> None:
    row = _module_row()
    del row[column]
    with pytest.raises(AmpioProtocolError, match=column):
        parse_devices(json.loads(_rows(row)))


def test_parse_states_snapshot_reads_every_row() -> None:
    entries = parse_states_snapshot(
        json.loads(_rows({"id": 7, "stan_json": '{"state":"1","on":1789000000000}'}))
    )
    assert [(e.id, e.stan_json) for e in entries] == [
        (7, '{"state":"1","on":1789000000000}')
    ]


@pytest.mark.parametrize("column", ["id", "stan_json"])
def test_parse_states_snapshot_refuses_a_row_without_a_served_column(
    column: str,
) -> None:
    row = {"id": 7, "stan_json": '{"state":"1","on":1789000000000}'}
    del row[column]
    with pytest.raises(AmpioProtocolError, match=column):
        parse_states_snapshot(json.loads(_rows(row)))


@pytest.mark.parametrize(
    "payload",
    [
        "255",  # plain text: no stamp to order the value by
        "not json at all",
        json.dumps([1, 2]),
        json.dumps({"state": "1"}),  # no `on` stamp
        json.dumps({"state": "0", "fallback": True}),  # a snapshot placeholder
        json.dumps({"state": "1", "on": "now"}),  # a stamp nothing can order by
        json.dumps({"on": 1700}),  # no value
        json.dumps({"state": None, "on": 1700}),  # a null value is no value
    ],
)
def test_a_state_push_without_a_value_and_a_stamp_is_refused(payload: str) -> None:
    """Every live push carries both, so a payload missing one is a fault to
    report rather than a value to stamp with this process's own clock."""
    with pytest.raises(AmpioProtocolError):
        _route("ampio/fromDB/u/ob/41/state", payload)


def test_parse_devices_resolves_the_model_name() -> None:
    """The model column is derived from the type code. A type code outside
    the catalogue resolves to None rather than failing the row."""
    modules = parse_devices(
        json.loads(
            _rows(
                _module_row(id=1, typ_urzadzenia=44),  # M-SENS
                _module_row(id=5, typ_urzadzenia=999),  # unknown type
            )
        )
    )
    by_id = {m.id: m for m in modules}
    assert by_id[1].model == "M-SENS"
    assert by_id[5].model is None


def test_parse_devices_returns_modules() -> None:
    [module] = parse_devices(json.loads(_rows(_module_row(id=3))))
    assert isinstance(module, AmpioModule)
    assert module.id == 3 and module.last_seen is None


def test_parse_server_info_extracts_safe_fields() -> None:
    payload = json.dumps(
        {
            "Results": {
                "mac": 1234,
                "userId": "-1",
                "serverVersion": "3.4.5",
                "local_ip": "192.168.1.10",
                "secretToken": "ignored",
            }
        }
    )
    info = parse_server_info(json.loads(payload))
    assert info.mac == 1234
    assert info.user_id == -1
    assert info.server_version == "3.4.5"
    assert info.local_ip == "192.168.1.10"


@pytest.mark.parametrize(
    "payload",
    [
        # The baseline server always wraps the fields in `Results`.
        json.dumps({"mac": 1}),
        # ... and always reports its mac: an identity-less reply is refused,
        # which is what keeps `AmpioServerInfo.server_key` populated by
        # construction.
        json.dumps({"Results": {}}),
        json.dumps({"Results": {"serverVersion": "1865"}}),
        # ... and always names the asking account, which is the wire's own
        # verdict on the tier the session is served.
        json.dumps({"Results": {"mac": 1}}),
    ],
)
def test_parse_server_info_refuses_a_reply_without_the_identity(payload: str) -> None:
    with pytest.raises(AmpioProtocolError):
        parse_server_info(json.loads(payload))


def test_redact_info_reply_keeps_only_the_parsed_values() -> None:
    """Every key outside the identity and the version fields is left out, so
    the retained copy carries neither the private values nor their names."""
    payload = json.dumps(
        {
            "Status": 0,
            "Results": {
                "mac": 1234,
                "userId": -1,
                "serverVersion": "1865",
                "serverRevision": "409",
                "mqttVersion": "5",
                "city": "Example Street 1, Springfield",
                "lat": "52.1000",
                "lon": "21.0000",
                "cloudInfo": {"host": "cloud.example", "port": 8883},
                "local_ip": "192.168.1.10",
                "device_id": "hw-0042",
                "publicKey": "PEMPEMPEM",
            },
        }
    )
    redacted = redact_info_reply(json.loads(payload))
    data = json.loads(redacted)
    results = data["Results"]
    assert results["mac"] == 1234
    assert results["userId"] == -1
    assert results["serverVersion"] == "1865"
    assert results["serverRevision"] == "409"
    assert results["mqttVersion"] == "5"
    assert "Status" not in data
    private = ("city", "lat", "lon", "cloudInfo", "local_ip", "device_id", "publicKey")
    for key in private:
        assert key not in results
    assert "Springfield" not in redacted
    assert "52.1000" not in redacted


def test_redact_info_reply_leaves_out_unknown_top_level_keys() -> None:
    """A top-level key is left out too: the allowlist
    covers fields a future firmware adds anywhere in the envelope."""
    payload = json.dumps(
        {"Results": {"mac": 1, "userId": -1}, "debugDump": {"ip": "10.0.0.1"}}
    )
    data = json.loads(redact_info_reply(json.loads(payload)))
    assert data == {"Results": {"mac": 1, "userId": -1}}


@pytest.mark.parametrize(
    "results",
    [
        {},
        {"mac": "broker.example.invalid", "userId": -1},
        {"mac": 1, "userId": "broker.example.invalid"},
        {"mac": 1},
    ],
)
def test_redact_info_reply_withholds_a_reply_the_parser_refuses(
    results: dict[str, object],
) -> None:
    """A reply that `parse_server_info` refuses is withheld outright (#308)."""
    data = {"Status": "OK", "Results": {**results, "serverVersion": "1865"}}
    assert redact_info_reply(data) == REDACTED


def test_redact_info_reply_keeps_the_parsed_identity() -> None:
    """`mac` and `userId` read as the integers the parser returns (#308)."""
    data = json.loads(redact_info_reply({"Results": {"mac": "12345", "userId": "-1"}}))
    assert data == {"Results": {"mac": 12345, "userId": -1}}


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        ("1865", "1865"),
        (1865, "1865"),
        ("3.4.5", "3.4.5"),
        ("broker.example.invalid", REDACTED),
        ("1865-beta", REDACTED),
        ("\u0661\u0668\u0666\u0665", REDACTED),
        ("1865\n", REDACTED),
        ("", REDACTED),
        (True, REDACTED),
        (None, REDACTED),
        ({"host": "x"}, REDACTED),
    ],
)
def test_redact_info_reply_keeps_a_version_only_in_the_dotted_number_form(
    value: object, kept: str
) -> None:
    """A version field outside the dotted-number form reads the redaction
    marker (#308)."""
    for key in ("serverVersion", "serverRevision", "mqttVersion"):
        data = json.loads(
            redact_info_reply({"Results": {"mac": 1, "userId": -1, key: value}})
        )
        assert data["Results"][key] == kept


@pytest.mark.parametrize(
    ("value", "parsed"),
    [
        ("1865", "1865"),
        (1865, "1865"),
        ("3.4.5", "3.4.5"),
        ("broker.example.invalid", None),
        ("1865-beta", None),
        ("\u0661\u0668\u0666\u0665", None),
        ("1865\n", None),
        ("", None),
        (5.1, None),
        (True, None),
        (None, None),
        ({"host": "x"}, None),
    ],
)
def test_parse_server_info_keeps_a_version_only_in_the_dotted_number_form(
    value: object, parsed: str | None
) -> None:
    """A version field outside the dotted-number form reads as None (#311)."""
    info = parse_server_info(
        {
            "Results": {
                "mac": 1,
                "userId": -1,
                "serverVersion": value,
                "serverRevision": value,
                "mqttVersion": value,
            }
        }
    )
    assert info.server_version == parsed
    assert info.server_revision == parsed
    assert info.mqtt_version == parsed


def test_redact_info_reply_leaves_out_an_absent_version() -> None:
    data = json.loads(redact_info_reply({"Results": {"mac": 1, "userId": -1}}))
    assert "serverVersion" not in data["Results"]


def test_redact_info_reply_withholds_a_reply_without_results() -> None:
    """A reply whose envelope carries no `Results` object is withheld
    outright, because the shape the safelist walks is not there. A reply
    the decode itself refuses never reaches this function."""
    for payload in (json.dumps({"mac": 1}), json.dumps({"Results": "text"})):
        assert redact_info_reply(json.loads(payload)) == REDACTED


def test_parse_server_info_coerces_numeric_version_fields() -> None:
    """The version fields are typed str; an int wire value must land as a
    string, or `server_below_baseline` would raise on splitting it."""
    payload = json.dumps(
        {
            "Results": {
                "mac": 1,
                "userId": -1,
                "serverVersion": 1865,
                "serverRevision": 409,
            }
        }
    )
    info = parse_server_info(json.loads(payload))
    assert info.server_version == "1865"
    assert info.server_revision == "409"


@pytest.mark.parametrize(
    ("version", "below"),
    [
        ("1865", False),  # the recorded baseline itself
        ("1866", False),
        ("1865.1", False),
        ("1864", True),
        ("409", True),
        (None, True),
        ("", True),
        ("release-7", True),  # unparseable counts as below
    ],
)
def test_server_below_baseline(version: str | None, below: bool) -> None:
    assert server_below_baseline(version) is below


@pytest.mark.parametrize(
    ("user_id", "tier"),
    [
        (-1, AccessTier.ADMIN),
        (4, AccessTier.RESTRICTED),
        (0, AccessTier.RESTRICTED),
    ],
)
def test_server_info_access_tier_from_account_id(
    user_id: int, tier: AccessTier
) -> None:
    """Every info reply carries the asking account's id, so the wire's own
    tier verdict is always readable."""
    assert AmpioServerInfo(mac=1, user_id=user_id).access_tier is tier


def test_state_route_json_payload() -> None:
    update = _route(
        "ampio/fromDB/u/ob/41/state", json.dumps({"state": "22.4", "on": 1700})
    )
    assert isinstance(update, StateUpdate)
    assert update.id == 41 and update.state == "22.4" and update.on_ms == 1700


@pytest.mark.parametrize(
    ("raw_state", "expected"),
    [
        pytest.param(24.4, "24.4", id="float"),
        pytest.param(1, "1", id="int"),
        pytest.param(0, "0", id="zero-int"),
        pytest.param(True, "True", id="bool"),
    ],
)
def test_state_route_coerces_numeric_state_to_str(
    raw_state: object, expected: str
) -> None:
    """Numeric JSON `state` values are normalized to text at the parser."""
    update = _route(
        "ampio/fromDB/u/ob/41/state",
        json.dumps({"state": raw_state, "on": 1700}),
    )
    assert isinstance(update, StateUpdate)
    assert update.state == expected
    assert isinstance(update.state, str)


@pytest.mark.parametrize(
    "topic",
    [
        "ampio/fromDB/u/notob/41/state",
        "too/short",
        "ampio/fromDB/u/ob/notanint/state",
        "ampio/fromDB/u/ob/41/state/extra",
        "ampio/fromDB/otheruser/ob/41/state",
    ],
)
def test_state_route_invalid_topic(topic: str) -> None:
    assert _route(topic, "x") is None


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("ampio/fromDB/u/ob/+/state", "ampio/fromDB/<account>/ob/+/state"),
        ("ampio/fromDB/u/md5/devices", "ampio/fromDB/<account>/md5/devices"),
        ("ampio/control/u/api", "ampio/control/<account>/api"),
        ("ampio/from/+/state/f/+", "ampio/from/+/state/f/+"),
        ("device_api/from/list", "device_api/from/list"),
    ],
)
def test_account_free_topic_masks_the_namespaced_trees(
    topic: str, expected: str
) -> None:
    """The account segment goes, the surface stays, and a global topic is
    left whole (#221)."""
    assert account_free_topic(topic) == expected


def test_parse_stan_json_extracts_state_and_timestamp() -> None:
    seed = parse_stan_json(json.dumps({"state": "21.0", "on": 1700000000000}))
    assert seed is not None
    assert seed.state == "21.0" and seed.on_ms == 1700000000000


@pytest.mark.parametrize(
    ("raw_state", "expected"),
    [
        pytest.param(21.0, "21.0", id="float"),
        pytest.param(7, "7", id="int"),
    ],
)
def test_parse_stan_json_coerces_numeric_state_to_str(
    raw_state: object, expected: str
) -> None:
    """`stan_json` seeds normalize numeric state to text too."""
    seed = parse_stan_json(json.dumps({"state": raw_state, "on": 1}))
    assert seed is not None
    assert seed.state == expected
    assert isinstance(seed.state, str)


def test_parse_stan_json_refuses_a_blob_without_a_state() -> None:
    with pytest.raises(AmpioProtocolError, match="state"):
        parse_stan_json(json.dumps({"on": 1700000000000}))


@pytest.mark.parametrize(
    "blob",
    [
        pytest.param({"state": "0"}, id="relay"),
        pytest.param({"state": "-100.0"}, id="sensor"),
    ],
)
def test_parse_stan_json_reads_a_blob_without_a_stamp_as_undated(blob: dict) -> None:
    seed = parse_stan_json(json.dumps(blob))
    assert seed is not None
    assert seed.state == blob["state"]
    assert seed.on_ms is None


def test_parse_stan_json_reads_a_fallback_blob_as_no_seed() -> None:
    blob = {"desc": "00", "state": "0", "fallback": True}
    assert parse_stan_json(json.dumps(blob)) is None


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "not json",
        json.dumps([1, 2]),
        json.dumps({"state": None, "on": 1}),  # a null value seeds nothing
        json.dumps({"state": "1", "on": "now"}),  # a stamp nothing can order by
        json.dumps({"state": "1", "on": None}),  # a null stamp is not an absent one
        json.dumps({"state": "0", "on": None, "fallback": True}),
        json.dumps({"fallback": True}),  # a placeholder still carries its value
        json.dumps({"state": None, "fallback": True}),
    ],
)
def test_parse_stan_json_refuses_a_payload_of_the_wrong_shape(payload: str) -> None:
    with pytest.raises(AmpioProtocolError):
        parse_stan_json(payload)


# A reg state as a live M-SERV serializes it: every field a string, the
# spacing verbatim from the capture.
REG_PAYLOAD = (
    '{ "state": "0", "cooling": "0", "mode": "S",'
    '"measureTemp": "25.90","setTemperature": "21.00", "on": 1787682427583}'
)


def test_state_route_reg_payload_carries_thermostat() -> None:
    update = _route("ampio/fromDB/u/ob/138/state", REG_PAYLOAD)
    assert isinstance(update, StateUpdate)
    assert update.state == "0" and update.on_ms == 1787682427583
    assert update.thermostat == ThermostatState(
        measure_temp=25.9,
        set_temperature=21.0,
        mode="S",
        cooling=False,
    )


def test_state_route_plain_shape_has_no_thermostat() -> None:
    update = _route(
        "ampio/fromDB/u/ob/41/state", json.dumps({"state": "1", "desc": "x", "on": 1})
    )
    assert isinstance(update, StateUpdate)
    assert update.thermostat is None


def test_parse_stan_json_reg_shape_carries_thermostat() -> None:
    seed = parse_stan_json(REG_PAYLOAD)
    assert seed is not None
    assert seed.thermostat == ThermostatState(
        measure_temp=25.9,
        set_temperature=21.0,
        mode="S",
        cooling=False,
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param(
            {"mode": "A"},
            ThermostatState(
                measure_temp=None,
                set_temperature=None,
                mode="A",
                cooling=None,
            ),
            id="mode-only",
        ),
        pytest.param(
            {"cooling": "1", "measureTemp": "junk", "setTemperature": "inf"},
            ThermostatState(
                measure_temp=None,
                set_temperature=None,
                mode=None,
                cooling=True,
            ),
            id="cooling-true-unparseable-temps",
        ),
        pytest.param(
            {"measureTemp": 10**400, "setTemperature": "21.00"},
            ThermostatState(
                measure_temp=None,
                set_temperature=21.0,
                mode=None,
                cooling=None,
            ),
            id="integer-too-large-for-a-float",
        ),
    ],
)
def test_reg_shape_partial_fields(fields: dict, expected: ThermostatState) -> None:
    """Any reg key makes the shape; absent or unparseable fields read None."""
    update = _route(
        "ampio/fromDB/u/ob/138/state",
        json.dumps({"state": "0", "on": 1789000000000, **fields}),
    )
    assert isinstance(update, StateUpdate)
    assert update.thermostat == expected


@pytest.mark.parametrize(
    ("topic", "expected"),
    [
        ("ampio/from/CFFE/state/f/32", (0xCFFE, "f", 32)),
        ("ampio/from/1/state/i/3", (1, "i", 3)),
        # MAC is parsed as hex int, so case/zero-padding is normalized.
        ("ampio/from/00cffe/state/f/1", (0xCFFE, "f", 1)),
    ],
)
def test_raw_channel_route_ok(topic: str, expected: tuple[int, str, int]) -> None:
    edge = _route(topic, " 1 ")
    assert isinstance(edge, RawChannelEdge)
    assert (edge.mac, edge.prefix, edge.channel) == expected
    assert edge.state == "1"  # payload arrives stripped


@pytest.mark.parametrize(
    "topic",
    [
        "ampio/from/CFFE/state/f",  # too short
        "ampio/from/CFFE/state/f/32/extra",  # too long
        "ampio/from/CFFE/notstate/f/32",  # wrong segment
        "ampio/to/CFFE/state/f/32",  # not a 'from' topic
        "ampio/from/ZZZZ/state/f/32",  # non-hex mac
        "ampio/from/CFFE/state/f/notint",  # non-int channel
    ],
)
def test_raw_channel_route_malformed(topic: str) -> None:
    assert _route(topic, "1") is None


# --- the color-temperature broadcast (`b/62`, `b/63`) ---------------------


def test_color_temp_frame_routes_one_edge_per_channel() -> None:
    """Each byte pair from offset 2 is one channel's `(power, coldness)`,
    repacked into the same u16 the per-object topic carries. `b/62` starts
    at channel 1."""
    frame = _route(
        "ampio/from/C80C/b/62", json.dumps({"d": [254, 98, 84, 85, 0, 0, 7, 9]})
    )
    assert isinstance(frame, ColorTempFrame)
    assert [(e.mac, e.prefix, e.channel, e.state) for e in frame.edges] == [
        (0xC80C, CCT_PREFIX, 1, str(84 | 85 << 8)),
        (0xC80C, CCT_PREFIX, 2, "0"),
        (0xC80C, CCT_PREFIX, 3, str(7 | 9 << 8)),
    ]


def test_color_temp_frame_second_frame_continues_the_channel_run() -> None:
    """`b/63` carries channels 4 to 6, so its offset must not restart at 1."""
    frame = _route("ampio/from/C80C/b/63", json.dumps({"d": [254, 99, 1, 2]}))
    assert isinstance(frame, ColorTempFrame)
    assert [(e.channel, e.state) for e in frame.edges] == [(4, str(1 | 2 << 8))]


@pytest.mark.parametrize(
    "payload",
    [
        json.dumps({"d": [254, 98, 84]}),  # odd length, no complete pair
        json.dumps({"d": [254, 98]}),  # no channels at all
        json.dumps({"d": [254, 99, 1, 2, 3]}),  # trailing half pair
        json.dumps({"d": [1, 98, 0, 0]}),  # not a broadcast frame
        json.dumps({"d": [254, 97, 0, 0]}),  # wrong function byte for the topic
        json.dumps({"nope": 1}),
        "not json",
    ],
)
def test_color_temp_frame_malformed(payload: str) -> None:
    assert _route("ampio/from/C80C/b/62", payload) is None


@pytest.mark.parametrize(
    ("topic", "payload", "expected"),
    [
        ("ampio/from/1/event", "189", BusEventRaised(event_number=189, mac=1)),
        ("ampio/from/D09A/event", " 42 ", BusEventRaised(event_number=42, mac=0xD09A)),
    ],
)
def test_event_route_ok(topic: str, payload: str, expected: BusEventRaised) -> None:
    assert _route(topic, payload) == expected


@pytest.mark.parametrize(
    ("topic", "payload"),
    [
        ("ampio/from/zz/event", "189"),  # non-hex mac
        ("ampio/from/1/event", "not-a-number"),
        ("ampio/from/1/2/event", "189"),  # wrong depth
        ("ampio/to/1/event", "189"),  # not a 'from' topic
        ("nmpio/from/1/event", "189"),  # wrong root
    ],
)
def test_event_route_malformed(topic: str, payload: str) -> None:
    assert _route(topic, payload) is None


def test_diagnostics_route_ok() -> None:
    report = _route("ampio/from/cafe/b/4F", json.dumps({"d": [254, 79, 63, 142]}))
    assert isinstance(report, DiagnosticsReport)
    assert report.mac == 0xCAFE
    assert report.diagnostics.supply_voltage == 12.6
    assert report.diagnostics.temperature == 42.0


@pytest.mark.parametrize(
    ("topic", "payload"),
    [
        ("ampio/from/cafe/b/50", '{"d": [254, 79, 63, 142]}'),  # not the 4F frame
        ("ampio/from/zz/b/4F", '{"d": [254, 79, 63, 142]}'),  # non-hex mac
        ("ampio/from/cafe/b/4F", "not json"),  # unparseable frame
        ("ampio/from/cafe/b/4F/extra", '{"d": [254, 79, 63, 142]}'),
        ("ampio/from/cafe/b/4F", '{"d": [254, 80, 63, 142]}'),  # wrong frame type
        ("ampio/from/cafe/b/4F", '{"d": [1, 79, 63, 142]}'),  # not a broadcast
        ("ampio/from/cafe/b/4F", '{"d": [254, 79]}'),  # truncated
    ],
)
def test_diagnostics_route_malformed(topic: str, payload: str) -> None:
    assert _route(topic, payload) is None


def test_the_base_endpoint_set_is_every_endpoint_served_to_both_tiers() -> None:
    assert tuple(ep for ep in ENDPOINTS if ep.tier is None) == BASE_ENDPOINTS
    assert ADMIN_ENDPOINTS is ENDPOINTS
    assert {ep.name for ep in ADMIN_ENDPOINTS} - {ep.name for ep in BASE_ENDPOINTS} == {
        "devices",
        "locations",
        "config_data",
        "flag_conditions",
        "config_scenes",
    }


_LOGIC_TABLES = [
    ("config_data", "data"),
    ("flag_conditions", "flag_conditions"),
    ("config_scenes", "scenes"),
]


@pytest.mark.parametrize(("name", "keyword"), _LOGIC_TABLES)
def test_a_logic_table_is_an_admin_config_endpoint(name: str, keyword: str) -> None:
    ep = ENDPOINT_BY_NAME[name]
    assert ep.tier is AccessTier.ADMIN
    assert not ep.initial
    assert ep.req_payload == keyword
    assert request_topic(ep, "admin") == "ampio/control/admin/config"
    assert response_topic(ep, "admin") == f"ampio/fromDB/admin/config/{keyword}"


@pytest.mark.parametrize(("name", "keyword"), _LOGIC_TABLES)
def test_a_logic_table_keeps_the_reply_whole(name: str, keyword: str) -> None:
    data = {
        "List": [{"id": 1, "nested": [1, {"x": None}]}],
        "Status": "OK",
        "Time": 5,
    }
    parses = ENDPOINT_BY_NAME[name].parses
    assert parses is not None
    assert parses(data) is data


@pytest.mark.parametrize(("name", "keyword"), _LOGIC_TABLES)
@pytest.mark.parametrize("data", [{}, {"List": 5}, {"List": [1]}])
def test_a_logic_table_refuses_a_reply_without_rows(
    name: str, keyword: str, data: dict[str, object]
) -> None:
    parses = ENDPOINT_BY_NAME[name].parses
    assert parses is not None
    with pytest.raises(AmpioProtocolError):
        parses(data)


@pytest.mark.parametrize(
    "topic, payload",
    [
        ("ampio/from/a/state/f/3", "1"),
        ("ampio/from/a/b/4F", '{"d": [254, 79, 63, 142]}'),
        ("ampio/from/a/event", "7"),
        ("ampio/fromDB/u/md5/devices", "a" * 32),
        ("device_api/from/list", '{"devices": []}'),
        (
            "rpc/v1/ctx/admin/response/com.ampio.mserv.rpc.mqtt.restricted",
            '{"method": "devices_status", "params": [{"macProd": 1, "state": 0}]}',
        ),
    ],
)
def test_a_base_router_routes_no_admin_shape(topic: str, payload: str) -> None:
    assert Router("u", BASE_ENDPOINTS, admin=False).route(topic, payload) is None
    assert Router("u", ADMIN_ENDPOINTS, admin=True).route(topic, payload) is not None


def test_an_admin_router_routes_a_raw_edge() -> None:
    routed = Router("admin", ADMIN_ENDPOINTS, admin=True).route(
        "ampio/from/a/state/f/3", "1"
    )
    assert isinstance(routed, RawChannelEdge)


def test_endpoint_reply_route_carries_raw_payload() -> None:
    reply = _route("ampio/fromDB/u/config/devices", "{corrupt")
    assert isinstance(reply, EndpointReply)
    assert reply.endpoint.name == "devices"
    assert reply.payload == "{corrupt"  # unparsed: the store's handlers decide


def test_route_is_user_scoped_for_endpoint_replies() -> None:
    assert _route("ampio/fromDB/other/config/devices", "{}") is None


def test_the_object_catalogue_pair_serves_both_tiers() -> None:
    assert "details" not in ENDPOINT_BY_NAME
    assert ENDPOINT_BY_NAME["data_devices"].tier is None
    assert ENDPOINT_BY_NAME["params_devices"].tier is None
    assert ENDPOINT_BY_NAME["devices"].tier is AccessTier.ADMIN
    assert ENDPOINT_BY_NAME["locations"].tier is AccessTier.ADMIN


@pytest.mark.parametrize("keyword", ["devices", "params_devices"])
def test_digest_route_ok(keyword: str) -> None:
    digest = _route(md5_topic("u", keyword), "0f343b0931126a20f133d67c2b018a3b\n")
    assert digest == CatalogueDigest(
        keyword=keyword, digest="0f343b0931126a20f133d67c2b018a3b"
    )


@pytest.mark.parametrize(
    ("topic", "payload"),
    [
        ("ampio/fromDB/u/md5/scenes", "abc"),  # no catalogue behind it
        ("ampio/fromDB/other/md5/devices", "abc"),  # another account
        ("ampio/fromDB/u/md5/devices", ""),  # a retained clear, not a digest
        ("ampio/fromDB/u/md5", "abc"),
    ],
)
def test_digest_route_rejects(topic: str, payload: str) -> None:
    assert _route(topic, payload) is None


def test_diagnostics_three_element_frame_has_no_temperature() -> None:
    report = _route("ampio/from/cafe/b/4F", '{"d": [254, 79, 61]}')
    assert isinstance(report, DiagnosticsReport)
    assert report.diagnostics.supply_voltage == 12.2
    assert report.diagnostics.temperature is None


# --- raw write builders ---------------------------------------------------


def test_raw_write_topic_is_lowercase_hex() -> None:
    assert raw_write_topic(0xCAFE) == "ampio/to/cafe/raw"
    assert raw_write_topic(1) == "ampio/to/1/raw"


def test_raw_output_payload_encodes_function_value_and_channel() -> None:
    assert raw_output_payload(0x30, 255, 1) == "30f9ff01"
    assert raw_output_payload(0x30, 0, 0) == "30f90000"
    assert raw_output_payload(0x32, 128, 23) == "32f98017"


def test_raw_output_function_is_mapped_per_proven_leaf_class() -> None:
    """Binary outputs (257) take 0x30, open-collector outputs (67) take 0x32;
    no other class has a proven byte."""
    assert RAW_OUTPUT_FUNCTION_BY_SF == {257: 0x30, 67: 0x32}


def test_raw_buzzer_payload_encodes_the_simple_action() -> None:
    """Sub-function ON or OFF, tone, and the time byte in 10 ms ticks."""
    assert raw_buzzer_payload(True, 6, 50) == "0c070370010632"
    assert raw_buzzer_payload(False, 6, 0) == "0c070370000600"


def test_raw_buzzer_pattern_payload_encodes_the_sequence_action() -> None:
    """Two tones with 16-bit little-endian times, a cycle count, and a delay."""
    assert raw_buzzer_pattern_payload(6, 30, 20, 30, 3, 0) == (
        "0c07037101000006001e0014001e0003"
    )
    assert raw_buzzer_pattern_payload(6, 30, 6, 0, 1, 100) == (
        "0c07037101640006001e000600000001"
    )
    assert raw_buzzer_pattern_payload(6, 400, 6, 0, 1, 0) == (
        "0c070371010000060090010600000001"
    )


def test_raw_buzzer_stop_frames() -> None:
    assert RAW_BUZZER_SILENCE == "0c070371010000000001000000000001"
    assert RAW_BUZZER_OFF == "0c070370000600"


def test_raw_identify_frames_are_the_designer_pair() -> None:
    """`[0x7E, flag]` as ASCII hex: 1 starts identify, 0 stops it."""
    assert RAW_IDENTIFY_ON == "7e01"
    assert RAW_IDENTIFY_OFF == "7e00"


def test_a_leaf_token_parses_into_its_four_address_fields() -> None:
    assert parse_module_address("0_cb8f_76_0_3") == ModuleAddress(
        mac=0xCB8F, channel=3, sf_id=76, sub_sf_id=0
    )


@pytest.mark.parametrize(
    "token",
    [
        "",
        "1_cb8f_76_0_3",
        "0_zz_76_0_3",
        "0_cb8f_x_0_3",
        "0_cb8f_76_0",
        "0_cb8f_76_0_3_9",
    ],
)
def test_a_leaf_token_of_another_shape_is_a_server_fault(token: str) -> None:
    with pytest.raises(AmpioProtocolError, match=repr(token)):
        parse_module_address(token)


def test_a_diagnostics_byte_out_of_range_reads_as_unreadable() -> None:
    """A frame byte holds 0-255. A voltage outside that refuses the frame, and
    a temperature outside that reads as no reading (#291)."""
    assert parse_diagnostics(json.dumps({"d": [254, 79, 10**400, 120]})) is None
    assert parse_diagnostics(json.dumps({"d": [254, 79, 256, 120]})) is None
    parsed = parse_diagnostics(json.dumps({"d": [254, 79, 63, 10**400]}))
    assert parsed is not None
    assert parsed.supply_voltage == 12.6 and parsed.temperature is None


def test_a_color_temperature_byte_out_of_range_refuses_the_frame() -> None:
    """A power or coldness value outside 0-255 would pack into a wrong state,
    so the frame reads as unreadable (#291)."""
    assert (
        parse_color_temp_frame(json.dumps({"d": [254, 98, 300, 10]}), 1, "62") is None
    )
    assert parse_color_temp_frame(json.dumps({"d": [254, 98, 10, -1]}), 1, "62") is None


def test_restart_payload_is_the_send_with_id_frame() -> None:
    assert raw_restart_payload(0xC0DE) == "02850f0000000000c0def0"
    assert raw_restart_payload(0x12345678) == "02850f00000012345678f0"


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ('{"uptime": 0, "conditions": ""}', ModuleInfo(mac=0xC0DE, uptime=0)),
        ('{"conditions": ""}', None),
        ('{"uptime": true}', None),
        ("[]", None),
        ("not json", None),
    ],
)
def test_a_module_read_routes_to_its_uptime(
    payload: str, expected: ModuleInfo | None
) -> None:
    router = Router("admin", ADMIN_ENDPOINTS, admin=True)
    assert router.route("device_api/from/C0DE/info", payload) == expected
    assert Router("u", ENDPOINTS).route("device_api/from/C0DE/info", payload) is None


STATES = "rpc/v1/ctx/admin/response/com.ampio.mserv.rpc.mqtt.restricted"


def _status(*params: object, method: str = "devices_status") -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": list(params)})


def test_module_states_route_ok() -> None:
    """The message shape of M-SERV 1865, with two modules and one of them offline."""
    payload = _status(
        {"macProd": 48770, "taskCntr": 0, "state": -1},
        {"macProd": 47846, "taskCntr": 0, "state": 0},
    )
    assert _route(STATES, payload) == ModuleStates({48770: -1, 47846: 0})


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        _status({"macProd": 1, "state": 0}, method="device_info"),
        '{"method": "devices_status", "params": {"macProd": 1, "state": 0}}',
        _status({"macProd": 1, "state": 0}, {"macProd": 2}),
        _status({"macProd": 1, "state": 0}, {"macProd": "2", "state": 0}),
        _status({"macProd": 1, "state": True}),
        _status("x"),
    ],
)
def test_module_states_route_malformed(payload: str) -> None:
    assert _route(STATES, payload) is None


@pytest.mark.parametrize("states", [(0, -1), (-1, 0)])
def test_module_states_refuse_two_states_for_one_mac(states: tuple[int, int]) -> None:
    payload = _status(*({"macProd": 1, "state": state} for state in states))
    assert _route(STATES, payload) is None


def test_module_states_take_one_mac_twice_with_one_state() -> None:
    entry = {"macProd": 1, "state": -1}
    assert _route(STATES, _status(entry, entry)) == ModuleStates({1: -1})
