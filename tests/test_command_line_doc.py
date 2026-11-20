"""docs/command-line.md and the command-line parser pin each other."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from ampio_mqtt.cli import build_parser
from ampio_mqtt.cli._common import DEFAULT_PORT, ENVIRONMENT, EXIT_CODES

_PAGE = Path(__file__).resolve().parents[1] / "docs" / "command-line.md"
_PROBE = "## `ampio-mqtt probe`"
_NAME = re.compile(r"`([^`]+)`")


def _section(text: str, heading: str) -> str:
    start = text.index(f"\n{heading}\n")
    end = text.find("\n## ", start + len(heading) + 2)
    return text[start : end if end != -1 else len(text)]


def _rows(text: str, heading: str) -> dict[tuple[str, ...], str]:
    """The section's table: the names in the first cell mapped to the second.

    A row whose names repeat an earlier row fails.
    """
    rows: dict[tuple[str, ...], str] = {}
    for line in _section(text, heading).splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or not cells[0].startswith("`"):
            continue
        names = tuple(_NAME.findall(cells[0]))
        assert names not in rows, f"{heading}: {names} is listed twice"
        rows[names] = cells[1]
    return rows


def _page_rows(heading: str) -> dict[tuple[str, ...], str]:
    return _rows(_PAGE.read_text(), heading)


def _flags(parser: argparse.ArgumentParser) -> dict[tuple[str, ...], argparse.Action]:
    """Every option by all of its names. The page states the help flags once."""
    return {
        tuple(action.option_strings): action
        for action in parser._actions
        if action.option_strings and not isinstance(action, argparse._HelpAction)
    }


def _commands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    (sub,) = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    return dict(sub.choices)


def _expected_default(action: argparse.Action) -> str:
    if isinstance(action, argparse._VersionAction):
        return "off"
    if isinstance(action, argparse._StoreTrueAction):
        return "on" if action.default else "off"
    if action.default is None:
        return "none"
    if action.default == "":
        return "empty"
    if isinstance(action.default, float):
        return f"`{action.default:g}`"
    return f"`{action.default}`"


def _check(heading: str, parser: argparse.ArgumentParser) -> None:
    documented = _page_rows(heading)
    flags = _flags(parser)
    assert set(documented) == set(flags), heading
    for names, action in flags.items():
        cell = documented[names]
        env = next((ENVIRONMENT[n] for n in names if n in ENVIRONMENT), None)
        if env is not None:
            assert action.default is None, names
            assert f"`{env}`" in cell, names
        else:
            assert cell == _expected_default(action), names


def test_the_root_table_pins_the_root_flags() -> None:
    _check("## `ampio-mqtt`", build_parser())


def test_each_command_table_pins_its_flags() -> None:
    for name, command in _commands(build_parser()).items():
        _check(f"## `ampio-mqtt {name}`", command)


def test_every_command_has_one_section() -> None:
    headings = re.findall(
        r"^## `ampio-mqtt ([a-z-]+)`$", _PAGE.read_text(), re.MULTILINE
    )
    assert sorted(headings) == sorted(_commands(build_parser()))


def test_the_port_cell_names_the_default_port() -> None:
    assert f"`{DEFAULT_PORT}`" in _page_rows(_PROBE)[("--port",)]


def test_the_page_states_the_help_flags() -> None:
    assert "`-h` and `--help`" in _PAGE.read_text()


def test_the_exit_code_table_pins_the_exit_codes() -> None:
    codes = sorted(int(names[0]) for names in _page_rows("## Exit codes"))
    assert codes == sorted(EXIT_CODES)


@pytest.mark.parametrize(
    ("dest", "value"), [("topic", "x"), ("password_stdin", True), ("port", 9999)]
)
def test_the_check_fails_on_a_changed_default(dest: str, value: object) -> None:
    probe = _commands(build_parser())["probe"]
    probe.set_defaults(**{dest: value})
    with pytest.raises(AssertionError):
        _check(_PROBE, probe)


def test_the_check_fails_on_an_added_flag() -> None:
    probe = _commands(build_parser())["probe"]
    probe.add_argument("--extra")
    with pytest.raises(AssertionError):
        _check(_PROBE, probe)


def test_a_repeated_row_fails() -> None:
    text = "\n## X\n\n| Flag | Default |\n| `--a` | `1` |\n| `--a` | `1` |\n"
    with pytest.raises(AssertionError, match="twice"):
        _rows(text, "## X")
