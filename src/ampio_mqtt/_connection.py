"""The broker connection: one MQTT session, kept up.

Owns the aiomqtt client, the subscribe set, and the reconnect loop, and knows
nothing about what the messages mean - it hands each one to a callback. Keeping
that boundary means a protocol change never touches reconnect behavior, and a
transport change never touches state.
"""

from __future__ import annotations

import asyncio
import logging
import random
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, cast

import aiomqtt

from ._protocol import account_free_topic
from .errors import (
    AmpioAuthError,
    AmpioConnectionError,
    AmpioError,
    AmpioTimeoutError,
)
from .models import ConnectionStats

if TYPE_CHECKING:
    from paho.mqtt.reasoncodes import ReasonCode

_LOGGER = logging.getLogger(__name__)

# Designer reconnects on a flat 2 s loop, so the M-SERV tolerates far more
# than this; the cap bounds how long a consumer stays stale once the
# broker is back (#69).
_RECONNECT_BACKOFF_MAX = 15.0
_AUTH_REJECTED = "Authentication rejected by Ampio broker"
# The M-SERV publishes everything at QoS 1, and per-object state topics are
# not retained, so a push lost in transit is gone until the next change.
# Subscribing at QoS 1 keeps the broker's at-least-once delivery leg; the
# default QoS 0 would downgrade it to at-most-once (#65).
SUBSCRIBE_QOS = 1
# The raw state tree is retained, and the broker (mosquitto) replays
# retained values into a per-client QoS 1 queue of `max_queued_messages`
# (1000 by default), dropping the surplus. The tree exceeds that on a full
# install, so its filters subscribe at QoS 0, which the broker delivers
# without a queue slot. A raw edge lost on a socket drop returns with the
# next connect's replay, because every channel is retained (#168).
RAW_STATE_QOS = 0
# Publishes go out at QoS 1 too: the awaited publish then completes on the
# broker's PUBACK, so a returned command means "the broker accepted it"
# rather than "the payload left the socket" (#68). Every publish rides the
# same path, so commands, scene/event publishes, and discovery requests all
# get the acknowledged leg.
_PUBLISH_QOS = 1
# The PUBACK deadline for a QoS 1 publish. Owned here rather than left to
# aiomqtt's per-client operation timeout: aiomqtt reports its own timeout as
# a bare MqttError distinguishable only by message text, while a local
# deadline maps the case structurally to the retryable AmpioTimeoutError.
_PUBLISH_TIMEOUT = 5.0
# MQTT 5 reason codes for a credential rejection: 134 "bad user name or
# password", 135 "not authorized". paho's VERSION2 callbacks (aiomqtt >= 2.2,
# hence the pyproject floor) normalize CONNACK rejections to these codes
# whatever protocol version is on the wire, so they are the only auth shapes.
# A tuple, not a set: paho's ReasonCode compares equal to its integer value
# but is unhashable.
_AUTH_REASON_CODES = (134, 135)
_AUTH_REASONS = {134: "bad user name or password", 135: "not authorized"}

# (topic, payload, retained): the broker sets the retain flag on a message
# it replays from its retained store at subscribe time and clears it on a
# live push, whatever the publisher set, so the flag tells the two apart.
MessageHandler = Callable[[str, str, bool], None]
AvailabilityHandler = Callable[[bool], None]
ConnectedHandler = Callable[[], Awaitable[None]]
AuthFailureHandler = Callable[[str], None]
FatalHandler = Callable[[str], None]
# The transport seam: a zero-argument callable returning the session object
# for one connect attempt. The default builds the real aiomqtt.Client; tests
# inject a fake instance and skip both patching and class-level state.
MqttClientFactory = Callable[[], aiomqtt.Client]


class Connection:
    """Maintains one MQTT session to the broker, reconnecting as needed."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str | None,
        *,
        reconnect_interval: float,
        topics: Sequence[tuple[str, int]],
        stats: ConnectionStats,
        on_message: MessageHandler,
        on_availability: AvailabilityHandler,
        on_connected: ConnectedHandler,
        on_auth_failure: AuthFailureHandler,
        on_fatal: FatalHandler,
        client_factory: MqttClientFactory | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._reconnect_interval = reconnect_interval
        self._topics = tuple(topics)
        self._stats = stats
        self._on_message = on_message
        self._on_availability = on_availability
        self._on_connected = on_connected
        self._on_auth_failure = on_auth_failure
        self._on_fatal = on_fatal

        # Reusing one client id across reconnects keeps the broker from seeing
        # parallel "ghost" sessions while the previous one expires.
        self._client_id = f"ampio_mqtt_{uuid.uuid4().hex}"
        self._client_factory = client_factory or self._default_client
        self._client: aiomqtt.Client | None = None
        self._runner: asyncio.Task[None] | None = None
        # Serializes open()/close(). close() cannot wait its turn behind
        # a full connect timeout, so it trips the abort event first and
        # the in-flight open() bails out promptly.
        self._lifecycle = asyncio.Lock()
        self._abort_open = asyncio.Event()
        self._connected = asyncio.Event()
        self._auth_failed = asyncio.Event()
        self._auth_error_message: str | None = None
        self._died = asyncio.Event()
        self._fatal_message: str | None = None
        self._available = False
        self._stop = False
        # Set by _shutdown() before it cancels the runner, so the teardown's
        # availability drop is recognizably consumer-initiated however the
        # cancellation surfaces through aiomqtt's cleanup. open() clears it
        # once that runner has finished.
        self._closing = False

    @property
    def available(self) -> bool:
        return self._available

    @property
    def auth_failure(self) -> str | None:
        """The broker's rejection reason once the loop has stopped for auth."""
        if not self._auth_failed.is_set():
            return None
        return self._auth_error_message or _AUTH_REJECTED

    def terminal_error(self) -> AmpioError | None:
        """The error a loop that stopped for good leaves, or None.

        A credential rejection reads as ``AmpioAuthError`` and a crash as
        ``AmpioConnectionError``. ``open()`` clears it for the next run, and
        ``close()`` sets neither.
        """
        if self._auth_failed.is_set():
            return AmpioAuthError(self._auth_error_message or _AUTH_REJECTED)
        if self._died.is_set():
            return AmpioConnectionError(self._fatal_message or "Connection loop died")
        return None

    async def wait_terminal(self) -> None:
        """Return once the loop stops for good on a rejection or a crash."""
        waiters = [
            asyncio.create_task(self._auth_failed.wait()),
            asyncio.create_task(self._died.wait()),
        ]
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waiters:
                task.cancel()

    async def open(self, timeout: float) -> None:
        """Start the loop and wait for the first connection.

        Raises ``AmpioAuthError`` if the broker rejects the credentials,
        ``AmpioConnectionError`` if nothing comes up within ``timeout``,
        ``close()`` is called while this connect is in flight, or the loop
        crashes before it connects. Concurrent ``open()`` calls run one
        after another, each closing whatever loop the previous one left.
        """
        async with self._lifecycle:
            # Swapped in before the first await so any close() arriving
            # while this open holds the lock lands its abort on THIS event.
            abort = self._abort_open = asyncio.Event()
            await self._shutdown()
            # The run counters restart with the run: a deliberate disconnect()/
            # connect() must not read as a reconnect in a diagnostics blob.
            self._stats.started_at = None
            self._stats.reconnect_count = 0
            self._stop = False
            self._closing = False
            self._connected.clear()
            self._auth_failed.clear()
            self._auth_error_message = None
            self._died.clear()
            self._fatal_message = None
            self._runner = asyncio.create_task(self._run())

            waiters = [
                asyncio.create_task(self._connected.wait()),
                asyncio.create_task(self._auth_failed.wait()),
                asyncio.create_task(self._died.wait()),
                asyncio.create_task(abort.wait()),
            ]
            try:
                await asyncio.wait(
                    waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                )
            except asyncio.CancelledError:
                await self._shutdown()
                raise
            finally:
                for task in waiters:
                    if not task.done():
                        task.cancel()
            # Connected wins even when a terminal signal raced in behind it:
            # the session did come up, so the crash/rejection is post-open
            # news and reaches the consumer through the event stream instead.
            if self._connected.is_set():
                return
            await self._shutdown()
            if (error := self.terminal_error()) is not None:
                raise error
            if abort.is_set():
                raise AmpioConnectionError("Client stopped while connecting")
            raise AmpioConnectionError("Timed out connecting to Ampio")

    async def close(self) -> None:
        """Stop the loop without raising whatever ended it.

        A deliberate stop is not an availability event: the consumer asked
        for it, so the availability listeners are not invoked, unlike every
        other way the connection goes down. ``available`` still reads False
        afterwards. An ``open()`` in flight is woken first and raises to
        its caller rather than waiting out its connect timeout.
        """
        self._abort_open.set()
        async with self._lifecycle:
            await self._shutdown()

    async def _shutdown(self) -> None:
        """Reap the runner; the lock-holding half of ``close()``.

        If a cancel lands here while the runner closes its session, the next
        call waits for the same runner. It does not cancel the runner again,
        because that would cut the close short.
        """
        already_closing, self._closing = self._closing, True
        self._stop = True
        runner = self._runner
        if runner is None:
            return
        if not already_closing:
            runner.cancel()
        # `asyncio.wait` leaves the runner's own cancellation on the finished
        # task instead of raising it here. `await runner` cannot tell that
        # apart from a second cancel landing on this task, and swallowing that
        # second cancel would let this return as if the reap had finished on
        # its own terms.
        await asyncio.wait([runner])
        self._runner = None

    async def publish(self, topic: str, payload: bytes) -> None:
        """Publish at QoS 1, returning once the broker acknowledges it.

        Raises ``AmpioConnectionError`` when no session is up or the
        transport fails mid-publish (the aiomqtt error chained as
        ``__cause__``), and ``AmpioTimeoutError`` when the broker accepts
        the session but the PUBACK does not arrive in time - the retryable
        shape. A consumer never sees an aiomqtt exception type.
        """
        if self._client is None:
            raise AmpioConnectionError("Not connected")
        try:
            async with asyncio.timeout(_PUBLISH_TIMEOUT):
                await self._client.publish(topic, payload, qos=_PUBLISH_QOS)
        except TimeoutError as err:
            raise AmpioTimeoutError(
                f"Broker did not acknowledge publish to {topic} "
                f"within {_PUBLISH_TIMEOUT}s"
            ) from err
        except aiomqtt.MqttError as err:
            raise AmpioConnectionError(str(err)) from err

    async def _run(self) -> None:
        """Drive the session loop, reporting a crash instead of dying silently.

        Anything the loop does not recognize as a transport or credential
        failure is a bug: nothing will retry, so it is terminal. After a
        successful ``open()`` the crash is reported through ``on_fatal``,
        behind the availability drop; during ``open()`` it makes
        ``open()`` raise instead.
        """
        try:
            await self._loop()
        except Exception as err:
            _LOGGER.exception("Ampio connection loop died")
            self._stats.last_error = str(err)
            self._fatal_message = f"Connection loop died: {err}"
            self._died.set()
            if self._connected.is_set():
                self._on_fatal(self._fatal_message)

    def _default_client(self) -> aiomqtt.Client:
        return _mqtt_client(
            self._host, self._port, self._username, self._password, self._client_id
        )

    async def _loop(self) -> None:
        attempt = 0
        while not self._stop:
            try:
                async with self._client_factory() as client:
                    self._client = client
                    # One SUBSCRIBE packet for the whole set, with the
                    # SUBACK verdicts read: an undiagnosed rejected filter
                    # reads as a mysteriously silent connection. The cast
                    # narrows away the plain-int arm of aiomqtt's
                    # annotation - the pre-VERSION2 callback shape the
                    # aiomqtt floor exists to rule out (pyproject).
                    codes = cast(
                        "list[ReasonCode]",
                        await client.subscribe(list(self._topics)),
                    )
                    rejected = [
                        (topic, code.value)
                        for (topic, _), code in zip(self._topics, codes, strict=True)
                        if code.is_failure
                    ]
                    # The stats key masks the account, because a consumer
                    # publishes the snapshot. The warning below keeps the
                    # real topic, which the operator matches against the
                    # broker's ACL.
                    self._stats.subscribe_failures = {
                        account_free_topic(topic): code for topic, code in rejected
                    }
                    # The subscribe set is tier-shaped, so every filter must
                    # be granted; a rejection means a broken broker or ACL.
                    for topic, code in rejected:
                        _LOGGER.warning(
                            "Ampio broker rejected subscription to %s "
                            "(reason code %d); no messages will arrive on it",
                            topic,
                            code,
                        )
                    if self._stats.started_at is None:
                        self._stats.started_at = time.time()
                    else:
                        self._stats.reconnect_count += 1
                    self._set_available(True)
                    self._connected.set()
                    attempt = 0
                    await self._on_connected()
                    async for message in client.messages:
                        self._on_message(
                            str(message.topic),
                            message.payload.decode("utf-8", "replace"),
                            message.retain,
                        )
            except (aiomqtt.MqttError, AmpioConnectionError) as err:
                # AmpioConnectionError is publish()'s wrapped form: a failure
                # inside the on-connected refresh arrives here as one and
                # recycles the session like any transport drop.
                # _is_auth_error walks the cause chain, so a wrapped auth
                # rejection still classifies.
                self._stats.last_error = str(err)
                reason_code = _auth_reason_code(err)
                if reason_code is not None:
                    # Reconnecting will not help; surface it and stop. The
                    # message names the reason code alone, because the text
                    # of the MQTT stack can carry any value.
                    reason = _AUTH_REASONS[reason_code]
                    self._auth_error_message = (
                        f"{_AUTH_REJECTED}: {reason} (reason code {reason_code})"
                    )
                    self._auth_failed.set()
                    self._stop = True
                else:
                    _LOGGER.debug("Ampio MQTT connection error: %s", err)
            finally:
                self._client = None
                self._set_available(False, notify=not self._closing)
            if self._auth_failed.is_set() and self._connected.is_set():
                # A rejection after a successful open() stops the loop for
                # good with no exception to reach a caller, so this
                # callback is the push signal. Fired after the availability
                # drop; a rejection on the initial connect is raised from
                # open() instead.
                self._on_auth_failure(self._auth_error_message or _AUTH_REJECTED)
            if not self._stop:
                await asyncio.sleep(self._backoff_seconds(attempt))
                attempt += 1

    def _backoff_seconds(self, attempt: int) -> float:
        """Capped exponential backoff with jitter, in seconds.

        Caps so a long outage with many concurrent installs does not
        thunder-herd the broker on recovery. The exponent is clamped because
        attempts are unbounded: a broker down overnight would otherwise
        overflow the float and kill the retry loop.
        """
        base = self._reconnect_interval
        capped = min(_RECONNECT_BACKOFF_MAX, base * (2.0 ** min(attempt, 16)))
        return float(capped + random.uniform(0.0, base))

    def _set_available(self, available: bool, *, notify: bool = True) -> None:
        if available == self._available:
            return
        self._available = available
        if notify:
            self._on_availability(available)


async def probe(
    host: str,
    port: int,
    username: str,
    password: str | None,
    *,
    request_topic: str,
    request_payload: str,
    reply_topic: str,
    timeout: float,
    client_factory: MqttClientFactory | None = None,
) -> str | None:
    """Connect once, ask for one reply, and return its payload.

    Used by the config-flow helper: it answers "do these credentials work, and
    what does the server say it is" without starting the reconnect loop.
    Returns None when the connection is fine but nothing answers in time.
    """
    factory = client_factory or (
        lambda: _mqtt_client(
            host, port, username, password, f"ampio_mqtt_test_{uuid.uuid4().hex}"
        )
    )
    try:
        async with factory() as client:
            await client.subscribe(reply_topic, qos=SUBSCRIBE_QOS)
            await client.publish(
                request_topic, request_payload.encode(), qos=_PUBLISH_QOS
            )
            with suppress(TimeoutError):
                async with asyncio.timeout(timeout):
                    async for message in client.messages:
                        if str(message.topic) == reply_topic:
                            return message.payload.decode("utf-8", "replace")
    except aiomqtt.MqttError as err:
        if _is_auth_error(err):
            raise AmpioAuthError(str(err)) from err
        raise AmpioConnectionError(str(err)) from err
    return None


def _mqtt_client(
    host: str, port: int, username: str, password: str | None, identifier: str
) -> aiomqtt.Client:
    """One session object, however the library connects (loop or probe)."""
    client = aiomqtt.Client(
        hostname=host,
        port=port,
        username=username,
        password=password,
        identifier=identifier,
        timeout=10,
    )
    # aiomqtt warns once per publish above this many in-flight QoS 1 calls
    # (default 10). Every publish on the session loop carries its own PUBACK
    # deadline in `publish()`, so a pile-up surfaces as AmpioTimeoutError and
    # the count itself warns about nothing. A multi-entity Home Assistant
    # service call fires one publish per entity at once and would otherwise
    # log a burst of warnings for a burst that completes.
    client.pending_calls_threshold = sys.maxsize
    return client


def _auth_reason_code(err: BaseException) -> int | None:
    """The credential-rejection reason code of an MQTT failure, or None.

    Reads the structured reason code off ``MqttCodeError``; the cause
    chain is walked because a drop during message iteration arrives as a
    bare ``MqttError`` with the coded disconnect chained as its
    ``__cause__``. paho's own ``MQTTErrorCode`` ints stay below 20, so
    they never collide with 134/135.
    """
    current: BaseException | None = err
    while current is not None:
        if isinstance(current, aiomqtt.MqttCodeError):
            for code in _AUTH_REASON_CODES:
                if current.rc == code:
                    return code
        current = current.__cause__
    return None


def _is_auth_error(err: BaseException) -> bool:
    """Whether an MQTT failure is a credential rejection rather than transport."""
    return _auth_reason_code(err) is not None
