"""Tests for the ampio-mqtt command line."""

from __future__ import annotations

import argparse
import io
from importlib.metadata import entry_points

import pytest

from ampio_mqtt import __version__
from ampio_mqtt.cli import build_parser, main
from ampio_mqtt.cli._common import Connection, UsageError, connection

_ENV = {
    "AMPIO_HOST": "env-host",
    "AMPIO_PORT": "1884",
    "AMPIO_USERNAME": "env-user",
    "AMPIO_PASSWORD": "env-pass",  # betterleaks:allow
}


def _probe_args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(["probe", *argv])


# --- the root command ------------------------------------------------------


def test_the_wheel_declares_the_console_script() -> None:
    (script,) = entry_points(group="console_scripts", name="ampio-mqtt")
    assert script.value == "ampio_mqtt.cli:main"


def test_version_prints_the_library_version(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"ampio-mqtt {__version__}"


def test_a_command_is_required() -> None:
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


# --- connection settings ---------------------------------------------------


def test_connection_reads_the_environment() -> None:
    conn = connection(_probe_args(), io.StringIO(), _ENV)
    assert conn == Connection("env-host", 1884, "env-user", "env-pass")


def test_flags_win_over_the_environment() -> None:
    args = _probe_args(
        "--host", "flag-host", "--port", "1999", "--username", "flag-user"
    )
    assert connection(args, io.StringIO(), _ENV) == Connection(
        "flag-host", 1999, "flag-user", "env-pass"
    )


def test_the_port_defaults_to_1883() -> None:
    assert connection(_probe_args("--host", "h"), io.StringIO(), {}).port == 1883


def test_no_password_anywhere_reads_none() -> None:
    assert connection(_probe_args("--host", "h"), io.StringIO(), {}).password is None


def test_password_stdin_reads_the_first_line() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    conn = connection(args, io.StringIO("s3cret\nnext\n"), {"AMPIO_PASSWORD": "env"})
    assert conn.password == "s3cret"


def test_a_missing_host_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args(), io.StringIO(), {})


def test_a_non_numeric_port_in_the_environment_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(_probe_args("--host", "h"), io.StringIO(), {"AMPIO_PORT": "x"})


def test_password_stdin_without_a_line_is_a_usage_error() -> None:
    args = _probe_args("--host", "h", "--password-stdin")
    with pytest.raises(UsageError, match="password"):
        connection(args, io.StringIO(""), {})


def test_an_empty_host_flag_wins_over_the_environment() -> None:
    with pytest.raises(UsageError, match="--host"):
        connection(_probe_args("--host", ""), io.StringIO(), _ENV)


def test_an_empty_username_flag_wins_over_the_environment() -> None:
    args = _probe_args("--username", "")
    assert connection(args, io.StringIO(), _ENV).username == ""


def test_a_port_flag_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="--port"):
        connection(_probe_args("--host", "h", "--port", "0"), io.StringIO(), {})


def test_an_environment_port_outside_the_range_is_a_usage_error() -> None:
    with pytest.raises(UsageError, match="AMPIO_PORT"):
        connection(_probe_args("--host", "h"), io.StringIO(), {"AMPIO_PORT": "70000"})
