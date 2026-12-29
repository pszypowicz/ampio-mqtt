"""The connection must survive bad input and bad consumers.

Once the runner task ends, nothing reconnects and every entity is frozen
for the lifetime of the process, so these tests are about staying alive
rather than about any single message.
"""

from __future__ import annotations

import asyncio
import json
import logging

import pytest
from conftest import (
    USER,
    FakeBroker,
    catalogue,
    details,
    devices,
    feed,
    make_client,
    params_of,
    params_table,
)

from ampio_mqtt import AmpioAdminClient, AmpioClient, ConnectionDied, ObjectUpdated


def _client() -> AmpioClient:
    return AmpioClient("host", username=USER)


def _establish(client: AmpioClient, *oids: int) -> None:
    """Catalogue rows establishing the objects the live pushes then update."""
    catalogue(client, *({"id": oid} for oid in oids))


# --- listeners are consumer code and may raise ------------------------------


def test_a_raising_listener_does_not_stop_the_others() -> None:
    client = _client()
    _establish(client, 41)
    seen: list[int] = []
    client.subscribe(lambda e: (_ for _ in ()).throw(ValueError("boom")))
    client.subscribe(lambda e: seen.append(e.object.id), of=ObjectUpdated)

    feed(
        client, f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"1","on":1789000000000}'
    )

    assert seen == [41]


def test_a_raising_listener_does_not_stop_later_messages() -> None:
    client = _client()
    _establish(client, 41)
    client.subscribe(lambda e: (_ for _ in ()).throw(ValueError("boom")))

    feed(
        client, f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"1","on":1789000000000}'
    )
    feed(
        client, f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"2","on":1789000000000}'
    )

    assert client.objects[41].state == "2"


# --- replies of the wrong shape --------------------------------------------


@pytest.mark.parametrize(
    "surface",
    [
        "config/devices",
        "data/devices",
        "data/params_devices",
        "data/states",
        "data/scenes",
    ],
)
@pytest.mark.parametrize("payload", [b"null", b"[]", b'{"List": 5}', b'{"List": [1]}'])
def test_malformed_replies_never_escape_the_dispatcher(
    surface: str, payload: bytes
) -> None:
    client = _client()
    feed(client, f"ampio/fromDB/{USER}/{surface}", payload)  # must not raise


def test_a_malformed_reply_does_not_stop_later_messages() -> None:
    client = _client()
    _establish(client, 41)
    feed(client, f"ampio/fromDB/{USER}/data/devices", b"null")
    feed(
        client, f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"77","on":1789000000000}'
    )
    assert client.objects[41].state == "77"


def test_a_refused_reply_is_reported_in_the_diagnostics() -> None:
    """Diagnostics retains the refusal reason and the reply's row count."""
    client = _client()
    topic = f"ampio/fromDB/{USER}/data/devices"
    feed(client, topic, b'{"List": [{"id": 5}]}')
    snapshot = client.diagnostics_snapshot()
    violations = snapshot["connection"]["protocol_violations"]
    assert "typ_komponentu" in violations["ampio/fromDB/<account>/data/devices"]
    assert snapshot["last_payloads"]["data_devices"] == '{"row_count": 1}'
    assert client.objects == {}


def test_a_refused_reply_logs_the_row_and_no_account(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The line is safe to paste into a report as it stands. It names the row
    and the type found, and it masks the account (#364)."""
    client = AmpioClient("host", username="acct-9f2")
    row = {"id": 245, "params": 0, "czas": 0, "url": {"opis_menu": "Bedroom"}}
    with caplog.at_level(logging.DEBUG, logger="ampio_mqtt"):
        feed(client, "ampio/fromDB/acct-9f2/data/params_devices", params_table(row))
    (record,) = caplog.records
    assert record.getMessage() == (
        "Refused an Ampio reply on ampio/fromDB/<account>/data/params_devices: "
            "params_devices table row id 245: `url` is an object, expected text or null"
    )


@pytest.mark.parametrize(
    ("surface", "payload", "reason"),
    [
        (
            "ob/41/state",
            '{"state": "1"}',
            "state push for object 41: `on` is missing",
        ),
        (
            "ob/41/state",
            "[]",
            "state push for object 41: the payload is an array, expected an object",
        ),
        (
            "data/info",
            '{"Results": {"mac": 1, "userId": null}}',
            "server info: `userId` is null, expected an integer",
        ),
    ],
)
def test_a_refused_document_without_rows_names_its_source(
    surface: str, payload: str, reason: str
) -> None:
    client = _client()
    feed(client, f"ampio/fromDB/{USER}/{surface}", payload)
    violations = client.diagnostics_snapshot()["connection"]["protocol_violations"]
    assert violations == {f"ampio/fromDB/<account>/{surface}": reason}


def test_a_snapshot_refusal_reports_the_row_of_the_bad_blob() -> None:
    client = _client()
    rows = [{"id": 7, "stan_json": '{"state": "1", "on": 1}'}]
    rows.append({"id": 41, "stan_json": '{"state": null, "on": 1}'})
    feed(client, f"ampio/fromDB/{USER}/data/states", json.dumps({"List": rows}))
    violations = client.diagnostics_snapshot()["connection"]["protocol_violations"]
    assert violations == {
        "ampio/fromDB/<account>/data/states": (
            "states snapshot row id 41: `state` is null, expected a value"
        )
    }


def test_a_malformed_leaf_refuses_its_row_whichever_reply_lands_last() -> None:
    """The door runs on the params reply when it completes the pair, and a
    leaf the library cannot parse still refuses only the row that carries
    it."""
    client = _client()
    feed(
        client,
        f"ampio/fromDB/{USER}/data/devices",
        details({"id": 41, "leafId": "garbage"}, {"id": 42}),
    )
    feed(
        client,
        f"ampio/fromDB/{USER}/data/params_devices",
        params_of({"id": 41}, {"id": 42}),
    )
    snap = client.diagnostics_snapshot()
    assert list(client.objects) == [42]
    assert [row["id"] for row in snap["unrecognized"]] == [41]
    assert snap["connection"]["protocol_violations"] == {}


def test_a_hidden_row_with_a_malformed_leaf_refuses_nothing() -> None:
    """A hidden row is soft-deleted and nothing drives it, so the door drops
    it before it reads the leaf. The rest of the reply is served."""
    client = _client()
    feed(
        client,
        f"ampio/fromDB/{USER}/data/devices",
        details({"id": 41, "leafId": "garbage"}, {"id": 42}),
    )
    feed(
        client,
        f"ampio/fromDB/{USER}/data/params_devices",
        params_of({"id": 41, "params": 16}, {"id": 42}),
    )
    assert list(client.objects) == [42]
    snap = client.diagnostics_snapshot()
    assert snap["unrecognized"] == []
    assert snap["connection"]["protocol_violations"] == {}


@pytest.mark.parametrize(
    "payload",
    [b'{"d":[254,79,null,0]}', b'{"d":[254,79,"x",0]}', b'{"d":"nope"}', b"null"],
)
def test_malformed_diagnostics_frames_are_ignored(payload: bytes) -> None:
    client = AmpioAdminClient("host")
    feed(client, "ampio/fromDB/admin/config/devices", devices({"id": 7, "mac": 0xCAFE}))
    feed(client, "ampio/from/CAFE/b/4F", payload)  # must not raise
    assert client.modules[7].supply_voltage is None


# --- lifecycle --------------------------------------------------------------


async def test_disconnect_after_the_loop_died_does_not_raise() -> None:
    broker = FakeBroker()
    client = make_client(broker)
    died: list[ConnectionDied] = []
    client.subscribe(died.append, of=ConnectionDied)
    await client.connect(timeout=2.0, discovery_timeout=0.05)
    broker.drop(RuntimeError("injected bug"))
    async with asyncio.timeout(2.0):
        while not died:
            await asyncio.sleep(0.01)
    await client.disconnect()  # must not raise
    assert client.available is False


async def test_disconnect_is_idempotent() -> None:
    client = _client()
    await client.disconnect()
    await client.disconnect()


# Attempts are unbounded, so the exponent must be clamped: a broker down
# overnight would otherwise overflow the float and kill the retry loop.
@pytest.mark.parametrize("attempt", [0, 16, 100_000])
def test_backoff_stays_finite_and_capped(attempt: int) -> None:
    base = 5.0
    client = AmpioClient("host", username=USER, reconnect_interval=base)
    backoff = client._connection._backoff_seconds(attempt)
    # Designer reconnects on a flat 2 s loop, so the M-SERV tolerates far
    # more than a 15 s cap; the cap bounds how stale a consumer stays
    # after the broker is back (#69).
    assert base <= backoff <= 15.0 + base


def test_updated_at_tracks_the_report_a_value_came_from() -> None:
    client = _client()
    _establish(client, 41)
    feed(
        client, f"ampio/fromDB/{USER}/ob/41/state", b'{"state":"1","on":1786700100000}'
    )
    assert client.objects[41].updated_at == 1786700100.0


# --- a message-processing bug costs one message, not the connection ---------


async def test_poison_message_does_not_kill_the_connection(
    connected: tuple[AmpioClient, FakeBroker],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The store's parsers make this unreachable today; the fragile shim
    stands in for a future defect. The guard's contract: the failing
    payload is dropped with one logged traceback, the connection stays
    up, and later messages process normally."""
    client, _broker = connected
    _establish(client, 5)
    original = client._store.apply

    def fragile(msg: object, *, retained: bool = False) -> object:
        if getattr(msg, "state", None) == "POISON":
            raise RuntimeError("simulated processing defect")
        return original(msg, retained=retained)  # type: ignore[arg-type]

    client._store.apply = fragile  # type: ignore[method-assign]
    topic = f"ampio/fromDB/{USER}/ob/5/state"
    poison = b'{"state":"POISON","on":1789000000000}'
    with caplog.at_level(logging.ERROR):
        feed(client, topic, poison)  # must not raise
    assert client.available
    assert sum("failed processing" in r.message for r in caplog.records) == 1
    # The reply itself stays out of the line. A consumer attaches its log to
    # the same report as the diagnostics download, which carries no payload.
    assert not any("POISON" in r.getMessage() for r in caplog.records)
    assert "fromDB/<account>/ob/5/state" in caplog.records[0].getMessage()

    feed(client, topic, b'{"state":"42","on":1789000000000}')
    assert client.objects[5].state == "42"

    # A recurring poison on the same topic stays out of the error log -
    # the traceback was already recorded once.
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        feed(client, topic, poison)
    assert not caplog.records
