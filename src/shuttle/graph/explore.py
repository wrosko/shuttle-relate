"""Reads for the visual explorer (`shuttle ui`): the ask history, what one answer or schema
element is connected to, the memory store's own shape and the stored drift record.

Every statement here is a read and runs on a read-only connection; values are parameters.
The provenance statements themselves (`why`, `impact`, the plan DAG) stay in
`shuttle.graph.provenance`; this module runs them and exposes their text so the explorer can
show the Cypher that produced what is on screen.
"""

from __future__ import annotations

from typing import Any

import relate

from shuttle.contracts import NEGATIVE_EVIDENCE
from shuttle.errors import LedgerError
from shuttle.graph import provenance
from shuttle.graph.drift import DRIFT_BY
from shuttle.graph.store import Connection, plain

# The statements of `shuttle.graph.provenance`, by the name the explorer shows them under.
STATEMENTS = {
    "why": provenance._WHY.strip(),
    "why_trail": provenance._WHY_GRAPH.strip(),
    "impact": provenance._IMPACT.strip(),
    "plan": provenance._PLAN_DAG.strip(),
}

_COUNTS = """
MATCH (n)
RETURN labels(n)[0] AS label, count(*) AS nodes
ORDER BY nodes DESC, label
"""
# The memory store's own shape: how many relationships of each type join each pair of labels.
_SHAPE = """
MATCH (a)-[r]->(b)
RETURN labels(a)[0] AS source, type(r) AS type, labels(b)[0] AS target, count(*) AS n
ORDER BY n DESC, source, type, target
"""
# The stored query that was approved from this answer (a first ask whose writers agreed, or
# the reading a caller chose).
_KEPT_AS = """
MATCH (t:Template)-[:APPROVED_FROM]->(a:Answer {id: $answer_id})
RETURN t.id AS template
ORDER BY template
"""
# The readings an ambiguous answer returned to its caller.
_READINGS = """
MATCH (a:Answer {id: $answer_id})-[r:CANDIDATE]->(x:Query)
RETURN r.choice AS choice, r.model AS model, r.reading AS reading, r.row_count AS row_count,
       x.text AS query
ORDER BY choice
"""
# Every schema element a stored query reads, with the stored queries that read it.
_FIELDS = """
MATCH (t:Template)-[:USES]->(e:SchemaElement)
OPTIONAL MATCH (e)-[:PROPERTY_OF]->(o:SchemaElement)
RETURN e.key AS key, e.name AS name, e.kind AS kind, e.type AS type, e.note AS note,
       coalesce(e.present, true) AS present, o.name AS owner,
       collect(DISTINCT t.id) AS templates
ORDER BY name
"""
# The ask history: every answer with its question, what it was served from and whether it
# belongs to a plan step; every model judgment with its cost; every plan.
_ANSWERS = """
MATCH (q:Question)-[:GOT]->(a:Answer)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (a)-[:RECOMPILED_FROM]->(old:Answer)
OPTIONAL MATCH (p:Plan)-[:HAS_STEP]->(s:Step)-[:ANSWERED_BY]->(a)
RETURN a.id AS id, q.text AS question, a.status AS status, a.path AS path, a.trust AS trust,
       a.reused AS reused, a.row_count AS row_count, a.refusal_reason AS refusal_reason,
       a.cost_usd AS cost_usd, a.asked_at AS asked_at, a.at AS at,
       x.template_id AS template, old.id AS recompiled_from, old.status AS recompiled_status,
       p.id AS plan, s.ord AS step, a.detail AS detail,
       COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS asked_by
ORDER BY a.at, a.id
"""
_JUDGMENTS = """
MATCH (d:Decision)
RETURN d.id AS id, d.at AS at, d.kind AS kind, d.method AS method, d.model AS model,
       d.cost_usd AS cost_usd, d.latency_s AS latency_s,
       coalesce(d.cache_creation_input_tokens, 0) AS cache_write_tokens
ORDER BY d.seq
"""
_PLANS = """
MATCH (p:Plan)-[:PLANS]->(q:Question)
RETURN p.id AS id, p.at AS at, p.kind AS kind, p.method AS method, p.status AS status,
       p.cost_usd AS cost_usd, p.decide_calls AS decide_calls,
       p.generate_calls AS generate_calls, q.text AS question,
       COUNT { (p)-[:HAS_STEP]->(:Step) } AS steps,
       COUNT { MATCH (p)-[:HAS_STEP]->(:Step)-[r:ANSWERED_BY]->(:Answer) WHERE r.reused }
         AS reused_steps
ORDER BY p.at, p.id
"""
# What surrounds an answer's trail and is not on a path outward from it: its question, the
# evidence about its template, the plan steps that used it.
_WHY_CONTEXT = """
MATCH (a:Answer {id: $answer_id})<-[:GOT]-(q:Question)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (x)-[:INSTANCE_OF]->(t:Template)
RETURN q.id AS question, x.id AS query, t.id AS template, a.detail AS detail,
  COLLECT { MATCH (a)-[:ASKED_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS asked_by,
  COLLECT { MATCH (a)-[:USED]->(d:Decision) RETURN d.id } AS decisions,
  COLLECT { MATCH (ev:Evidence)-[:ABOUT]->(t) RETURN ev.id } AS evidence,
  COLLECT { MATCH (t)-[:USES]->(e:SchemaElement) RETURN e.key } AS elements,
  COLLECT { MATCH (t)-[:USES]->(:SchemaElement)-[:PROPERTY_OF]->(o:SchemaElement)
            RETURN DISTINCT o.key } AS owners,
  COLLECT { MATCH (a)<-[:ANSWERED_BY]-(s:Step) RETURN s.id } AS steps,
  COLLECT { MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan) RETURN DISTINCT p.id }
    AS plans
"""
_ELEMENT = """
MATCH (e:SchemaElement {key: $key})
RETURN e.graph AS graph, e.name AS name, e.kind AS kind, e.type AS type,
       e.description AS description, e.values AS values, e.note AS note,
       coalesce(e.present, true) AS present,
       COLLECT { MATCH (e)<-[:PROPERTY_OF]-(p:SchemaElement) RETURN p.key ORDER BY p.key }
         AS properties,
       COLLECT { MATCH (e)<-[:PROPERTY_OF]-{0,1}(u:SchemaElement)<-[:USES]-(:Template)
                 RETURN DISTINCT u.key } AS used
"""
_ELEMENT_NAMED = _ELEMENT.replace("{key: $key}", "{name: $name}").replace(
    "RETURN e.graph", "RETURN e.key AS key, e.graph"
)
_TEMPLATE_SERVED = """
MATCH (t:Template {id: $id})<-[:INSTANCE_OF]-(x:Query)<-[:FROM_QUERY]-(a:Answer)
MATCH (a)<-[:GOT]-(q:Question)
RETURN a.id AS answer, q.text AS question, x.params AS params, a.at AS at, a.trust AS trust,
       a.row_count AS row_count, a.reused AS reused
ORDER BY a.at, a.id
"""
_TEMPLATE_CONTEXT = """
MATCH (t:Template {id: $id})
RETURN
  COLLECT { MATCH (t)-[:USES]->(e:SchemaElement)
            RETURN {key: e.key, name: e.name, kind: e.kind, note: e.note,
                    present: coalesce(e.present, true)}
            ORDER BY e.name } AS elements,
  COLLECT { MATCH (t)-[:RESTS_ON]->(d:Decision)
            RETURN {id: d.id, slot: d.slot, kind: d.kind, model: d.model} ORDER BY d.seq }
    AS rests_on,
  COLLECT { MATCH (s:Step)-[:ROUTED_TO]->(t) RETURN s.id } AS steps,
  COLLECT { MATCH (t)-[:APPROVED_FROM]->(a:Answer) RETURN a.id } AS approved_from
"""
_PLAN_CONTEXT = """
MATCH (p:Plan {id: $plan_id})-[:PLANS]->(q:Question)
RETURN q.id AS question, properties(p) AS plan,
  COLLECT { MATCH (p)-[:HAS_STEP]->(s:Step) RETURN s.id ORDER BY s.ord } AS steps,
  COLLECT { MATCH (p)-[:HAS_STEP]->(:Step)-[:ANSWERED_BY]->(a:Answer) RETURN a.id } AS answers,
  COLLECT { MATCH (p)-[:HAS_STEP]->(:Step)-[:ROUTED_TO]->(t:Template) RETURN DISTINCT t.id }
    AS templates,
  COUNT { (p)-[:RESTS_ON]->(:Decision) } AS decisions
"""
# The stored record of schema drift: snapshots, elements that went away (and what they were
# renamed to), elements a later snapshot added, and the evidence that demoted templates.
_SNAPSHOTS = """
MATCH (s:SchemaSnapshot)
RETURN s.id AS id, s.graph AS graph, s.at AS at, s.size AS size,
       COLLECT { MATCH (s)-[:PREVIOUS]->(p:SchemaSnapshot) RETURN p.id } AS previous
ORDER BY s.at, s.id
"""
_RETIRED = """
MATCH (e:SchemaElement)
WHERE e.present = false
RETURN e.key AS key, e.name AS name, e.kind AS kind, e.retired_at AS at, e.values AS values,
       COLLECT { MATCH (e)-[r:RENAMED_TO]->(n:SchemaElement)
                 RETURN {key: n.key, name: n.name, overlap: r.overlap, values: n.values} }
         AS renamed_to
ORDER BY e.name
"""
_ADDED = """
MATCH (s:SchemaSnapshot)-[:PREVIOUS]->(p:SchemaSnapshot)
MATCH (s)-[:HAS]->(e:SchemaElement)
WHERE NOT EXISTS { (p)-[:HAS]->(e) }
RETURN e.key AS key, e.name AS name, e.kind AS kind, s.at AS at
ORDER BY e.name
"""
_NEGATIVE = """
MATCH (ev:Evidence)-[:ABOUT]->(t:Template)
WHERE ev.kind IN $kinds
RETURN ev.id AS id, ev.kind AS kind, ev.by AS by, ev.note AS note, ev.at AS at,
       t.id AS template, t.canonical AS question,
       COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS answers
ORDER BY ev.at, ev.id
"""
# Every standing definition (a field's stored meaning, a business term, a reading a named
# caller chose) with who set it and the schema elements it is about.
_DEFINITIONS = """
MATCH (d:Definition {current: true})
RETURN d.id AS id, d.kind AS kind, d.name AS name, d.value AS value, d.text AS text,
       d.source AS source, d.confidence AS confidence, d.model AS model, d.at AS at,
       coalesce(d.stale, false) AS stale,
       COLLECT { MATCH (d)-[:SET_BY]->(c:Caller) RETURN c.id ORDER BY c.id } AS set_by,
       COLLECT { MATCH (d)-[:MEANING_OF|READS]->(e:SchemaElement) RETURN e.key ORDER BY e.key }
         AS elements
ORDER BY d.kind, d.name, d.value
"""
_GRAPHS = """
MATCH (n) WHERE (n:Question OR n:SchemaElement) AND n.graph IS NOT NULL
RETURN DISTINCT n.graph AS graph ORDER BY graph
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return plain(conn.execute(statement, params).data())
    except relate.Error as exc:
        raise LedgerError(f"explorer statement failed: {exc}") from None


def counts(conn: Connection) -> dict[str, int]:
    """Nodes per label, every label in the store."""
    return {row["label"]: row["nodes"] for row in _run(conn, _COUNTS)}


def shape(conn: Connection) -> list[dict[str, Any]]:
    """Relationship counts per (source label, type, target label)."""
    return _run(conn, _SHAPE)


def kept_as(conn: Connection, answer_id: str) -> list[str]:
    """Ids of the stored queries approved from this answer."""
    return [row["template"] for row in _run(conn, _KEPT_AS, answer_id=answer_id)]


def fields(conn: Connection) -> list[dict[str, Any]]:
    """Schema elements that at least one stored query reads."""
    return _run(conn, _FIELDS)


def history(conn: Connection) -> dict[str, list[dict[str, Any]]]:
    """The raw ask history: `answers`, `judgments` (decisions and writer calls) and `plans`."""
    return {
        "answers": _run(conn, _ANSWERS),
        "judgments": _run(conn, _JUDGMENTS),
        "plans": _run(conn, _PLANS),
    }


def why(conn: Connection, answer_id: str) -> dict[str, Any]:
    """`provenance.why` for one answer, with the ids of everything on its trail."""
    record = provenance.why(conn, answer_id)
    context = _run(conn, _WHY_CONTEXT, answer_id=answer_id)[0]
    readings = _run(conn, _READINGS, answer_id=answer_id)
    return {"record": plain(record), "context": context, "readings": readings}


def element(conn: Connection, key: str) -> dict[str, Any]:
    """One schema element by key, with what `provenance.impact` says depends on it."""
    rows = _run(conn, _ELEMENT, key=key)
    if not rows:  # the plain name the command line takes: `Employee.role`
        named = _run(conn, _ELEMENT_NAMED, name=key)
        if len(named) > 1:
            stores = ", ".join(sorted(r["key"] for r in named))
            raise LedgerError(f"{key!r} names more than one schema element: {stores}")
        rows = named
    if not rows:
        raise LedgerError(f"no schema element with key or name {key!r}")
    found = rows[0]
    key = found.get("key", key)
    reach = provenance.impact(conn, found["graph"], found["name"])
    return {"element": {**found, "key": key}, "impact": plain(reach)}


def template_context(conn: Connection, template_id: str) -> dict[str, Any]:
    """What a template detail needs beside the registry record: the answers it served, the
    schema elements it uses, the judgments it rests on and the plan steps routed to it."""
    rows = _run(conn, _TEMPLATE_CONTEXT, id=template_id)
    context = (
        rows[0] if rows else {"elements": [], "rests_on": [], "steps": [], "approved_from": []}
    )
    return {**context, "served": _run(conn, _TEMPLATE_SERVED, id=template_id)}


def plan(conn: Connection, plan_id: str) -> dict[str, Any]:
    """`provenance.plan_dag` for one plan, with the ids of the nodes it touches."""
    rows = provenance.plan_dag(conn, plan_id)
    return {"rows": plain(rows), "context": _run(conn, _PLAN_CONTEXT, plan_id=plan_id)[0]}


def drift_record(conn: Connection) -> dict[str, list[dict[str, Any]]]:
    """What the store remembers about schema change and other negative evidence."""
    negative = _run(conn, _NEGATIVE, kinds=list(NEGATIVE_EVIDENCE))
    return {
        "snapshots": _run(conn, _SNAPSHOTS),
        "retired": _run(conn, _RETIRED),
        "added": _run(conn, _ADDED),
        "demoted": [row for row in negative if row["by"] == DRIFT_BY],
        "other_negative": [row for row in negative if row["by"] != DRIFT_BY],
    }


def definitions(conn: Connection) -> list[dict[str, Any]]:
    """Every standing definition with who set it and the schema elements it is about."""
    return _run(conn, _DEFINITIONS)


def graph_names(conn: Connection) -> list[str]:
    """Names of the data graphs this memory store has answered questions about."""
    return [row["graph"] for row in _run(conn, _GRAPHS)]
