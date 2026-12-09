"""Which values of a low-cardinality field does a stored query leave out?

A template often compares a field to fixed values (invoices whose status is paid, open or
overdue) while the data holds more of them. This module reads those comparisons from the query
text and its parameter specs, compares them with the distinct values present in the data, and
words one deterministic note. No model, no I/O.

It is a pattern reader, not a Cypher parser, and it prefers silence to a wrong note: whatever
it cannot place with certainty (unknown or ambiguous variable, mixed selecting and excluding
comparisons, a function around the property, a non-string value) removes that field.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from shuttle.contracts import ParameterSpec

_ID = r"[A-Za-z_]\w*"
_STR = r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\""
_VALUE = rf"(?:({_STR})|\$({_ID})(?!\w))"
_LABEL = rf"{_ID}(?:\s*\|\s*:?{_ID})*"
_NODE = re.compile(rf"\(\s*({_ID})?\s*:\s*({_ID})")
_REL = re.compile(rf"\[\s*({_ID})?\s*:\s*({_LABEL})")
_FWD = re.compile(rf"(NOT\s+)?(?<![\w.$])({_ID})\.({_ID})\s*(=(?!~)|<>)\s*{_VALUE}")
_REV = re.compile(rf"(NOT\s+)?(?<![\w.$]){_VALUE}\s*(=|<>)\s*({_ID})\.({_ID})(?![\w.(])")
_IN = re.compile(rf"(NOT\s+)?(?<![\w.$])({_ID})\.({_ID})\s+IN\s*(?:\[([^\]]*)\]|\$({_ID})(?!\w))")
_LIST = re.compile(rf"\s*(?:{_STR})(?:\s*,\s*(?:{_STR}))*\s*")
_MAP = re.compile(rf"[(\[]\s*(?:{_ID})?\s*:\s*({_LABEL})[^(){{}}\[\]]*\{{([^}}]*)\}}")
_ENTRY = re.compile(rf"(?:^|,)\s*({_ID})\s*:\s*{_VALUE}\s*(?=,|$)")
_ANY_COMPARE = re.compile(
    rf"(?<![\w.$])({_ID})\.({_ID})\)?\s*"
    r"(?:=~|=|<>|<=|>=|<|>|\bIN\b|\bNOT\s+IN\b|\bCONTAINS\b|\bSTARTS\s+WITH\b|\bENDS\s+WITH\b)",
    re.I,
)


@dataclass(frozen=True)
class ValueFilter:
    owner: str  # label or relationship type, e.g. "Invoice"
    property: str  # e.g. "status"
    constants: tuple[str, ...]  # string literals in the query text, sorted, unique
    params: tuple[str, ...]  # $parameters compared with this field (= or IN), sorted, unique
    negated: bool = False  # True: the values are excluded (<> or NOT IN), not selected

    @property
    def element(self) -> str:
        return f"{self.owner}.{self.property}"


@dataclass(frozen=True)
class Coverage:
    element: str  # "Invoice.status"
    reads: tuple[str, ...]  # values of the data the query takes in, sorted
    left_out: tuple[str, ...]  # values present in the data that it does not, sorted

    @property
    def total(self) -> int:
        return len(self.reads) + len(self.left_out)


def _unquote(literal: str) -> str:
    return re.sub(r"\\(.)", r"\1", literal[1:-1])


def value_filters(text: str, parameters: Sequence[ParameterSpec] = ()) -> tuple[ValueFilter, ...]:
    """Every field the query compares with a set of string values by equality or membership,
    one ValueFilter per (owner, property), sorted by element. Silent about anything unsure."""
    bare = re.sub(r"\s+", " ", text.replace("`", ""))
    owners: dict[str, set[str]] = {}
    for variable, label in _NODE.findall(bare):
        if variable:
            owners.setdefault(variable, set()).add(label)
    for variable, types in _REL.findall(bare):
        if variable:
            owners.setdefault(variable, set()).update(
                t.strip().lstrip(":") for t in types.split("|")
            )

    # (owner, property, negated, constants, params)
    found: list[tuple[str, str, bool, tuple[str, ...], tuple[str, ...]]] = []
    poisoned: set[str] = set()  # property names seen in a comparison we could not read
    recognised: set[int] = set()
    specs = {
        p.name: p
        for p in parameters
        if p.role == "compare"
        and p.owner
        and p.property
        and p.operator.upper() in ("=", "IN", "<>")
        and p.type.upper() in ("STRING", "LIST")
    }
    for p in specs.values():
        found.append((p.owner, p.property, p.operator == "<>", (), (p.name,)))

    def add(not_: str, var: str, prop: str, op: str, consts: list[str], names: list[str]) -> None:
        label = owners.get(var, set())
        if len(label) != 1:
            poisoned.add(prop)
            return
        names = [n for n in names if n not in specs]
        if consts or names:
            negated = (op == "<>") != bool(not_)
            found.append((next(iter(label)), prop, negated, tuple(consts), tuple(names)))

    for m in _FWD.finditer(bare):
        recognised.add(m.start(2))
        s, name = m.group(5), m.group(6)
        add(
            m.group(1),
            m.group(2),
            m.group(3),
            m.group(4),
            [_unquote(s)] if s else [],
            [name] if name else [],
        )
    for m in _REV.finditer(bare):
        s, name = m.group(2), m.group(3)
        add(
            m.group(1),
            m.group(5),
            m.group(6),
            m.group(4),
            [_unquote(s)] if s else [],
            [name] if name else [],
        )
    for m in _IN.finditer(bare):
        recognised.add(m.start(2))
        body, name = m.group(4), m.group(5)
        if body is not None and not _LIST.fullmatch(body):
            poisoned.add(m.group(3))
            continue
        consts = [_unquote(s) for s in re.findall(_STR, body)] if body is not None else []
        add(m.group(1), m.group(2), m.group(3), "=", consts, [name] if name else [])
    for m in _MAP.finditer(bare):
        if "|" in m.group(1):
            continue
        for key, s, name in _ENTRY.findall(m.group(2)):
            names = [name] if name and name not in specs else []
            if s or names:
                found.append((m.group(1), key, False, (_unquote(s),) if s else (), tuple(names)))
    for m in _ANY_COMPARE.finditer(bare):
        if m.start(1) not in recognised:
            poisoned.add(m.group(2))

    grouped: dict[tuple[str, str], list[tuple[bool, tuple[str, ...], tuple[str, ...]]]] = {}
    for owner, prop, negated, consts, names in found:
        if prop not in poisoned:
            grouped.setdefault((owner, prop), []).append((negated, consts, names))
    out = []
    for (owner, prop), parts in grouped.items():
        if len({negated for negated, _, _ in parts}) != 1:
            continue
        consts = sorted({c for _, cs, _ in parts for c in cs})
        names = sorted({n for _, _, ns in parts for n in ns})
        out.append(ValueFilter(owner, prop, tuple(consts), tuple(names), parts[0][0]))
    return tuple(sorted(out, key=lambda f: f.element))


def values_used(f: ValueFilter, params: Mapping[str, Any]) -> tuple[str, ...] | None:
    """The values this filter compares with for one run, or None when a named parameter is
    missing or holds anything but a string or a list of strings."""
    used = set(f.constants)
    for name in f.params:
        value = params.get(name)
        if isinstance(value, str):
            used.add(value)
        elif isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
            used.update(value)
        else:
            return None
    return tuple(sorted(used))


def coverage(f: ValueFilter, used: Sequence[str], present: Sequence[str]) -> Coverage | None:
    """Compare the values used with the distinct values present. None when nothing can be said:
    no data values, no values used, a used value not in the data, or nothing left out."""
    have, mine = set(present), set(used)
    if not have or not mine or not mine <= have:
        return None
    reads, left = (have - mine, mine) if f.negated else (mine, have - mine)
    if not left:
        return None
    return Coverage(f.element, tuple(sorted(reads)), tuple(sorted(left)))


def note(c: Coverage, limit: int = 6) -> str:
    """One line: "reads 3 of 5 values of Invoice.status; leaves out refunded, void"."""
    shown = ", ".join(c.left_out[:limit])
    if len(c.left_out) > limit:
        shown += f" and {len(c.left_out) - limit} more"
    return f"reads {len(c.reads)} of {c.total} values of {c.element}; leaves out {shown}"


def named(used: Sequence[str], question: str) -> bool:
    """Does the question name every value the query compares with? Whole phrase, any case, a
    plural "s" or "es" allowed, and "-" or "_" in a value may be a space in the question. (A
    looser reading of the text branch of `registry.register.mentioned`: a miss here only means
    a note is shown, never that an answer changes.) Empty `used` is False."""

    def said(value: str) -> bool:
        text = value.strip()
        if not text:
            return False
        words = r"[\s_-]+".join(re.escape(w) for w in re.split(r"[\s_-]+", text) if w)
        return bool(re.search(rf"(?<!\w){words}(?:e?s)?(?!\w)", question, re.I))

    return bool(used) and all(said(v) for v in used)
