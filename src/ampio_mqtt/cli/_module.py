"""ampio-mqtt module: act on one CAN module of the live M-SERV.

``module restart`` prints what a restart switches off, and it restarts the
module only with ``--confirm``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Callable, Iterable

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
        description="Print what a restart of one module switches off. With "
        "--confirm, restart\nthe module and wait until it shows the restart.",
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
    try:
        return int(text, 16)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a hex mac: {text!r}") from None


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
    """Print what a restart switches off, and restart on ``--confirm``.

    ``client_factory`` is the test seam, and ``timeout`` bounds the wait for
    the proof of the restart.
    """
    # Set directly before the restart message can go out. From then on a
    # failure does not show that the module did not restart.
    sent = asyncio.Event()
    try:
        code = asyncio.run(_restart(args, conn, client_factory, timeout, sent))
    except AmpioError as err:
        if not sent.is_set():
            return failed(_RESTART, str(err), EXIT_CONNECTION)
        return _unproven(str(err))
    except KeyboardInterrupt:
        if not sent.is_set():
            raise
        return _unproven("interrupted")
    if code == EXIT_OK and args.confirm:
        to_stdout(f"Module {format_mac(args.module)} restarted.\n")
    return code


def _unproven(reason: str) -> int:
    # The library raises one type for a missing proof and for a publish that
    # the broker did not acknowledge, so the line has to be true for both.
    return failed(
        _RESTART,
        f"check the module, because the restart message can have been sent: {reason}",
        EXIT_INCOMPLETE,
    )


async def _restart(
    args: argparse.Namespace,
    conn: Connection,
    client_factory: Callable[[Connection], AmpioAdminClient],
    timeout: float,
    sent: asyncio.Event,
) -> int:
    client = client_factory(conn)
    try:
        try:
            if not await client.connect():
                return failed(
                    _RESTART,
                    "discovery did not complete, so the list of objects is incomplete",
                    EXIT_CONNECTION,
                )
        except AmpioNotConfigured:
            # The connection stays up and the admitted rows are served.
            pass
        module = _find(client.modules.values(), args.module)
        reason = restart_refusal(module)
        if reason is not None:
            return failed(
                _RESTART, f"module {format_mac(args.module)}: {reason}", EXIT_REFUSED
            )
        text = _describe(module, client.objects.values())
        if not args.confirm:
            to_stdout(
                f"{text}The module was not restarted. To restart it, run the "
                "command again with --confirm.\n"
            )
            return EXIT_OK
        to_stdout(text)
        sent.set()
        await client.restart(module.id, confirm=timeout)
        return EXIT_OK
    finally:
        await client.disconnect()


def _find(modules: Iterable[AmpioModule], mac: int) -> AmpioModule:
    """The module with the factory mac ``mac``. A row outside the CAN group can
    carry the factory mac of its CAN module, so the CAN row wins."""
    for module in sorted(modules, key=lambda module: module.mac_group != 0):
        if module.mac_global == mac:
            return module
    raise UsageError(f"--module: no module has the mac {format_mac(mac)}")


def _describe(module: AmpioModule, objects: Iterable[AmpioObject]) -> str:
    """The module, what is on, its covers and the limits of this list."""
    own = sorted(
        (obj for obj in objects if obj.address.mac == module.mac),
        key=lambda obj: obj.id,
    )
    name = f' "{module.nazwa_urzadzenia}"' if module.nazwa_urzadzenia else ""
    model = module.model or f"type {module.typ_urzadzenia}"
    lines = [f"Module {format_mac(module.mac_global)}{name} ({model})"]
    lines += _section("On now", "nothing", [obj for obj in own if _is_on(obj)])
    covers = [obj for obj in own if isinstance(obj.kind, OutputKind) and obj.kind.cover]
    lines += _section("Covers", "none", covers)
    lines.append(
        "After a restart, a relay module has its outputs and flags off, and the "
        "positions of its covers are lost."
    )
    if module.typ_urzadzenia != _MEASURED_TYPE:
        lines.append("Nobody measured the effects on this type of module.")
    lines.append("Outputs without an object in the app are not listed.")
    return "".join(f"{line}\n" for line in lines)


def _section(title: str, empty: str, objects: list[AmpioObject]) -> list[str]:
    if not objects:
        return [f"{title}: {empty}"]
    return [f"{title}:"] + [
        f"  {obj.name} (object {obj.id})" if obj.name else f"  object {obj.id}"
        for obj in objects
    ]


def _is_on(obj: AmpioObject) -> bool:
    """Whether ``obj`` is an output or a flag that is on."""
    kind = obj.kind
    if isinstance(kind, OutputKind):
        if kind.color_temp:
            # The state packs the color temperature above the power.
            return obj.cct is not None and obj.cct[0] > 0
        return not kind.cover and obj.is_on
    if isinstance(kind, InputKind):
        return (kind.switchable or kind.value_range is not None) and obj.is_on
    return False
