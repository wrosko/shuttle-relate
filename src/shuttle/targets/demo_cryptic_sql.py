"""The SQL half of the cryptic twin (`shuttle.demo.cryptic`): the finance tables under terse
names with coded values, and the demo's gold SQL rewritten for them.

A token rewriter for the demo's own gold SQL, not a SQL parser. A bare selected column keeps
its original name as an alias (`cust_id AS customer_id`), so result columns, required columns
and join keys are the same for both stores; `same_rows` checks the two stores agree.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from shuttle.demo.cryptic import SQL_CODES, SQL_COLUMNS, SQL_TABLES
from shuttle.targets.sqlite import TableSpec

_IDENT = re.compile(r"[A-Za-z_]\w*")
_SELECT = re.compile(r"^(\s*SELECT\s+)(.*?)(\s+FROM\s+)", re.I | re.S)
_CODED_PARAM = re.compile(r"\b(\w+)\s*(?:=|<>|IN)\s*\(?\s*:(\w+)", re.I)


def twin_tables(tables: Sequence[TableSpec]) -> tuple[TableSpec, ...]:
    return tuple(
        TableSpec(
            SQL_TABLES[t.name],
            tuple((SQL_COLUMNS[name], type_name) for name, type_name in t.columns),
            tuple(SQL_COLUMNS[c] for c in t.primary_key),
            tuple(
                (SQL_COLUMNS[c], SQL_TABLES[rt], SQL_COLUMNS[rc]) for c, rt, rc in t.foreign_keys
            ),
        )
        for t in tables
    )  # fmt: skip


def twin_rows(
    tables: Sequence[TableSpec], rows: Mapping[str, Sequence[Sequence[Any]]]
) -> dict[str, list[tuple[Any, ...]]]:
    out: dict[str, list[tuple[Any, ...]]] = {}
    for table in tables:
        codes = [SQL_CODES.get(name, {}) for name, _ in table.columns]
        out[SQL_TABLES[table.name]] = [
            tuple(code.get(v, v) for code, v in zip(codes, row, strict=True))
            for row in rows[table.name]
        ]
    return out


def rewrite_sql(sql: str, params: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """A gold query of the demo's SQL store and its parameter values, for the twin."""
    out_params = dict(params)
    for column, name in _CODED_PARAM.findall(sql):
        if column in SQL_CODES and name in out_params:
            value = out_params[name]
            codes = SQL_CODES[column]
            many = isinstance(value, list)
            out_params[name] = [codes.get(v, v) for v in value] if many else codes.get(value, value)
    aliases = set(re.findall(r"\bAS\s+(\w+)", sql, re.I))
    head = _SELECT.match(sql)
    if head:  # a bare selected column keeps its name as an alias
        items = []
        for item in head[2].split(","):
            name = item.strip()
            if name in SQL_COLUMNS:
                aliases.add(name)
                items.append(f"{SQL_COLUMNS[name]} AS {name}")
            else:
                items.append(item.strip())
        # a comma inside a function call splits an item; re-join keeps the text as it was
        sql = head[1] + ", ".join(items) + head[3] + sql[head.end() :]
    order_at = re.search(r"\bORDER\s+BY\b", sql, re.I)
    order_from = order_at.start() if order_at else len(sql)

    def token(m: re.Match[str]) -> str:
        word = m[0]
        before = sql[: m.start()].rstrip()
        if before.endswith(":") or re.search(r"\bAS$", before, re.I):
            return word  # a parameter name or an alias being declared
        if word in SQL_TABLES and re.search(r"\b(FROM|JOIN)$", before, re.I):
            return SQL_TABLES[word]
        if word in SQL_COLUMNS and not (m.start() >= order_from and word in aliases):
            return SQL_COLUMNS[word]
        return word

    return _IDENT.sub(token, sql), out_params


def same_rows(columns: Sequence[str], original: Sequence[Sequence[Any]],
              twin: Sequence[Sequence[Any]]) -> bool:  # fmt: skip
    """The twin's rows equal the original's with coded columns encoded, as a multiset."""
    codes = [SQL_CODES.get(name, {}) for name in columns]

    def bag(rows: Sequence[Sequence[Any]], encode: bool) -> Counter:
        return Counter(
            repr(tuple(
                (code.get(v, v) if encode and isinstance(v, str) else v)
                if not isinstance(v, float) else round(v, 6)
                for code, v in zip(codes, row, strict=True)
            ))
            for row in rows
        )  # fmt: skip

    return bag(original, True) == bag(twin, False)
