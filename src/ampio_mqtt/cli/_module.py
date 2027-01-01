"""ampio-mqtt module: act on one CAN module of the live M-SERV.

``module restart`` prints the outputs and flags of a module that are on, and
its covers, and it restarts the module only with ``--confirm``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping

from ampio_mqtt import (
    AmpioAdminClient,
    AmpioError,
    AmpioModule,
    AmpioNotConfigured,
    AmpioObject,
    InputKind,
    OutputKind,
)
from ampio_mqtt.cli._common import (
    EXIT_CONNECTION,
    EXIT_INCOMPLETE,
    EXIT_OK,
    EXIT_REFUSED,
    Connection,
    UsageError,
    add_connection_arguments,
    admin_client,
    connection,
)
from ampio_mqtt.cli._files import failed, to_stdout
from ampio_mqtt.client import restart_refusal
from ampio_mqtt.logic._sentences import plain, quoted
from ampio_mqtt.models import format_mac

_RESTART = "module restart"
# The one module type on which the effects of a restart are measured.
_MEASURED_TYPE = 4

_MODULE_EXAMPLES = """\
examples:
  ampio-mqtt module restart --host 192.0.2.10 --module 0xC0DE
  ampio-mqtt module restart --host 192.0.2.10 --module 0xC0DE --confirm
"""


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Attach the module group and its command."""
    parser = commands.add_parser(
        "module",
        help="Act on one CAN module",
        description="Act on one CAN module of the live M-SERV.",
        epilog=_MODULE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    module = parser.add_subparsers(
        dest="module_command", required=True, metavar="COMMAND"
    )
    restart = module.add_parser(
        "restart",
        help="Restart one module",
        description="Print the outputs and flags of one module that are on, and "
        "its covers.\nWith --confirm, restart the module and wait until it shows "
        "the restart.",
        epilog=_MODULE_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    restart.add_argument(
        "--module",
        metavar="MAC",
        type=_mac,
        required=True,
        help="The factory mac of the module, such as 0xC0DE",
    )
    restart.add_argument("--confirm", action="store_true", help="Restart the module")
    add_connection_arguments(restart, username=False)
    restart.set_defaults(handler=restart_main, command_parser=restart)


def _mac(text: str) -> int:
    if re.fullmatch(r"(0[xX])?[0-9a-fA-F]+", text) is None:
        raise argparse.ArgumentTypeError(f"not a hex mac: {text!r}")
    return int(text, 16)


def restart_main(args: argparse.Namespace) -> int:
    """Resolve the connection and run ``module restart``."""
    conn = connection(args, sys.stdin, os.environ, username=False)
    return run_restart(args, conn)


def run_restart(
    args: argparse.Namespace,
    conn: Connection,
    *,
    client_factory: Callable[[Connection], AmpioAdminClient] = admin_client,
    timeout: float = 30.0,
) -> int:
    """Print what is on and the covers, and restart on ``--confirm``.

    ``client_factory`` is the test seam, and ``timeout`` bounds the wait for
    the proof of the restart.
    """
    # Set directly before the restart message can go out. From then on a
    # failure does not show that the module did not restart.
    sent = asyncio.Event()
    # Set when the module has shown the restart. A failure or a Ctrl-C while
    # the client disconnects does not take that back.
    proven = asyncio.Event()
    try:
        code = asyncio.run(_restart(args, conn, client_factory, timeout, sent, proven))
    except AmpioError as err:
        if not proven.is_set():
            if not sent.is_set():
                return failed(_RESTART, str(err), EXIT_CONNECTION)
            return _unproven(str(err))
        code = EXIT_OK
    except KeyboardInterrupt:
        if not proven.is_set():
            if not sent.is_set():
                raise
            return _unproven("interrupted")
        code = EXIT_OK
    if proven.is_set():
        to_stdout(f"Module {format_mac(args.module)} restarted.\n")
    return code


def _unproven(reason: str) -> int:
    # The library raises one type for a missing proof and for a publish that
    # the broker did not acknowledge, so the line has to be true for both.
    return failed(
        _RESTART,
        f"check the module, because it can have restarted: {reason}",
        EXIT_INCOMPLETE,
    )


async def _restart(
    args: argparse.Namespace,
    conn: Connection,
    client_factory: Callable[[Connection], AmpioAdminClient],
    timeout: float,
    sent: asyncio.Event,
    proven: asyncio.Event,
) -> int:
    client = client_factory(conn)
    refused: AmpioNotConfigured | None = None
    try:
        try:
            if not await client.connect():
                return failed(
                    _RESTART,
                    "discovery did not complete, so the list of objects is incomplete",
                    EXIT_CONNECTION,
                )
        except AmpioNotConfigured as err:
            # The connection stays up and the admitted rows are served.
            refused = err
        module = _find(client.modules.values(), args.module)
        # Rows that share an override mac are not admitted, so the CAN row of
        # this module can be one of them. A collision with fewer than two ids
        # is a mac without a module row.
        shared = refused is not None and any(
            len(ids) > 1 for _, ids in refused.collisions
        )
        if shared and (module is None or module.mac_group != 0):
            return failed(
                _RESTART,
                f"module {format_mac(args.module)}: some modules share an override "
                "mac, and this module can be one of them. The installer fixes this "
                "in Designer.",
                EXIT_REFUSED,
            )
        if module is None:
            raise UsageError(
                f"--module: no module has the mac {format_mac(args.module)}"
            )
        reason = restart_refusal(module)
        if reason is not None:
            return failed(
                _RESTART, f"module {format_mac(args.module)}: {reason}", EXIT_REFUSED
            )
        unread = refused is not None and bool(refused.leafless or refused.unrecognized)
        # The broker replays the retained channels before the M-SERV answers the
        # requests of connect(), so they are here already.
        channels = client.unclaimed_channels(module.mac)
        text = _describe(module, client.objects.values(), channels, unread=unread)
        if not args.confirm:
            to_stdout(
                f"{text}The module was not restarted. To restart it, run the "
                "command again with --confirm.\n"
            )
            return EXIT_OK
        to_stdout(text)
        # A cancellation from Ctrl-C arrives only where the task waits, so let
        # one that is due take effect while nothing has been sent.
        await asyncio.sleep(0)
        # That wait also lets the client take in messages, and restart() looks
        # the id up again. No await may come between these checks and it.
        if not client.available:
            return failed(
                _RESTART,
                "the connection was lost before the restart message was sent",
                EXIT_CONNECTION,
            )
        current = client.modules.get(module.id)
        if current is None or _target(current) != _target(module):
            return failed(
                _RESTART,
                "the module list changed, so no restart message was sent. Run the "
                "command again.",
                EXIT_REFUSED,
            )
        sent.set()
        await client.restart(module.id, confirm=timeout)
        proven.set()
        return EXIT_OK
    finally:
        await client.disconnect()


def _find(modules: Iterable[AmpioModule], mac: int) -> AmpioModule | None:
    """The module with the factory mac ``mac``, or None. A row outside the CAN
    group can carry the factory mac of its CAN module, so the CAN row wins."""
    rows = sorted(modules, key=lambda module: module.mac_group != 0)
    return next((module for module in rows if module.mac_global == mac), None)


def _target(module: AmpioModule) -> tuple[int, int, int]:
    """What a module row says about the module that a restart reaches."""
    return module.mac, module.mac_global, module.mac_group


def _describe(
    module: AmpioModule,
    objects: Iterable[AmpioObject],
    channels: Mapping[tuple[str, int], str],
    *,
    unread: bool,
) -> str:
    """The module, what is on, its covers and the limits of this list.

    ``channels`` are the channels without an object. ``unread`` says that the catalogue holds objects the library cannot read.
    """
    own = sorted(
        (obj for obj in objects if obj.address.mac == module.mac),
        key=lambda obj: obj.id,
    )
    name = f" {quoted(module.nazwa_urzadzenia)}" if module.nazwa_urzadzenia else ""
    model = module.model or f"type {module.typ_urzadzenia}"
    lines = [f"Module {format_mac(module.mac_global)}{name} ({model})"]
    switched = [obj for obj in own if _can_be_on(obj)]
    numbered = [
        f"  {word} {number} (channel only)"
        for prefix, word in (("o", "output"), ("f", "flag"))
        for (kind, number), state in sorted(channels.items())
        if kind == prefix and state not in ("", "0")
    ]
    on_now = [_row(obj) for obj in switched if _is_on(obj)] + numbered
    lines += _section("On now", "nothing", on_now)
    unknown = [obj for obj in switched if obj.state is None]
    if unknown:
        lines += _section("State not known", "none", [_row(obj) for obj in unknown])
    covers = [obj for obj in own if isinstance(obj.kind, OutputKind) and obj.kind.cover]
    lines += _section("Covers", "none", [_row(obj) for obj in covers])
    lines.append(
        "Measured on a relay module with protocol 23: after a restart, its "
        "outputs and on/off flags are off, and the positions of its covers are lost."
    )
    lines.append(
        "It then starts its rules again, so a rule can act by itself, for example "
        "switch something on."
    )
    if module.typ_urzadzenia != _MEASURED_TYPE:
        lines.append("Nobody measured the effects on this type of module.")
    if numbered:
        lines.append(
            "An entry with (channel only) is the channel of an on/off output or "
            "flag. This library reads no object from that channel, so the entry "
            "has no name."
        )
    lines.append(
        "Covers, dimmed outputs and analog flags that are hidden, have no object in "
        "the app or have a type unknown to this library are not listed."
    )
    if unread:
        lines.append(
            "Some objects of the installation cannot be read, and they can be on "
            "this module. They are not listed by name."
        )
    return "".join(f"{line}\n" for line in lines)


def _section(title: str, empty: str, rows: list[str]) -> list[str]:
    return [f"{title}:", *rows] if rows else [f"{title}: {empty}"]


def _row(obj: AmpioObject) -> str:
    return (
        f"  {plain(obj.name)} (object {obj.id})" if obj.name else f"  object {obj.id}"
    )


def _can_be_on(obj: AmpioObject) -> bool:
    """Whether ``obj`` is an output or a flag. A cover is neither here."""
    kind = obj.kind
    if isinstance(kind, OutputKind):
        return not kind.cover
    if isinstance(kind, InputKind):
        return kind.switchable or kind.value_range is not None
    return False


def _is_on(obj: AmpioObject) -> bool:
    """Whether an output or a flag is on."""
    if isinstance(obj.kind, OutputKind) and obj.kind.color_temp:
        # The state packs the color temperature above the power.
        return obj.cct is not None and obj.cct[0] > 0
    return obj.is_on
