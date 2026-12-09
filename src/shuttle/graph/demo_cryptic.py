"""Rewrite the demo's gold Cypher for the cryptic twin (`shuttle.demo.cryptic`), and check
that a rewritten query returns what the original returns.

A pattern rewriter for the demo's own gold queries, not a Cypher parser: every variable in
them is bound with a label or relationship type, which is what tells a property's new name
(`c.status` is `stat_cd` on a customer, `i.status` on an invoice has other codes). Anything it
cannot place raises, and `same_result` compares the two graphs' rows, so a wrong rewrite is
caught rather than shipped. Column aliases are kept, so the required-columns sidecar applies
to both question sets.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from shuttle.demo.cryptic import CODES, LABELS, PROPERTIES, RELATIONSHIPS, encode
from shuttle.errors import ShuttleError
from shuttle.registry.parse import returned

_IDENT = r"[A-Za-z_]\w*"
_STRING = r"'(?:[^'\\]|\\.)*'"
_OPERATOR = r"(?:=|<>|<=|>=|<|>)"
_NODE = re.compile(rf"\(\s*({_IDENT})?\s*:\s*({_IDENT})")
_REL = re.compile(rf"\[\s*({_IDENT})?\s*:\s*({_IDENT})")
_PATTERN = re.compile(rf"([(\[]\s*(?:{_IDENT})?\s*:\s*)({_IDENT})([^(){{}}\[\]]*)(\{{[^}}]*\}})?")
_VAR_PROP = re.compile(rf"(?<![\w.$])({_IDENT})\.({_IDENT})")
_COMPARE = re.compile(rf"\b({_IDENT})\.({_IDENT})(\s*{_OPERATOR}\s*)({_STRING})")
_IN_LIST = re.compile(rf"\b({_IDENT})\.({_IDENT})(\s+IN\s+)\[([^\]]*)\]", re.I)
_PARAM_USE = re.compile(
    rf"\b({_IDENT})\.({_IDENT})\s*(?:{_OPERATOR}|IN)\s*(?:{_IDENT}\(\s*)?\$({_IDENT})", re.I
)
_MAP_ENTRY = re.compile(rf"({_IDENT})(\s*:\s*)({_STRING}|\$({_IDENT})|[^,}}]+)")


def _quote(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _unquote(literal: str) -> str:
    return re.sub(r"\\(.)", r"\1", literal[1:-1])


def rewrite(cypher: str, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """A gold query of the demo graph and its parameter values, for the twin."""
    owner_of: dict[str, str] = {}
    used: list[str] = []
    for variable, label in _NODE.findall(cypher):
        used.append(label)
        if variable:
            owner_of.setdefault(variable, label)
    for variable, rel_type in _REL.findall(cypher):
        if variable:
            owner_of.setdefault(variable, rel_type)
    out_params = dict(params)

    def owner(variable: str, prop: str) -> str:
        if variable in owner_of:
            return owner_of[variable]
        holders = [label for label in dict.fromkeys(used) if prop in PROPERTIES.get(label, {})]
        if len(holders) != 1:
            raise ShuttleError(f"cannot tell which label {variable}.{prop} belongs to: {cypher}")
        return holders[0]

    def new_name(owner_name: str, prop: str) -> str:
        try:
            return PROPERTIES[owner_name][prop]
        except KeyError:
            raise ShuttleError(f"cryptic mapping has no name for {owner_name}.{prop}") from None

    # coded values: parameters, then literals in comparisons and lists
    for variable, prop, name in _PARAM_USE.findall(cypher):
        if name in out_params:
            out_params[name] = encode(owner(variable, prop), prop, params[name])
    text = _COMPARE.sub(
        lambda m: f"{m[1]}.{m[2]}{m[3]}" + _quote(encode(owner(m[1], m[2]), m[2], _unquote(m[4]))),
        cypher,
    )

    def in_list(m: re.Match[str]) -> str:
        items = [
            _quote(encode(owner(m[1], m[2]), m[2], _unquote(item.strip())))
            for item in m[4].split(",")
        ]
        return f"{m[1]}.{m[2]}{m[3]}[{', '.join(items)}]"

    text = _IN_LIST.sub(in_list, text)

    # node and relationship patterns: the name, and the keys and coded values of a map
    def pattern(m: re.Match[str]) -> str:
        head, name, middle, body = m[1], m[2], m[3], m[4]
        is_node = head.startswith("(")
        table = LABELS if is_node else RELATIONSHIPS
        if name not in table:
            raise ShuttleError(f"cryptic mapping has no name for {name}")
        if body:

            def entry(e: re.Match[str]) -> str:
                key, value = e[1], e[3]
                if e[4] and e[4] in out_params:
                    out_params[e[4]] = encode(name, key, params[e[4]])
                elif value.startswith("'"):
                    value = _quote(encode(name, key, _unquote(value)))
                return f"{new_name(name, key)}{e[2]}{value}"

            body = "{" + _MAP_ENTRY.sub(entry, body[1:-1]) + "}"
        return f"{head}{table[name]}{middle}{body or ''}"

    marker = "\x00"  # keeps a renamed property from being renamed again
    text = _VAR_PROP.sub(lambda m: f"{m[1]}.{marker}{new_name(owner(m[1], m[2]), m[2])}", text)
    text = _PATTERN.sub(pattern, text)
    return text.replace(marker, ""), out_params


def encoded_rows(cypher: str, columns: tuple[str, ...], rows: list[tuple]) -> list[tuple]:
    """The original graph's result rows as the twin should return them: a column that is a
    plain coded property (`c.status AS status`) holds its code instead of the word."""
    coded: dict[str, tuple[str, str]] = {}
    for column in returned(cypher):
        if " = " not in column:
            continue
        alias, source = column.split(" = ", 1)
        if re.fullmatch(rf"{_IDENT}\.{_IDENT}", source):
            owner_name, prop = source.split(".")
            if prop in CODES.get(owner_name, {}):
                coded[alias] = (owner_name, prop)
    index = {i: coded[name] for i, name in enumerate(columns) if name in coded}
    return [
        tuple(encode(*index[i], v) if i in index else v for i, v in enumerate(row)) for row in rows
    ]


def same_result(
    cypher: str, columns: tuple[str, ...], original: list[tuple], twin: list[tuple]
) -> bool:
    """The twin's rows equal the original's (coded columns encoded) as a multiset: a coded
    column sorts differently, so row order is not compared."""

    def bag(rows: list[tuple]) -> Counter:
        return Counter(repr(tuple(_plain(v) for v in row)) for row in rows)

    return bag(encoded_rows(cypher, columns, original)) == bag(twin)


def _plain(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return str(value) if not isinstance(value, int | bool | str | type(None)) else value


def twin_records(original: Any, twin: Any, records: list[dict]) -> tuple[list[dict], list[str]]:
    """Question records for the twin: gold Cypher and parameters rewritten, the result
    recomputed on the twin. Also returns the ids whose twin result differs from the
    original's (there should be none). Both connections are read-only."""
    from shuttle.graph.demo_questions import jsonable

    out, differing = [], []
    for record in records:
        if not record.get("cypher"):
            out.append(dict(record))
            continue
        cypher, params = rewrite(record["cypher"], record.get("params") or {})
        if twin.classify(cypher, params).query_type != "r":
            raise ShuttleError(f"rewritten gold query is not read-only: {cypher}")
        cursor = original.execute(record["cypher"], record.get("params") or {})
        columns = tuple(cursor.keys())
        before = [tuple(jsonable(row[c]) for c in columns) for row in cursor.data()]
        rows = twin.execute(cypher, params).data()
        after = [tuple(jsonable(row[c]) for c in columns) for row in rows]
        if not same_result(record["cypher"], columns, before, after):
            differing.append(str(record.get("id")))
        out.append(
            {**record, "cypher": cypher, "params": jsonable(params), "n_rows": len(rows),
             "result_sample": jsonable(rows[:5])}
        )  # fmt: skip
    return out, differing
