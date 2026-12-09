"""The map of stores in the memory graph: which target every schema element belongs to, the
foreign keys between a SQL target's tables, and proposed join keys between targets.

    (:Target {name, kind, dialect, source, seen_at})
    (:SchemaElement)-[:IN_TARGET]->(:Target)             every element of the target
    (:SchemaElement {table})-[:REFERENCES {name}]->(:SchemaElement {table})   a foreign key
    (:SchemaElement {foreign key})-[:FROM_COLUMN|TO_COLUMN]->(:SchemaElement {column})
    (:SchemaElement {column})-[:JOINS_TO {overlap, method, status, at}]->(:SchemaElement)
                                                          the same values in two targets

Schema elements themselves are written by `shuttle.graph.drift` (snapshots) and
`shuttle.graph.registry` (template links); their keys are `<target name>|<kind>|<name>`, so a
template of any target `USES` its own target's elements and `impact`, `why` and `drift` need
no knowledge of what kind of store a target is. `JOINS_TO` is a structural proposal (sampled
values of a column all occur as values of a property in another target), never a fact.
Values are always parameters.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from typing import Any

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection

_RECORD = """
MERGE (t:Target {name: $name})
SET t.kind = $kind, t.dialect = $dialect, t.source = $source, t.seen_at = $at
WITH t
CALL (t) {
  MATCH (e:SchemaElement {graph: $name})
  SET e.target_kind = $kind
  MERGE (e)-[:IN_TARGET]->(t)
  RETURN count(e) AS elements
}
RETURN elements
"""
_REFERENCES = """
UNWIND $references AS r
MATCH (a:SchemaElement {key: r.from_table}), (b:SchemaElement {key: r.to_table})
MERGE (a)-[:REFERENCES {name: r.name}]->(b)
WITH r
MATCH (fk:SchemaElement {key: r.key}), (ca:SchemaElement {key: r.from_column}),
      (cb:SchemaElement {key: r.to_column})
MERGE (fk)-[:FROM_COLUMN]->(ca)
MERGE (fk)-[:TO_COLUMN]->(cb)
RETURN count(*) AS linked
"""
_TARGETS = """
MATCH (t:Target)
RETURN t.name AS name, t.kind AS kind, t.dialect AS dialect, t.source AS source,
       t.seen_at AS seen_at,
       COUNT { (t)<-[:IN_TARGET]-(e:SchemaElement) WHERE coalesce(e.present, true) } AS elements,
       COUNT { MATCH (x:Template {graph: t.name}) } AS templates,
       COUNT { MATCH (p:Plan)-[:HAS_STEP]->(:Step)-[:ROUTED_TO]->(:Template {graph: t.name})
               RETURN DISTINCT p } AS plans
ORDER BY name
"""
# Which (label, property) of a graph holds the sampled values of one column of another target.
_HOLDERS = """
MATCH (n)
UNWIND keys(n) AS property
WITH labels(n)[0] AS label, property, n[property] AS v
WHERE toString(v) IN $values
RETURN label, property, count(DISTINCT toString(v)) AS hits
ORDER BY hits DESC, label, property
LIMIT 5
"""
_JOIN = """
MATCH (a:SchemaElement {key: $from_key}), (b:SchemaElement {key: $to_key})
MERGE (a)-[j:JOINS_TO]->(b)
ON CREATE SET j.status = 'proposed', j.method = 'value-overlap', j.at = $at
SET j.overlap = $overlap
RETURN j.status AS status
"""
_JOINS = """
MATCH (a:SchemaElement)-[j:JOINS_TO]->(b:SchemaElement)
RETURN a.graph AS from_target, a.name AS from_element, b.graph AS to_target,
       b.name AS to_element, j.overlap AS overlap, j.method AS method, j.status AS status
ORDER BY from_target, from_element
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return conn.execute(statement, params).data()
    except relate.Error as exc:
        raise StoreError(f"target map statement failed: {exc}") from None


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def record_target(
    ledger: Connection, name: str, kind: str, dialect: str, source: str = "",
    references: Sequence[dict[str, str]] = (),
) -> int:  # fmt: skip
    """Record a target and tie every schema element of that name to it; returns how many.

    `source` is a short description of where the store is (a file name, never a full path).
    `references` are a SQL target's foreign keys: records with `name` (the foreign-key
    element) and `from_table`, `to_table`, `from_column`, `to_column` element names.
    """
    rows = _run(ledger, _RECORD, name=name, kind=kind, dialect=dialect, source=source, at=_now())
    if references:
        from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, element_key

        _run(
            ledger,
            _REFERENCES,
            references=[
                {
                    "name": r["name"],
                    "key": element_key(name, RELATIONSHIP, r["name"]),
                    "from_table": element_key(name, LABEL, r["from_table"]),
                    "to_table": element_key(name, LABEL, r["to_table"]),
                    "from_column": element_key(name, PROPERTY, r["from_column"]),
                    "to_column": element_key(name, PROPERTY, r["to_column"]),
                }
                for r in references
            ],
        )
    return rows[0]["elements"] if rows else 0


def targets(ledger: Connection) -> list[dict[str, Any]]:
    """The recorded targets with how many schema elements, templates and plans each has."""
    return _run(ledger, _TARGETS)


def propose_joins(
    data: Connection,
    ledger: Connection,
    graph: str,
    other: str,
    columns: Sequence[dict[str, Any]],
    *,
    min_overlap: float = 0.9,
    min_values: int = 5,
) -> list[dict[str, Any]]:
    """Propose join keys between another target's columns and the Relate graph `graph`.

    `columns` are the other target's property element records (`key`, `name`, `values`). A
    column whose sampled values (text identifiers, at least `min_values` of them) occur, at
    `min_overlap` or more, as values of one property of one label in `data` gets a `JOINS_TO`
    relationship to that property's element, status "proposed". Scans the graph once per
    column: meant for the explicit mapping step, not for every question.
    """
    from shuttle.graph.registry import PROPERTY, element_key

    out = []
    for column in columns:
        raw = list(column.get("values") or ())
        # identifiers only: text with a letter in it (small numbers and dates overlap by chance)
        if not all(isinstance(v, str) and any(c.isalpha() for c in v) for v in raw):
            continue
        values = list(raw)
        if len(values) < min_values:
            continue
        holders = _run(data, _HOLDERS, values=values)
        if not holders or holders[0]["hits"] / len(values) < min_overlap:
            continue
        best = holders[0]
        name = f"{best['label']}.{best['property']}"
        overlap = best["hits"] / len(values)
        to_key = element_key(graph, PROPERTY, name)
        linked = _run(ledger, _JOIN, from_key=column["key"], to_key=to_key, overlap=overlap,
                      at=_now())  # fmt: skip
        if linked:
            out.append({"from_target": other, "from_element": column["name"],
                        "to_target": graph, "to_element": name, "overlap": overlap})  # fmt: skip
    return out


def joins(ledger: Connection) -> list[dict[str, Any]]:
    """Every proposed or confirmed join key between targets."""
    return _run(ledger, _JOINS)
