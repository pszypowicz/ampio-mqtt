"""ampio-mqtt probe: subscribe to a filter, publish requests, print each message.

Every printed message line carries the seconds elapsed since the subscription,
so a slow or missing reply is visible. An `R` marks a message the broker
replayed from its retained store rather than a live push.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
import time
import uuid
from collections.abc import Callable

import aiomqtt

from ampio_mqtt.cli._common import (
    EXIT_CONNECTION,
    EXIT_OK,
    Connection,
    UsageError,
    add_connection_arguments,
    connection,
    silence_stdout,
)

_EXAMPLES = """\
examples:
  ampio-mqtt probe --topic 'ampio/fromDB/admin/config/#' \\
      --request ampio/control/admin/config --request-payload devices
  ampio-mqtt probe --topic device_api/from/list \\
      --request device_api/to/list --request-payload 0 --duration 15
  ampio-mqtt probe --topic 'ampio/from/+/state/f/+' --qos 0 --duration 5
"""


class _StdoutClosed(Exception):
    """The reader of stdout closed it."""


def _say(text: str) -> None:
    """Print one line and flush it, so a closed reader shows at once.

    Raises :class:`_StdoutClosed` after stdout points at the null device.
    """
    try:
        print(text, flush=True)
    except BrokenPipeError:
        silence_stdout()
        raise _StdoutClosed from None


def _count(text: str) -> int:
    """A whole number of 0 or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {value}")
    return value


def _positive_seconds(text: str) -> float:
    """A number of seconds above 0. ``inf`` is accepted."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not value > 0:
        raise argparse.ArgumentTypeError(f"must be more than 0, got {text}")
    return value


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the probe command."""
    parser = commands.add_parser(
        "probe",
        help="Subscribe to a topic filter, publish requests, print every message",
        description="Subscribe to a topic filter, publish each request after "
        "the subscription, and print every message that arrives.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    add_connection_arguments(parser, username=True)
    parser.add_argument("--topic", default="#", help="Topic filter (default '#')")
    parser.add_argument(
        "--qos",
        type=int,
        choices=(0, 1, 2),
        default=1,
        help="Subscription QoS (default 1). The broker caps a QoS 1 retained "
        "replay at its queue limit. QoS 0 receives it whole",
    )
    parser.add_argument(
        "--request",
        action="append",
        metavar="TOPIC",
        help="Topic to publish to after subscribing. Repeat it for a sweep",
    )
    parser.add_argument(
        "--request-payload",
        default="",
        help="Payload for every --request (default empty)",
    )
    parser.add_argument(
        "--duration",
        type=_positive_seconds,
        default=15.0,
        help="Seconds to listen after subscribing (default 15)",
    )
    parser.add_argument(
        "--max",
        type=_count,
        default=0,
        help="Stop after this many messages. 0 means no limit (default)",
    )
    parser.add_argument(
        "--outfile",
        help="Append flag, topic and payload lines, tab-separated, to this file",
    )
    parser.add_argument(
        "--max-payload",
        type=_count,
        default=200,
        help="Print at most this many payload characters per line. 0 prints "
        "the whole payload (default 200)",
    )
    parser.set_defaults(handler=main, command_parser=parser)


def main(args: argparse.Namespace) -> int:
    """Resolve the connection and run the probe."""
    return asyncio.run(
        run(args, connection(args, sys.stdin, os.environ, username=True))
    )


# A payload decoded with surrogateescape carries each byte that is not UTF-8
# as U+DC80..U+DCFF. The table escapes those bytes, the backslash, and every
# control character: U+0000..U+001F, U+007F..U+009F, U+2028 and U+2029. A
# control character shows as the \xNN form of each of its UTF-8 bytes, except
# line feed, carriage return and tab, which have short escapes.
_PAYLOAD_ESCAPES = {
    **{
        code: "".join(f"\\x{byte:02x}" for byte in chr(code).encode())
        for code in (*range(0x20), *range(0x7F, 0xA0), 0x2028, 0x2029)
    },
    ord("\\"): "\\\\",
    ord("\n"): "\\n",
    ord("\r"): "\\r",
    ord("\t"): "\\t",
    **{0xDC00 + byte: f"\\x{byte:02x}" for byte in range(0x80, 0x100)},
}


def _payload_text(payload: bytes) -> str:
    """The payload as one line of text that maps back to its bytes."""
    return payload.decode("utf-8", "surrogateescape").translate(_PAYLOAD_ESCAPES)


def _check_topics(args: argparse.Namespace) -> None:
    """Refuse a filter or a request topic the MQTT client would reject."""
    try:
        aiomqtt.Wildcard(args.topic)
    except ValueError:
        raise UsageError(
            f"--topic is not a valid topic filter: {args.topic!r}"
        ) from None
    for request in args.request or ():
        try:
            aiomqtt.Topic(request)
        except ValueError:
            raise UsageError(f"--request is not a valid topic: {request!r}") from None


def client_id() -> str:
    """A client id unique per run, so two captures at once do not kick each other."""
    return f"ampio_mqtt_probe_{uuid.uuid4().hex[:8]}"


def _line_sink(stack: contextlib.ExitStack, path: str | None) -> Callable[[str], None]:
    """A line writer for ``path``, or one that discards when ``path`` is None.

    The file opens before the connection, so a path that cannot be written
    fails the run before any request goes out. Flushes per line so a capture
    in progress can be read from another shell, and so an interrupted run
    keeps everything it saw.
    """
    if path is None:
        return lambda _line: None
    try:
        # The ExitStack closes the file when the run ends.
        fh = stack.enter_context(open(path, "a", encoding="utf-8"))  # noqa: SIM115
    except OSError as err:
        raise UsageError(f"cannot open --outfile {path!r}: {err.strerror}") from None

    def write(line: str) -> None:
        fh.write(line)
        fh.flush()

    return write


async def run(
    args: argparse.Namespace,
    conn: Connection,
    client_factory: Callable[[], aiomqtt.Client] | None = None,
) -> int:
    """Drive one probe. ``client_factory`` is the test seam for the session."""
    _check_topics(args)
    factory = client_factory or (
        lambda: aiomqtt.Client(
            hostname=conn.host,
            port=conn.port,
            username=conn.username,
            password=conn.password,
            identifier=client_id(),
            timeout=10,
        )
    )
    count = 0
    retained = 0
    try:
        with contextlib.ExitStack() as stack:
            capture = _line_sink(stack, args.outfile)
            async with factory() as client:
                await client.subscribe(args.topic, qos=args.qos)
                _say(
                    f"Subscribed to {args.topic!r} at QoS {args.qos}. "
                    f"Listening {args.duration}s ..."
                )
                started = time.monotonic()
                for request in args.request or ():
                    await client.publish(request, args.request_payload.encode(), qos=1)
                    _say(f"Published {args.request_payload!r} to {request!r}")

                async def reader() -> None:
                    nonlocal count, retained
                    async for message in client.messages:
                        count += 1
                        retained += message.retain
                        flag = "R" if message.retain else " "
                        payload = _payload_text(message.payload)
                        topic = str(message.topic)
                        elapsed = time.monotonic() - started
                        shown = (
                            payload[: args.max_payload] if args.max_payload else payload
                        )
                        capture(f"{flag}\t{topic}\t{payload}\n")
                        _say(f"  +{elapsed:7.3f}s {flag} {topic}  =  {shown}")
                        if args.max > 0 and count >= args.max:
                            return

                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(reader(), args.duration)
        _say(f"\nTotal messages received: {count} ({retained} retained)")
    except _StdoutClosed:
        return EXIT_OK
    except aiomqtt.MqttError as err:
        print(f"MQTT error: {err}", file=sys.stderr)
        return EXIT_CONNECTION
    return EXIT_OK
