"""The ampio-mqtt command line.

docs/command-line.md lists every command, flag, default and exit code. That
surface changes only by addition.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence

from ampio_mqtt import __version__
from ampio_mqtt.cli import _logic, _module, _probe
from ampio_mqtt.cli._common import EXIT_INTERRUPTED, UsageError


def build_parser() -> argparse.ArgumentParser:
    """The root parser with every command attached."""
    parser = argparse.ArgumentParser(
        prog="ampio-mqtt",
        description="Command-line tools for the Ampio M-SERV broker.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _probe.add_parser(commands)
    _logic.add_parser(commands)
    _module.add_parser(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code."""
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], int] = args.handler
    try:
        return handler(args)
    except UsageError as err:
        command: argparse.ArgumentParser = args.command_parser
        command.error(str(err))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
