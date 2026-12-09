"""The memory graph read as a whole: who asked what, which stored query answered it and which
fields that query reads (the weave); every answer served from one stored query (recall); the
nearest stored query that reads the same field differently (second opinion); and what no
stored query reads yet (the frontier).

    (:Template)-[:CORRECTS {by, note, at}]->(:Template)   a stored query that replaces another.
                                             One edge marks every answer served from the old
                                             one as "answered from a since-corrected query":
                                             the mark is a path, not a property on each answer.

Every statement is one read over the memory store, values as parameters. The two writes
(`link_correction`) add a relationship and nothing else; nothing is deleted or changed.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import relate

from shuttle.errors import LedgerError
from shuttle.graph.store import Connection, plain

# Every thread of the weave in one statement: an agent's question, the answer it got, the
# stored query that answer came from (or was kept as) and when. A question nothing stored
# answered (a refusal, a miss handed back) has no stored query.
THREADS = """
MATCH (q:Question)-[:GOT]->(a:Answer)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (x)-[:INSTANCE_OF]->(served:Template)
OPTIONAL MATCH (kept:Template)-[:APPROVED_FROM]->(a)
OPTIONAL MATCH (a)-[:RECOMPILED_FROM]->(old:Answer)
RETURN a.id AS answer, q.id AS question_id, q.text AS question, a.at AS at, a.status AS status,
       a.path AS path, a.detail AS detail, x.params AS params,
       coalesce(served.id, kept.id) AS query, kept.id IS NOT NULL AS kept_here,
       old.id AS recomputed_from,
       COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS agents,
       COLLECT { MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan) RETURN DISTINCT p.id }
         AS plans
ORDER BY a.at, a.id
"""
# Every stored query with the fields it reads, the fields it compares with fixed values
# (`FILTERS`, see `shuttle.graph.blindspots`) and what it corrects or was corrected by.
QUERIES = """
MATCH (t:Template)
RETURN t.id AS id, t.canonical AS question, t.proposed_by AS written_by, t.at AS at,
       t.graph AS graph,
       COLLECT { MATCH (t)-[:USES]->(e:SchemaElement) RETURN e.key ORDER BY e.key } AS reads,
       COLLECT { MATCH (t)-[f:FILTERS]->(e:SchemaElement)
                 RETURN {key: e.key, name: e.name, constants: f.constants, params: f.params,
                         negated: f.negated, present: e.value_set}
                 ORDER BY e.name } AS filters,
       COLLECT { MATCH (t)-[:CORRECTS]->(o:Template) RETURN o.id ORDER BY o.id } AS corrects,
       COLLECT { MATCH (t)<-[:CORRECTS]-(n:Template) RETURN n.id ORDER BY n.id } AS corrected_by,
       COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS served
ORDER BY t.at, t.id
"""
# The fields, labels and relationship types at least one stored query reads.
FIELDS = """
MATCH (e:SchemaElement)<-[:USES]-(t:Template)
OPTIONAL MATCH (e)-[:PROPERTY_OF]->(o:SchemaElement)
RETURN e.key AS key, e.name AS name, e.kind AS kind, o.name AS owner,
       coalesce(e.present, true) AS present, count(DISTINCT t) AS queries
ORDER BY coalesce(o.name, e.name), e.kind, e.name
"""
# Recall: every answer that rested on one stored query (served from it, or the answer it was
# kept from), who received it, when, with which values, the multi-step questions that used
# it, and whether it has been recomputed since.
RECALL = """
MATCH (t:Template {id: $id})
CALL (t) {
  MATCH (t)<-[:INSTANCE_OF]-(x:Query)<-[:FROM_QUERY]-(a:Answer)
  RETURN a, x, 'served' AS how
  UNION
  MATCH (t)-[:APPROVED_FROM]->(a:Answer)-[:FROM_QUERY]->(x:Query)
  RETURN a, x, 'kept from' AS how
}
MATCH (a)<-[:GOT]-(q:Question)
RETURN a.id AS answer, how, q.text AS question, x.params AS params, a.at AS at,
       a.status AS status, a.row_count AS row_count, a.trust AS trust,
       COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS agents,
       COLLECT { MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan)-[:PLANS]->(pq:Question)
                 RETURN DISTINCT {plan: p.id, question: pq.text} } AS plans,
       COLLECT { MATCH (n:Answer)-[:RECOMPILED_FROM]->(a) RETURN n.id ORDER BY n.at }
         AS recomputed_as
ORDER BY a.at, a.id
"""
# What a stored query was corrected by, and what it corrects.
CORRECTIONS = """
MATCH (t:Template {id: $id})
RETURN COLLECT { MATCH (n:Template)-[c:CORRECTS]->(t)
                 RETURN {id: n.id, question: n.canonical, by: c.by, note: c.note, at: c.at}
                 ORDER BY c.at } AS corrected_by,
       COLLECT { MATCH (t)-[c:CORRECTS]->(o:Template)
                 RETURN {id: o.id, question: o.canonical, by: c.by, note: c.note, at: c.at}
                 ORDER BY c.at } AS corrects
"""
# The mark on one answer: it was served from a stored query that has since been corrected.
SINCE_CORRECTED = """
MATCH (a:Answer {id: $answer_id})
CALL (a) {
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(old:Template)
  RETURN old
  UNION
  MATCH (a)<-[:APPROVED_FROM]-(old:Template)
  RETURN old
}
MATCH (old)<-[c:CORRECTS]-(new:Template)
RETURN old.id AS old, new.id AS new, new.canonical AS question, c.by AS by, c.at AS at,
       COLLECT { MATCH (n:Answer)-[:RECOMPILED_FROM]->(a) RETURN n.id ORDER BY n.at }
         AS recomputed_as
ORDER BY c.at
"""
# Second opinion: the other stored queries that read a field this one compares with fixed
# values, each with the path to it through that field (two hops in the memory graph) and how
# many parts of the data model the two read in common. The caller keeps the ones that read the
# field differently (no fixed values, or other values) and are about the same data.
SECOND_OPINION = """
MATCH p = (t:Template {id: $id})-[:FILTERS]->(e:SchemaElement)<-[:USES]-(o:Template)
WHERE o <> t AND o.graph = t.graph
OPTIONAL MATCH (o)-[g:FILTERS]->(e)
RETURN e.key AS key, e.name AS field, o.id AS id, o.canonical AS question,
       o.proposed_by AS written_by, o.parameters AS parameters,
       g IS NOT NULL AS filtered, g.constants AS constants, g.params AS params,
       g.negated AS negated, length(p) AS hops,
       [n IN nodes(p) | {label: labels(n)[0], id: coalesce(n.id, n.key),
                         name: coalesce(n.canonical, n.name)}] AS path,
       [r IN relationships(p) | type(r)] AS types,
       COUNT { (o)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS served,
       COUNT { (t)-[:USES]->(:SchemaElement)<-[:USES]-(o) } AS shared,
       COUNT { (t)-[:USES]->(:SchemaElement) } AS mine,
       COUNT { (o)-[:USES]->(:SchemaElement) } AS theirs,
       EXISTS { (o)<-[:CORRECTS]-(:Template) } AS corrected
ORDER BY field, filtered, shared DESC, id
"""
# The same word on another field: other stored queries that compare a different field, one
# this stored query does not read, with fixed values, with that field's values and the
# two-hop paths between the two stored queries (through what both read). The caller keeps
# the ones where a value this query compares with is also a value of that other field.
OTHER_FIELD = """
MATCH (t:Template {id: $id})-[f:FILTERS]->(a:SchemaElement)
MATCH (o:Template)-[:FILTERS]->(b:SchemaElement)
WHERE o <> t AND o.graph = t.graph AND b <> a AND b.value_set IS NOT NULL
  AND NOT EXISTS { (t)-[:USES]->(b) }
MATCH p = (t)-[:USES]->(:SchemaElement)<-[:USES]-(o)
RETURN a.name AS field, f.constants AS my_constants, f.params AS my_params,
       f.negated AS my_negated, b.key AS key, b.name AS other_field, b.value_set AS present,
       o.id AS id, o.canonical AS question, o.proposed_by AS written_by, length(p) AS hops,
       [n IN nodes(p) | {label: labels(n)[0], id: coalesce(n.id, n.key),
                         name: coalesce(n.canonical, n.name)}] AS path,
       [r IN relationships(p) | type(r)] AS types,
       COUNT { (o)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS served,
       COUNT { (t)-[:USES]->(:SchemaElement)<-[:USES]-(o) } AS shared,
       COUNT { (t)-[:USES]->(:SchemaElement) } AS mine,
       EXISTS { (o)<-[:CORRECTS]-(:Template) } AS corrected
ORDER BY field, other_field, shared DESC, id
"""
# The frontier: parts of the data model no stored query reads yet, and questions that were
# asked and refused.
UNREAD = """
MATCH (e:SchemaElement {graph: $graph})
WHERE coalesce(e.present, true) AND NOT EXISTS { (e)<-[:USES]-(:Template) }
OPTIONAL MATCH (e)-[:PROPERTY_OF]->(o:SchemaElement)
RETURN e.key AS key, e.name AS name, e.kind AS kind, o.name AS owner
ORDER BY coalesce(o.name, e.name), e.kind, e.name
"""
REFUSED = """
MATCH (q:Question)-[:GOT]->(a:Answer {status: 'refused'})
WHERE NOT EXISTS { MATCH (q)-[:GOT]->(b:Answer) WHERE b.status <> 'refused' }
RETURN q.text AS question, count(a) AS times, min(a.at) AS first_at, max(a.at) AS last_at,
       collect(DISTINCT a.refusal_reason) AS reasons, collect(a.detail)[0] AS detail,
       COLLECT { MATCH (q)-[:GOT]->(:Answer)-[:ASKED_BY]->(g:Agent)
                 RETURN DISTINCT g.name ORDER BY g.name } AS agents
ORDER BY times DESC, first_at
"""
_GRAPHS = "MATCH (t:Template) RETURN DISTINCT t.graph AS graph ORDER BY graph"
_LINK_CORRECTS = """
MATCH (new:Template {id: $new}), (old:Template {id: $old})
MERGE (new)-[c:CORRECTS]->(old)
ON CREATE SET c.by = $by, c.note = $note, c.at = $at
"""
# The wordings that led to the old stored query now lead to the one that corrects it.
_COPY_PHRASINGS = """
MATCH (q:Question)-[:PHRASING_OF]->(:Template {id: $old})
MATCH (new:Template {id: $new})
MERGE (q)-[:PHRASING_OF]->(new)
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return plain(conn.execute(statement, params).data())
    except relate.Error as exc:
        raise LedgerError(f"memory statement failed: {exc}") from None


def threads(conn: Connection) -> list[dict[str, Any]]:
    """One row per answer: its question, who asked, and the stored query behind it."""
    return _run(conn, THREADS)


def queries(conn: Connection) -> list[dict[str, Any]]:
    """Every stored query with what it reads, filters and corrects."""
    return _run(conn, QUERIES)


def fields(conn: Connection) -> list[dict[str, Any]]:
    """Schema elements a stored query reads, with how many read each."""
    return _run(conn, FIELDS)


def recall(conn: Connection, template_id: str) -> list[dict[str, Any]]:
    """Every answer that rested on one stored query, oldest first."""
    return _run(conn, RECALL, id=template_id)


def corrections(conn: Connection, template_id: str) -> dict[str, list[dict[str, Any]]]:
    rows = _run(conn, CORRECTIONS, id=template_id)
    return rows[0] if rows else {"corrected_by": [], "corrects": []}


def since_corrected(conn: Connection, answer_id: str) -> list[dict[str, Any]]:
    """The corrections that reach this answer along the graph (empty when none does)."""
    return _run(conn, SINCE_CORRECTED, answer_id=answer_id)


def second_opinions(conn: Connection, template_id: str) -> list[dict[str, Any]]:
    """Other stored queries on a field this one compares with fixed values, with the shortest
    path to each."""
    return _run(conn, SECOND_OPINION, id=template_id)


def other_fields(conn: Connection, template_id: str) -> list[dict[str, Any]]:
    """Other stored queries that compare a field this one does not read with fixed values."""
    return _run(conn, OTHER_FIELD, id=template_id)


def unread(conn: Connection, graph: str) -> list[dict[str, Any]]:
    return _run(conn, UNREAD, graph=graph)


def refused(conn: Connection) -> list[dict[str, Any]]:
    return _run(conn, REFUSED)


def graphs(conn: Connection) -> list[str]:
    return [row["graph"] for row in _run(conn, _GRAPHS) if row["graph"]]


def link_correction(conn: Connection, new_id: str, old_id: str, *, by: str, note: str) -> None:
    """Record that one stored query corrects another, and let the old one's wordings lead to
    the new one. Idempotent."""
    at = dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")
    _run(conn, _LINK_CORRECTS, new=new_id, old=old_id, by=by, note=note, at=at)
    _run(conn, _COPY_PHRASINGS, new=new_id, old=old_id)
