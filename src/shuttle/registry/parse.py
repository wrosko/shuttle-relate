"""Read a Cypher query as a template: its parameters, the schema elements it uses, and
(optionally) its literals turned into parameters.

This is a pattern reader, not a Cypher parser. It recognises the common forms
(`var.prop OP $p`, `{prop: $p}`, `date($p)`, `IN $p`, `LIMIT $p`) and leaves everything else as
written. Whatever it cannot place is still a parameter (role "other") and whatever it reads is
checked against the live schema by the caller.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from shuttle.contracts import ParameterSpec, SchemaSummary

_STRING = r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\""
_NUMBER = r"-?\d+(?:\.\d+)?"
_LITERAL = rf"(?:{_STRING}|{_NUMBER}|true|false)"
_IDENT = r"[A-Za-z_]\w*"
_OPERATOR = r"(?:=|<>|<=|>=|<|>|CONTAINS|STARTS WITH|ENDS WITH)"
_CAST = r"(?:date|localdatetime|datetime)"
_CAST_TYPE = {"date": "DATE", "localdatetime": "LOCAL DATETIME", "datetime": "ZONED DATETIME"}

_COMPARE_LITERAL = re.compile(
    rf"(\b{_IDENT}\.{_IDENT}\s*{_OPERATOR}\s*)(?:({_CAST})\(\s*({_STRING})\s*\)|({_LITERAL}))"
    r"(?![\w.])",
    re.I,
)
_MAP_LITERAL = re.compile(rf"([{{,]\s*{_IDENT}\s*:\s*)({_LITERAL})(?=\s*[,}}])", re.I)
_LIMIT_LITERAL = re.compile(r"(\bLIMIT\s+)(\d+)\b", re.I)
_PARAM = re.compile(rf"\$({_IDENT})")
_NODE = re.compile(rf"\(\s*({_IDENT})?\s*:\s*({_IDENT})")
_REL = re.compile(rf"\[\s*({_IDENT})?\s*:\s*({_IDENT}(?:\s*\|\s*:?{_IDENT})*)")
_PATTERN_MAP = re.compile(rf"[(\[]\s*(?:{_IDENT})?\s*:\s*({_IDENT})[^(){{}}\[\]]*\{{([^}}]*)\}}")
_VAR_PROP = re.compile(rf"(?<![\w.$])({_IDENT})\.({_IDENT})")
_RETURN = re.compile(r"\bRETURN\b(?!.*\bRETURN\b)(.*?)(?:\bORDER BY\b|\bLIMIT\b|\bSKIP\b|$)", re.I)


@dataclass(frozen=True)
class ParsedQuery:
    text: str
    params: dict[str, Any]
    parameters: tuple[ParameterSpec, ...]
    labels: tuple[str, ...]
    relationship_types: tuple[str, ...]
    properties: tuple[str, ...]  # "Owner.prop"
    returns: tuple[str, ...]
    unknown: tuple[str, ...]  # elements the query names that the schema does not have


def normalise(text: str) -> str:
    """One line, single spaces, no trailing semicolon. Escaped newlines become spaces."""
    return re.sub(r"\s+", " ", text.replace("\\n", " ")).strip().rstrip(";").strip()


def parameterise_literals(text: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Turn literals in comparisons, pattern maps and LIMIT into parameters p1, p2, ...

    Other literals (ranges, function arguments, list literals) stay in the text. A temporal
    literal such as `date('2024-01-01')` becomes `date($p1)` with the ISO string as the value.
    """
    out = dict(params)
    counter = 0

    def fresh(value: Any) -> str:
        nonlocal counter
        counter += 1
        while f"p{counter}" in out:
            counter += 1
        out[f"p{counter}"] = value
        return f"$p{counter}"

    def compare(match: re.Match[str]) -> str:
        head, cast, cast_value, literal = match.groups()
        if cast:
            return f"{head}{cast}({fresh(_value(cast_value))})"
        return head + fresh(_value(literal))

    text = _COMPARE_LITERAL.sub(compare, text)
    text = _MAP_LITERAL.sub(lambda m: m.group(1) + fresh(_value(m.group(2))), text)
    text = _LIMIT_LITERAL.sub(lambda m: m.group(1) + fresh(int(m.group(2))), text)
    return text, out


def parse(
    text: str, params: dict[str, Any], schema: SchemaSummary, *, literals: bool = False
) -> ParsedQuery:
    """Read `text` as a template for the given schema.

    `params` are the example values the query was approved with. With `literals=True`, inline
    literals are first turned into parameters. A schema of a SQL store is read by the SQL
    reader (`shuttle.targets.sqlparse`), which returns the same `ParsedQuery`.
    """
    if schema.target.dialect == "sql":
        from shuttle.targets.sqlparse import parse_sql

        return parse_sql(text, params, schema, literals=literals)
    text = normalise(text)
    params = dict(params)
    if literals:
        text, params = parameterise_literals(text, params)
    bare = text.replace("`", "")

    owner_of, labels, rel_types = _owners(bare)

    properties: list[str] = []
    for variable, prop in _VAR_PROP.findall(bare):
        if variable in owner_of:
            properties.append(f"{owner_of[variable]}.{prop}")
    for owner, body in _PATTERN_MAP.findall(bare):
        for prop in re.findall(rf"({_IDENT})\s*:", body):
            properties.append(f"{owner}.{prop}")

    specs = tuple(
        _spec(name, bare, owner_of, schema, params.get(name))
        for name in dict.fromkeys(_PARAM.findall(bare))
    )
    labels_t = tuple(dict.fromkeys(labels))
    rels_t = tuple(dict.fromkeys(rel_types))
    props_t = tuple(dict.fromkeys(properties))
    unknown = [f"label {name}" for name in labels_t if schema.node(name) is None]
    unknown += [f"relationship {t}" for t in rels_t if schema.relationship(t) is None]
    for name in props_t:
        owner, prop = name.rsplit(".", 1)
        holder = schema.node(owner) or schema.relationship(owner)
        if holder is not None and holder.property(prop) is None:
            unknown.append(f"property {name}")
    returned = _RETURN.search(bare)
    returns = tuple(_columns(returned.group(1))) if returned else ()
    return ParsedQuery(text, params, specs, labels_t, rels_t, props_t, returns, tuple(unknown))


def _owners(bare: str) -> tuple[dict[str, str], list[str], list[str]]:
    """The label or relationship type each variable is bound to, and every label and type
    the query names, in order."""
    owner_of: dict[str, str] = {}
    labels: list[str] = []
    rel_types: list[str] = []
    for variable, label in _NODE.findall(bare):
        labels.append(label)
        if variable:
            owner_of.setdefault(variable, label)
    for variable, types in _REL.findall(bare):
        names = [t.strip().lstrip(":") for t in types.split("|")]
        rel_types.extend(names)
        if variable and len(names) == 1:
            owner_of.setdefault(variable, names[0])
    return owner_of, labels, rel_types


_WRAPPER = r"(?:trim|ltrim|rtrim|toLower|toUpper|lower|upper|toString)"
_WRAPPED = rf"((?:\b{_WRAPPER}\s*\(\s*)*)\b({_IDENT})\.({_IDENT})((?:\s*\))*)"


def compared_field(text: str, name: str) -> tuple[str, str, tuple[str, ...], str] | None:
    """The field `$name` is compared with, directly or through string functions: (label or
    relationship type, property, the functions applied to the field, outermost first, the
    operator: "=", "<>", "STARTS WITH", "ENDS WITH" or "CONTAINS"). `trim(s.name) = $name`
    gives ("states", "name", ("trim",), "="). None when the parameter is not compared that
    way, is itself wrapped, or the field's variable is not bound to one label or type in the
    query. Pure."""
    bare = normalise(text).replace("`", "")
    owner_of, _, _ = _owners(bare)
    p = re.escape("$" + name) + r"(?!\w)"
    operator = r"(=|<>|STARTS\s+WITH|ENDS\s+WITH|CONTAINS)"
    forward = re.compile(rf"{_WRAPPED}\s*{operator}\s*{p}", re.I)
    backward = re.compile(rf"(?<![\w.]){p}\s*(=|<>)\s*{_WRAPPED}", re.I)
    for pattern, groups in ((forward, (1, 2, 3, 4, 5)), (backward, (2, 3, 4, 5, 1))):
        for m in pattern.finditer(bare):
            prefix, variable, prop, closes, op = (m.group(i) for i in groups)
            wrappers = tuple(re.findall(_WRAPPER, prefix, re.I))
            closing = closes.count(")")
            if pattern is backward:  # closing parentheses beyond the wrappers belong outside
                closing = min(closing, len(wrappers))
            if closing != len(wrappers) or variable not in owner_of:
                continue
            return owner_of[variable], prop, wrappers, " ".join(op.upper().split())
    return None


def applied(value: str, wrappers: tuple[str, ...]) -> str:
    """`value` as the string functions `wrappers` (outermost first) turn it. Pure."""
    for function in reversed(wrappers):
        name = function.lower()
        if name == "trim":
            value = value.strip()
        elif name == "ltrim":
            value = value.lstrip()
        elif name == "rtrim":
            value = value.rstrip()
        elif name in ("tolower", "lower"):
            value = value.lower()
        elif name in ("toupper", "upper"):
            value = value.upper()
    return value


def returned(text: str) -> tuple[str, ...]:
    """What each column of the final RETURN holds, with variables replaced by their label or
    relationship type: `i.title AS title` -> "title = Incident.title", `count(DISTINCT t) AS n`
    -> "n = count(DISTINCT Ticket)". Pure text; for showing a template to a decision model."""
    bare = normalise(text).replace("`", "")
    owner_of: dict[str, str] = {}
    for variable, label in _NODE.findall(bare):
        if variable:
            owner_of.setdefault(variable, label)
    for variable, types in _REL.findall(bare):
        names = [t.strip().lstrip(":") for t in types.split("|")]
        if variable and len(names) == 1:
            owner_of.setdefault(variable, names[0])
    clause = _RETURN.search(bare)
    if not clause:
        return ()
    out = []
    for column in _split(clause.group(1)):
        column = re.sub(r"^\s*DISTINCT\s+", "", column.strip(), flags=re.I)
        alias = re.search(rf"\s+AS\s+({_IDENT})\s*$", column, re.I)
        expression = column[: alias.start()] if alias else column
        source = re.sub(
            rf"(?<![\w.$])({_IDENT})\b(?!\s*\()",
            lambda m: owner_of.get(m.group(1), m.group(1)),
            expression.strip(),
        )
        name = alias.group(1) if alias else expression.strip()
        out.append(name if source == name else f"{name} = {source}")
    return tuple(out)


def _split(clause: str) -> list[str]:
    columns, depth, current = [], 0, ""
    for char in clause:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            columns.append(current)
            current = ""
        else:
            current += char
    columns.append(current)
    return [c for c in columns if c.strip()]


def _negated(text: str, p: ParameterSpec) -> bool:
    """Whether the comparison of `p` is written under a NOT (`NOT i.Invoice STARTS WITH $p2`),
    so the description does not say the opposite of what the query keeps."""
    operator = r"\s+".join(map(re.escape, str(p.operator).split()))
    pattern = (
        rf"\bNOT\s*\(?\s*{_IDENT}\.{re.escape(p.property)}\s*{operator}\s*\${re.escape(p.name)}\b"
    )
    return bool(re.search(pattern, text, re.I))


def _operand(p: ParameterSpec) -> str:
    """`$name`, or for a fixed parameter its value: it is part of what the template means
    (`STARTS WITH "C"`), the same on every use."""
    if p.fixed and isinstance(p.example, (str, int, float)) and not isinstance(p.example, bool):
        return json.dumps(p.example, ensure_ascii=False)
    return f"${p.name}"


def describe(parsed: ParsedQuery) -> str:
    """A short deterministic description of what a template returns and takes."""
    parts = []
    if parsed.returns:
        parts.append("Returns " + ", ".join(parsed.returns))
    conditions = [
        ("not " if _negated(parsed.text, p) else "")
        + f"{p.owner}.{p.property} {p.operator} {_operand(p)}".replace("  ", " ")
        for p in parsed.parameters
        if p.role == "compare"
    ]
    if conditions:
        parts.append("where " + " and ".join(conditions))
    limits = [p.name for p in parsed.parameters if p.role == "limit"]
    if limits:
        parts.append("limited to $" + limits[0] + " rows")
    elements = [*parsed.labels, *parsed.relationship_types]
    if elements:
        parts.append("over " + ", ".join(elements))
    return "; ".join(parts)


def _spec(
    name: str, text: str, owner_of: dict[str, str], schema: SchemaSummary, example: Any
) -> ParameterSpec:
    p = re.escape("$" + name) + r"(?!\w)"
    role, owner, prop, operator, cast = "other", "", "", "", ""
    if m := re.search(
        rf"\b({_IDENT})\.({_IDENT})\s*({_OPERATOR}|IN)\s*(?:({_CAST})\(\s*)?{p}", text, re.I
    ):
        variable, prop, operator, cast = m.group(1), m.group(2), m.group(3).upper(), m.group(4)
        role, owner = "compare", owner_of.get(variable, "")
    elif m := next(
        (
            (owner_name, inner)
            for owner_name, body in _PATTERN_MAP.findall(text)
            for inner in re.findall(rf"({_IDENT})\s*:\s*(?:{_CAST}\(\s*)?{p}", body)
        ),
        None,
    ):
        role, owner, prop, operator = "compare", m[0], m[1], "="
    elif re.search(rf"\bLIMIT\s+{p}", text, re.I):
        role = "limit"
    if not cast and (m := re.search(rf"({_CAST})\(\s*{p}", text, re.I)):
        cast = m.group(1)

    holder = (schema.node(owner) or schema.relationship(owner)) if owner else None
    info = holder.property(prop) if holder is not None else None
    if operator == "IN":
        type_name = "LIST"
    elif cast:
        type_name = _CAST_TYPE[cast.lower()]
    elif role == "limit":
        type_name = "INTEGER"
    elif info is not None and info.type != "LIST":
        type_name = info.type
    else:
        type_name = _type_of(example)
    return ParameterSpec(name, type_name, role, owner, prop, operator, example)


def _type_of(value: Any) -> str:
    if isinstance(value, bool):
        return "BOOLEAN"
    if isinstance(value, int):
        return "INTEGER"
    if isinstance(value, float):
        return "FLOAT"
    if isinstance(value, list | tuple):
        return "LIST"
    return "STRING"


def _value(literal: str) -> Any:
    if literal[0] in "'\"":
        return re.sub(r"\\(.)", r"\1", literal[1:-1])
    if literal.lower() in ("true", "false"):
        return literal.lower() == "true"
    return float(literal) if "." in literal else int(literal)


def _columns(clause: str) -> list[str]:
    """Column names of a RETURN clause: the alias when there is one, else the expression."""
    columns, depth, current = [], 0, ""
    for char in clause:
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if char == "," and depth == 0:
            columns.append(current)
            current = ""
        else:
            current += char
    columns.append(current)
    out = []
    for column in columns:
        column = re.sub(r"^\s*DISTINCT\s+", "", column.strip(), flags=re.I)
        alias = re.search(rf"\bAS\s+({_IDENT})\s*$", column, re.I)
        if column:
            out.append(alias.group(1) if alias else column)
    return out
