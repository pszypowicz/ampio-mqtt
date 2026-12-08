"""Designer's function catalogue, as the web bundle defines it, and its JSON form."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, TypeGuard

from ..errors import AmpioError

CATALOGUE_SCHEMA = "ampio-logic-catalogue/1"
EXTRACTOR = 4  # bump whenever extraction changes, so cached catalogues re-extract

# The sub-function enums that the module map and the trigger resolvers name.
SUB_FUNCTION_ENUM_NAMES = (
    "sub_function_in_out",
    "sub_function_lcd_type",
    "sub_function_thermostat",
    "sub_function_time",
    "sub_function_alarm",
    "sub_function_satel",
    "sub_function_amplifier",
    "sub_function_tuner",
    "sub_function_roller",
    "sub_function_screen",
    "sub_function_screen_mask",
    "sub_function_remote",
    "sub_function_warm_white",
)

# The names of `Catalogue.enums`, in the order the catalogue keeps them.
ENUM_NAMES = (
    "special_function",
    "action_id",
    "broadcast_table",
    "action_type",
    "data_type",
    "trigger_type",
    *SUB_FUNCTION_ENUM_NAMES,
)

# Each value kind a reader checks, as a message names it.
JSON_TYPES: Mapping[type, str] = {
    str: "a string",
    int: "an integer",
    bool: "a boolean",
    dict: "an object",
    list: "an array",
}


def is_kind[T](value: object, kind: type[T]) -> TypeGuard[T]:
    """Whether ``value`` is of ``kind``, where a bool is not an int.

    JSON and JavaScript booleans read as Python bools, which are ints.
    """
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


class CatalogueError(AmpioError):
    """Raised when a bundle or a catalogue file does not hold a readable catalogue."""


@dataclass(frozen=True, slots=True)
class BroadcastLayout:
    """Where a special function's io values sit in one broadcast type."""

    io_offset: int
    io_count: int
    data_type: str  # data-type member name
    start_byte: int | None = None


@dataclass(frozen=True, slots=True)
class TableLayout:
    """One broadcast type in a broadcast table, or in the fixed or generic set."""

    sf_id: int
    sub_sf_id: int
    io_offset: int
    io_count: int
    data_type: str


@dataclass(frozen=True, slots=True)
class SubFunction:
    """One sub-function of a special function."""

    name: str | None
    action_type: str | None  # action-type member name
    trigger_type: str | None  # trigger-type member name
    # None when the bundle gives the sub-function no broadcasts at all
    broadcasts: Mapping[int, BroadcastLayout] | None
    visual_type: str | None = None  # member name
    minimum: float | None = None
    maximum: float | None = None
    precision: int | None = None  # decimal places
    not_a_leaf: bool = False  # the sub-function gives no leaves
    desc_id: int | None = None  # description type of the pair (sf, this sub-function)


@dataclass(frozen=True, slots=True)
class SpecialFunction:
    """One entry of Designer's special-function table, keyed by its id."""

    name: str
    rw: str | None  # member name
    visual_type: str | None  # member name
    trigger_type: str | None  # trigger-type member name
    action_type: str | None  # action-type member name
    action_dst_raw: int | None
    fixed: bool
    generic: bool
    broadcasts: Mapping[int, BroadcastLayout]
    sub_functions: Mapping[int, SubFunction]
    unused: bool = False  # the function gives no leaves, nor do its sub-functions
    not_a_leaf: bool = False  # the function gives no leaves of its own
    minimum: float | None = None
    maximum: float | None = None
    precision: int | None = None  # decimal places
    desc_id: int | None = None  # description type of the pair (this function, 0)


@dataclass(frozen=True, slots=True)
class ActionId:
    """One action id: the raw destination and the function it drives."""

    name: str  # action-id member name
    raw_dst: int
    sf_id: int
    action_type: str  # action-type member name


@dataclass(frozen=True, slots=True)
class ActionFallback:
    """The special function that owns a raw action destination."""

    sf_id: int
    action_type: str  # action-type member name


@dataclass(frozen=True, slots=True)
class FunctionEntry:
    """One entry of Designer's function table, keyed by its uuid."""

    type: int  # the action-type value, or the literal number the entry gives
    func: int
    f_no: tuple[int, ...]
    fun_name: str
    sub_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Catalogue:
    """Designer's function catalogue, read from one web bundle.

    Every mapping is a plain ``dict``. An int-keyed mapping is ordered by
    ascending key. A string-keyed mapping keeps the order of the bundle's
    source.
    """

    bundle_sha256: str
    extractor: int  # the EXTRACTOR version that read the bundle
    designer_version: str | None
    special_functions: Mapping[int, SpecialFunction]
    broadcast_tables: Mapping[int, Mapping[int, TableLayout]]
    fixed_broadcasts: Mapping[int, TableLayout]
    generic_broadcasts: Mapping[int, TableLayout]
    action_ids: Mapping[int, ActionId]
    action_fallback: Mapping[int, ActionFallback]
    functions: Mapping[str, FunctionEntry]
    # Each action type's function labels by function id, in switch order.
    function_labels: Mapping[str, Mapping[int, str]]
    # Enums by name for code that names members, in the order of
    # `ENUM_NAMES`. Each maps a member name to its value.
    enums: Mapping[str, Mapping[str, int]]


def desc_id(catalogue: Catalogue, sf_id: int, sub_id: int) -> int | None:
    """The description type of the exact pair (special function, sub-function).

    A special function's own type belongs to the pair (sf, 0), and a
    sub-function 0 that carries its own type replaces it. A pair without a
    type gives None, whatever its parent function carries.
    """
    sf = catalogue.special_functions.get(sf_id)
    if sf is None:
        return None
    sub = sf.sub_functions.get(sub_id)
    if sub is not None and sub.desc_id:
        return sub.desc_id
    return (sf.desc_id or None) if sub_id == 0 else None


def broadcast_set(
    special_functions: Mapping[int, SpecialFunction],
    chosen: Callable[[SpecialFunction], bool],
) -> dict[int, TableLayout]:
    """The top-level broadcasts of the chosen special functions, by type.

    The special functions and their broadcasts are walked in ascending order,
    and a later special function overwrites an earlier one on a type.
    """
    found: dict[int, TableLayout] = {}
    for sf_id, sf in special_functions.items():
        if not chosen(sf):
            continue
        for br_type, layout in sf.broadcasts.items():
            found[br_type] = TableLayout(
                sf_id, 0, layout.io_offset, layout.io_count, layout.data_type
            )
    return dict(sorted(found.items()))


def action_fallback(
    special_functions: Mapping[int, SpecialFunction],
) -> dict[int, ActionFallback]:
    """The special function of each raw action destination, by destination.

    The special functions are walked in ascending id order, and a later
    special function overwrites an earlier one on a destination.
    """
    fallback: dict[int, ActionFallback] = {}
    for sf_id, sf in special_functions.items():
        destination, action_type = sf.action_dst_raw, sf.action_type
        if destination is None or action_type is None:
            continue
        fallback[destination] = ActionFallback(sf_id, action_type)
    return dict(sorted(fallback.items()))


def dump_catalogue(catalogue: Catalogue) -> str:
    """The catalogue as JSON text in the ``ampio-logic-catalogue/1`` form.

    An int key becomes its decimal string, a dataclass an object with the
    field names, and a tuple an array. Every mapping keeps its order.
    """
    # The schema and the extractor version lead the document. The extractor
    # key that `asdict` repeats keeps this first place.
    document = {
        "schema": CATALOGUE_SCHEMA,
        "extractor": catalogue.extractor,
        **asdict(catalogue),
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def load_catalogue(text: str) -> Catalogue:
    """Read a catalogue from its JSON text.

    Raises :class:`CatalogueError` when the text is not JSON, holds a lone
    surrogate, names a schema other than ``ampio-logic-catalogue/1``, lacks a
    field, holds a field of the wrong JSON type, or holds a key that is not a
    decimal integer where the form has an int key. It also raises for an
    ``extractor`` other than :data:`EXTRACTOR`, because another extractor
    version reads other fields. It raises when the fixed broadcasts, the
    generic broadcasts or the action fallback differ from what the special
    functions give. A field the form does not define
    is ignored.
    """
    return load_document(_document(text))


def _document(text: str) -> dict[str, Any]:
    """The JSON object in ``text``, which UTF-8 can encode."""
    try:
        document = json.loads(text)
    except (ValueError, RecursionError) as err:
        raise CatalogueError("the catalogue is not JSON") from err
    if not isinstance(document, dict):
        raise CatalogueError("a catalogue is a JSON object")
    try:
        json.dumps(document, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as err:
        raise CatalogueError("the catalogue holds a lone surrogate") from err
    return document


def load_document(document: Mapping[str, Any]) -> Catalogue:
    """Read a catalogue from its decoded JSON object, as :func:`load_catalogue` does."""
    schema = document.get("schema")
    if schema != CATALOGUE_SCHEMA:
        raise CatalogueError(
            f"unknown catalogue schema {schema!r}, expected {CATALOGUE_SCHEMA!r}"
        )
    extractor = _field(document, "extractor", "", _INT)
    if extractor != EXTRACTOR:
        raise CatalogueError(
            f"the catalogue was read by extractor {extractor}, "
            f"and this library reads extractor {EXTRACTOR}"
        )
    catalogue = Catalogue(
        bundle_sha256=_field(document, "bundle_sha256", "", _STR),
        extractor=extractor,
        designer_version=_field(document, "designer_version", "", _OPTIONAL_STR),
        special_functions=_field(document, "special_functions", "", _SPECIALS),
        broadcast_tables=_field(document, "broadcast_tables", "", _TABLES),
        fixed_broadcasts=_field(document, "fixed_broadcasts", "", _TABLE),
        generic_broadcasts=_field(document, "generic_broadcasts", "", _TABLE),
        action_ids=_field(document, "action_ids", "", _by_int(_action_id)),
        action_fallback=_field(
            document, "action_fallback", "", _by_int(_fallback_entry)
        ),
        functions=_field(document, "functions", "", _by_str(_function)),
        function_labels=_field(document, "function_labels", "", _by_str(_by_int(_STR))),
        enums=_field(document, "enums", "", _enums),
    )
    specials = catalogue.special_functions
    if (
        catalogue.fixed_broadcasts != broadcast_set(specials, lambda sf: sf.fixed)
        or catalogue.generic_broadcasts
        != broadcast_set(specials, lambda sf: sf.generic)
        or catalogue.action_fallback != action_fallback(specials)
    ):
        raise CatalogueError(
            "the catalogue's derived sets differ from its special functions"
        )
    return catalogue


type _Read[T] = Callable[[object, str], T]


def _typed[T](value: object, kind: type[T], path: str) -> T:
    if is_kind(value, kind):
        return value
    raise CatalogueError(f"the catalogue field {path} is not {JSON_TYPES[kind]}")


def _field[T](fields: Mapping[str, Any], key: str, path: str, read: _Read[T]) -> T:
    """The field ``key`` of the object at ``path``, read by ``read``."""
    path = f"{path}.{key}" if path else key
    if key not in fields:
        raise CatalogueError(f"the catalogue lacks the field {path}")
    return read(fields[key], path)


def _of[T](kind: type[T]) -> _Read[T]:
    return lambda value, path: _typed(value, kind, path)


def _nullable[T](read: _Read[T]) -> _Read[T | None]:
    return lambda value, path: None if value is None else read(value, path)


def _tuple_of[T](read: _Read[T]) -> _Read[tuple[T, ...]]:
    def tuple_of(value: object, path: str) -> tuple[T, ...]:
        items = _typed(value, list, path)
        return tuple(read(item, f"{path}.{i}") for i, item in enumerate(items))

    return tuple_of


def _by_int[T](read: _Read[T]) -> _Read[dict[int, T]]:
    """A reader of an int-keyed mapping, which orders it by ascending key."""

    def by_int(value: object, path: str) -> dict[int, T]:
        entries: dict[int, T] = {}
        for key, item in _typed(value, dict, path).items():
            entries[_int_key(key, path)] = read(item, f"{path}.{key}")
        return dict(sorted(entries.items()))

    return by_int


def _int_key(key: str, path: str) -> int:
    """The int that ``str()`` writes as ``key``."""
    try:
        value: int | None = int(key)
    except ValueError:
        value = None
    if value is None or str(value) != key:
        raise CatalogueError(
            f"the catalogue key {key!r} in {path} is not a decimal integer"
        )
    return value


def _by_str[T](read: _Read[T]) -> _Read[dict[str, T]]:
    """A reader of a string-keyed mapping, which keeps the order of the text."""

    def by_str(value: object, path: str) -> dict[str, T]:
        entries = _typed(value, dict, path)
        return {key: read(item, f"{path}.{key}") for key, item in entries.items()}

    return by_str


def _number(value: object, path: str) -> float:
    if is_kind(value, int) or is_kind(value, float):
        return value
    raise CatalogueError(f"the catalogue field {path} is not a number")


_STR = _of(str)
_INT = _of(int)
_BOOL = _of(bool)
_OPTIONAL_STR = _nullable(_STR)
_OPTIONAL_INT = _nullable(_INT)
_OPTIONAL_NUMBER = _nullable(_number)


def _broadcast_layout(value: object, path: str) -> BroadcastLayout:
    fields = _typed(value, dict, path)
    return BroadcastLayout(
        io_offset=_field(fields, "io_offset", path, _INT),
        io_count=_field(fields, "io_count", path, _INT),
        data_type=_field(fields, "data_type", path, _STR),
        start_byte=_field(fields, "start_byte", path, _OPTIONAL_INT),
    )


def _table_layout(value: object, path: str) -> TableLayout:
    fields = _typed(value, dict, path)
    return TableLayout(
        sf_id=_field(fields, "sf_id", path, _INT),
        sub_sf_id=_field(fields, "sub_sf_id", path, _INT),
        io_offset=_field(fields, "io_offset", path, _INT),
        io_count=_field(fields, "io_count", path, _INT),
        data_type=_field(fields, "data_type", path, _STR),
    )


_BROADCASTS = _by_int(_broadcast_layout)
_TABLE = _by_int(_table_layout)
_TABLES = _by_int(_TABLE)


def _sub_function(value: object, path: str) -> SubFunction:
    fields = _typed(value, dict, path)
    return SubFunction(
        name=_field(fields, "name", path, _OPTIONAL_STR),
        action_type=_field(fields, "action_type", path, _OPTIONAL_STR),
        trigger_type=_field(fields, "trigger_type", path, _OPTIONAL_STR),
        broadcasts=_field(fields, "broadcasts", path, _nullable(_BROADCASTS)),
        visual_type=_field(fields, "visual_type", path, _OPTIONAL_STR),
        minimum=_field(fields, "minimum", path, _OPTIONAL_NUMBER),
        maximum=_field(fields, "maximum", path, _OPTIONAL_NUMBER),
        precision=_field(fields, "precision", path, _OPTIONAL_INT),
        not_a_leaf=_field(fields, "not_a_leaf", path, _BOOL),
        desc_id=_field(fields, "desc_id", path, _OPTIONAL_INT),
    )


def _special_function(value: object, path: str) -> SpecialFunction:
    fields = _typed(value, dict, path)
    return SpecialFunction(
        name=_field(fields, "name", path, _STR),
        rw=_field(fields, "rw", path, _OPTIONAL_STR),
        visual_type=_field(fields, "visual_type", path, _OPTIONAL_STR),
        trigger_type=_field(fields, "trigger_type", path, _OPTIONAL_STR),
        action_type=_field(fields, "action_type", path, _OPTIONAL_STR),
        action_dst_raw=_field(fields, "action_dst_raw", path, _OPTIONAL_INT),
        fixed=_field(fields, "fixed", path, _BOOL),
        generic=_field(fields, "generic", path, _BOOL),
        broadcasts=_field(fields, "broadcasts", path, _BROADCASTS),
        sub_functions=_field(fields, "sub_functions", path, _by_int(_sub_function)),
        unused=_field(fields, "unused", path, _BOOL),
        not_a_leaf=_field(fields, "not_a_leaf", path, _BOOL),
        minimum=_field(fields, "minimum", path, _OPTIONAL_NUMBER),
        maximum=_field(fields, "maximum", path, _OPTIONAL_NUMBER),
        precision=_field(fields, "precision", path, _OPTIONAL_INT),
        desc_id=_field(fields, "desc_id", path, _OPTIONAL_INT),
    )


_SPECIALS = _by_int(_special_function)


def _action_id(value: object, path: str) -> ActionId:
    fields = _typed(value, dict, path)
    return ActionId(
        name=_field(fields, "name", path, _STR),
        raw_dst=_field(fields, "raw_dst", path, _INT),
        sf_id=_field(fields, "sf_id", path, _INT),
        action_type=_field(fields, "action_type", path, _STR),
    )


def _fallback_entry(value: object, path: str) -> ActionFallback:
    fields = _typed(value, dict, path)
    return ActionFallback(
        sf_id=_field(fields, "sf_id", path, _INT),
        action_type=_field(fields, "action_type", path, _STR),
    )


def _function(value: object, path: str) -> FunctionEntry:
    fields = _typed(value, dict, path)
    return FunctionEntry(
        type=_field(fields, "type", path, _INT),
        func=_field(fields, "func", path, _INT),
        f_no=_field(fields, "f_no", path, _tuple_of(_INT)),
        fun_name=_field(fields, "fun_name", path, _STR),
        sub_names=_field(fields, "sub_names", path, _tuple_of(_STR)),
    )


def _enums(value: object, path: str) -> dict[str, dict[str, int]]:
    """The enums, in the order of ``ENUM_NAMES``."""
    fields = _typed(value, dict, path)
    members = _by_str(_INT)
    return {name: _field(fields, name, path, members) for name in ENUM_NAMES}
