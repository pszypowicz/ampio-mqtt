"""The legacy steps that complete a module's function lists, and each module's
broadcast map and action map."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from ampio_mqtt import AmpioError
from ampio_mqtt.logic import (
    EXTRACTOR,
    ActionId,
    Catalogue,
    CatalogueError,
    SpecialFunction,
    TableLayout,
)
from ampio_mqtt.logic._legacy import (
    ActionTab,
    Add,
    Append,
    BrTab,
    Condition,
    Device,
    FunctionLists,
    Pcb,
    PcbIn,
    Protocol,
    Rekey,
    Remove,
    SoftMod100,
    Step,
    SupportedFunction,
    When,
    check_names,
    js_remainder,
    run_steps,
    step_members,
)


def make_catalogue(
    special_function: dict[str, int],
    *,
    action_id: dict[str, int] | None = None,
    broadcast_table: dict[str, int] | None = None,
    special_functions: dict[int, SpecialFunction] | None = None,
    broadcast_tables: dict[int, dict[int, TableLayout]] | None = None,
    action_ids: dict[int, ActionId] | None = None,
) -> Catalogue:
    """A catalogue with the given enums and entries, and nothing else."""
    return Catalogue(
        bundle_sha256="0" * 64,
        extractor=EXTRACTOR,
        designer_version=None,
        special_functions=special_functions or {},
        broadcast_tables=broadcast_tables or {},
        fixed_broadcasts={},
        generic_broadcasts={},
        action_ids=action_ids or {},
        action_fallback={},
        functions={},
        enums={
            "special_function": special_function,
            "action_id": action_id or {},
            "broadcast_table": broadcast_table or {},
            "action_type": {},
            "data_type": {},
            "trigger_type": {},
        },
    )


MINI = make_catalogue(
    {"ALPHA": 1, "BETA": 2, "GAMMA": 3},
    action_id={"ACT_ONE": 7},
    broadcast_table={"TABLE_ONE": 10},
)
MINI_NAMES = check_names(MINI, [])


def fn(sf_id: int, count: int, *subs: tuple[int, int]) -> SupportedFunction:
    return SupportedFunction(sf_id, count, subs)


def run_mini(
    steps: Sequence[Step],
    *,
    pcb: int = 0,
    supported: Sequence[SupportedFunction] = (),
) -> FunctionLists:
    lists = FunctionLists(list(supported), [], [])
    run_steps(steps, Device(22, 0, pcb, 0), lists, MINI_NAMES)
    return lists


def test_add_appends_a_missing_function_and_keeps_a_stored_count() -> None:
    lists = run_mini((Add("ALPHA", 4), Add("BETA", 9)), supported=[fn(2, 5)])
    assert lists.supported == [fn(2, 5), fn(1, 4)]


def test_remove_deletes_the_first_match_only() -> None:
    entries = [fn(1, 1), fn(2, 2), fn(1, 3)]
    assert run_mini((Remove("ALPHA"),), supported=entries).supported == entries[1:]
    assert run_mini((Remove("GAMMA"),), supported=entries).supported == entries


def test_rekey_renames_the_first_match_in_place() -> None:
    entries = [fn(2, 2), fn(1, 5, (1, 3)), fn(1, 6)]
    lists = run_mini((Rekey("ALPHA", "GAMMA"),), supported=entries)
    assert lists.supported == [fn(2, 2), fn(3, 5, (1, 3)), fn(1, 6)]
    assert run_mini((Rekey("GAMMA", "BETA"),), supported=entries).supported == entries


def test_append_adds_whatever_the_list_holds() -> None:
    lists = run_mini((Append("ALPHA", 0, ((1, 4), (2, 4))),), supported=[fn(1, 1)])
    assert lists.supported == [fn(1, 1), fn(1, 0, (1, 4), (2, 4))]


def test_table_and_action_steps_append_repeats() -> None:
    steps: tuple[Step, ...] = (
        BrTab("TABLE_ONE"),
        ActionTab("ACT_ONE"),
        BrTab("TABLE_ONE"),
        ActionTab("ACT_ONE"),
    )
    lists = run_mini(steps)
    assert (lists.tables, lists.actions) == ([10, 10], [7, 7])


def test_when_runs_one_branch() -> None:
    step = When(
        Pcb("==", 3),
        (Add("ALPHA", 1),),
        (When(Pcb("==", 4), (Add("BETA", 1),)),),
    )
    assert run_mini((step,), pcb=3).supported == [fn(1, 1)]
    assert run_mini((step,), pcb=4).supported == [fn(2, 1)]
    assert run_mini((step,), pcb=5).supported == []


@pytest.mark.parametrize(
    ("condition", "device", "holds"),
    [
        (Pcb("==", 3), Device(22, 0, 3, 0), True),
        (Pcb("==", 3), Device(22, 0, 4, 0), False),
        (Pcb("<=", 3), Device(22, 0, 3, 0), True),
        (Pcb("<=", 3), Device(22, 0, 4, 0), False),
        (Pcb("<", 3), Device(22, 0, 2, 0), True),
        (Pcb("<", 3), Device(22, 0, 3, 0), False),
        (PcbIn((2, 4)), Device(22, 0, 4, 0), True),
        (PcbIn((2, 4)), Device(22, 0, 3, 0), False),
        (SoftMod100(7), Device(22, 0, 0, 307), True),
        (SoftMod100(7), Device(22, 0, 0, -193), False),
        (SoftMod100(-93), Device(22, 0, 0, -193), True),
        (Protocol(23), Device(23, 0, 0, 0), True),
        (Protocol(23), Device(22, 0, 0, 0), False),
    ],
)
def test_conditions_read_the_device(
    condition: Condition, device: Device, holds: bool
) -> None:
    assert condition.holds(device) is holds


def test_the_remainder_keeps_the_sign_of_the_value() -> None:
    assert (js_remainder(207, 100), js_remainder(-207, 100)) == (7, -7)
    assert js_remainder(-200, 100) == 0


def test_step_members_walk_both_branches() -> None:
    step = When(
        Pcb("==", 1),
        (Add("ALPHA", 1), Rekey("BETA", "GAMMA")),
        (BrTab("TABLE_ONE"), ActionTab("ACT_ONE"), Remove("ALPHA"), Append("BETA", 0)),
    )
    assert list(step_members((step,))) == [
        ("special_function", "ALPHA"),
        ("special_function", "BETA"),
        ("special_function", "GAMMA"),
        ("broadcast_table", "TABLE_ONE"),
        ("action_id", "ACT_ONE"),
        ("special_function", "ALPHA"),
        ("special_function", "BETA"),
    ]


def test_check_names_lists_every_missing_member() -> None:
    wanted = [
        ("special_function", "ALPHA"),
        ("special_function", "DELTA"),
        ("action_id", "GONE"),
        ("special_function", "DELTA"),
    ]
    with pytest.raises(CatalogueError) as caught:
        check_names(MINI, wanted)
    assert str(caught.value) == (
        "the catalogue lacks the members action_id.GONE, special_function.DELTA"
    )
    assert isinstance(caught.value, AmpioError)
    names = check_names(MINI, wanted[:1])
    assert (names.special_function["ALPHA"], names.action_id["ACT_ONE"]) == (1, 7)
    assert names.broadcast_table["TABLE_ONE"] == 10
