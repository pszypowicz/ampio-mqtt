"""ampio-mqtt probe: subscribe to a filter, publish requests, print each message."""

from __future__ import annotations

import argparse

from ampio_mqtt.cli._common import add_connection_arguments


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the probe command."""
    parser = commands.add_parser(
        "probe",
        help="Subscribe to a topic filter, publish requests, print every message",
    )
    add_connection_arguments(parser)
    parser.set_defaults(handler=_not_ready, command_parser=parser)


def _not_ready(args: argparse.Namespace) -> int:
    raise NotImplementedError
