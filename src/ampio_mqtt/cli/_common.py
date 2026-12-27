"""What every ampio-mqtt command shares: connection settings and exit codes."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TextIO

from ampio_mqtt import AmpioAdminClient

HOST_ENV = "AMPIO_HOST"
PORT_ENV = "AMPIO_PORT"
USERNAME_ENV = "AMPIO_USERNAME"
PASSWORD_ENV = "AMPIO_PASSWORD"
DEFAULT_PORT = 1883
CACHE_ENV = "XDG_CACHE_HOME"

# The flag each environment variable stands in for. The Credentials table in
# docs/command-line.md lists the same pairs, and a test pins the two to each
# other.
ENVIRONMENT: Mapping[str, str] = {
    "--host": HOST_ENV,
    "--port": PORT_ENV,
    "--username": USERNAME_ENV,
}

# The flags whose default is computed from an environment variable. The doc
# page names the variable in the flag's default cell.
COMPUTED_DEFAULTS: Mapping[str, str] = {"--cache-dir": CACHE_ENV}

EXIT_OK = 0
# The broker refused or dropped the connection, or another error stopped the
# command.
EXIT_CONNECTION = 1
# A flag, a setting or a topic is missing or wrong, or an output file cannot be
# opened. argparse exits with this code on a usage error, and so does UsageError.
EXIT_USAGE = 2
# The bundle changed shape, so the catalogue cannot be read.
EXIT_CATALOGUE = 3
# An input file cannot be used.
EXIT_INPUT = 4
# A change that must not be written, so nothing was written, or a module that
# cannot be restarted, so no restart message went out.
EXIT_REFUSED = 5
# A write did not complete, and a module may have changed, or a restart message
# can have been sent and there is no proof of the restart.
EXIT_INCOMPLETE = 6
# Ctrl-C or another interrupt stopped the command.
EXIT_INTERRUPTED = 130
EXIT_CODES = (
    EXIT_OK,
    EXIT_CONNECTION,
    EXIT_USAGE,
    EXIT_CATALOGUE,
    EXIT_INPUT,
    EXIT_REFUSED,
    EXIT_INCOMPLETE,
    EXIT_INTERRUPTED,
)


def silence_stdout() -> None:
    """Point stdout at the null device after its reader closed it.

    The flush at exit then raises nothing, and no "Exception ignored" line
    reaches stderr.
    """
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, sys.stdout.fileno())
    finally:
        os.close(devnull)


class UsageError(Exception):
    """A setting the command needs is missing or malformed."""


@dataclass(frozen=True, slots=True)
class Connection:
    """The broker settings one command run connects with."""

    host: str
    port: int
    username: str | None
    password: str | None


def add_connection_arguments(
    parser: argparse.ArgumentParser, *, username: bool
) -> None:
    """The broker flags, with `--username` only when `username` is True."""
    parser.add_argument("--host", help=f"Broker host (default: ${HOST_ENV})")
    parser.add_argument(
        "--port",
        type=int,
        help=f"Broker port (default: ${PORT_ENV}, else {DEFAULT_PORT})",
    )
    if username:
        parser.add_argument(
            "--username", help=f"Account name (default: ${USERNAME_ENV})"
        )
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help=f"Read the password from the first line of stdin instead of "
        f"${PASSWORD_ENV}",
    )


def connection(
    args: argparse.Namespace,
    stdin: TextIO,
    environ: Mapping[str, str],
    *,
    username: bool,
) -> Connection:
    """The settings from the flags, else the environment, else the defaults.

    The account name is read only when `username` is True.

    A flag given with an empty value still wins over its variable.
    """
    host = args.host if args.host is not None else environ.get(HOST_ENV)
    if not host:
        raise UsageError(f"missing --host (or {HOST_ENV})")
    if args.port is not None:
        port = _checked_port(args.port, "--port")
    else:
        port = _env_port(environ)
    if args.password_stdin:
        password: str | None = stdin.readline().rstrip("\r\n")
        if not password:
            raise UsageError("--password-stdin read no password from stdin")
    else:
        password = environ.get(PASSWORD_ENV)
    account: str | None = None
    if username:
        account = (
            args.username if args.username is not None else environ.get(USERNAME_ENV)
        )
    return Connection(host=host, port=port, username=account, password=password)


def admin_client(conn: Connection) -> AmpioAdminClient:
    """The administrator client for the broker of ``conn``."""
    return AmpioAdminClient(conn.host, conn.password, port=conn.port)


def _env_port(environ: Mapping[str, str]) -> int:
    raw = environ.get(PORT_ENV)
    if raw is None:
        return DEFAULT_PORT
    try:
        value = int(raw)
    except ValueError:
        raise UsageError(f"{PORT_ENV} is not a port number: {raw!r}") from None
    return _checked_port(value, PORT_ENV)


def _checked_port(port: int, source: str) -> int:
    """The port, or a UsageError when it is outside 1 to 65535."""
    if not 1 <= port <= 65535:
        raise UsageError(f"{source} must be between 1 and 65535, got {port}")
    return port
