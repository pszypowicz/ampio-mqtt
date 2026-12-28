"""Tests for the object command surface (`ampio/control/<user>/api`)."""

from __future__ import annotations

import asyncio
import json

import aiomqtt
import pytest
from conftest import (
    ADMIN_DATA_DEVICES_TOPIC,
    ADMIN_DEVICES_TOPIC,
    ADMIN_PARAMS_DEVICES_TOPIC,
    ADMIN_USER,
    API_TOPIC,
    USER,
    FakeBroker,
    catalogue,
    deliver_later,
    details,
    devices,
    feed,
    make_admin_client,
    make_client,
    params_of,
)

from ampio_mqtt import (
    HEATING_MODES,
    MAX_PANEL_FIELD,
    AmpioAdminClient,
    AmpioClient,
    AmpioConnectionError,
    AmpioNotConfigured,
    AmpioTimeoutError,
    AmpioUnsupported,
    AmpioValueError,
    LockRefusal,
    LockTarget,
    ModuleFunction,
)
from ampio_mqtt.client import _LOCK_REFUSALS


async def test_command_builds_payload_on_the_account_topic(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 64})
    broker.published.clear()
    await client.command(64, "setValue", 255)
    assert broker.published == [(API_TOPIC, b"/api/set/64/setValue/255")]
    # Commands publish at QoS 1 so returning means the broker accepted the
    # command (#68).
    assert broker.published_qos == [1]


async def test_command_without_args_omits_trailing_slash(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 64})
    broker.published.clear()
    await client.command(64, "turnOn")
    assert broker.published == [(API_TOPIC, b"/api/set/64/turnOn")]


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda c: c.turn_on(64), b"/api/set/64/turnOn"),
        (lambda c: c.turn_off(64), b"/api/set/64/turnOff"),
        (lambda c: c.switch(64), b"/api/set/64/switch"),
        (lambda c: c.set_value(111, 128), b"/api/set/111/setValue/128"),
        # pulse_ms is wire-encoded in 10 ms units: 1000 ms -> 100, and a
        # non-multiple rounds down: 505 ms -> 50.
        (
            lambda c: c.set_value(111, 255, pulse_ms=1000),
            b"/api/set/111/setValue/255/100",
        ),
        (
            lambda c: c.set_value(111, 255, pulse_ms=505),
            b"/api/set/111/setValue/255/50",
        ),
        (
            lambda c: c.set_colors(50, 10, 20, 30, 40),
            b"/api/set/50/setColors/10/20/30/40",
        ),
        (lambda c: c.set_colors(50, 1, 2, 3), b"/api/set/50/setColors/1/2/3/0"),
        (lambda c: c.open(48), b"/api/set/48/open"),
        (lambda c: c.close(48), b"/api/set/48/close"),
    ],
)
async def test_helpers_map_to_verified_verbs(
    connected: tuple[AmpioClient, FakeBroker], call, expected: bytes
) -> None:
    client, broker = connected
    catalogue(
        client,
        {"id": 64, "typ_komponentu": "przekaznik"},
        {"id": 111, "typ_komponentu": "przekaznik"},
        {"id": 50},
        {"id": 48},
    )
    broker.published.clear()
    await call(client)
    assert broker.published == [(API_TOPIC, expected)]


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda c: c.set_value(111, 0), b"/api/set/111/setValue/0"),
        (lambda c: c.set_value(111, 255), b"/api/set/111/setValue/255"),
        (lambda c: c.set_value(111, 1, pulse_ms=0), b"/api/set/111/setValue/1/0"),
        (
            lambda c: c.set_value(111, 1, pulse_ms=655350),
            b"/api/set/111/setValue/1/65535",
        ),
        (lambda c: c.set_colors(50, 0, 0, 0, 0), b"/api/set/50/setColors/0/0/0/0"),
        (
            lambda c: c.set_colors(50, 255, 255, 255, 255),
            b"/api/set/50/setColors/255/255/255/255",
        ),
        (lambda c: c.set_roller_pos(48, 0), b"/api/set/48/setRollerPos/0/101"),
        (
            lambda c: c.set_roller_pos(48, 100, lamella=100),
            b"/api/set/48/setRollerPos/100/100",
        ),
        (lambda c: c.set_event(1), b"/api/setEvent/1"),
        (lambda c: c.set_event(65535), b"/api/setEvent/65535"),
    ],
)
async def test_boundary_values_pass_the_range_checks(
    connected: tuple[AmpioClient, FakeBroker], call, expected: bytes
) -> None:
    """The range limits themselves are legal commands - an off-by-one in
    the range checks must not silently reject them."""
    client, broker = connected
    catalogue(
        client, {"id": 111, "typ_komponentu": "przekaznik"}, {"id": 50}, {"id": 48}
    )
    broker.published.clear()
    await call(client)
    assert broker.published == [(API_TOPIC, expected)]


@pytest.mark.parametrize(
    ("call", "match"),
    [
        (lambda c: c.set_value(1, 256), "value must be an int in 0..255, got 256"),
        (lambda c: c.set_value(1, -1), "value must be an int in 0..255, got -1"),
        (
            lambda c: c.set_value(1, 10, pulse_ms=-5),
            "pulse_ms must be an int in 0..655350, got -5",
        ),
        (
            lambda c: c.set_colors(1, 0, 0, 300),
            "blue must be an int in 0..255, got 300",
        ),
        (
            lambda c: c.set_roller_pos(1, 101),
            "position must be an int in 0..100, got 101",
        ),
        (
            lambda c: c.set_roller_pos(1, 50, lamella=200),
            "lamella must be an int in 0..100, got 200",
        ),
    ],
)
async def test_out_of_range_arguments_are_rejected(
    connected: tuple[AmpioClient, FakeBroker], call, match: str
) -> None:
    client, broker = connected
    catalogue(client, {"id": 1, "typ_komponentu": "przekaznik"})
    broker.published.clear()
    with pytest.raises(AmpioValueError, match=match):
        await call(client)
    assert broker.published == []


@pytest.mark.parametrize(
    ("call", "match"),
    [
        (lambda c: c.set_value(1, True), "value must be an int in 0..255, got True"),
        (
            lambda c: c.set_value(1, 10, pulse_ms=True),
            "pulse_ms must be an int in 0..655350, got True",
        ),
        (
            lambda c: c.set_colors(1, True, 0, 0),
            "red must be an int in 0..255, got True",
        ),
        (
            lambda c: c.set_roller_pos(1, False),
            "position must be an int in 0..100, got False",
        ),
        (
            lambda c: c.set_roller_lamella(1, True),
            "lamella must be an int in 0..100, got True",
        ),
        (
            lambda c: c.set_event(True),
            "event_number must be an int in 1..65535, got True",
        ),
    ],
)
async def test_bool_arguments_are_rejected(
    connected: tuple[AmpioClient, FakeBroker], call, match: str
) -> None:
    """bool passes isinstance(int) and the type checker, but the wire
    encoding is str(), so it would go out as the literal 'True' - a
    malformed command the M-SERV silently drops."""
    client, broker = connected
    catalogue(client, {"id": 1, "typ_komponentu": "przekaznik"})
    broker.published.clear()
    with pytest.raises(AmpioValueError, match=match):
        await call(client)
    assert broker.published == []


async def test_command_requires_a_connection() -> None:
    client = AmpioClient("host", username=USER)
    catalogue(client, {"id": 64, "typ_komponentu": "przekaznik"})
    with pytest.raises(AmpioConnectionError):
        await client.turn_on(64)


async def test_a_write_for_an_id_outside_the_catalogue_raises(connected) -> None:
    client, broker = connected
    with pytest.raises(AmpioValueError, match="999"):
        await client.command(999, "turnOn")
    with pytest.raises(AmpioValueError, match="999"):
        await client.turn_on(999)
    assert not broker.published


# --- the rgbw switch-verb exception ----------------------------------------


def _learn(client: AmpioClient, oid: int, typ: str) -> None:
    """Teach the store one object's type via a catalogue reply."""
    catalogue(client, {"id": oid, "typ_komponentu": typ})


async def test_turn_off_on_rgbw_routes_through_set_colors(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """The M-SERV ignores `turnOff` for rgbw objects (no effect, no reply);
    off is unambiguous, so the library sends the one verb that works."""
    client, broker = connected
    _learn(client, 50, "rgbw")
    await client.turn_off(50)
    assert broker.published == [(API_TOPIC, b"/api/set/50/setColors/0/0/0/0")]


@pytest.mark.parametrize(
    "call",
    [lambda c: c.turn_on(50), lambda c: c.switch(50)],
)
async def test_turn_on_and_switch_on_rgbw_are_rejected(
    connected: tuple[AmpioClient, FakeBroker], call
) -> None:
    """`turnOn` and `switch` are dropped silently by the M-SERV for rgbw,
    and turning a color light on means choosing a color - the consumer's
    call via `set_colors()`. Rejecting before the wire beats a silent no-op,
    exactly as the range checks do. The kind comes from the catalogue, so
    this is the install refusing a well-formed call, not the caller's
    fault."""
    client, broker = connected
    _learn(client, 50, "rgbw")
    with pytest.raises(AmpioUnsupported) as refused:
        await call(client)
    assert not isinstance(refused.value, AmpioValueError)
    assert broker.published == []


async def test_switch_verbs_pass_through_for_other_outputs(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """Only rgbw carries the exception; a dimmer answers all three verbs."""
    client, broker = connected
    _learn(client, 111, "led")
    await client.turn_on(111)
    await client.switch(111)
    await client.turn_off(111)
    assert broker.published == [
        (API_TOPIC, b"/api/set/111/turnOn"),
        (API_TOPIC, b"/api/set/111/switch"),
        (API_TOPIC, b"/api/set/111/turnOff"),
    ]


# --- the ledww color-temperature surface ----------------------------------


async def test_set_ww_packs_both_axes(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """One packed argument carries both axes: `power | coldness<<8`."""
    client, broker = connected
    catalogue(client, {"id": 197})
    broker.published.clear()
    await client.set_ww(197, 84, 85)
    assert broker.published == [(API_TOPIC, b"/api/set/197/setWW/21844")]


async def test_set_ww_power_drives_the_power_axis_alone(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """`setWWPower` leaves the color temperature where it stands."""
    client, broker = connected
    catalogue(client, {"id": 197})
    broker.published.clear()
    await client.set_ww_power(197, 35)
    assert broker.published == [(API_TOPIC, b"/api/set/197/setWWPower/35")]


async def test_set_ww_coldness_drives_the_temperature_axis_alone(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """`setWWColdness` leaves the power where it stands."""
    client, broker = connected
    catalogue(client, {"id": 197})
    broker.published.clear()
    await client.set_ww_coldness(197, 150)
    assert broker.published == [(API_TOPIC, b"/api/set/197/setWWColdness/150")]


@pytest.mark.parametrize(
    ("call", "match"),
    [
        (lambda c: c.set_ww(197, 256, 0), "power must be an int in 0..255, got 256"),
        (lambda c: c.set_ww(197, -1, 0), "power must be an int in 0..255, got -1"),
        (
            lambda c: c.set_ww(197, 0, 256),
            "coldness must be an int in 0..255, got 256",
        ),
        (lambda c: c.set_ww(197, 0, -1), "coldness must be an int in 0..255, got -1"),
        (
            lambda c: c.set_ww_power(197, 256),
            "power must be an int in 0..255, got 256",
        ),
        (lambda c: c.set_ww_power(197, -1), "power must be an int in 0..255, got -1"),
        (
            lambda c: c.set_ww_coldness(197, 256),
            "coldness must be an int in 0..255, got 256",
        ),
        (
            lambda c: c.set_ww_coldness(197, -1),
            "coldness must be an int in 0..255, got -1",
        ),
    ],
)
async def test_ww_axes_are_range_checked(
    connected: tuple[AmpioClient, FakeBroker], call, match: str
) -> None:
    """Both axes are single bytes; a value outside 0-255 never reaches the
    wire."""
    client, broker = connected
    catalogue(client, {"id": 197})
    broker.published.clear()
    with pytest.raises(AmpioValueError, match=match):
        await call(client)
    assert broker.published == []


async def test_turn_off_on_ledww_routes_through_set_ww_power(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """The M-SERV ignores `turnOff` for a CCT light. Off is the power axis
    at zero, which holds the color temperature for the next turn-on."""
    client, broker = connected
    _learn(client, 197, "ledww")
    await client.turn_off(197)
    assert broker.published == [(API_TOPIC, b"/api/set/197/setWWPower/0")]


async def test_switch_passes_through_for_ledww(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """`switch` is the one verb of the family a CCT light answers."""
    client, broker = connected
    _learn(client, 197, "ledww")
    await client.switch(197)
    assert broker.published == [(API_TOPIC, b"/api/set/197/switch")]


async def test_turn_on_on_ledww_is_rejected(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """`turnOn` is dropped silently by the M-SERV for a CCT light, so the
    library refuses before the wire and names the verb that works."""
    client, broker = connected
    _learn(client, 197, "ledww")
    with pytest.raises(AmpioUnsupported) as refused:
        await client.turn_on(197)
    assert "set_ww_power" in str(refused.value)
    assert broker.published == []


async def test_set_value_on_ledww_is_rejected(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """`setValue` is dead on a CCT light: the power axis moves through
    `setWWPower` alone."""
    client, broker = connected
    _learn(client, 197, "ledww")
    with pytest.raises(AmpioUnsupported):
        await client.set_value(197, 200)
    assert broker.published == []


@pytest.mark.parametrize("typ", ["flaga_liniowa", "flaga_liniowa16"])
async def test_pulse_is_refused_where_nothing_reverts(
    connected: tuple[AmpioClient, FakeBroker], typ: str
) -> None:
    """An analog flag takes the timed `setValue`, sets the value and never
    reverts, so a caller asking for a pulse would get a permanent write
    (#248)."""
    client, broker = connected
    _learn(client, 198, typ)
    with pytest.raises(AmpioUnsupported) as refused:
        await client.set_value(198, 100, pulse_ms=500)
    assert "does not pulse" in str(refused.value)
    assert broker.published == []


@pytest.mark.parametrize("typ", ["roleta", "roleta_procenty", "roleta_lamelki"])
@pytest.mark.parametrize("pulse_ms", [None, 500])
async def test_set_value_on_a_cover_is_rejected(
    connected: tuple[AmpioClient, FakeBroker], typ: str, pulse_ms: int | None
) -> None:
    """The M-SERV drops `setValue` on a cover in both forms, with no effect
    and no reply, so the position axis moves through `setRollerPos` alone
    (#253)."""
    client, broker = connected
    _learn(client, 193, typ)
    with pytest.raises(AmpioUnsupported) as refused:
        await client.set_value(193, 80, pulse_ms=pulse_ms)
    hint = "open() or close()" if typ == "roleta" else "set_roller_pos()"
    assert hint in str(refused.value)
    assert broker.published == []


async def test_pulse_on_an_analog_flag_leaves_the_plain_write_alone(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """Only the time argument is refused. The value still writes."""
    client, broker = connected
    _learn(client, 198, "flaga_liniowa")
    await client.set_value(198, 100)
    assert broker.published == [(API_TOPIC, b"/api/set/198/setValue/100")]


async def test_pulse_on_a_relay_still_writes_the_timed_form(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """A relay reverts after the time argument, so the guard must pass it."""
    client, broker = connected
    _learn(client, 199, "przekaznik")
    await client.set_value(199, 255, pulse_ms=500)
    assert broker.published == [(API_TOPIC, b"/api/set/199/setValue/255/50")]


# --- cover tilt ------------------------------------------------------------


async def test_position_only_move_leaves_the_slats_alone(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """Both cover types take the sentinel on the axis that must not move."""
    client, broker = connected
    catalogue(client, {"id": 48}, {"id": 66})
    broker.published.clear()
    await client.set_roller_pos(48, 55)
    await client.set_roller_pos(66, 95)
    assert broker.published == [
        (API_TOPIC, b"/api/set/48/setRollerPos/55/101"),
        (API_TOPIC, b"/api/set/66/setRollerPos/95/101"),
    ]


async def test_tilt_only_move_leaves_the_position_alone(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 66})
    broker.published.clear()
    await client.set_roller_lamella(66, 50)
    assert broker.published == [(API_TOPIC, b"/api/set/66/setRollerPos/101/50")]


async def test_stop_publishes_the_stop_verb(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 66})
    broker.published.clear()
    await client.stop(66)
    assert broker.published == [(API_TOPIC, b"/api/set/66/stop")]


async def test_both_axes_move_in_one_command(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 66})
    broker.published.clear()
    await client.set_roller_pos(66, 95, lamella=20)
    assert broker.published == [(API_TOPIC, b"/api/set/66/setRollerPos/95/20")]


@pytest.mark.parametrize("lamella", [-1, 101, 200])
async def test_tilt_range_is_checked(
    connected: tuple[AmpioClient, FakeBroker], lamella: int
) -> None:
    client, broker = connected
    catalogue(client, {"id": 66})
    broker.published.clear()
    with pytest.raises(
        ValueError, match=f"lamella must be an int in 0..100, got {lamella}"
    ):
        await client.set_roller_lamella(66, lamella)
    assert broker.published == []


async def test_set_temperature_publishes_the_setpoint(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 138})
    broker.published.clear()
    await client.set_temperature(138, 21.5)
    await client.set_temperature(138, 19)
    assert broker.published == [
        (API_TOPIC, b"/api/set/138/setTemperature/21.5"),
        (API_TOPIC, b"/api/set/138/setTemperature/19"),
    ]


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "21"])
async def test_set_temperature_rejects_non_numbers(
    connected: tuple[AmpioClient, FakeBroker], bad: object
) -> None:
    """Bools and non-finite floats would serialize as text the M-SERV
    silently drops - the same trap the int helpers guard against."""
    client, broker = connected
    with pytest.raises(ValueError):
        await client.set_temperature(138, bad)  # type: ignore[arg-type]
    assert broker.published == []


async def test_set_heating_mode_publishes_the_letter(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    catalogue(client, {"id": 138})
    broker.published.clear()
    for mode in sorted(HEATING_MODES):
        await client.set_heating_mode(138, mode)
    assert broker.published == [
        (API_TOPIC, f"/api/set/138/setHeatingMode/{m}".encode())
        for m in sorted(HEATING_MODES)
    ]


@pytest.mark.parametrize("bad", ["", "s", "X", "SM", "Schedule"])
async def test_set_heating_mode_rejects_unlisted_letters(
    connected: tuple[AmpioClient, FakeBroker], bad: str
) -> None:
    """An unlisted letter raises here instead of being dropped by the
    M-SERV; command() stays the escape hatch for experimenting."""
    client, broker = connected
    with pytest.raises(ValueError):
        await client.set_heating_mode(138, bad)
    assert broker.published == []


# --- confirm: the opt-in state-echo wait (#67) ------------------------------


def _ob_state(oid: int, user: str = USER) -> str:
    """The per-object state topic the echo lands on."""
    return f"ampio/fromDB/{user}/ob/{oid}/state"


def _push(state: str) -> str:
    """One live state push, with the M-SERV stamp every push carries."""
    return json.dumps({"state": state, "on": 1789000000000})


async def test_confirm_resolves_with_the_echo_snapshot(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    _learn(client, 64, "przekaznik")
    task = asyncio.create_task(client.set_value(64, 255, confirm=1.0))
    delivery = deliver_later(client, (_ob_state(64), _push("255")))
    obj = await task
    await delivery
    assert broker.published == [(API_TOPIC, b"/api/set/64/setValue/255")]
    assert obj is not None
    assert (obj.id, obj.state) == (64, "255")


async def test_confirm_ignores_updates_for_other_objects(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, _ = connected
    catalogue(
        client,
        {"id": 64, "typ_komponentu": "przekaznik"},
        {"id": 65, "typ_komponentu": "przekaznik"},
    )
    task = asyncio.create_task(client.turn_on(64, confirm=1.0))
    delivery = deliver_later(
        client, (_ob_state(65), _push("255")), (_ob_state(64), _push("255"))
    )
    obj = await task
    await delivery
    assert obj is not None
    assert obj.id == 64


async def test_confirm_expiry_raises_the_retryable_timeout(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """No echo is how every silent drop surfaces - an ignored verb, an
    out-of-grant object, a no-op command - and the shape is the retryable
    one, exactly like a fetch that got no reply."""
    client, broker = connected
    _learn(client, 64, "przekaznik")
    with pytest.raises(AmpioTimeoutError):
        await client.turn_on(64, confirm=0.01)
    assert broker.published == [(API_TOPIC, b"/api/set/64/turnOn")]
    # The waiter disarms with the call: no stale listener remains to catch
    # a later update.
    assert client._listeners == []


async def test_confirm_defaults_off(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """Without confirm the call is fire-and-forget: returns None as soon as
    the broker acknowledges, arming nothing."""
    client, _ = connected
    catalogue(client, {"id": 64})
    assert await client.command(64, "turnOn") is None
    assert client._listeners == []


@pytest.mark.parametrize(
    ("typ", "oid", "call", "expected"),
    [
        (
            "przekaznik",
            64,
            lambda c: c.turn_on(64, confirm=1.0),
            b"/api/set/64/turnOn",
        ),
        # The rgbw off-routing and confirm compose: the echo confirms the
        # setColors command the library substituted.
        (
            "rgbw",
            50,
            lambda c: c.turn_off(50, confirm=1.0),
            b"/api/set/50/setColors/0/0/0/0",
        ),
        (
            "roleta",
            48,
            lambda c: c.set_roller_pos(48, 55, confirm=1.0),
            b"/api/set/48/setRollerPos/55/101",
        ),
    ],
)
async def test_wrappers_thread_confirm_through(
    connected: tuple[AmpioClient, FakeBroker], typ: str, oid: int, call, expected: bytes
) -> None:
    client, broker = connected
    _learn(client, oid, typ)
    task = asyncio.create_task(call(client))
    delivery = deliver_later(client, (_ob_state(oid), _push("1")))
    obj = await task
    await delivery
    assert broker.published == [(API_TOPIC, expected)]
    assert obj is not None
    assert obj.id == oid


async def test_concurrent_confirms_resolve_on_one_echo(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, _ = connected
    _learn(client, 64, "przekaznik")
    first = asyncio.create_task(client.turn_on(64, confirm=1.0))
    second = asyncio.create_task(client.turn_on(64, confirm=1.0))
    delivery = deliver_later(client, (_ob_state(64), _push("255")))
    one, other = await asyncio.gather(first, second)
    await delivery
    assert one == other
    assert one is not None
    assert one.state == "255"


async def test_confirm_propagates_a_publish_failure(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """A transport failure keeps its own type - the confirm window must not
    relabel it as the retryable echo timeout."""
    client, broker = connected
    _learn(client, 64, "przekaznik")
    broker.publish_errors = [aiomqtt.MqttError("boom")]
    with pytest.raises(AmpioConnectionError) as excinfo:
        await client.turn_on(64, confirm=1.0)
    assert not isinstance(excinfo.value, AmpioTimeoutError)
    assert client._listeners == []


async def test_confirm_on_the_admin_tier_resolves_on_the_raw_edge() -> None:
    """The store drops a raw-owned object's per-object echo whole, so the
    raw edge must satisfy the wait - any-source ObjectUpdated is the
    primitive, or admin-tier confirms on bridged inputs would always
    time out."""
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    try:
        feed(
            client,
            ADMIN_DEVICES_TOPIC,
            devices(
                {
                    "id": 7,
                    "mac": 0xCAFE,
                    "typ_urzadzenia": 11,
                    "nazwa_urzadzenia": "panel",
                }
            ),
        )
        feed(
            client,
            ADMIN_PARAMS_DEVICES_TOPIC,
            params_of(
                {
                    "id": 10,
                    "typ_komponentu": "flaga",
                    "interpretacja": 1,
                    "funkcja": 3,
                    "opis_menu": "Flag",
                }
            ),
        )
        feed(
            client,
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 10,
                    "typ_komponentu": "flaga",
                    "interpretacja": 1,
                    "funkcja": 3,
                    "opis_menu": "Flag",
                }
            ),
        )
        # One raw edge proves the raw path owns the object from here on.
        feed(client, "ampio/from/CAFE/state/f/3", "0")
        task = asyncio.create_task(client.set_value(10, 255, confirm=1.0))
        await asyncio.sleep(0)
        feed(client, "ampio/from/CAFE/state/f/3", "255")
        obj = await task
        assert obj is not None
        assert (obj.id, obj.state) == (10, "255")
    finally:
        await client.disconnect()


# --- panel outputs (the raw CAN write path) --------------------------------

ADMIN_API_TOPIC = f"ampio/control/{ADMIN_USER}/api"
PANEL_RAW_TOPIC = "ampio/to/cafe/raw"


async def _admin_with_panel_output() -> tuple[AmpioAdminClient, FakeBroker]:
    """Admin client whose catalogue holds a panel LED (90) and a relay (91)."""
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(
        client,
        ADMIN_DEVICES_TOPIC,
        devices(
            {"id": 7, "mac": 0xCAFE, "typ_urzadzenia": 11, "nazwa_urzadzenia": "p"},
            {"id": 8, "mac": 0xB0B0, "typ_urzadzenia": 4, "nazwa_urzadzenia": "r"},
            {"id": 9, "mac": 0x1A2B, "typ_urzadzenia": 14, "nazwa_urzadzenia": "oc"},
        ),
    )
    feed(
        client,
        ADMIN_PARAMS_DEVICES_TOPIC,
        params_of(
            {
                "id": 90,
                "typ_komponentu": "przekaznik",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_cafe_257_2_1",
                "opis_menu": "LED",
            },
            {
                "id": 91,
                "typ_komponentu": "przekaznik",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_b0b0_257_2_0",
                "opis_menu": "Relay",
            },
            {
                "id": 93,
                "typ_komponentu": "przekaznik",
                "interpretacja": 8,
                "funkcja": 8,
                "leafId": "0_1a2b_67_0_7",
                "opis_menu": "OC",
            },
            {
                "id": 94,
                "typ_komponentu": "przekaznik",
                "interpretacja": 4,
                "funkcja": 4,
                "leafId": "0_b0b0_999_0_3",
                "opis_menu": "Odd",
            },
        ),
    )
    feed(
        client,
        ADMIN_DATA_DEVICES_TOPIC,
        details(
            {
                "id": 90,
                "typ_komponentu": "przekaznik",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_cafe_257_2_1",
                "opis_menu": "LED",
            },
            {
                "id": 91,
                "typ_komponentu": "przekaznik",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_b0b0_257_2_0",
                "opis_menu": "Relay",
            },
            {
                "id": 93,
                "typ_komponentu": "przekaznik",
                "interpretacja": 8,
                "funkcja": 8,
                "leafId": "0_1a2b_67_0_7",
                "opis_menu": "OC",
            },
            {
                "id": 94,
                "typ_komponentu": "przekaznik",
                "interpretacja": 4,
                "funkcja": 4,
                "leafId": "0_b0b0_999_0_3",
                "opis_menu": "Odd",
            },
        ),
    )
    broker.published.clear()
    broker.published_qos.clear()
    return client, broker


async def test_panel_output_switch_verbs_ride_the_raw_frame() -> None:
    """The frame channel is the 0-based address.channel, one below funkcja."""
    client, broker = await _admin_with_panel_output()
    try:
        await client.turn_on(90)
        await client.turn_off(90)
        await client.set_value(90, 128)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"30f9ff01"),
            (PANEL_RAW_TOPIC, b"30f90001"),
            (PANEL_RAW_TOPIC, b"30f98001"),
        ]
        assert broker.published_qos == [1, 1, 1]
    finally:
        await client.disconnect()


async def test_panel_output_switch_inverts_the_held_state() -> None:
    client, broker = await _admin_with_panel_output()
    try:
        await client.switch(90)  # no value yet -> reads off -> turns on
        feed(client, "ampio/from/CAFE/state/o/2", "1")
        await client.switch(90)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"30f9ff01"),
            (PANEL_RAW_TOPIC, b"30f90001"),
        ]
    finally:
        await client.disconnect()


async def test_pulse_always_rides_api() -> None:
    """The raw frame has no timed form, so a pulse keeps the /api path -
    which a panel output ignores; confirm= is what surfaces that."""
    client, broker = await _admin_with_panel_output()
    try:
        await client.set_value(90, 255, pulse_ms=500)
        assert broker.published == [(ADMIN_API_TOPIC, b"/api/set/90/setValue/255/50")]
    finally:
        await client.disconnect()


async def test_relay_output_rides_the_raw_frame_on_admin_too() -> None:
    """Dumb routing: every CAN-module przekaznik uses the raw frame on the
    admin tier - the frame is the generic output write, proven on relays."""
    client, broker = await _admin_with_panel_output()
    try:
        await client.turn_on(91)
        assert broker.published == [("ampio/to/b0b0/raw", b"30f9ff00")]
    finally:
        await client.disconnect()


async def test_oc_output_rides_the_raw_frame_with_its_own_function_byte() -> None:
    """An open-collector output (leaf class 67) takes the 0x32 function the
    Designer sends it; 0x30 is dropped by the module."""
    client, broker = await _admin_with_panel_output()
    try:
        await client.turn_on(93)
        await client.turn_off(93)
        assert broker.published == [
            ("ampio/to/1a2b/raw", b"32f9ff07"),
            ("ampio/to/1a2b/raw", b"32f90007"),
        ]
    finally:
        await client.disconnect()


async def test_relay_of_an_unproven_leaf_class_keeps_the_api_path() -> None:
    client, broker = await _admin_with_panel_output()
    try:
        await client.turn_on(94)
        assert broker.published == [(ADMIN_API_TOPIC, b"/api/set/94/turnOn")]
    finally:
        await client.disconnect()


async def test_oc_output_confirm_resolves_on_the_a_edge() -> None:
    """The OC output echoes on the `a` prefix, 1-based, and never on the
    object topic."""
    client, _broker = await _admin_with_panel_output()
    try:
        task = asyncio.create_task(client.turn_on(93, confirm=1.0))
        await asyncio.sleep(0)
        feed(client, "ampio/from/1A2B/state/a/8", "255")
        obj = await task
        assert obj is not None
        assert obj.state == "255" and 93 in client._store._raw_owned
    finally:
        await client.disconnect()


async def test_server_owned_output_keeps_the_api_path() -> None:
    """The M-SERV's own virtual outputs live in its DB, not on the CAN
    bus - /api stays their surface on every tier."""
    client, broker = await _admin_with_panel_output()
    try:
        feed(
            client,
            ADMIN_PARAMS_DEVICES_TOPIC,
            params_of(
                {
                    "id": 92,
                    "typ_komponentu": "przekaznik",
                    "interpretacja": 1,
                    "funkcja": 1,
                    "leafId": "0_1_257_2_0",
                    "opis_menu": "Virtual",
                }
            ),
        )
        feed(
            client,
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 92,
                    "typ_komponentu": "przekaznik",
                    "interpretacja": 1,
                    "funkcja": 1,
                    "leafId": "0_1_257_2_0",
                    "opis_menu": "Virtual",
                }
            ),
        )
        broker.published.clear()
        await client.turn_on(92)
        assert broker.published == [(ADMIN_API_TOPIC, b"/api/set/92/turnOn")]
    finally:
        await client.disconnect()


async def test_restricted_tier_keeps_the_api_path_for_panel_objects(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """The raw write tree is admin-only, so the restricted tier publishes
    the /api form - which the M-SERV drops for a panel output, surfaced
    by confirm=. Documented as an Ampio limitation in panel-writes.md."""
    client, broker = connected
    catalogue(
        client,
        {
            "id": 90,
            "typ_komponentu": "przekaznik",
            "interpretacja": 2,
            "funkcja": 2,
            "leafId": "0_cafe_257_2_1",
            "opis_menu": "LED",
        },
    )
    broker.published.clear()
    await client.turn_on(90)
    assert broker.published == [(API_TOPIC, b"/api/set/90/turnOn")]


async def test_a_binary_output_rides_the_raw_frame_on_the_admin_client_only() -> None:
    """The same catalogue row takes the `/api` path on the base client and
    the raw CAN write topic on the admin client: the class decides."""
    row = {
        "id": 5,
        "typ_komponentu": "przekaznik",
        "interpretacja": 0,
        "leafId": "0_be82_257_0_1",
    }
    broker = FakeBroker()
    client = make_client(broker)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    catalogue(client, row)
    broker.published.clear()
    await client.turn_on(5)
    assert broker.published == [(f"ampio/control/{USER}/api", b"/api/set/5/turnOn")]
    await client.disconnect()

    broker = FakeBroker()
    admin = make_admin_client(broker)
    await admin.connect(timeout=2.0, discovery_timeout=0.01)
    catalogue(admin, row)
    broker.published.clear()
    await admin.turn_on(5)
    assert [t for t, _ in broker.published] == ["ampio/to/be82/raw"]
    await admin.disconnect()


async def test_panel_output_confirm_resolves_on_the_raw_edge() -> None:
    client, _broker = await _admin_with_panel_output()
    try:
        task = asyncio.create_task(client.turn_on(90, confirm=1.0))
        await asyncio.sleep(0)
        feed(client, "ampio/from/CAFE/state/o/2", "1")
        obj = await task
        assert obj is not None
        assert (obj.id, obj.state) == (90, "1")
    finally:
        await client.disconnect()


async def test_admin_subscribes_the_o_wildcard_and_restricted_does_not(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    admin_client, admin_broker = await _admin_with_panel_output()
    try:
        assert "ampio/from/+/state/o/+" in admin_broker.subscribed
        assert "ampio/from/+/state/a/+" in admin_broker.subscribed
    finally:
        await admin_client.disconnect()
    _, restricted_broker = connected
    assert "ampio/from/+/state/o/+" not in restricted_broker.subscribed
    assert "ampio/from/+/state/a/+" not in restricted_broker.subscribed


# --- flags as switch targets (#125) ----------------------------------------


async def test_flag_switch_verbs_ride_api_on_the_admin_tier() -> None:
    """A flag answers the switch family over `/api`, and never over the raw
    write topic - the raw output frame addresses the module's output
    channels, a space a flag index does not belong to."""
    client, broker = await _admin_with_panel_output()
    try:
        feed(
            client,
            ADMIN_PARAMS_DEVICES_TOPIC,
            params_of(
                {
                    "id": 93,
                    "typ_komponentu": "flaga",
                    "leafId": "0_cafe_3_0_23",
                    "opis_menu": "Flag",
                }
            ),
        )
        feed(
            client,
            ADMIN_DATA_DEVICES_TOPIC,
            details(
                {
                    "id": 93,
                    "typ_komponentu": "flaga",
                    "leafId": "0_cafe_3_0_23",
                    "opis_menu": "Flag",
                }
            ),
        )
        broker.published.clear()
        await client.turn_on(93)
        await client.switch(93)
        await client.turn_off(93)
        assert broker.published == [
            (ADMIN_API_TOPIC, b"/api/set/93/turnOn"),
            (ADMIN_API_TOPIC, b"/api/set/93/switch"),
            (ADMIN_API_TOPIC, b"/api/set/93/turnOff"),
        ]
    finally:
        await client.disconnect()


async def test_flag_switch_verbs_ride_api_on_the_restricted_tier(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    client, broker = connected
    _learn(client, 70, "flaga")
    await client.turn_on(70)
    await client.switch(70)
    await client.turn_off(70)
    assert broker.published == [
        (API_TOPIC, b"/api/set/70/turnOn"),
        (API_TOPIC, b"/api/set/70/switch"),
        (API_TOPIC, b"/api/set/70/turnOff"),
    ]


# --- panel buzzer (the raw CAN write path) ----------------------------------


async def _admin_with_panel_module() -> tuple[AmpioAdminClient, FakeBroker]:
    """Admin client whose module catalogue holds one M-DOT panel (id 7)."""
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(
        client,
        ADMIN_DEVICES_TOPIC,
        devices(
            {"id": 7, "mac": 0xCAFE, "typ_urzadzenia": 11, "nazwa_urzadzenia": "p"}
        ),
    )
    broker.published.clear()
    broker.published_qos.clear()
    return client, broker


async def test_buzz_rides_the_simple_buzzer_action() -> None:
    """Sub-function ON, the tone, and the length in 10 ms ticks."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.buzz(7)
        await client.buzz(7, tone=24, seconds=2.55)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c070370010632"),
            (PANEL_RAW_TOPIC, b"0c0703700118ff"),
        ]
        assert broker.published_qos == [1, 1]
    finally:
        await client.disconnect()


async def test_buzz_pattern_rides_the_sequence_buzzer_action() -> None:
    """Two tones with little-endian 16-bit times, cycles 0 = until stopped."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.buzz_pattern(
            7, tone=6, seconds=0.3, tone2=20, seconds2=0.3, cycles=3
        )
        await client.buzz_pattern(7, tone=6, seconds=4.0, cycles=0, delay=1.0)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c07037101000006001e0014001e0003"),
            (PANEL_RAW_TOPIC, b"0c070371016400060090010000000000"),
        ]
    finally:
        await client.disconnect()


async def test_buzz_stop_sends_the_silent_sequence_then_the_off() -> None:
    client, broker = await _admin_with_panel_module()
    try:
        await client.buzz_stop(7)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c070371010000000001000000000001"),
            (PANEL_RAW_TOPIC, b"0c070370000600"),
        ]
    finally:
        await client.disconnect()


async def test_set_panel_backlight_rides_the_backlight_action() -> None:
    """Destination 0x50, sub-function 1, then RGBW and the field mask."""
    client, broker = await _admin_with_panel_module()
    try:
        # No record sweep has run, so the width falls back to the full
        # three bytes, which a panel reads down to the fields it has.
        await client.set_panel_backlight(7, 0, 255, 0)
        await client.set_panel_backlight(7, 255, 0, 0, fields=[1, 3])
        await client.set_panel_backlight(7, 0, 0, 0, white=255)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c0703500100ff0000ffffff"),
            (PANEL_RAW_TOPIC, b"0c07035001ff000000050000"),
            (PANEL_RAW_TOPIC, b"0c07035001000000ffffffff"),
        ]
        assert broker.published_qos == [1, 1, 1]
    finally:
        await client.disconnect()


async def test_the_panel_mask_is_one_width_whatever_the_module_reports() -> None:
    """A panel reads the width its own field count needs and ignores the
    rest, so the frame carries the full width even after a sweep has read
    the count. One width means no panel write depends on a sweep."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.set_panel_backlight(7, 0, 255, 0)
        client._store.apply_sweep(
            frozenset({0xCAFE}),
            {},
            {},
            {},
            {0xCAFE: {ModuleFunction.BACKLIGHT_RGBW: 4}},
            {},
        )
        await client.set_panel_backlight(7, 0, 255, 0)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c07035001" + b"00ff0000" + b"ffffff"),
            (PANEL_RAW_TOPIC, b"0c07035001" + b"00ff0000" + b"ffffff"),
        ]
    finally:
        await client.disconnect()


async def test_a_field_beyond_the_frame_is_refused() -> None:
    """The frame addresses ``MAX_PANEL_FIELD`` fields, the most a panel
    reports. A panel with fewer ignores the surplus bits, so the only
    rejection is a field no frame can carry."""
    client, _broker = await _admin_with_panel_module()
    try:
        with pytest.raises(AmpioValueError, match="field"):
            await client.set_panel_backlight(7, 0, 255, 0, fields=[MAX_PANEL_FIELD + 1])
        await client.set_panel_backlight(7, 0, 255, 0, fields=[MAX_PANEL_FIELD])
    finally:
        await client.disconnect()


async def test_a_bad_field_and_an_unknown_module_both_raise_ampio_value_error() -> None:
    """A bad field and an unknown module id are both the caller's own
    fault, before any publish (#220)."""
    client, _broker = await _admin_with_panel_module()
    try:
        with pytest.raises(AmpioValueError):
            await client.set_panel_status_light(7, 0, 255, 0, fields=[0])
        with pytest.raises(AmpioValueError):
            await client.set_panel_status_light(9, 0, 255, 0, fields=[1])
    finally:
        await client.disconnect()


async def test_set_panel_status_light_rides_the_status_action() -> None:
    """Destination 0x60, the same shape as the backlight minus the white."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.set_panel_status_light(7, 0, 0, 255)
        await client.set_panel_status_light(7, 255, 10, 10, fields=[2])
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c070360010000ffffffff"),
            (PANEL_RAW_TOPIC, b"0c07036001ff0a0a020000"),
        ]
    finally:
        await client.disconnect()


async def test_lock_panel_rides_the_escaped_key_lock_action() -> None:
    """Destination 303 takes the escape form, and the time is 10 ms ticks."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.lock_panel(7, seconds=10)
        await client.lock_panel(7, seconds=655.35)
        await client.unlock_panel(7)
        assert broker.published == [
            (PANEL_RAW_TOPIC, b"0c0703f02f01e803"),
            (PANEL_RAW_TOPIC, b"0c0703f02f01ffff"),
            (PANEL_RAW_TOPIC, b"0c0703f02f000000"),
        ]
    finally:
        await client.disconnect()


async def test_panel_writes_reject_bad_arguments_without_a_publish() -> None:
    """A zero lock holds for no time at all, so lock_panel() refuses it."""
    client, broker = await _admin_with_panel_module()
    try:
        with pytest.raises(ValueError):
            await client.lock_panel(7, seconds=0)
        with pytest.raises(ValueError):
            await client.lock_panel(7, seconds=655.36)
        with pytest.raises(AmpioValueError):
            await client.lock_panel(8, seconds=10)
        with pytest.raises(ValueError):
            await client.set_panel_backlight(7, 256, 0, 0)
        with pytest.raises(ValueError):
            await client.set_panel_backlight(7, 0, 0, 0, white=-1)
        with pytest.raises(ValueError):
            await client.set_panel_backlight(7, 0, 0, 0, fields=[0])
        with pytest.raises(ValueError):
            await client.set_panel_backlight(7, 0, 0, 0, fields=[25])
        with pytest.raises(ValueError):
            await client.set_panel_status_light(7, 0, 0, 300)
        with pytest.raises(AmpioValueError):
            await client.set_panel_status_light(8, 0, 0, 0)
        assert broker.published == []
    finally:
        await client.disconnect()


async def test_buzz_rejects_bad_arguments_without_a_publish() -> None:
    """A zero length latches the buzzer on, so buzz() refuses it."""
    client, broker = await _admin_with_panel_module()
    try:
        with pytest.raises(ValueError):
            await client.buzz(7, seconds=0)
        with pytest.raises(ValueError):
            await client.buzz(7, seconds=2.56)
        with pytest.raises(ValueError):
            await client.buzz(7, tone=0)
        with pytest.raises(ValueError):
            await client.buzz_pattern(7, tone=6, seconds=1.0, cycles=255)
        with pytest.raises(ValueError):
            await client.buzz_pattern(7, tone=32, seconds=1.0)
        with pytest.raises(AmpioValueError):
            await client.buzz(8)
        with pytest.raises(ValueError):
            await client.buzz(7, tone=True)
        with pytest.raises(ValueError):
            await client.buzz_pattern(7, tone=6, seconds=1.0, cycles=3.5)  # type: ignore[arg-type]
        assert broker.published == []
    finally:
        await client.disconnect()


# --- module identify (the raw CAN write path) ------------------------------


async def test_identify_sends_the_start_frame() -> None:
    """The Designer's identify start, `[0x7E, 1]`, on the module's raw topic."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.identify(7)
        assert broker.published == [(PANEL_RAW_TOPIC, b"7e01")]
        assert broker.published_qos == [1]
    finally:
        await client.disconnect()


async def test_identify_stop_sends_the_stop_frame() -> None:
    """`[0x7E, 0]` ends identify; the library never schedules it by itself."""
    client, broker = await _admin_with_panel_module()
    try:
        await client.identify_stop(7)
        assert broker.published == [(PANEL_RAW_TOPIC, b"7e00")]
    finally:
        await client.disconnect()


async def test_identify_rejects_an_unknown_module_without_a_publish() -> None:
    client, broker = await _admin_with_panel_module()
    try:
        with pytest.raises(AmpioValueError):
            await client.identify(8)
        with pytest.raises(AmpioValueError):
            await client.identify_stop(8)
        assert broker.published == []
    finally:
        await client.disconnect()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Laundry done", b"/api/pushNotification/Laundry done"),
        ("Zazolc gesla jazn", b"/api/pushNotification/Zazolc gesla jazn"),
        ("100% humidity", b"/api/pushNotification/100% humidity"),
        ("pct%20encoded", b"/api/pushNotification/pct%20encoded"),
        ("x" * 300, b"/api/pushNotification/" + b"x" * 300),
    ],
)
async def test_send_notification_passes_the_message_through(
    connected: tuple[AmpioClient, FakeBroker], message: str, expected: bytes
) -> None:
    """The payload is an MQTT string, not an HTTP request line, so the
    M-SERV delivers a space, a percent sequence and a long message
    unchanged."""
    client, broker = connected
    await client.send_notification(message)
    assert broker.published == [(API_TOPIC, expected)]


async def test_send_notification_carries_utf8(
    connected: tuple[AmpioClient, FakeBroker],
) -> None:
    """Polish diacritics reach the app intact, so the payload is UTF-8."""
    client, broker = connected
    await client.send_notification("Zażółć gęślą jaźń")
    assert broker.published == [
        (API_TOPIC, "/api/pushNotification/Zażółć gęślą jaźń".encode())
    ]


@pytest.mark.parametrize("message", ["", "Zone 1/2 open", "/leading", "trailing/"])
async def test_send_notification_rejects_an_ambiguous_message(
    connected: tuple[AmpioClient, FakeBroker], message: str
) -> None:
    """A slash starts the optional user segment, so the M-SERV would drop
    everything after it. An empty message has nothing to deliver."""
    client, broker = connected
    with pytest.raises(AmpioValueError):
        await client.send_notification(message)
    assert broker.published == []


# --- the cover roller lock (#208) -------------------------------------------

ROLLER_RAW_TOPIC = "ampio/to/be82/raw"


async def _admin_with_covers(
    *, swept: bool = True, roller_count: int | None = 4
) -> tuple[AmpioAdminClient, FakeBroker]:
    """Admin client holding two covers and one relay on a module that
    advertises four roller channels, and a cover on a module that
    advertises none. The relay shares channel index 0 with the first
    cover.

    ``swept`` False leaves the covers' module unanswered by any sweep.
    ``roller_count`` None seeds an answered module that advertises no
    roller count; otherwise it is the roller count the module
    advertises.
    """
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(
        client,
        ADMIN_DEVICES_TOPIC,
        devices(
            {"id": 3, "mac": 0xBE82, "typ_urzadzenia": 4, "nazwa_urzadzenia": "new"},
            {"id": 15, "mac": 0xCB86, "typ_urzadzenia": 3, "nazwa_urzadzenia": "old"},
        ),
    )
    feed(
        client,
        ADMIN_PARAMS_DEVICES_TOPIC,
        params_of(
            {
                "id": 193,
                "typ_komponentu": "roleta_procenty",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_be82_5_0_0",
                "opis_menu": "First",
            },
            {
                "id": 194,
                "typ_komponentu": "roleta_lamelki",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_be82_5_0_1",
                "opis_menu": "Second",
            },
            {
                "id": 48,
                "typ_komponentu": "roleta_procenty",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_cb86_5_0_1",
                "opis_menu": "Old",
            },
            {
                "id": 195,
                "typ_komponentu": "przekaznik",
                "interpretacja": 0,
                "funkcja": 1,
                "leafId": "0_be82_257_0_0",
                "opis_menu": "Relay",
            },
        ),
    )
    feed(
        client,
        ADMIN_DATA_DEVICES_TOPIC,
        details(
            {
                "id": 193,
                "typ_komponentu": "roleta_procenty",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_be82_5_0_0",
                "opis_menu": "First",
            },
            {
                "id": 194,
                "typ_komponentu": "roleta_lamelki",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_be82_5_0_1",
                "opis_menu": "Second",
            },
            {
                "id": 48,
                "typ_komponentu": "roleta_procenty",
                "interpretacja": 2,
                "funkcja": 2,
                "leafId": "0_cb86_5_0_1",
                "opis_menu": "Old",
            },
            {
                "id": 195,
                "typ_komponentu": "przekaznik",
                "interpretacja": 0,
                "funkcja": 1,
                "leafId": "0_be82_257_0_0",
                "opis_menu": "Relay",
            },
        ),
    )
    # The newer module advertises its four roller channels; the older one
    # advertises none, which is what tells the two generations apart.
    if swept:
        capabilities: dict[int, dict[int, int]] = (
            {0xBE82: {}}
            if roller_count is None
            else {0xBE82: {ModuleFunction.ROLLER: roller_count}}
        )
        client._store.apply_sweep(frozenset({0xBE82}), {}, {}, {}, capabilities, {})
    broker.published.clear()
    broker.published_qos.clear()
    return client, broker


def test_every_lock_refusal_carries_a_message() -> None:
    """`NOT_SWEPT` raises with its own message, and each of the other
    members has one in `_LOCK_REFUSALS`. A member added later must not
    reach that lookup as a bare `KeyError`."""
    assert set(_LOCK_REFUSALS) | {LockRefusal.NOT_SWEPT} == set(LockRefusal)


async def test_lock_target_answers_a_cover_a_non_cover_and_an_unknown_id() -> None:
    client, _broker = await _admin_with_covers()
    try:
        cover, relay = 193, 195
        assert client.lock_target(cover) == LockTarget(
            mac=0xBE82, channel=0, channels=4
        )
        assert client.lock_target(relay) is LockRefusal.NOT_A_COVER
        with pytest.raises(AmpioValueError, match="999"):
            client.lock_target(999)
    finally:
        await client.disconnect()


async def test_lock_target_reads_not_swept_before_any_sweep() -> None:
    client, _broker = await _admin_with_covers(swept=False)
    try:
        assert client.lock_target(193) is LockRefusal.NOT_SWEPT
        with pytest.raises(AmpioValueError, match="resolve_records"):
            await client.block_opening(193)
    finally:
        await client.disconnect()


async def test_lock_target_refuses_a_mac_no_admitted_module_carries() -> None:
    """A second module row on the cover's mac makes the door admit
    neither, so no frame can name the module it would reach."""
    client, broker = await _admin_with_covers()
    try:
        feed(
            client,
            ADMIN_DEVICES_TOPIC,
            devices(
                {
                    "id": 3,
                    "mac": 0xBE82,
                    "typ_urzadzenia": 4,
                    "nazwa_urzadzenia": "new",
                },
                {
                    "id": 4,
                    "mac": 0xBE82,
                    "typ_urzadzenia": 4,
                    "nazwa_urzadzenia": "twin",
                },
                {
                    "id": 15,
                    "mac": 0xCB86,
                    "typ_urzadzenia": 3,
                    "nazwa_urzadzenia": "old",
                },
            ),
        )
        with pytest.raises(AmpioNotConfigured, match="0xBE82"):
            client.lock_target(193)
        with pytest.raises(AmpioNotConfigured):
            await client.block_opening(193)
        assert broker.published == []
        # The raise reaches the caller through all four lock methods, so the
        # docstring the other three reference names the class as well.
        assert "AmpioNotConfigured" in (AmpioAdminClient.block_opening.__doc__ or "")
    finally:
        await client.disconnect()


async def test_lock_target_refuses_a_module_without_a_roller_count() -> None:
    client, _broker = await _admin_with_covers(roller_count=None)
    try:
        assert client.lock_target(193) is LockRefusal.NO_ROLLER_COUNT
        with pytest.raises(AmpioUnsupported):
            await client.block_closing(193)
    finally:
        await client.disconnect()


async def test_lock_target_refuses_a_channel_past_the_count() -> None:
    client, _broker = await _admin_with_covers(roller_count=0)
    try:
        assert client.lock_target(193) is LockRefusal.PAST_LAST_CHANNEL
        with pytest.raises(AmpioUnsupported):
            await client.unblock_opening(193)
    finally:
        await client.disconnect()


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda c: c.block_opening(193), b"0c0703f0050a0100000000"),
        (lambda c: c.block_closing(193), b"0c0703f005090100000000"),
        (lambda c: c.unblock_opening(193), b"0c0700f0050a0100000000"),
        (lambda c: c.unblock_closing(193), b"0c0700f005090100000000"),
        # The mask is one bit per channel, lowest channel first.
        (lambda c: c.block_opening(194), b"0c0703f0050a0200000000"),
    ],
)
async def test_roller_lock_frames(call, expected: bytes) -> None:
    """Each frame is the one the wire answered, byte for byte."""
    client, broker = await _admin_with_covers()
    try:
        await call(client)
        assert broker.published == [(ROLLER_RAW_TOPIC, expected)]
    finally:
        await client.disconnect()


async def test_roller_lock_mask_is_as_wide_as_the_channel_count_needs() -> None:
    """A module with one roller channel takes a one-byte mask, the same
    width as a four-channel module: both round up to one byte."""
    client, broker = await _admin_with_covers()
    try:
        client._store.apply_sweep(
            frozenset({0xBE82}), {}, {}, {}, {0xBE82: {ModuleFunction.ROLLER: 1}}, {}
        )
        await client.block_opening(193)
        assert broker.published == [(ROLLER_RAW_TOPIC, b"0c0703f0050a0100000000")]
    finally:
        await client.disconnect()


async def test_roller_lock_refuses_a_channel_past_the_advertised_count() -> None:
    """A single-channel module cannot address a second channel, so the
    mask would silently land on a channel that does not exist."""
    client, broker = await _admin_with_covers()
    try:
        client._store.apply_sweep(
            frozenset({0xBE82}), {}, {}, {}, {0xBE82: {ModuleFunction.ROLLER: 1}}, {}
        )
        with pytest.raises(AmpioUnsupported, match="past the roller count"):
            await client.block_opening(194)
        assert broker.published == []
    finally:
        await client.disconnect()


async def test_roller_lock_refuses_a_module_without_a_roller_count() -> None:
    """That module generation takes the ordinary roller moves on the same
    destination and discards a lock frame in silence, so a raise beats a
    publish that vanishes."""
    client, broker = await _admin_with_covers()
    try:
        # Object 48 sits on mac 0xCB86; seed it as an answered module that
        # advertises no roller count, so the resolver reads that refusal
        # rather than "no sweep has answered yet".
        client._store.apply_sweep(frozenset({0xCB86}), {}, {}, {}, {0xCB86: {}}, {})
        with pytest.raises(AmpioUnsupported, match="advertises no roller"):
            await client.block_opening(48)
        assert broker.published == []
    finally:
        await client.disconnect()


async def test_roller_lock_refuses_an_object_that_is_not_a_cover() -> None:
    """The relay shares channel index 0 with a cover on the same module, so
    the frame it would take is that cover's lock."""
    client, broker = await _admin_with_covers()
    try:
        with pytest.raises(AmpioUnsupported, match="not a cover"):
            await client.block_opening(195)
        assert broker.published == []
    finally:
        await client.disconnect()


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.block_opening(4242),
        lambda c: c.unblock_opening(4242),
        lambda c: c.block_closing(4242),
        lambda c: c.unblock_closing(4242),
    ],
)
async def test_roller_lock_refuses_an_unknown_object(call) -> None:
    client, broker = await _admin_with_covers()
    try:
        with pytest.raises(AmpioValueError):
            await call(client)
        assert broker.published == []
    finally:
        await client.disconnect()


ADMIN_API_TOPIC = f"ampio/control/{ADMIN_USER}/api"


async def _admin_with_flags() -> tuple[AmpioAdminClient, FakeBroker]:
    """Admin client holding the u8 and the signed i16 analog flags."""
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(
        client,
        ADMIN_PARAMS_DEVICES_TOPIC,
        params_of(
            {
                "id": 199,
                "typ_komponentu": "flaga_liniowa",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_1_4_0_0",
                "opis_menu": "u8",
            },
            {
                "id": 200,
                "typ_komponentu": "flaga_liniowa16",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_1_18_0_0",
                "opis_menu": "i16",
            },
        ),
    )
    feed(
        client,
        ADMIN_DATA_DEVICES_TOPIC,
        details(
            {
                "id": 199,
                "typ_komponentu": "flaga_liniowa",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_1_4_0_0",
                "opis_menu": "u8",
            },
            {
                "id": 200,
                "typ_komponentu": "flaga_liniowa16",
                "interpretacja": 1,
                "funkcja": 1,
                "leafId": "0_1_18_0_0",
                "opis_menu": "i16",
            },
        ),
    )
    broker.published.clear()
    return client, broker


@pytest.mark.parametrize(
    ("oid", "value", "expected"),
    [
        (199, 0, b"/api/set/199/setValue/0"),
        (199, 255, b"/api/set/199/setValue/255"),
        (200, -32768, b"/api/set/200/setValue/-32768"),
        (200, -1, b"/api/set/200/setValue/-1"),
        (200, 32767, b"/api/set/200/setValue/32767"),
    ],
)
async def test_set_value_spans_each_flag_width(
    oid: int, value: int, expected: bytes
) -> None:
    """The signed flag reaches below zero, which the shared 0-255 range
    would have rejected."""
    client, broker = await _admin_with_flags()
    try:
        await client.set_value(oid, value)
        assert broker.published == [(ADMIN_API_TOPIC, expected)]
    finally:
        await client.disconnect()


@pytest.mark.parametrize(
    ("oid", "value"),
    [(199, 256), (199, -1), (200, 32768), (200, -32769)],
)
async def test_set_value_refuses_a_value_past_the_flag_width(
    oid: int, value: int
) -> None:
    """The M-SERV truncates to the field width instead of refusing, so a
    300 would land as 44. The library refuses before the wire."""
    client, broker = await _admin_with_flags()
    try:
        with pytest.raises(AmpioValueError):
            await client.set_value(oid, value)
        assert broker.published == []
    finally:
        await client.disconnect()


# A switch verb or a pulse goes out only when the object's kind says it
# answers (#286). Every other kind, an unclassified type included, is
# refused before any publish.
_SWITCH_CALLS = {
    "turn_on": lambda client, oid: client.turn_on(oid),
    "turn_off": lambda client, oid: client.turn_off(oid),
    "switch": lambda client, oid: client.switch(oid),
}


@pytest.mark.parametrize("verb", list(_SWITCH_CALLS))
@pytest.mark.parametrize(
    "typ", ["wej", "flaga_liniowa", "flaga_liniowa16", "temp", "reg", "not_a_type"]
)
async def test_a_switch_verb_is_refused_for_a_kind_that_does_not_answer(
    connected: tuple[AmpioClient, FakeBroker], verb: str, typ: str
) -> None:
    """A read-only input, an analog flag, a sensor, a thermostat and an
    unclassified type get no switch verb (#286)."""
    client, broker = connected
    _learn(client, 60, typ)
    with pytest.raises(AmpioUnsupported):
        await _SWITCH_CALLS[verb](client, 60)
    assert broker.published == []


@pytest.mark.parametrize("verb", list(_SWITCH_CALLS))
@pytest.mark.parametrize("typ", ["flaga", "przekaznik", "led"])
async def test_a_switch_verb_reaches_a_kind_that_answers(
    connected: tuple[AmpioClient, FakeBroker], verb: str, typ: str
) -> None:
    """A binary flag, a relay and a dimmer take all three switch verbs."""
    client, broker = connected
    _learn(client, 61, typ)
    await _SWITCH_CALLS[verb](client, 61)
    assert len(broker.published) == 1


@pytest.mark.parametrize("typ", ["temp", "reg", "not_a_type", "wej", "rgbw"])
async def test_a_pulse_is_refused_for_a_kind_that_does_not_pulse(
    connected: tuple[AmpioClient, FakeBroker], typ: str
) -> None:
    """A sensor, a thermostat, an unclassified type, a read-only input and
    an RGBW light get no timed `setValue` (#286)."""
    client, broker = connected
    _learn(client, 62, typ)
    with pytest.raises(AmpioUnsupported):
        await client.set_value(62, 100, pulse_ms=500)
    assert broker.published == []


@pytest.mark.parametrize("typ", ["flaga", "przekaznik", "led"])
async def test_a_pulse_reaches_a_kind_that_pulses(
    connected: tuple[AmpioClient, FakeBroker], typ: str
) -> None:
    """The relay, the flag and the dimmer take the timed form."""
    client, broker = connected
    _learn(client, 63, typ)
    await client.set_value(63, 100, pulse_ms=500)
    assert broker.published == [(API_TOPIC, b"/api/set/63/setValue/100/50")]


@pytest.mark.parametrize(
    "typ", ["wej", "temp", "reg", "satel_alarm", "bit8", "lin_wej", "not_a_type"]
)
async def test_a_plain_set_value_is_refused_for_a_kind_that_takes_no_value(
    connected: tuple[AmpioClient, FakeBroker], typ: str
) -> None:
    """A read-only input, a sensor, a thermostat, an alarm half, a value
    kind and an unclassified type get no `setValue` (#299)."""
    client, broker = connected
    _learn(client, 64, typ)
    with pytest.raises(AmpioUnsupported):
        await client.set_value(64, 1)
    assert broker.published == []


@pytest.mark.parametrize(
    "typ", ["przekaznik", "led", "flaga", "flaga_liniowa", "flaga_liniowa16"]
)
async def test_a_plain_set_value_reaches_a_kind_that_takes_a_value(
    connected: tuple[AmpioClient, FakeBroker], typ: str
) -> None:
    """The relay, the dimmer, the flag and both analog flags take `setValue`."""
    client, broker = connected
    _learn(client, 65, typ)
    await client.set_value(65, 1)
    assert broker.published == [(API_TOPIC, b"/api/set/65/setValue/1")]


# --- module restart ----------------------------------------------------------


async def _admin_with_modules() -> tuple[AmpioAdminClient, FakeBroker]:
    """Admin client with a CAN module (id 7), the M-SERV (id 1), and a module
    outside the CAN group (id 9) that shares the factory mac of id 7."""
    broker = FakeBroker()
    client = AmpioAdminClient("host", mqtt_client_factory=broker.factory)
    await client.connect(timeout=2.0, discovery_timeout=0.01)
    feed(
        client,
        ADMIN_DEVICES_TOPIC,
        devices(
            {"id": 7, "mac": 0xB1D, "mac_global": 0xB11D, "typ_urzadzenia": 4},
            {"id": 1, "mac": 1, "mac_global": 0xA1A1, "typ_urzadzenia": 10},
            {
                "id": 9,
                "mac": 0x200,
                "mac_global": 0xB11D,
                "typ_urzadzenia": 4,
                "macGroup": 1,
            },
        ),
    )
    broker.published.clear()
    return client, broker


async def _restart_task(
    client: AmpioAdminClient, broker: FakeBroker, confirm: float
) -> asyncio.Task[None]:
    """A confirmed restart of id 7, returned once its frame is published."""
    task = asyncio.create_task(client.restart(7, confirm=confirm))
    async with asyncio.timeout(1.0):
        while not broker.published:
            await asyncio.sleep(0)
    return task


async def test_restart_sends_one_frame_with_the_factory_mac() -> None:
    client, broker = await _admin_with_modules()
    try:
        await client.restart(7)
        assert broker.published == [("hw/out", b"02850f0000000000b11df0")]
    finally:
        await client.disconnect()


async def test_restart_refuses_before_a_publish() -> None:
    client, broker = await _admin_with_modules()
    try:
        with pytest.raises(AmpioUnsupported, match="M-SERV"):
            await client.restart(1)
        with pytest.raises(AmpioUnsupported, match="outside the CAN group"):
            await client.restart(9)
        with pytest.raises(AmpioValueError, match="not in the catalogue"):
            await client.restart(8)
        assert broker.published == []
    finally:
        await client.disconnect()


async def test_restart_confirm_returns_on_an_uptime_from_after_the_frame() -> None:
    client, broker = await _admin_with_modules()
    try:
        task = await _restart_task(client, broker, 2.0)
        broker.deliver("device_api/from/B11D/info", '{"uptime": 0}')
        await task
    finally:
        await client.disconnect()


async def test_restart_confirm_ignores_an_uptime_from_before_the_frame() -> None:
    client, broker = await _admin_with_modules()
    try:
        task = await _restart_task(client, broker, 0.1)
        broker.deliver("device_api/from/B11D/info", '{"uptime": 1}')
        with pytest.raises(AmpioTimeoutError, match="was sent"):
            await task
    finally:
        await client.disconnect()


async def test_restart_confirm_ignores_other_reads() -> None:
    client, broker = await _admin_with_modules()
    try:
        task = await _restart_task(client, broker, 0.1)
        broker.deliver("device_api/from/B11D/info", '{"uptime": 40643546}')
        broker.deliver("device_api/from/C0DE/info", '{"uptime": 0}')
        with pytest.raises(AmpioTimeoutError, match="was sent"):
            await task
        assert len(broker.published) == 1
    finally:
        await client.disconnect()


async def test_restart_confirm_ignores_a_retained_read() -> None:
    client, broker = await _admin_with_modules()
    try:
        task = await _restart_task(client, broker, 0.1)
        broker.deliver("device_api/from/B11D/info", '{"uptime": 0}', retain=True)
        with pytest.raises(AmpioTimeoutError, match="was sent"):
            await task
    finally:
        await client.disconnect()


async def test_restart_confirm_does_not_count_the_publish() -> None:
    client, broker = await _admin_with_modules()
    try:
        broker.publish_delay = 0.3
        task = await _restart_task(client, broker, 0.2)
        broker.deliver("device_api/from/B11D/info", '{"uptime": 0}')
        await task
    finally:
        await client.disconnect()


async def test_restart_leaves_no_waiter_when_the_publish_fails() -> None:
    client, broker = await _admin_with_modules()
    try:
        broker.publish_errors = [aiomqtt.MqttError("connection lost")]
        with pytest.raises(AmpioConnectionError):
            await client.restart(7, confirm=2.0)
        assert client._restart_waiters == []
    finally:
        await client.disconnect()
