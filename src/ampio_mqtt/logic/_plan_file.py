"""The plan of a logic change, and its JSON form.

A plan holds the exact bytes to write, and every fact that they rest on or its
digest. Its id covers all of it, so an approval of one id fits one plan.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import asdict, dataclass
from typing import Any

from ..errors import AmpioError
from ._change import unknown_schema
from ._codec import split_container
from ._graph_conditions import JsonObject, written_mac
from ._snapshot import BundleRef

PLAN_SCHEMA = "ampio-logic-plan/1"

# The kinds of module that a plan can be applied to: (type, protocol).
WRITABLE_KINDS = frozenset({(4, 23)})


class PlanError(AmpioError, ValueError):
    """Raised for a change that must not be written, and for text that is not an
    unchanged plan or backup."""


@dataclass(frozen=True, slots=True)
class ModuleFacts:
    """Which module a plan writes, and of which kind it is."""

    factory_mac: int
    user_mac: int
    type: int
    board: int
    protocol: int
    software: int


@dataclass(frozen=True, slots=True)
class Blobs:
    """The three fields of a module that a plan can change."""

    conditions: bytes
    links: bytes
    descriptions: bytes

    @property
    def memory(self) -> int:
        """The bytes that the rules, their terminator and the links need."""
        return split_container(self.conditions).stop_offset + 1 + len(self.links)


@dataclass(frozen=True, slots=True)
class ModuleWrite:
    """One module's fields as stored and as the plan leaves them. The conditions
    have no terminator, also when the device list shows one."""

    facts: ModuleFacts
    before: Blobs
    after: Blobs

    @property
    def starts_rules(self) -> bool:
        """Whether the module takes other rules or links. It then starts all of its
        rules again."""
        before, after = self.before, self.after
        return (before.conditions, before.links) != (after.conditions, after.links)


@dataclass(frozen=True, slots=True)
class NameRow:
    """One row of the data table to write, with its value as stored text."""

    id: int | None  # None for a new row
    key: str
    before: str | None
    after: str


@dataclass(frozen=True, slots=True)
class Plan:
    """What a change writes, and what that rests on."""

    origin: str  # the text of the change file or of the backup
    bundle: BundleRef  # the web bundle of the catalogue it was made with
    now_ms: int  # the time of its new names, in epoch milliseconds
    modules: tuple[ModuleWrite, ...]
    names: tuple[NameRow, ...]
    claimed_flags: tuple[tuple[int, int], ...]  # factory mac, slot
    preview: str
    logic_sha256: str  # the digest of all the logic that the plan was checked on

    @property
    def id(self) -> str:
        """The id that approves this plan and no other: 8 hex digits over all of
        its fields."""
        return json_sha256(_document(self))[:8]

    @property
    def writable(self) -> str | None:
        """Why the plan cannot be applied, or None when it can."""
        for module in self.modules:
            facts = module.facts
            if (facts.type, facts.protocol) not in WRITABLE_KINDS:
                return (
                    f"module {written_mac(facts.factory_mac)} is of type {facts.type} "
                    f"with protocol {facts.protocol}, and a plan for this kind of "
                    "module cannot be applied"
                )
        return None


def dump_plan(plan: Plan) -> str:
    """The plan as JSON text in the ``ampio-logic-plan/1`` form."""
    return document_text({**_document(plan), "id": plan.id})


def load_plan(text: str) -> Plan:
    """Read a plan from its JSON text.

    Raises :class:`PlanError` when the text is not JSON, names a schema other
    than ``ampio-logic-plan/1``, or is not exactly what :func:`dump_plan` wrote.
    """
    # The text of a plan holds the id that its fields give.
    return read_document(text, "plan", PLAN_SCHEMA, _plan, dump_plan)


def _plan(document: Mapping[str, Any]) -> Plan:
    return Plan(
        origin=document["origin"],
        bundle=BundleRef(**document["bundle"]),
        now_ms=document["now_ms"],
        modules=tuple(
            ModuleWrite(
                ModuleFacts(**module["facts"]),
                read_blobs(module["before"]),
                read_blobs(module["after"]),
            )
            for module in document["modules"]
        ),
        names=tuple(NameRow(**row) for row in document["names"]),
        claimed_flags=tuple((mac, slot) for mac, slot in document["claimed_flags"]),
        preview=document["preview"],
        logic_sha256=document["logic_sha256"],
    )


def read_blobs(document: Mapping[str, str]) -> Blobs:
    """The blobs that a document holds as base64 text."""
    names = ("conditions", "links", "descriptions")
    return Blobs(*(base64.b64decode(document[name]) for name in names))


def _document(plan: Plan) -> JsonObject:
    """The plan's document without its id. Its bytes are not yet base64."""
    return {"schema": PLAN_SCHEMA, **asdict(plan)}


def read_document[T](
    text: str,
    what: str,
    schema: str,
    read: Callable[[Mapping[str, Any]], T],
    dump: Callable[[T], str],
) -> T:
    """What ``read`` makes of a JSON document, which a message calls ``what``.

    Raises :class:`PlanError` when the text is not JSON, names another schema than
    ``schema``, or is not exactly what ``dump`` writes for the result.
    """
    try:
        document = json.loads(text)
    except (ValueError, RecursionError) as err:
        raise PlanError(f"the {what} is not JSON") from err
    found = document.get("schema") if isinstance(document, dict) else None
    if found != schema:
        raise PlanError(unknown_schema(what, found, schema))
    with suppress(KeyError, TypeError, ValueError, RecursionError):
        value = read(document)
        if dump(value) == text:
            return value
    raise PlanError(f"the {what} was changed after it was made")


def document_text(document: JsonObject) -> str:
    """A document as JSON text, with its bytes as base64."""
    text = json.dumps(document, ensure_ascii=False, indent=2, default=base64_text)
    return text + "\n"


def json_sha256(value: object) -> str:
    """The digest of a JSON value, whatever the order of its keys."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=base64_text)
    return hashlib.sha256(text.encode()).hexdigest()


def base64_text(raw: bytes) -> str:
    """``raw`` as the text that a JSON document stores."""
    return base64.b64encode(raw).decode("ascii")
