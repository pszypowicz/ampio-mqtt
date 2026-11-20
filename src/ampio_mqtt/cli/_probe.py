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
)

_EXAMPLES = """\
examples:
  ampio-mqtt probe --topic 'ampio/fromDB/admin/config/#' \\
      --request ampio/control/admin/config --request-payload devices
  ampio-mqtt probe --topic device_api/from/list \\
      --request device_api/to/list --request-payload 0 --duration 15
  ampio-mqtt probe --topic 'ampio/from/+/state/f/+' --qos 0 --duration 5
"""


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the probe command."""
    parser = commands.add_parser(
        "probe",
        help="Subscribe to a topic filter, publish requests, print every message",
        description="Subscribe to a topic filter, publish each request after "
        "the subscription, and print every message that arrives.",
        epilog=_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    add_connection_arguments(parser)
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
        type=float,
        default=15.0,
        help="Seconds to listen after subscribing (default 15)",
    )
    parser.add_argument(
        "--max",
        type=int,
        default=0,
        help="Stop after this many messages. 0 means no limit (default)",
    )
    parser.add_argument(
        "--outfile",
        help="Append flag, topic and payload lines, tab-separated, to this file",
    )
    parser.add_argument(
        "--max-payload",
        type=int,
        default=200,
        help="Print at most this many payload characters per line. 0 prints "
        "the whole payload (default 200)",
    )
    parser.set_defaults(handler=main, command_parser=parser)


def main(args: argparse.Namespace) -> int:
    """Resolve the connection and run the probe."""
    return asyncio.run(run(args, connection(args, sys.stdin, os.environ)))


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
    with contextlib.ExitStack() as stack:
        capture = _line_sink(stack, args.outfile)
        try:
            async with factory() as client:
                await client.subscribe(args.topic, qos=args.qos)
                print(
                    f"Subscribed to {args.topic!r} at QoS {args.qos}. "
                    f"Listening {args.duration}s ..."
                )
                started = time.monotonic()
                for request in args.request or ():
                    await client.publish(request, args.request_payload.encode(), qos=1)
                    print(f"Published {args.request_payload!r} to {request!r}")

                async def reader() -> None:
                    nonlocal count, retained
                    async for message in client.messages:
                        count += 1
                        retained += message.retain
                        flag = "R" if message.retain else " "
                        payload = message.payload.decode("utf-8", "replace")
                        topic = str(message.topic)
                        elapsed = time.monotonic() - started
                        shown = (
                            payload[: args.max_payload] if args.max_payload else payload
                        )
                        print(f"  +{elapsed:7.3f}s {flag} {topic}  =  {shown}")
                        capture(f"{flag}\t{topic}\t{payload}\n")
                        if args.max > 0 and count >= args.max:
                            return

                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(reader(), args.duration)
        except aiomqtt.MqttError as err:
            print(f"MQTT error: {err}", file=sys.stderr)
            return EXIT_CONNECTION
    print(f"\nTotal messages received: {count} ({retained} retained)")
    return EXIT_OK
