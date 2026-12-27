"""Everything that a rule can name, as the ``ampio-logic-leaves/1`` document.

The logic graph holds only the leaves that rules and objects name.
:func:`list_leaves` holds every leaf of every module that has a map, with what a
rule can do with it. Nothing in it is masked, because it has no secret field.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, Literal, cast

from ..errors import AmpioError
from ._catalogue import Catalogue
from ._flags import free_flags
from ._graph import decode
from ._graph_modules import every_leaf
from ._leaves import parse_leaf_key
from ._link_table import CompileError, link_entry
from ._modulemap import LeafTrees, ModuleMap, ModuleMaps, build_module_maps
from ._pack_action import drives
from ._pack_trigger import testable, writable_form
from ._sentences import Phrases
from ._snapshot import LogicSnapshot
from ._triggers import TriggerResolver

LEAVES_SCHEMA = "ampio-logic-leaves/1"

_FLAG_FUNCTION = "IO_TYPE_FLAG_BIN"
_ON_OFF = ("bin", "binInOut", "ScMaskInMask")  # the trigger types of single bits


type Role = Literal["trigger", "link", "target"]


class UnknownModuleError(AmpioError, ValueError):
    """Raised for a module that is not in the installation."""


def list_leaves(
    snapshot: LogicSnapshot,
    catalogue: Catalogue,
    *,
    library: str,
    match: Sequence[str] = (),
    module: str | None = None,
    role: Role | None = None,
) -> Mapping[str, Any]:
    """The leaves of ``snapshot``, in the order of the device list.

    Each leaf of a module with a map is one entry, used or not. ``label`` is
    what a plan's preview calls the leaf. ``roles`` holds ``trigger``, ``link``
    and ``target`` where a change can name the leaf so. ``rules`` holds the refs
    of the rules that name it, disabled ones included, without the rules that
    cannot be read. ``free_flag`` is true for a flag that a change can claim,
    and None for a flag of a module whose free flags are not known. ``unread``
    holds the modules without a map, whose leaves are not known.

    ``match``, ``module`` and ``role`` keep the leaves that fit all of them.
    Each text of ``match`` must be in a name, the label or the key of a leaf,
    without account of case or accents. ``module`` is a factory mac as the
    graph writes it.

    ``library`` is the listing library's version. Raises as :func:`decode` does,
    and :class:`UnknownModuleError` for a ``module`` that no module has.
    """
    document = decode(snapshot, catalogue, library=library).document
    rows = snapshot.device_list["devices"]
    leaves = every_leaf(rows, catalogue, document["leaves"])
    words = Phrases({**document, "leaves": leaves})
    lister = _Lister(rows, catalogue, document)
    names = {item["mac"]: item["name"] for item in document["modules"]}
    if module is not None and module not in names:
        raise UnknownModuleError(f"no module has the mac {module}")
    rules = _rules(document["conditions"])
    found = []
    for key in sorted(
        (key for key, leaf in leaves.items() if leaf["in_tree"]), key=lister.place
    ):
        leaf = leaves[key]
        roles = lister.roles(key)
        found.append(
            {
                "leaf": key,
                "module": leaf["module"],
                "module_name": names[leaf["module"]],
                "function": leaf["function"],
                "sub_function": leaf["sub_function"],
                "channel": leaf["channel"],
                "objects": [
                    {"id": ref, "name": document["objects"][ref]["name"]}
                    for ref in leaf["objects"]
                ],
                "name": leaf["can_name"],
                "label": words.leaf(key),
                "value_type": "on_off" if "link" in roles else lister.value_type(key),
                "unit": lister.unit(key),
                "roles": roles,
                "rules": rules.get(key, []),
                "free_flag": lister.free_flag(key),
            }
        )
    return {
        "schema": LEAVES_SCHEMA,
        "library": library,
        "leaves": _search(found, match, module, role),
        "unread": [
            {
                "mac": item["mac"],
                "name": item["name"],
                "reason": item["map_refusal"],
            }
            for item in document["modules"]
            if item["map_refusal"] is not None
        ],
    }


def dump_leaves(leaves: Mapping[str, Any]) -> str:
    """The list of :func:`list_leaves` as indented JSON text with a final
    newline."""
    return json.dumps(leaves, ensure_ascii=False, indent=2) + "\n"


def _search(
    leaves: Collection[Mapping[str, Any]],
    match: Sequence[str],
    module: str | None,
    role: Role | None,
) -> list[Mapping[str, Any]]:
    """The entries of ``leaves`` that fit the search of :func:`list_leaves`."""
    texts = [_folded(text) for text in match]

    def fits(leaf: Mapping[str, Any]) -> bool:
        if module is not None and leaf["module"] != module:
            return False
        if role is not None and role not in leaf["roles"]:
            return False
        names = [leaf["module_name"], leaf["label"], leaf["name"], leaf["leaf"]]
        names += [found["name"] for found in leaf["objects"]]
        held = [_folded(name) for name in names if name is not None]
        return all(any(text in name for name in held) for text in texts)

    return [leaf for leaf in leaves if fits(leaf)]


def _folded(text: str) -> str:
    """``text`` without its case and its accents."""
    parts = unicodedata.normalize("NFKD", text.casefold())
    bare = "".join(part for part in parts if not unicodedata.combining(part))
    return bare.replace("\u0142", "l")  # the Polish l with a stroke is one letter


def _rules(conditions: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """The refs of the rules that name each leaf, in the order of the graph."""
    found: dict[str, list[str]] = {}
    for condition in conditions:
        link = condition["link"]
        states = [*condition["trigger"].get("predicates", ())]
        states += [] if link is None else link["members"]
        states += condition["action"].get("targets", ())
        named: set[str] = set()
        for state in states:
            named.update(state.get("leaves", ()))
            if state.get("leaf") is not None:
                named.add(state["leaf"])
        for leaf in named:
            found.setdefault(leaf, []).append(condition["ref"])
    return found


class _Lister:
    """What the list says about a leaf beyond the graph's words."""

    def __init__(
        self,
        rows: list[Any],
        catalogue: Catalogue,
        document: Mapping[str, Any],
    ) -> None:
        self._rows = rows
        self._catalogue = catalogue
        self._document = document
        self._maps: ModuleMaps = build_module_maps(rows, catalogue)
        self._trees = LeafTrees(catalogue)
        self._resolver = TriggerResolver(self._maps, catalogue, self._trees)
        self._flag = catalogue.enums["special_function"][_FLAG_FUNCTION]
        self._free: dict[int, tuple[int, ...] | None] = {}  # by device entry

    def _module(self, leaf: str) -> ModuleMap:
        """The module of a leaf that is in a tree."""
        # A leaf in a tree has a module.
        return cast(ModuleMap, self._maps.source(parse_leaf_key(leaf).mac))

    def place(self, leaf: str) -> tuple[int, int, int, int]:
        address = parse_leaf_key(leaf)
        index = self._module(leaf).index
        return index, address.sf_id, address.sub_sf_id, address.io

    def value_type(self, leaf: str) -> str | None:
        """``on_off``, ``number`` or ``clock``, or None for a leaf without a
        value. A leaf that a trigger can test for 0 and 1 only is ``on_off``.
        Any other goes by the trigger type of its function. A leaf that a link
        can name is ``on_off`` whatever this gives."""
        address = parse_leaf_key(leaf)
        form = writable_form(address, self._catalogue)
        if form is not None and form.top == 1:
            return "on_off"
        sf_id = address.sf_id
        match self._catalogue.special_functions[sf_id].trigger_type:
            case None | "event":
                return None
            case "time":
                return "clock"
            case kind:
                return "on_off" if kind in _ON_OFF else "number"

    def unit(self, leaf: str) -> str | None:
        return self._resolver.unit(leaf)

    def roles(self, leaf: str) -> list[str]:
        roles = []
        if testable(leaf, self._maps, self._trees, self._catalogue):
            roles.append("trigger")
        try:
            link_entry(leaf, False, self._maps, self._trees, self._catalogue)
        except CompileError:
            pass
        else:
            roles.append("link")
        if drives(leaf, self._module(leaf), self._catalogue):
            roles.append("target")
        return roles

    def free_flag(self, leaf: str) -> bool | None:
        address = parse_leaf_key(leaf)
        if address.sf_id != self._flag or address.sub_sf_id != 0:
            return False
        module = self._module(leaf)
        if module.index not in self._free:
            row = self._rows[module.index]
            self._free[module.index] = free_flags(module, row, self._document)
        free = self._free[module.index]
        return None if free is None else address.io in free
