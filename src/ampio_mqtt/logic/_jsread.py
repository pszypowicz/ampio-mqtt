"""A no-eval reader for the literals in a minified JavaScript bundle.

The reader accepts a fixed literal subset and resolves enum members and
constant references by name. It never executes the text.
"""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
from types import MappingProxyType
from typing import Any, NamedTuple

MAX_DEPTH = 64  # nesting of objects and arrays
MAX_REFERENCES = 8  # chain of constant references

# Number.MAX_SAFE_INTEGER. An integer within it has the same value in Python
# and as a JavaScript number.
_MAX_SAFE_INTEGER = 2**53 - 1

_ID = r"[A-Za-z_$][A-Za-z0-9_$]*"
_WS = r"[ \t\n\r]*"
_INTEGER = r"(?:0|[1-9][0-9]*)"
_STRING = r'"(?:[^"\\\n\r]|\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4}|x[0-9A-Fa-f]{2}))*"'

_IDENTIFIER = re.compile(_ID)
_INTEGER_KEY = re.compile(_INTEGER)
_NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", re.ASCII)
_HEX = re.compile(r"[0-9A-Fa-f]*")
_BOOLEAN = re.compile(rf"!{_WS}([01])(?![A-Za-z0-9_$.])")
_VOID = re.compile(r"void[ \t\n\r]+0(?![A-Za-z0-9_$.])")
_SURROGATE = re.compile("[\ud800-\udfff]")

# `(P=>(P[P.NAME=VALUE]="NAME",...,P))(VAR||{})`, as TypeScript compiles a
# numeric enum, and `(P=>(P.NAME="value",...,P))(VAR||{})` for a string enum.
_NUMERIC_ENUM = re.compile(
    rf"\((?P<p>{_ID})=>\((?P<members>(?:(?P=p)\[(?P=p)\.(?P<name>{_ID})="
    rf'-?{_INTEGER}\]="(?P=name)",)+)(?P=p)\)\)\((?P<var>{_ID})\|\|\{{\}}\)'
)
_STRING_ENUM = re.compile(
    rf"\((?P<p>{_ID})=>\((?P<members>(?:(?P=p)\.{_ID}={_STRING},)+)"
    rf"(?P=p)\)\)\((?P<var>{_ID})\|\|\{{\}}\)"
)
_NUMERIC_MEMBER = re.compile(rf'{_ID}\[{_ID}\.({_ID})=(-?{_INTEGER})\]="{_ID}",')
_STRING_MEMBER = re.compile(rf"{_ID}\.({_ID})=({_STRING}),")

_CONSTANT = re.compile(
    rf"(?:,|(?<![A-Za-z0-9_$])(?:const|let|var)[ \t\n\r]){_WS}({_ID}){_WS}="
    rf"{_WS}(?=[{{\[])"
)
# The start of an assigned or written name. The first alternative refuses a
# start inside a name or after a dot with its first lookbehind. Its second
# lookbehind admits only the start of the text, whitespace, or a character that
# can come before an assignment target in valid JavaScript, which includes the
# "*" of `yield*NAME=1`. The second alternative admits a name right after a
# spread of exactly three dots, as in `[...NAME=x]` and `[...NAME.k=x]`. A
# single dot still makes a member write on the name before it. A name in a
# string or a comment after one of these still matches, so the scan errs toward
# a refusal. Each lookbehind tests a fixed width, so the scans stay linear.
_TARGET = r"(?:(?<![\w$.])(?<![^\s,;(){}\[\]:?=>/*])|(?<=\.\.\.))"
# Every assignment of a name, whatever value follows. Each match of `_CONSTANT`
# must also match here, so a name with a literal site counts at least once.
_ASSIGNMENT = re.compile(rf"{_TARGET}({_ID}){_WS}=(?![=>])")

# The writes to a name other than a plain assignment. Group 1 is the name.
# `_COMPOUND` is an assignment operator without its final "=", and `_PART` one
# member access. A member name follows its dot directly, as a minifier writes
# it. A name after a gap can start a match of its own, so a chain that took a
# gap after the dot would be walked again from each such name. A computed key
# is on one line and holds at most one level of nested brackets. A shorter
# name, gap or key never completes a match, so those quantifiers are
# possessive. `Object` and `delete` come before their lookbehind, so the
# search can skip ahead to the literal. Each of them starts an expression, and
# an operator such as "&&" or "!" can come before an expression. Their
# lookbehinds refuse a name character, a quote, a backtick, "#" and "\". After
# a name character the word ends a longer name, and after the others it is in a
# string or a private name. The lookbehind of `delete` also refuses a dot,
# which makes the word a method name. A dot can come before `Object`, as in
# `globalThis.Object`.
#
# An increment or a decrement can apply to an operand after any operator, as in
# `n&&NAME.x++`. So the lookbehind of its name refuses only the characters of
# `_NO_EXPRESSION` and a dot, and admits a spread of exactly three dots. A line
# break before a postfix "++" or "--" ends the statement, so only spaces and
# tabs come before that operator. A prefix "++" or "--" also starts an
# expression, and it comes before its lookbehinds for the same skip. Its first
# lookbehind refuses the characters of `_NO_EXPRESSION` and the sign of the
# operator, because JavaScript reads `a+++b` as `a++ + b`. A keyword of
# `_KEYWORDS` is the exception, because an expression can follow it with no
# space, as in `return++x`. Each keyword has two fixed-width lookbehinds of its
# own. The second refuses the keyword when a name character, a quote, a
# backtick, "#", "\" or a dot comes before it, as in `xreturn++y`.
_NO_EXPRESSION = r"""\w$"'`#\\"""
_NAME = r"[A-Za-z_$][A-Za-z0-9_$]*+"
_GAP = r"[ \t\n\r]*+"
_COMPOUND = r"(?:[-+*/%&|^]|\*\*|<<|>>>?|&&|\|\||\?\?)"
_KEY = r"\[(?:[^\[\]\n\r]++|\[[^\[\]\n\r]*+\])*+\]"
_PART = rf"(?:{_GAP}\.{_NAME}|{_GAP}{_KEY})"
_OPERAND = rf"(?:(?<![{_NO_EXPRESSION}.])|(?<=\.\.\.))"
_KEYWORDS = (
    "await",
    "case",
    "delete",
    "do",
    "else",
    "in",
    "instanceof",
    "new",
    "of",
    "return",
    "throw",
    "typeof",
    "void",
    "yield",
)


def _prefix(operator: str) -> str:
    """A prefix ``operator``, ``++`` or ``--``, with the lookbehinds that
    admit it."""
    sign = re.escape(operator[0])
    literal = sign * 2
    after_keyword = "".join(
        rf"|(?<={word}{literal})(?<![{_NO_EXPRESSION}.]{word}{literal})"
        for word in _KEYWORDS
    )
    return rf"{literal}(?:(?<![{_NO_EXPRESSION}{sign}]{literal}){after_keyword})"


_WRITES = (
    # `NAME.x=`, `NAME[k]+=`, `NAME.x[k].y??=`, and `NAME+=` on the name itself
    re.compile(
        rf"{_TARGET}({_NAME})(?:{_PART}++{_GAP}{_COMPOUND}?|{_GAP}{_COMPOUND})"
        rf"=(?![=>])"
    ),
    # `NAME++`, `NAME.x[k] --`
    re.compile(rf"{_OPERAND}({_NAME}){_PART}*+[ \t]*+(?:\+\+|--)"),
    # `++NAME`, `--NAME[k].y`, `++(NAME.x)`
    re.compile(rf"(?:{_prefix('++')}|{_prefix('--')})[ \t\n\r(]*+({_NAME})"),
    re.compile(
        rf"Object(?<![{_NO_EXPRESSION}]Object){_GAP}\.{_GAP}"
        rf"(?:assign|defineProperties|defineProperty|setPrototypeOf)"
        rf"{_GAP}\({_GAP}({_NAME})"
    ),
    re.compile(
        rf"delete(?<![{_NO_EXPRESSION}.]delete)[ \t\n\r(]++({_NAME}){_GAP}[.\[]"
    ),
)

_WHITESPACE = frozenset(" \t\n\r")
_DECLARATIONS = ("var", "let", "const")
_CONSTANT_ENDS = frozenset(",;})")
_DIGITS = frozenset("0123456789")
_IDENTIFIER_START = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$")
_IDENTIFIER_PART = _IDENTIFIER_START | _DIGITS
_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_HEX_WIDTHS = {"u": 4, "x": 2}

# The words the reader refuses where a reference is expected: the reserved
# words of strict-mode module code and the names of the global values.
_RESERVED = frozenset(
    {
        "arguments",
        "await",
        "break",
        "case",
        "catch",
        "class",
        "const",
        "continue",
        "debugger",
        "default",
        "delete",
        "do",
        "else",
        "enum",
        "eval",
        "export",
        "extends",
        "false",
        "finally",
        "for",
        "function",
        "if",
        "implements",
        "import",
        "in",
        "instanceof",
        "interface",
        "let",
        "new",
        "null",
        "package",
        "private",
        "protected",
        "public",
        "return",
        "static",
        "super",
        "switch",
        "this",
        "throw",
        "true",
        "try",
        "typeof",
        "var",
        "void",
        "while",
        "with",
        "yield",
        "undefined",
        "NaN",
        "Infinity",
    }
)

_PRECEDENCE = {"|": 1, "<<": 2, "+": 3, "-": 3, "*": 4}

_SHOWN = 40  # characters of the input that a reason quotes


class ReaderError(Exception):
    """The text at ``offset`` is outside the literal subset the reader accepts."""

    def __init__(self, offset: int, reason: str) -> None:
        super().__init__(f"{reason} at character {offset}")
        self.offset = offset
        self.reason = reason


@dataclass(frozen=True, slots=True)
class EnumRef:
    """A reference to a member of a compiled enum, resolved to its value."""

    enum: str  # the enum's variable in this text
    member: str
    value: int | str


class _Resolved(NamedTuple):
    """A constant's value, and how far its read reached below the reference."""

    value: Any
    height: int  # nesting levels the value adds
    length: int  # constants on the chain, the constant itself included


def _shown(text: str) -> str:
    """``text`` for a reason that quotes it: at most 40 characters, then "..."."""
    return text if len(text) <= _SHOWN else text[:_SHOWN] + "..."


def _safe_integer(text: str) -> int | None:
    """The value of a decimal integer, or None outside the safe range."""
    number = float(text)
    return int(number) if abs(number) <= _MAX_SAFE_INTEGER else None


def _int32(value: int) -> int:
    """JavaScript ToInt32: the value modulo 2**32, as a signed integer."""
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def _decode_string(text: str, start: int) -> tuple[str, int]:
    """The double-quoted string at ``start``, and the offset just past it.

    A surrogate pair combines into one character, as in UTF-16. A surrogate
    outside a pair raises :class:`ReaderError`.
    """
    parts: list[str] = []
    i = start + 1
    while True:
        char = text[i : i + 1]
        if char == '"':
            break
        if char in ("", "\n", "\r"):
            raise ReaderError(start, "unterminated string")
        if char != "\\":
            parts.append(char)
            i += 1
            continue
        escape = text[i + 1 : i + 2]
        if escape in _ESCAPES:
            parts.append(_ESCAPES[escape])
            i += 2
            continue
        width = _HEX_WIDTHS.get(escape, 0)
        digits = text[i + 2 : i + 2 + width]
        if not width or len(digits) != width or not _HEX.fullmatch(digits):
            raise ReaderError(i, "unsupported escape")
        parts.append(chr(int(digits, 16)))
        i += 2 + width
    value = "".join(parts)
    if _SURROGATE.search(value):
        try:
            value = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
        except UnicodeDecodeError:
            raise ReaderError(start, "lone surrogate") from None
    return value, i + 1


def _enum_members(text: str, enum: re.Match[str]) -> dict[str, int | str] | None:
    """The members of a matched enum, or None when it is not an enum.

    A repeated member, a numeric value outside the safe range and a string
    value with a lone surrogate break the enum grammar.
    """
    members: dict[str, int | str] = {}
    start, end = enum.span("members")
    if enum.re is _NUMERIC_ENUM:
        for member in _NUMERIC_MEMBER.finditer(text, start, end):
            value = _safe_integer(member[2])
            if value is None or member[1] in members:
                return None
            members[member[1]] = value
    else:
        for member in _STRING_MEMBER.finditer(text, start, end):
            if member[1] in members:
                return None
            try:
                members[member[1]] = _decode_string(text, member.start(2))[0]
            except ReaderError:
                return None
    return members


def _skip_back(text: str, end: int) -> int:
    """The offset where the run of whitespace that ends at ``end`` starts."""
    while end > 0 and text[end - 1] in _WHITESPACE:
        end -= 1
    return end


def _declares(text: str, start: int, name: str) -> bool:
    """Whether a declaration assigns the value at ``start`` to ``name``.

    The text before ``start`` must read ``name=`` after ``var``, ``let`` or
    ``const`` and whitespace, or after a comma. Whitespace may also stand
    between the name, the "=" and the value.
    """
    equals = _skip_back(text, start)
    if text[equals - 1 : equals] != "=":
        return False
    end = _skip_back(text, equals - 1)
    begin = end - len(name)
    if not text.endswith(name, 0, end) or text[begin - 1 : begin] in _IDENTIFIER_PART:
        return False
    before = _skip_back(text, begin)
    if text[before - 1 : before] == ",":
        return True
    return before < begin and any(
        text.endswith(word, 0, before)
        and text[before - len(word) - 1 : before - len(word)] not in _IDENTIFIER_PART
        for word in _DECLARATIONS
    )


class BundleText:
    """One bundle's text, with its enums collected and its constants indexed.

    Raises :class:`ReaderError` when two enums have the same variable. A
    constant read more than once gives the same object each time, so the
    values a read returns are shared between reads. Callers must treat every
    returned value as read-only.

    A name is written when the text holds a member write to it with any
    assignment operator, a compound assignment to it, a ``delete`` of one of
    its members, or ``Object.assign``, ``Object.defineProperty``,
    ``Object.defineProperties`` or ``Object.setPrototypeOf`` with it as the
    first argument. The text changes a constant when it writes to it. It
    changes an enum when it writes to it, assigns it more than once, or passes
    it to an enum IIFE that the collector does not take. A read refuses a
    changed constant or enum.

    The collector takes an enum IIFE ``(P=>(...))(VAR||{})`` only as the value
    that ``var``, ``let``, ``const`` or a comma assigns to that same VAR.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        enums: dict[str, Mapping[str, int | str]] = {}
        self._enum_starts: dict[str, int] = {}
        found = chain(_NUMERIC_ENUM.finditer(text), _STRING_ENUM.finditer(text))
        passed: list[str] = []  # the variables of the IIFEs not taken
        for enum in sorted(found, key=lambda match: match.start()):
            members = None
            if _declares(text, enum.start(), enum["var"]):
                members = _enum_members(text, enum)
            if members is None:
                passed.append(enum["var"])
                continue
            if enum["var"] in enums:
                raise ReaderError(
                    enum.start(),
                    f"a second enum on the variable {_shown(enum['var'])}",
                )
            enums[enum["var"]] = MappingProxyType(members)
            self._enum_starts[enum["var"]] = enum.start()
        self._enums: Mapping[str, Mapping[str, int | str]] = MappingProxyType(enums)
        # An IIFE the collector does not take still sets members on its variable.
        self._passed = frozenset(var for var in passed if var in enums)
        sites: dict[str, list[int]] = {}
        self._starts: list[int] = []
        self._start_names: list[str] = []
        for constant in _CONSTANT.finditer(text):
            sites.setdefault(constant[1], []).append(constant.end())
            self._starts.append(constant.end())
            self._start_names.append(constant[1])
        self._sites = {name: tuple(offsets) for name, offsets in sites.items()}
        self._assignments = Counter(match[1] for match in _ASSIGNMENT.finditer(text))
        self._written = frozenset(
            match[1] for pattern in _WRITES for match in pattern.finditer(text)
        )
        self._resolved: dict[str, _Resolved] = {}

    @property
    def enums(self) -> Mapping[str, Mapping[str, int | str]]:
        """Every collected enum: variable -> member -> value."""
        return self._enums

    def enum_with_member(self, member: str) -> str:
        """The variable of the one enum that has ``member``.

        Raises :class:`ReaderError` when no enum or several enums have it, or
        when the text changes that enum.
        """
        owners = [var for var, members in self._enums.items() if member in members]
        if not owners:
            raise ReaderError(0, f"no enum has the member {_shown(member)}")
        if len(owners) > 1:
            raise ReaderError(
                self._enum_starts[owners[1]],
                f"enums {_shown(', '.join(owners))} have the member {_shown(member)}",
            )
        self._refuse_changed_enum(owners[0], self._enum_starts[owners[0]])
        return owners[0]

    def enums_with_members(
        self, members: Sequence[str], *, exact: bool = False
    ) -> tuple[str, ...]:
        """The variables of every enum that has all of ``members``, or exactly
        ``members`` when ``exact``, in source order.

        Raises :class:`ReaderError` when no enum has them, or when the text
        changes one that does.
        """
        wanted = set(members)
        owners = tuple(
            var
            for var, found in self._enums.items()
            if (set(found) == wanted if exact else wanted <= set(found))
        )
        if not owners:
            listed = ", ".join(members)
            which = "exactly the members" if exact else "the members"
            raise ReaderError(0, f"no enum has {which} {_shown(listed)}")
        for var in owners:
            self._refuse_changed_enum(var, self._enum_starts[var])
        return owners

    def _refuse_written(self, kind: str, name: str, at: int) -> None:
        """Raise :class:`ReaderError` at ``at`` when the text writes to ``name``."""
        if name in self._written:
            raise ReaderError(
                at, f"{kind} {_shown(name)} is written outside its definition"
            )

    def _refuse_changed_enum(self, enum: str, at: int) -> None:
        """Raise :class:`ReaderError` at ``at`` when the text changes ``enum``."""
        assignments = self._assignments[enum]
        if assignments > 1:
            raise ReaderError(
                at, f"enum {_shown(enum)} is assigned {assignments} times"
            )
        if enum in self._passed:
            raise ReaderError(
                at, f"enum {_shown(enum)} is changed outside its definition"
            )
        self._refuse_written("enum", enum, at)

    def constant_sites(self, name: str) -> tuple[int, ...]:
        """The value offsets of each definition of ``name``, ascending."""
        return self._sites.get(name, ())

    def constant_at(self, offset: int) -> tuple[str, int]:
        """The name and value offset of the nearest constant at or before ``offset``.

        Raises :class:`ReaderError` when no constant starts there or before.
        """
        index = bisect_right(self._starts, offset) - 1
        if index < 0:
            raise ReaderError(offset, "no constant starts at or before this offset")
        return self._start_names[index], self._starts[index]

    def read_literal(self, start: int) -> tuple[Any, int]:
        """The literal at ``start``, and the offset just past it.

        Raises :class:`ReaderError` for text outside the literal subset, and
        for a reference to a changed constant or enum.
        """
        if not 0 <= start <= len(self._text):
            raise ReaderError(start, "offset outside the text")
        reader = _Reader(self, start)
        value = reader.value()
        return value, reader.position

    def read_constant(self, name: str) -> Any:
        """The value of the constant ``name``.

        Raises :class:`ReaderError` unless ``name`` is assigned exactly once, by
        an object or array literal that ends its definition. Also raises when
        the text writes to ``name``, and for a value outside the literal subset
        or a reference to a changed constant or enum. Without one literal
        assignment, or for a written ``name``, the error is at character 0.
        """
        return _Reader(self, 0).constant(name, 0)


class _Reader:
    """One read: the position, the nesting and the constants being resolved."""

    def __init__(self, bundle: BundleText, position: int) -> None:
        self._bundle = bundle
        self._text = bundle._text
        self.position = position
        self._depth = 0
        self._deepest = 0
        self._resolving: list[str] = []
        self._longest = 0

    def value(self) -> Any:
        """Read one value."""
        i = self._peek()
        char = self._char(i)
        if char == "{":
            return self._object(i)
        if char == "[":
            return self._array(i)
        if char == '"':
            value, self.position = _decode_string(self._text, i)
            return value
        if char == "!":
            return self._boolean(i)
        void = _VOID.match(self._text, i)
        if void is not None:
            self.position = void.end()
            return None
        if char in _IDENTIFIER_START:
            name = self._reference(i)
            if self._char(self._peek()) != ".":
                return self.constant(name, i)
            return self._climb(self._member(name, i), 0)
        return self._climb(self._operand(), 0)

    def constant(self, name: str, at: int) -> Any:
        """Resolve the constant ``name``, referenced at ``at``."""
        if name in self._resolving:
            raise ReaderError(at, f"reference cycle through {_shown(name)}")
        resolved = self._bundle._resolved.get(name)
        if resolved is None:
            resolved = self._resolve(name, at)
            self._bundle._resolved[name] = resolved
        if self._depth + resolved.height > MAX_DEPTH:
            raise ReaderError(at, f"nesting deeper than {MAX_DEPTH}")
        chain_length = len(self._resolving) + resolved.length
        if chain_length > MAX_REFERENCES:
            raise ReaderError(at, f"reference chain longer than {MAX_REFERENCES}")
        self._deepest = max(self._deepest, self._depth + resolved.height)
        self._longest = max(self._longest, chain_length)
        return resolved.value

    def _resolve(self, name: str, at: int) -> _Resolved:
        """Read the value at the one definition site of ``name``."""
        assignments = self._bundle._assignments[name]
        if assignments != 1:
            raise ReaderError(
                at, f"constant {_shown(name)} defined {assignments} times"
            )
        sites = self._bundle.constant_sites(name)
        if not sites:
            raise ReaderError(
                at, f"constant {_shown(name)} is not an object or array literal"
            )
        self._bundle._refuse_written("constant", name, at)
        if len(self._resolving) == MAX_REFERENCES:
            raise ReaderError(at, f"reference chain longer than {MAX_REFERENCES}")
        saved = self.position, self._deepest, self._longest
        self._resolving.append(name)
        self.position, self._deepest = sites[0], self._depth
        self._longest = len(self._resolving)
        value = self.value()
        end = self._peek()
        if self._char(end) and self._char(end) not in _CONSTANT_ENDS:
            raise ReaderError(
                end, f"constant {_shown(name)} continues past its literal"
            )
        self._resolving.pop()
        resolved = _Resolved(
            value,
            self._deepest - self._depth,
            self._longest - len(self._resolving),
        )
        self.position, self._deepest, self._longest = saved
        return resolved

    def _peek(self) -> int:
        """The offset of the next character that is not whitespace."""
        i = self.position
        while i < len(self._text) and self._text[i] in _WHITESPACE:
            i += 1
        return i

    def _char(self, i: int) -> str:
        return self._text[i : i + 1]

    def _unexpected(self, i: int) -> ReaderError:
        if i >= len(self._text):
            return ReaderError(i, "unexpected end of text")
        return ReaderError(i, f"unexpected token {self._text[i]!r}")

    def _expect(self, char: str) -> None:
        i = self._peek()
        if self._char(i) != char:
            raise self._unexpected(i)
        self.position = i + 1

    def _closes(self, close: str) -> bool:
        """Consume ``close`` when it is the next token."""
        i = self._peek()
        if self._char(i) != close:
            return False
        self.position = i + 1
        return True

    def _separator(self, close: str) -> bool:
        """Consume a comma (True) or ``close`` (False)."""
        if self._closes(","):
            return True
        if self._closes(close):
            return False
        raise self._unexpected(self._peek())

    def _enter(self, at: int) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise ReaderError(at, f"nesting deeper than {MAX_DEPTH}")
        self._deepest = max(self._deepest, self._depth)

    def _object(self, at: int) -> dict[int | str, Any]:
        self._enter(at)
        self.position = at + 1
        entries: dict[int | str, Any] = {}
        # JavaScript names a property by the string form of its key.
        names: set[str] = set()
        if not self._closes("}"):
            self._entry(entries, names)
            while self._separator("}"):
                self._entry(entries, names)
        self._depth -= 1
        return entries

    def _entry(self, entries: dict[int | str, Any], names: set[str]) -> None:
        i = self._peek()
        key = self._key(i)
        if str(key) in names:
            raise ReaderError(i, f"repeated key {_shown(repr(key))}")
        names.add(str(key))
        self._expect(":")
        entries[key] = self.value()

    def _key(self, i: int) -> int | str:
        char = self._char(i)
        if char == '"':
            key, self.position = _decode_string(self._text, i)
            return key
        if char == "[":
            self.position = i + 1
            j = self._peek()
            value = self._member(self._reference(j), j).value
            self._expect("]")
            return value
        number = _INTEGER_KEY.match(self._text, i)
        if number is not None:
            key_value = _safe_integer(number[0])
            if key_value is None:
                raise ReaderError(i, "integer key outside the safe range")
            self.position = number.end()
            return key_value
        name = _IDENTIFIER.match(self._text, i)
        if name is None:
            raise self._unexpected(i)
        self.position = name.end()
        return name[0]

    def _array(self, at: int) -> list[Any]:
        self._enter(at)
        self.position = at + 1
        items: list[Any] = []
        if not self._closes("]"):
            items.append(self.value())
            while self._separator("]"):
                items.append(self.value())
        self._depth -= 1
        return items

    def _boolean(self, i: int) -> bool:
        match = _BOOLEAN.match(self._text, i)
        if match is None:
            raise self._unexpected(i)
        self.position = match.end()
        return match[1] == "0"

    def _name(self, i: int) -> str:
        """Read an identifier, refusing a call on it."""
        match = _IDENTIFIER.match(self._text, i)
        if match is None:
            raise self._unexpected(i)
        self.position = match.end()
        if self._char(self._peek()) == "(":
            raise ReaderError(i, f"call of {_shown(match[0])}")
        return match[0]

    def _reference(self, i: int) -> str:
        """Read the identifier that opens a reference, refusing a reserved word."""
        word = _IDENTIFIER.match(self._text, i)
        if word is not None and word[0] in _RESERVED:
            raise ReaderError(i, f"unsupported word {word[0]}")
        return self._name(i)

    def _member(self, enum: str, at: int) -> EnumRef:
        """Read ``.M`` after the enum variable ``enum``, which starts at ``at``."""
        self._expect(".")
        i = self._peek()
        member = self._name(i)
        members = self._bundle.enums.get(enum)
        if members is None:
            raise ReaderError(at, f"unresolved enum {_shown(enum)}")
        self._bundle._refuse_changed_enum(enum, at)
        if member not in members:
            raise ReaderError(i, f"unresolved member {_shown(f'{enum}.{member}')}")
        return EnumRef(enum, member, members[member])

    def _number(self, i: int) -> int | float:
        match = _NUMBER.match(self._text, i)
        if match is None:
            raise self._unexpected(i)
        text = match[0]
        if text[0] == "0" and text[1:2] in _DIGITS:
            raise ReaderError(i, "number with a leading zero")
        if self._char(match.end()) in _IDENTIFIER_PART:
            raise ReaderError(i, "unsupported number")
        number = float(text)
        if not math.isfinite(number):
            raise ReaderError(i, "number out of range")
        self.position = match.end()
        return int(number) if number.is_integer() else number

    def _operand(self) -> Any:
        """Read a number, an enum reference or a parenthesized expression."""
        i = self._peek()
        char = self._char(i)
        if char == "(":
            self._enter(i)
            self.position = i + 1
            value = self._climb(self._operand(), 0)
            self._expect(")")
            self._depth -= 1
            return value
        if char == "-":
            self.position = i + 1
            j = self._peek()
            if self._char(j) in _IDENTIFIER_START:
                ref = self._member(self._reference(j), j)
                if isinstance(ref.value, str):
                    raise ReaderError(i, "minus before a string")
                return -ref.value
            return -self._number(j)
        if char in _IDENTIFIER_START:
            return self._member(self._reference(i), i)
        return self._number(i)

    def _operator(self) -> tuple[str, int] | None:
        """The next binary operator and its offset, without consuming it."""
        i = self._peek()
        if self._text.startswith("--", i):
            raise self._unexpected(i)
        for operator in ("<<", "|", "+", "-", "*"):
            if self._text.startswith(operator, i):
                return operator, i
        return None

    def _climb(self, left: Any, floor: int) -> Any:
        """Apply each operator that binds at least as tightly as ``floor``."""
        while (found := self._operator()) is not None:
            operator, at = found
            precedence = _PRECEDENCE[operator]
            if precedence < floor:
                break
            self.position = at + len(operator)
            right = self._operand()
            while (ahead := self._operator()) is not None and (
                _PRECEDENCE[ahead[0]] > precedence
            ):
                right = self._climb(right, precedence + 1)
            left = _apply(operator, left, right, at)
        return left


def _integer_operand(value: Any, operator: str, at: int) -> int:
    if isinstance(value, EnumRef):
        value = value.value
    if not isinstance(value, int):
        raise ReaderError(at, f"operand of {operator} is not an integer")
    return value


def _apply(operator: str, left: Any, right: Any, at: int) -> int:
    """Apply a binary operator with JavaScript's integer results."""
    a = _integer_operand(left, operator, at)
    b = _integer_operand(right, operator, at)
    if operator == "|":
        return _int32(a) | _int32(b)
    if operator == "<<":
        return _int32(_int32(a) << (b & 31))
    if operator == "*":
        result = a * b
    elif operator == "+":
        result = a + b
    else:
        result = a - b
    if abs(result) > _MAX_SAFE_INTEGER:
        raise ReaderError(at, f"result of {operator} outside the safe range")
    return result
