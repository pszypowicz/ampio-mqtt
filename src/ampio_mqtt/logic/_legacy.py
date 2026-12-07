"""How Designer completes a module's function lists in code before it builds
the module's maps.

A module reports its supported functions, broadcast tables and action ids.
For a module below protocol 24, Designer adds to these lists by the module's
``typ``, ``pcb`` and ``soft``. Every protocol then gets the virtual in/out
entry and the DALI and Modbus expansions. The additions for protocol below 24
are a data table of steps, and :func:`run_steps` interprets it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from typing import Literal

from ._catalogue import Catalogue, CatalogueError

type Member = tuple[str, str]  # (catalogue enum name, member name)


@dataclass(frozen=True, slots=True)
class SupportedFunction:
    """One entry of a module's supported-function list."""

    sf_id: int
    count: int
    # (sub-function id, count) pairs, set only where Designer's code sets them
    sub_counts: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, slots=True)
class Device:
    """The device facts the steps test."""

    protocol: int
    typ: int
    pcb: int
    soft: int


@dataclass(slots=True)
class FunctionLists:
    """A module's three lists while the steps run."""

    supported: list[SupportedFunction]
    tables: list[int]  # broadcast-table ids
    actions: list[int]  # action ids


@dataclass(frozen=True, slots=True)
class Names:
    """Member values by name, from a catalogue that holds every name asked for."""

    special_function: Mapping[str, int]
    broadcast_table: Mapping[str, int]
    action_id: Mapping[str, int]


def check_names(catalogue: Catalogue, members: Iterable[Member]) -> Names:
    """Return the enum mappings, or raise when the catalogue lacks a member."""
    missing = sorted(
        {(enum, name) for enum, name in members if name not in catalogue.enums[enum]}
    )
    if missing:
        listed = ", ".join(f"{enum}.{name}" for enum, name in missing)
        raise CatalogueError(f"the catalogue lacks the members {listed}")
    return Names(
        catalogue.enums["special_function"],
        catalogue.enums["broadcast_table"],
        catalogue.enums["action_id"],
    )


def js_remainder(value: int, divisor: int) -> int:
    """The remainder as JavaScript computes it, so its sign follows ``value``."""
    result = abs(value) % divisor
    return -result if value < 0 else result


@dataclass(frozen=True, slots=True)
class Pcb:
    """Holds when the board revision compares to ``value`` by ``op``."""

    op: Literal["==", "<=", "<"]
    value: int

    def holds(self, device: Device) -> bool:
        if self.op == "==":
            return device.pcb == self.value
        if self.op == "<=":
            return device.pcb <= self.value
        return device.pcb < self.value


@dataclass(frozen=True, slots=True)
class PcbIn:
    """Holds when the board revision is one of ``values``."""

    values: tuple[int, ...]

    def holds(self, device: Device) -> bool:
        return device.pcb in self.values


@dataclass(frozen=True, slots=True)
class SoftMod100:
    """Holds when the software version, remainder 100, equals ``value``."""

    value: int

    def holds(self, device: Device) -> bool:
        return js_remainder(device.soft, 100) == self.value


@dataclass(frozen=True, slots=True)
class Protocol:
    """Holds when the protocol equals ``value``."""

    value: int

    def holds(self, device: Device) -> bool:
        return device.protocol == self.value


type Condition = Pcb | PcbIn | SoftMod100 | Protocol


@dataclass(frozen=True, slots=True)
class Add:
    """Append the function with ``count`` when no entry has its id."""

    sf: str
    count: int

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        if all(entry.sf_id != sf_id for entry in lists.supported):
            lists.supported.append(SupportedFunction(sf_id, self.count))

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class Remove:
    """Delete the first entry that has the function's id."""

    sf: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        for index, entry in enumerate(lists.supported):
            if entry.sf_id == sf_id:
                del lists.supported[index]
                return

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class Rekey:
    """Give the first entry with the function's id the id of ``new``."""

    sf: str
    new: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        sf_id = names.special_function[self.sf]
        for index, entry in enumerate(lists.supported):
            if entry.sf_id == sf_id:
                lists.supported[index] = replace(
                    entry, sf_id=names.special_function[self.new]
                )
                return

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)
        yield ("special_function", self.new)


@dataclass(frozen=True, slots=True)
class Append:
    """Append the function with its count and sub-counts, whatever the list holds."""

    sf: str
    count: int
    subs: tuple[tuple[int, int], ...] = ()

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.supported.append(
            SupportedFunction(names.special_function[self.sf], self.count, self.subs)
        )

    def members(self) -> Iterator[Member]:
        yield ("special_function", self.sf)


@dataclass(frozen=True, slots=True)
class BrTab:
    """Append the broadcast-table id, whatever the list holds."""

    table: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.tables.append(names.broadcast_table[self.table])

    def members(self) -> Iterator[Member]:
        yield ("broadcast_table", self.table)


@dataclass(frozen=True, slots=True)
class ActionTab:
    """Append the action id, whatever the list holds."""

    action: str

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        lists.actions.append(names.action_id[self.action])

    def members(self) -> Iterator[Member]:
        yield ("action_id", self.action)


@dataclass(frozen=True, slots=True)
class When:
    """Run ``then`` when the condition holds, and ``otherwise`` when it does not."""

    condition: Condition
    then: tuple[Step, ...]
    otherwise: tuple[Step, ...] = ()

    def apply(self, device: Device, lists: FunctionLists, names: Names) -> None:
        branch = self.then if self.condition.holds(device) else self.otherwise
        run_steps(branch, device, lists, names)

    def members(self) -> Iterator[Member]:
        yield from step_members(self.then)
        yield from step_members(self.otherwise)


type Step = Add | Remove | Rekey | Append | BrTab | ActionTab | When


def run_steps(
    steps: Iterable[Step], device: Device, lists: FunctionLists, names: Names
) -> None:
    """Apply each step in order."""
    for step in steps:
        step.apply(device, lists, names)


def step_members(steps: Iterable[Step]) -> Iterator[Member]:
    """Yield the catalogue members each step names."""
    for step in steps:
        yield from step.members()
