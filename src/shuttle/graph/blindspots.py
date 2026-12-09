"""Blind-spot notes, kept in the memory graph: which fields a stored query compares with fixed
values, and which values the data holds for those fields.

    (:Template)-[:FILTERS {constants, params, negated, at}]->(:SchemaElement)
                                  the stored query compares this field with the string values
                                  in `constants` and with the parameters named in `params`
    (:SchemaElement {value_set, value_set_at})
                                  every distinct value of a low-cardinality field, read once
                                  from the data (at most `CAP` values; absent when there are more)
    (:Template {filters_at})      when the stored query was last read for comparisons

With those, "reads 3 of 5 values of Invoice.status; leaves out refunded, void" is computed for
any answer from the memory store alone: no model, and no data graph at read time. The reading
of the query text is `shuttle.blindspot` (pure). Nothing here changes trust or what is served.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from typing import Any

import relate

from shuttle import blindspot
from shuttle.contracts import ParameterSpec
from shuttle.errors import LedgerError
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, element_key
from shuttle.graph.store import Connection, plain

CAP = 12  # a field with more distinct values than this is not a set of categories

_DISTINCT = {
    LABEL: """
MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL
RETURN DISTINCT x[$property] AS v LIMIT $limit
""",
    RELATIONSHIP: """
MATCH ()-[x:$($owner)]->() WHERE x[$property] IS NOT NULL
RETURN DISTINCT x[$property] AS v LIMIT $limit
""",
}
_UNREAD = """
MATCH (t:Template)
WHERE t.graph = $graph AND ($all OR t.filters_at IS NULL)
RETURN t.id AS id, t.text AS text, t.parameters AS parameters
ORDER BY t.at, t.id
"""
_OWNER_KIND = """
MATCH (e:SchemaElement {graph: $graph, name: $name}) WHERE e.kind IN ['label', 'relationship']
RETURN e.kind AS kind
"""
_SET_VALUES = """
MATCH (e:SchemaElement {key: $key})
SET e.value_set = $values, e.value_set_at = $at
"""
_LINK_FILTER = """
MATCH (t:Template {id: $id}), (e:SchemaElement {key: $key})
MERGE (t)-[f:FILTERS]->(e)
SET f.constants = $constants, f.params = $params, f.negated = $negated, f.at = $at
"""
_MARK_READ = "MATCH (t:Template {id: $id}) SET t.filters_at = $at"
# What one stored query compares with fixed values, with the values the data holds.
FILTERS = """
MATCH (t:Template {id: $id})-[f:FILTERS]->(e:SchemaElement)
RETURN e.key AS key, e.name AS name, f.constants AS constants, f.params AS params,
       f.negated AS negated, e.value_set AS present
ORDER BY name
"""
_TEMPLATE = """
MATCH (t:Template {id: $id}) RETURN t.parameters AS parameters, t.canonical AS question
"""
_ANSWER = """
MATCH (q:Question)-[:GOT]->(a:Answer {id: $answer_id})-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (x)-[:INSTANCE_OF]->(served:Template)
OPTIONAL MATCH (kept:Template)-[:APPROVED_FROM]->(a)
RETURN q.text AS question, x.params AS params, coalesce(served.id, kept.id) AS template,
       coalesce(served.parameters, kept.parameters) AS parameters
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return plain(conn.execute(statement, params).data())
    except relate.Error as exc:
        raise LedgerError(f"blind-spot statement failed: {exc}") from None


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def distinct_values(
    data: Connection, kind: str, owner: str, prop: str, cap: int = CAP
) -> tuple[str, ...] | None:
    """Every distinct value of one property, when there are at most `cap` and all are text.
    None otherwise: the field is not a small set of categories, so nothing is said about it."""
    statement = _DISTINCT.get(kind)
    if statement is None:
        return None
    try:
        rows = data.execute(statement, {"owner": owner, "property": prop, "limit": cap + 1}).data()
    except relate.Error:
        return None
    values = [row["v"] for row in rows]
    if not values or len(values) > cap or not all(isinstance(v, str) for v in values):
        return None
    return tuple(sorted(values))


def _specs(parameters: str | None) -> tuple[ParameterSpec, ...]:
    return tuple(ParameterSpec(**p) for p in json.loads(parameters or "[]"))


def record(
    memory: Connection, data: Connection, graph: str, *, template_id: str = "", force: bool = False
) -> int:
    """Read the stored queries of `graph` that have not been read yet (only `template_id` when
    given; all again with `force`) for comparisons with fixed values, link each to those fields
    and store the fields' distinct values. Returns how many `FILTERS` links were written. Needs
    the data graph once; idempotent."""
    rows = _run(memory, _UNREAD, graph=graph, all=force)
    written = 0
    scanned: dict[str, tuple[str, ...] | None] = {}
    for row in rows:
        if template_id and row["id"] != template_id:
            continue
        at = _now()
        for found in blindspot.value_filters(row["text"], _specs(row["parameters"])):
            kinds = _run(memory, _OWNER_KIND, graph=graph, name=found.owner)
            if len(kinds) != 1:
                continue
            key = element_key(graph, PROPERTY, found.element)
            if key not in scanned:
                scanned[key] = distinct_values(data, kinds[0]["kind"], found.owner, found.property)
                if scanned[key] is not None:
                    _run(memory, _SET_VALUES, key=key, values=list(scanned[key]), at=at)
            if scanned[key] is None:
                continue
            _run(memory, _LINK_FILTER, id=row["id"], key=key, constants=list(found.constants),
                 params=list(found.params), negated=found.negated, at=at)  # fmt: skip
            written += 1
        _run(memory, _MARK_READ, id=row["id"], at=at)
    return written


def notes(
    filters: Sequence[Mapping[str, Any]], params: Mapping[str, Any], question: str = ""
) -> list[dict[str, Any]]:
    """The blind-spot notes of one use of a stored query: for each field it compares with fixed
    values, what it reads of the values the data holds. A comparison whose values the question
    itself names is what was asked for, so nothing is said about it; a note is about values
    the query chose. Without a question every comparison is described (`named` False).
    Pure: `filters` are rows of `FILTERS` (or of `weave.QUERIES`)."""
    out = []
    for row in filters:
        owner, _, prop = row["name"].rpartition(".")
        found = blindspot.ValueFilter(
            owner, prop, tuple(row["constants"] or ()), tuple(row["params"] or ()),
            bool(row["negated"]),
        )  # fmt: skip
        used = blindspot.values_used(found, params)
        if used is None:
            continue
        cover = blindspot.coverage(found, used, row["present"] or ())
        if cover is None or (question and blindspot.named(used, question)):
            continue
        out.append(
            {
                "field": cover.element,
                "key": row.get("key", ""),
                "note": blindspot.note(cover),
                "reads": list(cover.reads),
                "left_out": list(cover.left_out),
                "total": cover.total,
                "named": False,
            }
        )
    return out


def example_params(parameters: str | None) -> dict[str, Any]:
    """The values a stored query was written with (its parameters' examples)."""
    return {spec.name: spec.example for spec in _specs(parameters)}


def template_notes(memory: Connection, template_id: str) -> list[dict[str, Any]]:
    """The notes of a stored query as it was written: the values it reads that its own
    question did not name."""
    rows = _run(memory, _TEMPLATE, id=template_id)
    if not rows:
        return []
    return notes(
        _run(memory, FILTERS, id=template_id),
        example_params(rows[0]["parameters"]),
        rows[0]["question"] or "",
    )


def answer_notes(memory: Connection, answer_id: str) -> list[dict[str, Any]]:
    """The notes of one recorded answer: the stored query it came from, with this answer's
    values and this question's wording. Empty when nothing can be said."""
    rows = _run(memory, _ANSWER, answer_id=answer_id)
    if not rows or not rows[0]["template"]:
        return []
    row = rows[0]
    # the answer a stored query was kept from ran with literals, not with the parameters the
    # stored query has now: its values are the parameters' examples
    params = {**example_params(row["parameters"]), **json.loads(row["params"] or "{}")}
    return notes(_run(memory, FILTERS, id=row["template"]), params, row["question"])


def answer_template(memory: Connection, answer_id: str) -> str:
    """The stored query one recorded answer came from or was kept as ("" when none)."""
    rows = _run(memory, _ANSWER, answer_id=answer_id)
    return (rows[0]["template"] or "") if rows else ""
