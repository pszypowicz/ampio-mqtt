"""docs/command-line.md and the command-line parser pin each other."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from ampio_mqtt.cli import build_parser
from ampio_mqtt.cli._common import (
    CACHE_ENV,
    COMPUTED_DEFAULTS,
    DEFAULT_PORT,
    ENVIRONMENT,
    EXIT_CODES,
    PASSWORD_ENV,
    add_connection_arguments,
)

_PAGE = Path(__file__).resolve().parents[1] / "docs" / "command-line.md"
_PROBE = "## `ampio-mqtt probe`"
_NAME = re.compile(r"`([^`]+)`")


def _section(text: str, heading: str) -> str:
    assert f"\n{heading}\n" in text, f"no section {heading}"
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


def _parsers(
    parser: argparse.ArgumentParser, path: tuple[str, ...] = ()
) -> dict[tuple[str, ...], argparse.ArgumentParser]:
    """Every parser in the tree by its command path. The root is ()."""
    found = {path: parser}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, child in action.choices.items():
                found.update(_parsers(child, (*path, name)))
    return found


def _heading(path: tuple[str, ...]) -> str:
    return "## `" + " ".join(("ampio-mqtt", *path)) + "`"


def _expected_default(action: argparse.Action) -> str:
    if action.required:
        return "required"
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


def _check_rows(
    heading: str,
    documented: dict[tuple[str, ...], str],
    parser: argparse.ArgumentParser,
) -> None:
    flags = _flags(parser)
    assert set(documented) == set(flags), heading
    for names, action in flags.items():
        cell = documented[names]
        env = next((ENVIRONMENT[n] for n in names if n in ENVIRONMENT), None)
        computed = next(
            (COMPUTED_DEFAULTS[n] for n in names if n in COMPUTED_DEFAULTS), None
        )
        if env is not None:
            assert action.default is None, names
            assert f"`{env}`" in cell, names
        elif computed is not None:
            assert action.default is None, names
            assert f"${computed}" in cell, names
        else:
            assert cell == _expected_default(action), names


def _check(heading: str, parser: argparse.ArgumentParser) -> None:
    _check_rows(heading, _page_rows(heading), parser)


def test_every_parser_table_pins_its_flags() -> None:
    for path, parser in _parsers(build_parser()).items():
        _check(_heading(path), parser)


Shape = tuple[str, str | None, object, tuple[object, ...] | None, bool]


def _shape(action: argparse.Action) -> Shape:
    """The parts of a flag that a caller depends on besides its name."""
    return (
        type(action).__name__,
        getattr(action.type, "__name__", None),
        action.nargs,
        None if action.choices is None else tuple(action.choices),
        action.required,
    )


def _shapes(
    parser: argparse.ArgumentParser,
) -> dict[tuple[tuple[str, ...], tuple[str, ...]], Shape]:
    return {
        (path, names): _shape(action)
        for path, found in _parsers(parser).items()
        for names, action in _flags(found).items()
    }


_STORE = "_StoreAction"
_GOLDEN: dict[tuple[tuple[str, ...], tuple[str, ...]], Shape] = {
    ((), ("--version",)): ("_VersionAction", None, 0, None, False),
    (("probe",), ("--host",)): (_STORE, None, None, None, False),
    (("probe",), ("--port",)): (_STORE, "int", None, None, False),
    (("probe",), ("--username",)): (_STORE, None, None, None, False),
    (("probe",), ("--password-stdin",)): ("_StoreTrueAction", None, 0, None, False),
    (("probe",), ("--topic",)): (_STORE, None, None, None, False),
    (("probe",), ("--qos",)): (_STORE, "int", None, (0, 1, 2), False),
    (("probe",), ("--request",)): ("_AppendAction", None, None, None, False),
    (("probe",), ("--request-payload",)): (_STORE, None, None, None, False),
    (("probe",), ("--duration",)): (_STORE, "_positive_seconds", None, None, False),
    (("probe",), ("--max",)): (_STORE, "_count", None, None, False),
    (("probe",), ("--outfile",)): (_STORE, None, None, None, False),
    (("probe",), ("--max-payload",)): (_STORE, "_count", None, None, False),
    (("logic", "catalogue"), ("--host",)): (_STORE, None, None, None, False),
    (("logic", "catalogue"), ("--bundle",)): (_STORE, None, None, None, False),
    (("logic", "catalogue"), ("--refresh",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
    (("logic", "catalogue"), ("--out",)): (_STORE, None, None, None, False),
    (("logic", "catalogue"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "snapshot"), ("--host",)): (_STORE, None, None, None, False),
    (("logic", "snapshot"), ("--port",)): (_STORE, "int", None, None, False),
    (("logic", "snapshot"), ("--password-stdin",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
    (("logic", "snapshot"), ("--out",)): (_STORE, None, None, None, False),
    (("logic", "snapshot"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "decode"), ("--snapshot",)): (_STORE, None, None, None, True),
    (("logic", "decode"), ("--catalogue",)): (_STORE, None, None, None, False),
    (("logic", "decode"), ("--reveal",)): ("_StoreTrueAction", None, 0, None, False),
    (("logic", "decode"), ("--out",)): (_STORE, None, None, None, False),
    (("logic", "decode"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "check"), ("--graph",)): (_STORE, None, None, None, True),
    (("logic", "check"), ("--out",)): (_STORE, None, None, None, False),
    (("logic", "analyze"), ("--host",)): (_STORE, None, None, None, False),
    (("logic", "analyze"), ("--port",)): (_STORE, "int", None, None, False),
    (("logic", "analyze"), ("--password-stdin",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
    (("logic", "analyze"), ("--out-dir",)): (_STORE, None, None, None, True),
    (("logic", "analyze"), ("--reveal",)): ("_StoreTrueAction", None, 0, None, False),
    (("logic", "analyze"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "leaves"), ("--snapshot",)): (_STORE, None, None, None, True),
    (("logic", "leaves"), ("--catalogue",)): (_STORE, None, None, None, False),
    (("logic", "leaves"), ("--match",)): ("_AppendAction", None, None, None, False),
    (("logic", "leaves"), ("--module",)): (_STORE, None, None, None, False),
    (("logic", "leaves"), ("--role",)): (
        _STORE,
        None,
        None,
        ("trigger", "link", "target"),
        False,
    ),
    (("logic", "leaves"), ("--out",)): (_STORE, None, None, None, False),
    (("logic", "leaves"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "plan"), ("--snapshot",)): (_STORE, None, None, None, True),
    (("logic", "plan"), ("--change",)): (_STORE, None, None, None, True),
    (("logic", "plan"), ("--catalogue",)): (_STORE, None, None, None, False),
    (("logic", "plan"), ("--out",)): (_STORE, None, None, None, True),
    (("logic", "plan"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "apply"), ("--plan",)): (_STORE, None, None, None, True),
    (("logic", "apply"), ("--backup-dir",)): (_STORE, None, None, None, True),
    (("logic", "apply"), ("--confirm",)): (_STORE, None, None, None, False),
    (("logic", "apply"), ("--host",)): (_STORE, None, None, None, False),
    (("logic", "apply"), ("--port",)): (_STORE, "int", None, None, False),
    (("logic", "apply"), ("--password-stdin",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
    (("logic", "apply"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("logic", "restore"), ("--backup",)): (_STORE, None, None, None, True),
    (("logic", "restore"), ("--backup-dir",)): (_STORE, None, None, None, True),
    (("logic", "restore"), ("--confirm",)): (_STORE, None, None, None, False),
    (("logic", "restore"), ("--host",)): (_STORE, None, None, None, False),
    (("logic", "restore"), ("--port",)): (_STORE, "int", None, None, False),
    (("logic", "restore"), ("--password-stdin",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
    (("logic", "restore"), ("--cache-dir",)): (_STORE, None, None, None, False),
    (("module", "restart"), ("--module",)): (_STORE, "_mac", None, None, True),
    (("module", "restart"), ("--confirm",)): ("_StoreTrueAction", None, 0, None, False),
    (("module", "restart"), ("--host",)): (_STORE, None, None, None, False),
    (("module", "restart"), ("--port",)): (_STORE, "int", None, None, False),
    (("module", "restart"), ("--password-stdin",)): (
        "_StoreTrueAction",
        None,
        0,
        None,
        False,
    ),
}


def test_every_flag_keeps_its_shape() -> None:
    assert _shapes(build_parser()) == _GOLDEN


def test_the_shape_check_fails_on_a_changed_choice() -> None:
    probe = _parsers(build_parser())[("probe",)]
    qos = _flags(probe)[("--qos",)]
    qos.choices = (0, 1)
    assert _shape(qos) != _GOLDEN[(("probe",), ("--qos",))]


def test_every_parser_refuses_abbreviations() -> None:
    for parser in _parsers(build_parser()).values():
        assert parser.allow_abbrev is False


def test_the_credentials_table_pins_the_environment_variables() -> None:
    rows: dict[str, str] = {}
    for line in _section(_PAGE.read_text(), "## Credentials").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 3 or not cells[1].startswith("`"):
            continue
        flag = _NAME.findall(cells[1])[0]
        assert flag not in rows, f"{flag} is listed twice"
        rows[flag] = _NAME.findall(cells[2])[0]
    assert rows == {**ENVIRONMENT, "--password-stdin": PASSWORD_ENV}


def test_every_parser_has_one_section() -> None:
    headings = re.compile(r"^## `(ampio-mqtt(?: [a-z-]+)*)`$", re.MULTILINE).findall(
        _PAGE.read_text()
    )
    expected = [" ".join(("ampio-mqtt", *path)) for path in _parsers(build_parser())]
    assert sorted(headings) == sorted(expected)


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
    probe = _parsers(build_parser())[("probe",)]
    probe.set_defaults(**{dest: value})
    with pytest.raises(AssertionError):
        _check(_PROBE, probe)


def test_the_check_fails_on_an_added_flag() -> None:
    probe = _parsers(build_parser())[("probe",)]
    probe.add_argument("--extra")
    with pytest.raises(AssertionError):
        _check(_PROBE, probe)


def test_a_repeated_row_fails() -> None:
    text = "\n## X\n\n| Flag | Default |\n| `--a` | `1` |\n| `--a` | `1` |\n"
    with pytest.raises(AssertionError, match="twice"):
        _rows(text, "## X")


def test_the_check_fails_on_an_undocumented_nested_command() -> None:
    parser = build_parser()
    (commands,) = [
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    ]
    probe = commands.choices["probe"]
    hidden = probe.add_subparsers().add_parser("hidden")
    hidden.add_argument("--undocumented")
    assert ("probe", "hidden") in _parsers(parser)
    with pytest.raises(AssertionError):
        for path, found in _parsers(parser).items():
            _check(_heading(path), found)


def test_the_check_fails_on_a_removed_flag() -> None:
    bare = argparse.ArgumentParser()
    add_connection_arguments(bare, username=True)
    with pytest.raises(AssertionError):
        _check(_PROBE, bare)


def test_a_required_flag_renders_as_required() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--must", required=True)
    assert _expected_default(_flags(parser)[("--must",)]) == "required"


def test_computed_defaults_and_environment_share_no_flag() -> None:
    assert not set(COMPUTED_DEFAULTS) & set(ENVIRONMENT)
    assert COMPUTED_DEFAULTS == {"--cache-dir": CACHE_ENV}


@pytest.mark.parametrize(
    ("cell", "default", "passes"),
    [
        (
            "`$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue`",
            None,
            True,
        ),
        ("none", None, False),
        ("`$XDG_CACHE_HOME/ampio-mqtt/catalogue`", "x", False),
    ],
)
def test_a_computed_default_is_checked_against_its_variable(
    cell: str, default: object, passes: bool
) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", default=default)
    text = f"\n## X\n\n| Flag | Default |\n| `--cache-dir` | {cell} |\n"
    rows = _rows(text, "## X")
    if passes:
        _check_rows("## X", rows, parser)
    else:
        with pytest.raises(AssertionError):
            _check_rows("## X", rows, parser)
