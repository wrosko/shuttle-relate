"""Read a SQL query as a template: its parameters, the tables, columns and foreign keys it
uses, and (optionally) its literals turned into parameters.

A small, conservative reader over the statement's tokens, not a SQL parser. It recognises the
common forms (`FROM t [AS] a`, `JOIN t a`, `a.col`, `col OP :p`, `col IN (:p)`,
`col BETWEEN :a AND :b`, `LIMIT :p`) and when it is unsure which column a name means it links
the table only. Whatever it reads is checked against the live schema by the caller and the
statement is run before it is stored. No SQL text is written here.
"""

from __future__ import annotations

from typing import Any

from shuttle.contracts import NodeType, ParameterSpec, SchemaSummary
from shuttle.registry.parse import ParsedQuery, _type_of, normalise
from shuttle.targets.sqlite import Token, canonical, tokens

_AFTER_TABLE = frozenset(
    [
        "WHERE",
        "ON",
        "JOIN",
        "LEFT",
        "RIGHT",
        "INNER",
        "OUTER",
        "CROSS",
        "FULL",
        "NATURAL",
        "GROUP",
        "ORDER",
        "LIMIT",
        "UNION",
        "EXCEPT",
        "INTERSECT",
        "HAVING",
        "USING",
        "WINDOW",
        "OFFSET",
        "SET",
    ]  # noqa: SIM905
)
_NOT_A_COLUMN = frozenset(
    [
        "SELECT",
        "FROM",
        "WHERE",
        "AND",
        "OR",
        "NOT",
        "IN",
        "IS",
        "NULL",
        "LIKE",
        "BETWEEN",
        "CASE",
        "WHEN",
        "THEN",
        "ELSE",
        "END",
        "AS",
        "ON",
        "JOIN",
        "GROUP",
        "BY",
        "ORDER",
        "HAVING",
        "LIMIT",
        "OFFSET",
        "DISTINCT",
        "ASC",
        "DESC",
        "UNION",
        "ALL",
        "WITH",
        "EXISTS",
    ]  # noqa: SIM905
)
_OPERATORS = ("<=", ">=", "<>", "!=", "=", "<", ">")
_CASTS = {"DATE": "DATE", "DATETIME": "LOCAL DATETIME"}


def _name(token: Token) -> str:
    """A word or quoted identifier without its quotes."""
    text = token.text
    return text[1:-1] if token.kind == "quoted" else text


def _is_name(token: Token | None) -> bool:
    return token is not None and token.kind in ("word", "quoted")


def _upper(token: Token | None) -> str:
    return token.text.upper() if token is not None and token.kind == "word" else ""


class _Reader:
    def __init__(self, text: str, schema: SchemaSummary):
        self.text = text
        self.schema = schema
        self.tokens = tokens(text)
        self.by_lower = {n.label.lower(): n for n in schema.nodes}
        self.aliases: dict[
            str, NodeType | None
        ] = {}  # alias or table name -> table (None: derived)
        self.tables: list[str] = []
        self.unknown: list[str] = []
        self._read_tables()

    def at(self, index: int) -> Token | None:
        return self.tokens[index] if 0 <= index < len(self.tokens) else None

    # ------------------------------------------------------------------ tables

    def _cte_names(self) -> set[str]:
        names = set()
        for i, token in enumerate(self.tokens):
            if _upper(token) != "AS" or self.at(i + 1) is None or self.at(i + 1).text != "(":
                continue
            before = self.at(i - 1)
            if before is not None and before.text == ")":  # name (columns) AS (
                depth, j = 0, i - 1
                while j >= 0:
                    depth += {")": 1, "(": -1}.get(self.tokens[j].text, 0)
                    if depth == 0:
                        break
                    j -= 1
                before = self.at(j - 1)
            if _is_name(before):
                names.add(_name(before).lower())
        return names

    def _read_tables(self) -> None:
        derived = self._cte_names()
        i = 0
        while i < len(self.tokens):
            if _upper(self.tokens[i]) not in ("FROM", "JOIN"):
                i += 1
                continue
            comma_list = _upper(self.tokens[i]) == "FROM"
            i += 1
            while True:
                token = self.at(i)
                if not _is_name(token) or _upper(token) in _NOT_A_COLUMN:
                    break
                name = _name(token)
                nxt = self.at(i + 1)
                if nxt is not None and nxt.text == "." and _is_name(self.at(i + 2)):
                    name, i = _name(self.at(i + 2)), i + 2  # main.table
                i += 1
                if _upper(self.at(i)) == "AS":
                    i += 1
                alias = name
                token = self.at(i)
                if _is_name(token) and _upper(token) not in _AFTER_TABLE | _NOT_A_COLUMN:
                    alias = _name(token)
                    i += 1
                table = None if name.lower() in derived else self.by_lower.get(name.lower())
                if name.lower() not in derived and table is None:
                    self.unknown.append(f"table {name}")
                elif table is not None and table.label not in self.tables:
                    self.tables.append(table.label)
                self.aliases[alias.lower()] = table
                self.aliases.setdefault(name.lower(), table)
                token = self.at(i)
                if comma_list and token is not None and token.text == ",":
                    i += 1
                    continue
                break

    # ------------------------------------------------------------------ columns

    def column_at(self, index: int) -> tuple[str, str, int] | None:
        """The column reference that ENDS at token `index`: (table, column, first token index),
        or None. A qualified name resolves through the alias; a bare name resolves when exactly
        one referenced table has that column."""
        token = self.at(index)
        if not _is_name(token):
            return None
        dot, owner = self.at(index - 1), self.at(index - 2)
        if dot is not None and dot.text == "." and _is_name(owner):
            table = self.aliases.get(_name(owner).lower())
            if table is None:
                return None
            found = _column(table, _name(token))
            return (table.label, found or _name(token), index - 2)
        if token.kind == "word" and token.text.upper() in _NOT_A_COLUMN:
            return None
        holders = [
            (t, c)
            for t in dict.fromkeys(v.label for v in self.aliases.values() if v is not None)
            for c in (_column(self.by_lower[t.lower()], _name(token)),)
            if c
        ]
        return (holders[0][0], holders[0][1], index) if len(holders) == 1 else None

    def properties(self) -> list[str]:
        out: list[str] = []
        for i, token in enumerate(self.tokens):
            if not _is_name(token):
                continue
            nxt, prev = self.at(i + 1), self.at(i - 1)
            if nxt is not None and nxt.text in (".", "("):
                continue  # a qualifier or a function name
            if _upper(prev) == "AS":
                continue  # an output alias being defined
            qualified = prev is not None and prev.text == "."
            found = self.column_at(i)
            if found is None:
                continue
            table, column, _ = found
            holder = self.by_lower[table.lower()]
            if _column(holder, column) is None:
                if qualified:
                    self.unknown.append(f"column {table}.{column}")
                continue
            out.append(f"{table}.{column}")
        return list(dict.fromkeys(out))

    def foreign_keys(self) -> list[str]:
        known = set(self.schema.relationship_types)
        out = []
        for i, token in enumerate(self.tokens):
            if token.text != "=":
                continue
            left = self.column_at(i - 1)
            right = self._column_starting(i + 1)
            if left is None or right is None:
                continue
            a, b = f"{left[0]}.{left[1]}", f"{right[0]}.{right[1]}"
            for name in (f"{a}->{b}", f"{b}->{a}"):
                if name in known:
                    out.append(name)
        return list(dict.fromkeys(out))

    def _column_starting(self, index: int) -> tuple[str, str] | None:
        dot = self.at(index + 1)
        end = index + 2 if dot is not None and dot.text == "." else index
        found = self.column_at(end)
        return (found[0], found[1]) if found is not None and found[2] == index else None

    # ------------------------------------------------------------------ parameters

    def spec(self, name: str, example: Any) -> ParameterSpec:
        role, owner, prop, operator, cast = "other", "", "", "", ""
        for i, token in enumerate(self.tokens):
            if token.kind != "param" or token.text[1:] != name:
                continue
            j = i - 1
            if (
                self.at(j) is not None
                and self.at(j).text == "("
                and _upper(self.at(j - 1)) in _CASTS
            ):
                cast, j = _CASTS[_upper(self.at(j - 1))], j - 2
            before = self.at(j)
            if _upper(before) in ("LIMIT", "OFFSET") and role == "other":
                role = "limit" if _upper(before) == "LIMIT" else "other"
                continue
            found: tuple[str, str, int] | None = None
            op = ""
            if before is not None and before.text == "(" and _upper(self.at(j - 1)) == "IN":
                j -= 1
                before = self.at(j)
            if _upper(before) == "IN":
                op = "IN"
                j -= 1
                if _upper(self.at(j)) == "NOT":
                    j -= 1
                found = self.column_at(j)
            elif _upper(before) == "BETWEEN":
                op, found = ">=", self.column_at(j - 1)
            elif _upper(before) == "AND" and _upper(self.at(j - 2)) == "BETWEEN":
                op, found = "<=", self.column_at(j - 3)
            elif _upper(before) == "LIKE":
                op, found = "LIKE", self.column_at(j - 1)
            else:
                two = (self.at(j - 1).text if self.at(j - 1) else "") + (
                    before.text if before else ""
                )
                one = before.text if before else ""
                if two in _OPERATORS:
                    op, found = two, self.column_at(j - 2)
                elif one in _OPERATORS:
                    op, found = one, self.column_at(j - 1)
            if op and found is not None:
                role, owner, prop, operator = "compare", found[0], found[1], op
                break
            if op == "IN":
                operator = "IN"
        holder = self.by_lower.get(owner.lower()) if owner else None
        info = holder.property(prop) if holder is not None else None
        if operator == "IN":
            type_name = "LIST"
        elif role == "limit":
            type_name = "INTEGER"
        elif cast:
            type_name = cast
        elif info is not None:
            type_name = info.type
        else:
            type_name = _type_of(example)
        return ParameterSpec(name, type_name, role, owner, prop, operator, example)

    # ------------------------------------------------------------------ result columns

    def returns(self) -> tuple[str, ...]:
        depth = 0
        start = None
        for i, token in enumerate(self.tokens):
            depth += {"(": 1, ")": -1}.get(token.text, 0) if token.kind == "other" else 0
            if depth == 0 and _upper(token) == "SELECT":
                start = i + 1
        if start is None:
            return ()
        columns: list[list[Token]] = [[]]
        depth = 0
        for token in self.tokens[start:]:
            if token.kind == "other":
                depth += {"(": 1, ")": -1}.get(token.text, 0)
            if depth == 0 and _upper(token) == "FROM":
                break
            if depth == 0 and token.text == "," and token.kind == "other":
                columns.append([])
            else:
                columns[-1].append(token)
        out = []
        for column in columns:
            if column and _upper(column[0]) == "DISTINCT":
                column = column[1:]
            if not column:
                continue
            last = column[-1]
            aliased = len(column) >= 2 and _is_name(last) and column[-2].text not in (".", "(")
            if _is_name(last) and (len(column) == 1 or aliased or column[-2].text == "."):
                out.append(_name(last))
            else:
                out.append(self.text[column[0].start : last.end])
        return tuple(out)


def _column(table: NodeType, name: str) -> str | None:
    """The table's column with this name (case-insensitively), as the schema spells it."""
    return next((p.name for p in table.properties if p.name.lower() == name.lower()), None)


def _literal(token: Token) -> Any:
    if token.kind == "string":
        return token.text[1:-1].replace("''", "'")
    text = token.text
    return float(text) if any(c in text for c in ".eE") else int(text)


def parameterise_literals(text: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Turn the literals of comparisons (`col OP 'x'`, `col OP 12`, `col BETWEEN a AND b`,
    `col IN ('a', 'b')`) and of LIMIT into parameters p1, p2, ... Literals anywhere else
    (function arguments, arithmetic, CASE results) stay in the text."""
    found = tokens(text)
    out = dict(params)
    edits: list[tuple[int, int, str]] = []
    counter = 0

    def fresh(value: Any) -> str:
        nonlocal counter
        counter += 1
        while f"p{counter}" in out:
            counter += 1
        out[f"p{counter}"] = value
        return f":p{counter}"

    def at(index: int) -> Token | None:
        return found[index] if 0 <= index < len(found) else None

    def literal(index: int) -> bool:
        token = at(index)
        return token is not None and token.kind in ("string", "number")

    def column_before(index: int) -> bool:
        token = at(index)
        return _is_name(token) and _upper(token) not in _NOT_A_COLUMN

    i = 0
    while i < len(found):
        token = found[i]
        if not literal(i):
            i += 1
            continue
        one = at(i - 1).text if at(i - 1) else ""
        two = (at(i - 2).text if at(i - 2) else "") + one
        word = _upper(at(i - 1))
        if (
            two in _OPERATORS
            and column_before(i - 3)
            or one in _OPERATORS
            and two not in _OPERATORS
            and column_before(i - 2)
        ):
            edits.append((token.start, token.end, fresh(_literal(token))))
        elif word == "LIMIT" and token.kind == "number":
            edits.append((token.start, token.end, fresh(int(_literal(token)))))
        elif (
            word == "BETWEEN"
            and column_before(i - 2)
            and _upper(at(i + 1)) == "AND"
            and literal(i + 2)
        ):
            edits.append((token.start, token.end, fresh(_literal(token))))
            edits.append((found[i + 2].start, found[i + 2].end, fresh(_literal(found[i + 2]))))
            i += 3
            continue
        elif one == "(" and _upper(at(i - 2)) == "IN" and column_before(i - 3):
            j, items = i, []
            while literal(j) and at(j + 1) is not None and at(j + 1).text in (",", ")"):
                items.append(_literal(found[j]))
                if found[j + 1].text == ")":
                    edits.append((token.start, found[j].end, fresh(items)))
                    i = j
                    break
                j += 2
        i += 1
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text, out


def parse_sql(
    text: str, params: dict[str, Any], schema: SchemaSummary, *, literals: bool = False
) -> ParsedQuery:
    """Read `text` as a SQL template for the given schema (see `shuttle.registry.parse.parse`,
    which this mirrors for the "sql" dialect). Parameters are written `:name`."""
    text = canonical(normalise(text))
    params = dict(params)
    try:
        if literals:
            text, params = parameterise_literals(text, params)
        reader = _Reader(text, schema)
    except ValueError as exc:
        return ParsedQuery(text, params, (), (), (), (), (), (f"a statement that parses ({exc})",))
    properties = reader.properties()
    names = dict.fromkeys(t.text[1:] for t in reader.tokens if t.kind == "param")
    specs = tuple(reader.spec(name, params.get(name)) for name in names)
    return ParsedQuery(
        text,
        params,
        specs,
        tuple(reader.tables),
        tuple(reader.foreign_keys()),
        tuple(properties),
        reader.returns(),
        tuple(dict.fromkeys(reader.unknown)),
    )
