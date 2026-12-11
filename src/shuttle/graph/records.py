"""Single records of a data store, for the live page: a few nodes of a label, the node a row
of an answer names, and the records one or two relationships away from it.

Labels, relationship types and field names travel as parameters. Everything here reads; the
one write, `set_fields`, is for the session's own working copy of a shipped data set.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection, check_read_only, plain

_SAMPLE = "MATCH (n:$($label)) RETURN properties(n) AS record LIMIT $limit"
_COUNT = "MATCH (n:$($label)) RETURN count(n) AS records"
_NAMED = """
MATCH (n:$($label)) WHERE any(k IN keys(n) WHERE n[k] IN $values)
RETURN properties(n) AS record LIMIT $limit
"""
_WITH_VALUE = "MATCH (n:$($label)) WHERE n[$field] = $value RETURN count(n) AS records"
_BEHIND = """
MATCH (a:$($from))-[r*1..3]-(b:$($to))
WHERE a[$field] = $value AND size(r) <= $hops AND all(x IN r WHERE type(x) IN $types)
RETURN DISTINCT properties(b) AS record LIMIT $limit
"""
_SET = """
MATCH (n:$($label)) WHERE n[$field] = $value
SET n += $to
RETURN count(n) AS changed
"""

KEYS = ("id", "number", "name", "title", "code")  # the field that names a record, in this order
BEHIND = 200  # records read behind one row, before they are narrowed
_LITERAL = re.compile(r"'((?:[^'\\]|\\.)*)'")


def _run(conn: Connection, statement: str, params: dict[str, Any], what: str) -> list[dict]:
    try:
        return conn.execute(statement, params).data()
    except relate.Error as exc:
        raise StoreError(f"could not read {what}: {' '.join(str(exc).split())}") from None


def key_of(record: Mapping[str, Any], label: str = "") -> str:
    """The field that names a record: `id`, a number or a name, a field named as the label,
    a field ending in id or code; else its first field by name."""
    names = sorted(record)
    lowered = {name.lower(): name for name in names}
    for want in (*KEYS[:2], label.lower(), *KEYS[2:]):
        if want and want in lowered:
            return lowered[want]
    for ending in ("id", "code", "no"):
        for name in names:
            if name.lower().endswith(ending):
                return name
    return names[0] if names else ""


def shown(
    record: Mapping[str, Any], first: Sequence[str] = (), limit: int = 2, label: str = ""
) -> list[str]:
    """The fields to show beside a record's key: `first`, then a state, an amount, a date."""
    key = key_of(record, label)
    picked = [name for name in first if name in record and name != key]

    def take(test: Any) -> None:
        for name in sorted(record):
            if len(picked) < limit and name != key and name not in picked and test(name):
                picked.append(name)
                return

    take(lambda n: n.lower() in ("status", "state", "severity", "kind", "type"))
    take(lambda n: isinstance(record[n], int | float) and not isinstance(record[n], bool))
    take(lambda n: n.lower().endswith(("_on", "_at", "date")))
    take(lambda n: isinstance(record[n], str))
    take(lambda n: True)
    return picked[:limit]


def card(record: Mapping[str, Any], first: Sequence[str] = (), label: str = "") -> dict[str, Any]:
    """A record as the page shows it: its key, two fields, and every field for a closer look."""
    key = key_of(record, label)
    return {
        "label": label,
        "key": key,
        "id": record.get(key),
        "fields": [[name, record[name]] for name in shown(record, first, label=label)],
        "all": dict(record),
    }


def sample(conn: Connection, label: str, limit: int = 3) -> dict[str, Any]:
    """How many nodes a label has now, and the first few as records."""
    count = _run(conn, _COUNT, {"label": label}, label)[0]["records"]
    rows = _run(conn, _SAMPLE, {"label": label, "limit": limit}, label)
    return {
        "label": label,
        "count": count,
        "records": [card(plain(r["record"]), label=label) for r in rows],
    }


def literals(text: str, params: Mapping[str, Any]) -> list[Any]:
    """The values a query compares with: its quoted literals and its parameters."""
    found: list[Any] = [m.replace("\\'", "'") for m in _LITERAL.findall(text)]
    found += [v for v in params.values() if isinstance(v, str | int) and not isinstance(v, bool)]
    return found


_NODE = re.compile(r"\(\s*(\w+)\s*:\s*(\w+)\s*(?:\{([^}]*)\})?")
_PAIR = re.compile(r"(\w+)\s*:\s*(\$\w+|'[^']*'|\"[^\"]*\"|-?\d+(?:\.\d+)?)")
_EQUALS = re.compile(r"(\w+)\.(\w+)\s*=\s*(\$\w+|'[^']*'|\"[^\"]*\"|-?\d+(?:\.\d+)?)")


def filters(text: str, params: Mapping[str, Any]) -> list[tuple[str, Any]]:
    """The equality filters a query states, as (`Label.field`, value) in its order: the
    property maps of its node patterns and its `variable.field = value` comparisons, with
    parameters filled in. Other conditions are left out; nothing is guessed."""

    def value(token: str) -> Any:
        if token.startswith("$"):
            return params.get(token[1:])
        if token[0] in "'\"":
            return token[1:-1]
        return float(token) if "." in token else int(token)

    label_of: dict[str, str] = {}
    found: list[tuple[str, Any]] = []
    for variable, label, inside in _NODE.findall(text):
        label_of[variable] = label
        for field, token in _PAIR.findall(inside or ""):
            found.append((f"{label}.{field}", value(token)))
    for m in _EQUALS.finditer(text):
        variable, field, token = m.groups()
        if variable in label_of and not re.search(r"\bNOT\s*\(?\s*$", text[: m.start()], re.I):
            found.append((f"{label_of[variable]}.{field}", value(token)))
    return [pair for pair in dict.fromkeys(found) if pair[1] is not None]


_OPS = r"<>|!=|<=|>=|=|<|>|IN\b|STARTS\s+WITH|ENDS\s+WITH|CONTAINS|IS\s+NOT\s+NULL|IS\s+NULL"
_VALUE = r"\$\w+|'[^']*'|\"[^\"]*\"|-?\d+(?:\.\d+)?|\[[^\]]*\]"
_COMPARE = re.compile(rf"(\bNOT\s+)?\(?\s*\b(\w+)\.(\w+)\s*({_OPS})\s*({_VALUE})?", re.IGNORECASE)
_COALESCE = re.compile(
    rf"\bcoalesce\(\s*(\w+)\.(\w+)\s*,\s*('[^']*'|\"[^\"]*\")\s*\)\s*(<>|!=|=)\s*({_VALUE})",
    re.IGNORECASE,
)
_SYMBOL = {"=": "=", "<>": "≠", "!=": "≠", "<": "<", "<=": "≤", ">": ">", ">=": "≥",
           "IN": "in", "STARTS WITH": "starts with", "ENDS WITH": "ends with",
           "CONTAINS": "contains"}  # fmt: skip
_NEGATED = {"=": "≠", "≠": "=", "<": "≥", "≤": ">", ">": "≤", "≥": "<", "in": "not in"}


def _shown_value(token: str, params: Mapping[str, Any]) -> str | None:
    if token.startswith("$"):
        v = params.get(token[1:])
        if v is None:
            return None
        return ", ".join(str(x) for x in v) if isinstance(v, list | tuple) else str(v)
    if token.startswith("["):
        return ", ".join(t.strip().strip("'\"") for t in token[1:-1].split(",") if t.strip())
    return token.strip("'\"")


def compared(field: str, operator: str, value: Any) -> str | None:
    """One comparison in words with its true operator ("status ≠ churned"); None for an
    operator it cannot say."""
    name = field.rpartition(".")[2].replace("_", " ")
    op = " ".join((operator or "=").upper().split())
    if op in ("IS NULL", "IS NOT NULL"):
        return f"{name} empty" if op == "IS NULL" else f"{name} set"
    symbol = _SYMBOL.get(op)
    if symbol is None or value is None:
        return None
    shown = ", ".join(str(v) for v in value) if isinstance(value, list | tuple) else str(value)
    return f"{name} {symbol} {shown}"


def readings_of(text: str, params: Mapping[str, Any]) -> dict[str, str | None]:
    """How a query reads each field it compares, in words with the true operator, keyed by
    `Label.field`: "status = overdue", "status ≠ churned", "status empty or status ≠ churned",
    "amount ≥ 100 and amount < 500", "status in open, overdue". A field whose conditions
    cannot be said simply (an operator negated in a way not listed, a value not known, three
    or more conditions mixing AND and OR) maps to None: say it some other way, never as an
    equality it is not. Pure."""
    label_of = {variable: label for variable, label, _ in _NODE.findall(text)}
    parts: dict[str, list[tuple[int, int, str | None]]] = {}
    for _variable, label, inside in _NODE.findall(text):
        for field, token in _PAIR.findall(inside or ""):
            value = _shown_value(token, params)
            name = field.replace("_", " ")
            parts.setdefault(f"{label}.{field}", []).append(
                (-1, -1, None if value is None else f"{name} = {value}")
            )
    for m in _COALESCE.finditer(text):  # coalesce(c.status, '') <> $p: an empty field counts
        variable, field, default, op, token = m.groups()
        if variable not in label_of:
            continue
        name, op = field.replace("_", " "), " ".join(op.upper().split())
        value, symbol = _shown_value(token, params), _SYMBOL.get(op)
        said = None
        if value is not None and symbol in ("=", "≠"):
            empty = (default.strip("'\"") == value) == (symbol == "=")
            said = (
                f"{name} empty or {name} {symbol} {value}" if empty else f"{name} {symbol} {value}"
            )
        parts.setdefault(f"{label_of[variable]}.{field}", []).append((m.start(), m.end(), said))
    for m in _COMPARE.finditer(text):
        negated, variable, field, op, token = m.groups()
        if variable not in label_of:
            continue
        name, op = field.replace("_", " "), " ".join(op.upper().split())
        said: str | None
        if op in ("IS NULL", "IS NOT NULL"):
            empty = (op == "IS NULL") != bool(negated)
            said = f"{name} empty" if empty else f"{name} set"
        else:
            value = _shown_value(token, params) if token else None
            symbol = _SYMBOL.get(op)
            if negated and symbol is not None:
                symbol = _NEGATED.get(symbol)
            said = None if value is None or symbol is None else f"{name} {symbol} {value}"
        parts.setdefault(f"{label_of[variable]}.{field}", []).append((m.start(), m.end(), said))
    out: dict[str, str | None] = {}
    for key, found in parts.items():
        if any(said is None for _, _, said in found):
            out[key] = None
            continue
        words = list(dict.fromkeys(said for _, _, said in found if said))
        joins = [
            "or" if re.search(r"\bOR\b", text[a[1] : b[0]], re.IGNORECASE) else "and"
            for a, b in zip(found, found[1:], strict=False)
            if a[1] >= 0 and b[0] >= 0
        ]
        if len(set(joins)) > 1:
            out[key] = None
        else:
            out[key] = f" {joins[0] if joins else 'and'} ".join(words)
    return out


def behind(
    conn: Connection,
    row: Sequence[Any],
    labels: Sequence[str],
    types: Sequence[str],
    query_values: Iterable[Any] = (),
    limit: int = 8,
    prefer: str = "",
    keep: tuple[str, Any] | None = None,
) -> dict[str, Any]:
    """The records behind one row of an answer, as far as they can be read honestly.

    `labels` and `types` are the labels and relationship types the answer's query names, in
    its order. The row's own text and whole-number values are looked up as field values of
    those labels, first label first:

    - one node holds a value: that is the row's record ("one"). The records shown are the
      nodes of the query's last other label (or `prefer`, when the query names it) within
      its relationships of that node; when some
      of them hold a value the query compares with, only those ("narrowed" says by what).
      A numeric field of them that adds up to a number in the row is reported as `sum`.
    - several nodes hold it: the row is a group ("group"): how many, and the first few.
    - no node holds any: nothing is claimed ("none").
    """
    values = [v for v in row if isinstance(v, str | int) and not isinstance(v, bool) and v != ""]
    numbers = [float(v) for v in row if isinstance(v, int | float) and not isinstance(v, bool)]
    group: dict[str, Any] | None = None
    for label in dict.fromkeys(labels) if values else ():
        found = _run(conn, _NAMED, {"label": label, "values": values, "limit": 2}, label)
        if not found:
            continue
        record = plain(found[0]["record"])
        field = next((k for k in sorted(record) if record[k] in values), "")
        if not field:
            continue
        if len(found) > 1:
            second = plain(found[1]["record"])
            if second.get(field) != record[field]:
                continue  # two records named by different values: neither one record nor a group
            if group is None:
                params = {"label": label, "field": field, "value": record[field]}
                count = _run(conn, _WITH_VALUE, params, label)[0]["records"]
                group = {
                    "kind": "group",
                    "label": label,
                    "field": field,
                    "value": record[field],
                    "count": count,
                    "records": [card(plain(r["record"]), [field], label) for r in found],
                }
            continue
        others = [name for name in dict.fromkeys(labels) if name != label]
        out: dict[str, Any] = {
            "kind": "one",
            "label": label,
            "record": card(record, [field], label),
        }
        if not others or not types:
            return out | {"of": label, "records": [], "count": 0}
        to = prefer if prefer in others else others[-1]
        params = {
            "from": label,
            "to": to,
            "field": field,
            "value": record[field],
            "types": list(dict.fromkeys(types)),
            "hops": min(len(set(types)), 3),
            "limit": BEHIND,
        }
        nodes = [plain(r["record"]) for r in _run(conn, _BEHIND, params, to)]
        wanted = [v for v in query_values if v not in values]
        narrowed = next(
            (
                (name, value)
                for value in wanted
                for name in sorted({k for n in nodes for k in n})
                if any(n.get(name) == value for n in nodes)
            ),
            None,
        )
        if keep:  # read again after a change: the filter stays, even when it now holds fewer
            narrowed = (str(keep[0]), keep[1])
        if narrowed:
            nodes = [n for n in nodes if n.get(narrowed[0]) == narrowed[1]]
        total = None
        for name in sorted({k for n in nodes for k in n}):
            figures = [n.get(name) for n in nodes]
            if not all(isinstance(f, int | float) and not isinstance(f, bool) for f in figures):
                continue
            added = float(sum(figures))
            if any(abs(added - number) < 0.005 for number in numbers):
                total = {"field": name, "value": added}
                break
        first = [
            name for name in (narrowed[0] if narrowed else "", total and total["field"]) if name
        ]
        return out | {
            "of": to,
            "count": len(nodes),
            "capped": len(nodes) >= BEHIND,
            "narrowed": {"field": narrowed[0], "value": narrowed[1]} if narrowed else None,
            "sum": total,
            "records": [card(n, first, to) for n in nodes[:limit]],
        }
    return group or {"kind": "none"}


def set_fields(conn: Connection, label: str, field: str, value: Any, to: dict[str, Any]) -> int:
    """Set fields on the nodes of `label` whose `field` is `value`; how many changed. For a
    working copy only."""
    params = {"label": label, "field": field, "value": value, "to": to}
    try:
        return int(conn.execute(_SET, params).data()[0]["changed"])
    except relate.Error as exc:
        raise StoreError(f"the change was not applied: {' '.join(str(exc).split())}") from None


def read(
    conn: Connection, text: str, params: dict[str, Any], cap: int = 200
) -> tuple[list[str], list[list[Any]], bool]:
    """Run one read-only statement as it is written: its columns, at most `cap` rows, and
    whether there were more. A statement that writes is refused before it runs."""
    check = check_read_only(conn, text, params)
    if not check.ok:
        raise StoreError(f"refusing to run: {check.error}")
    cursor = conn.cursor()
    try:
        cursor.execute(text, params)
        columns = list(cursor.keys())
        fetched = cursor.fetchmany(cap + 1)
    except relate.Error as exc:
        raise StoreError(f"query failed: {' '.join(str(exc).split())}") from None
    finally:
        cursor.close()
    rows = [[plain(row[c]) for c in columns] for row in fetched[:cap]]
    return columns, rows, len(fetched) > cap
