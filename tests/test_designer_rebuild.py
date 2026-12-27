"""The next save in Designer keeps what each written rule means.

Designer builds a module's link table anew on every save. It clears the table and
walks the rules in order. A rule that nobody edited keeps its bytes: each entry
that it names is found in the new table or appended, and only the index bytes
change. For an edited rule Designer reads and finds each leaf in a filtered view
of a table, which holds only the entries that name an on/off leaf, and it takes
the place in the view for the index. It reads each leaf without the io offset of
its layout, so two entries can show one leaf. A leaf that the view lacks gets the length
of the view as its index, and its entry goes to the end of the table. Without the
module of the leaf Designer has no entry to add, and it stores the index alone. A
rule that names a place outside the view loses its whole link.

:func:`save` is that algorithm.
"""

from __future__ import annotations

import base64
import dataclasses
import os
import random
import re
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest
from logic_write_kit import (
    ALARM,
    BLIND,
    BUTTON_4,
    CATALOGUE,
    FLAG_4,
    FLAG_5,
    FLAG_STATES,
    RELAY,
    ZONE_INPUT_STATES,
    ZONE_INPUT_STATES_48,
    link_entry,
)
from test_plan import (
    CANNOT_UNDO,
    NIGHT,
    NOW,
    RELAY_ROW,
    Json,
    add,
    b64,
    change,
    delete,
    edit,
    linked,
    new_flag,
    on,
    plan,
    pressed,
    ref,
    relay,
    send,
    with_extra_types,
)
from test_restore import (
    _random_change,
    _random_rules,
    _triggers,
    applied,
    backup_of,
    blobs,
    records,
    reordered,
    restore,
    undoes,
    with_rule,
)

from ampio_mqtt.logic import (
    Catalogue,
    CompileError,
    LogicSnapshot,
    Plan,
    PlanError,
    decode,
    extract_catalogue,
    load_snapshot,
    make_plan,
)
from ampio_mqtt.logic._codec import (
    ConditionRecord,
    LinkEntry,
    LinkTable,
    decode_record,
    description_key,
    encode_record,
    split_container,
)
from ampio_mqtt.logic._leaves import leaf_key, parse_leaf_key
from ampio_mqtt.logic._modulemap import LeafTrees, ModuleMaps, build_module_maps
from ampio_mqtt.logic._triggers import (
    NO_LINK_BIT,
    NOT_IN_TREE,
    TriggerResolver,
    Unresolved,
    lookup,
)

# --- the save in Designer -------------------------------------------------------

type Leaf = tuple[str, bool]  # the leaf of a link entry, and its negation

_SIZE = 6


class Reader(NamedTuple):
    """What reads the entries of a link table as Designer does."""

    maps: ModuleMaps
    catalogue: Catalogue
    resolver: TriggerResolver

    def leaf(self, entry: LinkEntry) -> str | None:
        """The leaf that Designer shows for an entry, or None when it drops it."""
        state = self.resolver.link_state(entry)
        if isinstance(state, Unresolved):
            return None
        module = self.maps.source(entry.address)
        layout = lookup(entry.broadcast_type, module, self.catalogue)
        assert not isinstance(layout, str)
        group, mac, sf_id, sub, io = dataclasses.astuple(parse_leaf_key(state.leaf))
        # The two halves of an in/out layout count from io 0 for the library too.
        offset = layout.io_offset if layout.data_type == "bin" else 0
        return leaf_key(group, mac, sf_id, sub, io - offset)


def reader_of(maps: ModuleMaps, catalogue: Catalogue) -> Reader:
    trees = LeafTrees(catalogue)
    return Reader(maps, catalogue, TriggerResolver(maps, catalogue, trees))


def split_entries(table: bytes) -> list[bytes]:
    return [table[at : at + _SIZE] for at in range(0, len(table), _SIZE)]


def filtered_view(table: list[bytes], reader: Reader) -> list[tuple[Leaf, bytes]]:
    """The entries of ``table`` that name an on/off leaf, each after its leaf."""
    view = []
    for entry in LinkTable(b"".join(table)).entries or ():
        leaf = reader.leaf(entry)
        if leaf is not None:
            view.append(((leaf, entry.negated), entry.raw))
    return view


def find_or_append(table: list[bytes], entry: bytes) -> int:
    if entry not in table:
        table.append(entry)
    return table.index(entry)


def link_byte_offset(raw: bytes) -> int | None:
    """Where Designer looks for the link byte of a stored record, or None for a
    record without links. It does not count the extra broadcast types."""
    if not (raw[2] & 4 and raw[2] & 1):
        return None
    head = 1 if raw[3] & 0x40 else 4
    has_id = bool(raw[2] & 2)
    return 3 + head + 1 + (2 if has_id else 0)


def rewrite_unedited(raw: bytes, stored: list[bytes], table: list[bytes]) -> bytes:
    """``raw`` with its indices moved from the ``stored`` table to ``table``."""
    named = [stored[n] for n in decode_record(raw).link_indices]
    indices = [find_or_append(table, entry) for entry in named]
    at = link_byte_offset(raw)
    if at is None or raw[at] & 15 != len(indices):
        return raw
    return raw[: at + 1] + bytes(indices) + raw[at + 1 + len(indices) :]


def rewrite_edited(
    record: ConditionRecord,
    stored: list[bytes],
    table: list[bytes],
    reader: Reader,
) -> bytes:
    """``record`` written anew from the leaves that the editor shows for it."""
    shown = filtered_view(stored, reader)
    indices = []
    if all(n < len(shown) for n in record.link_indices):
        for leaf, entry in (shown[n] for n in record.link_indices):
            found = [known for known, _ in filtered_view(table, reader)]
            if leaf in found:
                indices.append(found.index(leaf))
            else:
                indices.append(len(found))
                if reader.maps.source(LinkEntry(entry).address) is not None:
                    table.append(entry)
    if indices:
        assert record.link_byte is not None
        link_byte = record.link_byte & 0x10 | len(indices)
        record = replace(record, link_byte=link_byte, link_indices=bytes(indices))
    elif record.link_byte is not None:
        flags = record.flags & ~(1 if record.id_bytes else 5)
        record = replace(record, flags=flags, link_byte=None, link_indices=b"")
    return encode_record(record)


def save(
    taken: LogicSnapshot,
    catalogue: Catalogue,
    macs: Collection[int],
    edited: Collection[tuple[int, int]] = (),
) -> LogicSnapshot:
    """``taken`` after a save of the modules with the factory macs ``macs``, in
    which the rules ``edited``, each a mac and an ordinal, were edited."""
    maps = build_module_maps(taken.device_list["devices"], catalogue)
    reader = reader_of(maps, catalogue)
    devices = list(taken.device_list["devices"])
    for index, row in enumerate(devices):
        if row["macProd"] not in macs:
            continue
        stored = split_entries(base64.b64decode(row.get("linkedConditions", "")))
        table: list[bytes] = []
        written = []
        found = split_container(base64.b64decode(row.get("conditions", ""))).records
        for ordinal, raw in enumerate(found):
            if (row["macProd"], ordinal) in edited:
                record = decode_record(raw)
                written.append(rewrite_edited(record, stored, table, reader))
            else:
                written.append(rewrite_unedited(raw, stored, table))
        devices[index] = {**row, "conditions": b64(b"".join(written) + b"\xff")}
        # An emptied table is not written back.
        if table:
            devices[index]["linkedConditions"] = b64(b"".join(table))
    return replace(taken, device_list={**taken.device_list, "devices": devices})


# --- what a rule means ----------------------------------------------------------


def meaning(taken: LogicSnapshot, catalogue: Catalogue = CATALOGUE) -> list[Json]:
    """The decoded rules of ``taken`` without their link indices."""
    found: list[Json] = decode(taken, catalogue, library="").document["conditions"]
    for rule in found:
        if rule["link"] is not None:
            for member in rule["link"]["members"]:
                del member["index"]
    return found


class Stored(NamedTuple):
    record: ConditionRecord
    table: bytes


def stored_rules(
    taken: LogicSnapshot, macs: Collection[int]
) -> dict[tuple[int, int], Stored]:
    """Each rule of the modules ``macs``, by mac and ordinal, with the table of
    its module."""
    found = {}
    for row in taken.device_list["devices"]:
        if row["macProd"] not in macs:
            continue
        table = base64.b64decode(row.get("linkedConditions", ""))
        conditions = base64.b64decode(row.get("conditions", ""))
        for ordinal, raw in enumerate(split_container(conditions).records):
            found[row["macProd"], ordinal] = Stored(decode_record(raw), table)
    return found


def keys(taken: LogicSnapshot, macs: Collection[int]) -> list[str]:
    """The description key of each rule of the modules ``macs``."""
    return [
        description_key(record, LinkTable(table))
        for record, table in stored_rules(taken, macs).values()
    ]


def written_macs(made: Plan) -> list[int]:
    return [write.facts.factory_mac for write in made.modules]


def count_changes(
    before: LogicSnapshot, after: LogicSnapshot, macs: Collection[int]
) -> Counter[str]:
    """What a save did to the tables and the indices of the modules ``macs``."""
    counts: Counter[str] = Counter()
    old = stored_rules(before, macs)
    new = stored_rules(after, macs)
    for place, (record, table) in old.items():
        counts["rules with moved indices"] += (
            record.link_indices != new[place].record.link_indices
        )
        if place[1] == 0:  # once for each module
            counts["tables with fewer entries"] += len(new[place].table) < len(table)
    return counts


def _linked_rules(taken: LogicSnapshot, macs: Collection[int]) -> list[tuple[int, int]]:
    return [
        place
        for place, (record, _) in stored_rules(taken, macs).items()
        if record.link_byte is not None
    ]


def check_save(
    taken: LogicSnapshot,
    macs: Collection[int],
    rng: random.Random,
    *,
    edit_one: bool,
) -> Counter[str]:
    """Save the modules ``macs``, with one linked rule edited when ``edit_one``,
    and compare the rules and their description keys."""
    linked_rules = _linked_rules(taken, macs)
    edited = [rng.choice(linked_rules)] if edit_one and linked_rules else []
    saved = save(taken, CATALOGUE, macs, edited)
    assert meaning(saved) == meaning(taken)
    assert keys(saved, macs) == keys(taken, macs)
    counts = count_changes(taken, saved, macs)
    counts["saves"] += 1
    counts["edited rules"] += len(edited)
    return counts


# --- the kit --------------------------------------------------------------------


def shuffled_links(rng: random.Random, operations: tuple[Json, ...]) -> list[Json]:
    """``operations`` with a random join and random negations in every link, and at
    times a linked rule on a second module."""
    other = add(on(BUTTON_4), send(9, BLIND), link=linked(FLAG_4, FLAG_5))
    found = [*operations, *([other] if rng.random() < 0.5 else [])]
    for operation in found:
        parts = operation.get("rule") or operation.get("set") or {}
        if link := parts.get("link"):
            members = [
                {**member, "negated": rng.random() < 0.3} for member in link["members"]
            ]
            parts["link"] = {"op": rng.choice(["and", "or"]), "members": members}
    return found


def with_damaged_rules(rng: random.Random, taken: LogicSnapshot) -> LogicSnapshot:
    """``taken``, at times with a rule that Designer damages on the relay, on the
    blinds or on both."""
    if rng.random() < 0.3:
        entries = len(blobs(taken).links) // _SIZE
        links = bytes([rng.randrange(entries)])
        taken = with_rule(taken, with_extra_types(pressed(7, 7, links=links)))
    if rng.random() < 0.2:
        (row,) = (r for r in taken.device_list["devices"] if r["macProd"] == BLIND)
        rule = with_extra_types(pressed(2, links=bytes([1]), event=200))
        row["conditions"] = b64(encode_record(rule))
        row["linkedConditions"] = b64(TO_FLAG_5 + TO_FLAG_4)
    return taken


def holds_damaged_rule(taken: LogicSnapshot, macs: Collection[int]) -> bool:
    return any(
        rule.record.extra_count is not None
        for rule in stored_rules(taken, macs).values()
    )


# An edit without an effect, two equal rules, or a module that keeps a rule that
# Designer damages.
REFUSALS = "nothing would change|rules would be equal|would damage|Designer damages"


def random_plan(rng: random.Random) -> tuple[LogicSnapshot, Plan] | None:
    """A random installation and a plan on it, or None for a refused change."""
    start = with_damaged_rules(rng, _random_rules(rng))
    operations = shuffled_links(rng, _random_change(rng, start))
    flags = [new_flag()] if NIGHT in _triggers(operations) else []
    try:
        return start, plan(*operations, on_=start, flags=flags)
    except (CompileError, PlanError) as err:
        assert re.search(REFUSALS, str(err))
        return None


@pytest.mark.parametrize("edit_one", [False, True], ids=["unedited", "one edited"])
def test_a_save_keeps_the_rules_of_a_plan(edit_one: bool) -> None:
    rng = random.Random(20261227)
    counts: Counter[str] = Counter()
    for _ in range(160):
        if (planned := random_plan(rng)) is None:
            continue
        start, made = planned
        live = applied(start, made)
        macs = written_macs(made)
        counts += check_save(live, macs, rng, edit_one=edit_one)
        counts["two modules"] += len(made.modules) > 1
        counts["damaged rule deleted"] += holds_damaged_rule(start, macs)
    assert counts["saves"] >= 40 and counts["damaged rule deleted"]
    assert counts["two modules"] and counts["rules with moved indices"]
    assert counts["tables with fewer entries"]
    assert bool(counts["edited rules"]) == edit_one


@pytest.mark.parametrize("edit_one", [False, True], ids=["unedited", "one edited"])
def test_a_save_keeps_the_rules_of_a_restore(edit_one: bool) -> None:
    rng = random.Random(20261228)
    counts: Counter[str] = Counter()
    for _ in range(160):
        if (planned := random_plan(rng)) is None:
            continue
        start, made = planned
        live = applied(start, made)
        cannot = CANNOT_UNDO in made.preview
        assert undoes(live, backup_of(made, start)) != cannot
        counts["no way back"] += cannot
        # A rule that somebody gave extra types in Designer since.
        if rng.random() < 0.3:
            live = with_damaged_rules(rng, live)
        entries = len(blobs(live).links) // _SIZE
        live = reordered(live, rng.sample(range(entries), entries))
        try:
            back = restore(live, backup_of(made, start))
        except PlanError as err:
            counts["damaged rule refused"] += "would damage" in str(err)
            assert re.search("would change nothing|would damage", str(err))
            continue
        end = applied(live, back)
        macs = written_macs(back)
        counts["unused entries"] += any(
            len({n for rule in records(held) for n in rule.link_indices})
            < len(held.links) // _SIZE
            for held in (write.after for write in back.modules)
        )
        counts += check_save(end, macs, rng, edit_one=edit_one)
    assert counts["saves"] >= 40 and counts["damaged rule refused"]
    assert counts["unused entries"] and counts["tables with fewer entries"]
    assert counts["no way back"]
    assert bool(counts["edited rules"]) == edit_one


# --- the model can fail ---------------------------------------------------------

# An entry that Designer drops, because byte 0 of a broadcast holds no state.
NOWHERE = link_entry(RELAY, FLAG_STATES, 0, 0)
TO_FLAG_4 = link_entry(RELAY, FLAG_STATES, 2, 4)
TO_FLAG_5 = link_entry(RELAY, FLAG_STATES, 2, 5)
# A flag of a module that the installation does not have.
TO_NO_MODULE = link_entry(0x999, FLAG_STATES, 2, 0)


@pytest.mark.parametrize(
    ("table", "links", "entry", "why"),
    [
        (NOWHERE + TO_FLAG_4, [1], 0, NO_LINK_BIT),
        (NOWHERE + TO_FLAG_4 + TO_FLAG_5, [1], 0, NO_LINK_BIT),
        # The edited rule appends its leaf and gets the length of the view, which
        # is the place of the other entry.
        (TO_FLAG_4 + NOWHERE, [1, 0], 1, NO_LINK_BIT),
        (TO_FLAG_4 + TO_NO_MODULE, [0, 1], 1, NOT_IN_TREE),
    ],
    ids=["the link is lost", "the link names another leaf", "a new leaf", "no module"],
)
def test_an_entry_that_names_no_leaf_moves_the_links_of_an_edited_rule(
    table: bytes, links: list[int], entry: int, why: str
) -> None:
    rules = [pressed(n + 1, n, links=bytes([index])) for n, index in enumerate(links)]
    taken = relay(*rules, relay_links=table)
    last = len(rules) - 1
    edited = save(taken, CATALOGUE, [RELAY], [(RELAY, last)])
    assert meaning(edited) != meaning(taken)
    assert meaning(save(taken, CATALOGUE, [RELAY])) == meaning(taken)
    reason = f"link entry {entry} names no on/off leaf: {why}"
    with pytest.raises(PlanError, match=re.escape(reason)):
        plan(edit(ref(last), disabled=True), on_=taken)


# Two inputs of the alarm module. The layout of the first one starts at io 48, and
# Designer shows both as input 1.
TO_INPUT_48 = link_entry(ALARM, ZONE_INPUT_STATES_48, 2, 0)
TO_INPUT_0 = link_entry(ALARM, ZONE_INPUT_STATES, 2, 0)


def test_two_entries_that_show_one_leaf_mix_up_the_links_of_an_edited_rule() -> None:
    rules = pressed(1, links=bytes([0])), pressed(2, 1, links=bytes([1]))
    for table in (TO_INPUT_48 + TO_INPUT_0, TO_INPUT_0 + TO_INPUT_48):
        taken = relay(*rules, relay_links=table)
        assert meaning(save(taken, CATALOGUE, [RELAY])) == meaning(taken)
        assert meaning(save(taken, CATALOGUE, [RELAY], [(RELAY, 1)])) != meaning(taken)
    other = TO_INPUT_48 + link_entry(ALARM, ZONE_INPUT_STATES, 2, 1)
    for table in (other, TO_INPUT_48 + link_entry(ALARM, 70, 2, 0, negated=True)):
        taken = relay(*rules, relay_links=table)
        assert meaning(save(taken, CATALOGUE, [RELAY], [(RELAY, 1)])) == meaning(taken)


def test_a_rule_with_extra_types_and_links_loses_its_link() -> None:
    record = with_extra_types(pressed(1, links=bytes([1])))
    taken = relay(record, relay_links=TO_FLAG_5 + TO_FLAG_4)
    saved = save(taken, CATALOGUE, [RELAY])
    assert meaning(saved) != meaning(taken)
    assert blobs(saved, RELAY_ROW).links == TO_FLAG_4
    assert records(blobs(saved, RELAY_ROW))[0].link_indices == bytes([1])
    with pytest.raises(CompileError, match="extra broadcast types and links"):
        plan(edit(ref(0), link=linked(FLAG_5)), on_=taken)


# --- a real capture -------------------------------------------------------------

_SNAPSHOT = os.environ.get("AMPIO_TEST_SNAPSHOT")
_BUNDLE = os.environ.get("AMPIO_TEST_BUNDLE")

_gated = pytest.mark.skipif(
    _SNAPSHOT is None or _BUNDLE is None,
    reason="set AMPIO_TEST_SNAPSHOT to a snapshot and AMPIO_TEST_BUNDLE to its bundle",
)


def lost(
    before: LogicSnapshot, after: LogicSnapshot, catalogue: Catalogue
) -> tuple[int, int]:
    """How many rules mean something else after, and how many have another key.
    The numbers alone keep the capture out of a failure message."""
    macs = [r["macProd"] for r in before.device_list["devices"] if r["protocol"] < 25]
    pairs = zip(meaning(before, catalogue), meaning(after, catalogue), strict=True)
    stored = zip(keys(before, macs), keys(after, macs), strict=True)
    return sum(a != b for a, b in pairs), sum(a != b for a, b in stored)


def planned(
    taken: LogicSnapshot,
    catalogue: Catalogue,
    edits: dict[str, Json],
    counts: Counter[str],
) -> Plan | None:
    """The plan of those ``edits``, by ref, that are not refused."""
    while edits:
        try:
            return make_plan(taken, catalogue, change(*edits.values()), now_ms=NOW)
        except (CompileError, PlanError) as err:
            name = re.search(r"operation (\d+)|(0x[0-9A-F]+#\d+)", str(err))
            ref = name and (name[2] or list(edits)[int(name[1])])
            if ref not in edits:
                counts["plans refused as a whole"] += 1
                return None
            del edits[ref]
    return None


def _disable(rule: Json, _: list[Json]) -> Json | None:
    return edit(rule["ref"], disabled=not rule["disabled"])


def _delete(rule: Json, _: list[Json]) -> Json | None:
    return delete(rule["ref"]) if rule["ordinal"] % 3 == 0 else None


def _relink(rule: Json, others: list[Json]) -> Json | None:
    """Turn the links of a rule around, or give an unlinked rule the leaf of
    another rule of its module."""
    if rule["link"] is not None:
        op, members = rule["link"]["op"], rule["link"]["members"][::-1]
    else:
        linked_ones = [r["link"]["members"] for r in others if r["link"]]
        op, members = "and", linked_ones[0][:1] if linked_ones else []
    if not members or any("leaf" not in member for member in members):
        return None
    wanted = [{"leaf": m["leaf"], "negated": m["negated"]} for m in members]
    return edit(rule["ref"], link={"op": op, "members": wanted})


_CHANGES: tuple[Callable[[Json, list[Json]], Json | None], ...] = (
    _disable,
    _delete,
    _relink,
)


@_gated
def test_a_save_keeps_the_rules_of_a_real_capture() -> None:
    assert _SNAPSHOT is not None and _BUNDLE is not None
    taken = load_snapshot(Path(_SNAPSHOT).read_text(encoding="utf-8"))
    catalogue = extract_catalogue(Path(_BUNDLE).read_bytes())
    rows = taken.device_list["devices"]
    # A newer protocol has another container, which has no link table of this kind.
    macs = [row["macProd"] for row in rows if row["protocol"] < 25]
    counts: Counter[str] = Counter()

    saved = save(taken, catalogue, macs)
    assert lost(taken, saved, catalogue) == (0, 0)
    counts["rules"] = len(meaning(taken, catalogue))
    counts += count_changes(taken, saved, macs)

    live = taken
    for make_edit in _CHANGES:
        found = decode(live, catalogue, library="").document["conditions"]
        edits = {}
        for rule in found:
            others = [r for r in found if r["module"] == rule["module"]]
            if (operation := make_edit(rule, others)) is not None:
                edits[rule["ref"]] = operation
        if (made := planned(live, catalogue, edits, counts)) is None:
            continue
        counts["written plans"] += 1
        before, live = live, applied(live, made)
        written = written_macs(made)
        counts["planned operations"] += len(edits)
        for chosen in ([], _linked_rules(live, written)):
            after = save(live, catalogue, written, chosen)
            assert lost(live, after, catalogue) == (0, 0)
            counts += count_changes(live, after, written)
            counts["edited in the editor"] += len(chosen)
        try:
            back = restore(live, backup_of(made, before), catalogue)
        except (CompileError, PlanError):
            counts["restores refused"] += 1
            continue
        end = applied(live, back)
        after = save(end, catalogue, written_macs(back))
        assert lost(end, after, catalogue) == (0, 0)
        counts["restores"] += 1
    print(f"\n{dict(counts)}")
    assert counts["rules"] and counts["rules with moved indices"]
    assert counts["restores"] == counts["written plans"] > 0
