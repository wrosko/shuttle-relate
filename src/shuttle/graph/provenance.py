"""Provenance and impact as single path queries over the ledger store. All are reads.

    why        everything one answer rests on: decisions (with corrections), the template, the
               evidence about it, the schema elements it uses and the plans that used the answer
    why_path   the shortest chain from an answer to a schema element
    impact     what a schema element's rename or removal reaches: templates, their answers and
               later recompiles, answers whose decisions chose it by name, and plan steps
    dependants after a correction: the templates it demotes, the answers served from them and
               the plans that used those answers
    recompute  after a correction: the answers to re-derive and the plan steps downstream of them
    plan_dag   a plan's steps with dependencies, reuse and what each step rests on

Each is one Cypher statement using quantified path patterns, `CALL (x) { ... UNION ... }` and
COLLECT / COUNT / EXISTS subqueries. Values are always parameters.
"""

from __future__ import annotations

from typing import Any

import relate

from shuttle.errors import LedgerError
from shuttle.graph.store import Connection

_WHY = """
MATCH (a:Answer {id: $answer_id})<-[:GOT]-(q:Question)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (x)-[:INSTANCE_OF]->(t:Template)
RETURN q.text AS question, a.status AS status, a.path AS path, a.trust AS trust,
  a.reading AS reading, a.row_count AS row_count, a.at AS at, x.text AS query,
  x.params AS params,
  COLLECT { MATCH (a)-[:USED]->(d:Decision)
            OPTIONAL MATCH (fix:Decision)-[:SUPERSEDES]->+(d)
            WHERE NOT EXISTS { (:Decision)-[:SUPERSEDES]->(fix) }
            RETURN {id: d.id, slot: d.slot, kind: d.kind,
                    choice: CASE d.kind WHEN 'generate' THEN '(generated)' ELSE d.choice END,
                    probability: d.probability, method: d.method, model: d.model,
                    corrected_to: fix.choice, corrected_by: fix.by}
            ORDER BY d.seq } AS decisions,
  t.id AS template, t.canonical AS template_question, t.proposed_by AS template_written_by,
  COLLECT { MATCH (ev:Evidence)-[:ABOUT]->(t)
            RETURN {kind: ev.kind, by: ev.by, note: ev.note, at: ev.at,
                    from_answers: COUNT { (ev)-[:FROM_ANSWER]->(:Answer) }}
            ORDER BY ev.at } AS evidence,
  COLLECT { MATCH (t)-[:USES]->(e:SchemaElement)
            OPTIONAL MATCH (e)-[:PROPERTY_OF]->(o:SchemaElement)
            RETURN {name: e.name, kind: e.kind, owner: o.name,
                    present: coalesce(e.present, true)}
            ORDER BY e.name } AS schema_elements,
  COLLECT { MATCH (t)-[:RESTS_ON]->(d0:Decision) RETURN d0.id } AS template_rests_on,
  COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS template_answers,
  COLLECT { MATCH (a)<-[:ANSWERED_BY]-(s:Step)<-[:HAS_STEP]-(p:Plan)-[:PLANS]->(pq:Question)
            RETURN {plan: p.id, step: s.ord, question: pq.text} } AS plans,
  COLLECT { MATCH (a)<-[:ANSWERED_BY]-(s:Step)<-[side:LEFT|RIGHT]-(j:Join)<-[:HAS_JOIN]-(p:Plan)
            MATCH (j)-[:LEFT|RIGHT]->(o:Step) WHERE o <> s
            RETURN {plan: p.id, step: s.ord, side: toLower(type(side)), with_step: o.ord,
                    how: j.how, left_key: j.left_key, right_key: j.right_key,
                    row_count: j.row_count} } AS joins,
  COLLECT { MATCH (a)-[:RECOMPILED_FROM]->+(old:Answer) RETURN old.id } AS replaces,
  COLLECT { MATCH (new:Answer)-[:RECOMPILED_FROM]->+(a) RETURN new.id } AS replaced_by
"""
# The same trail as a subgraph (for a visualiser): every path of up to four hops outward.
_WHY_GRAPH = """
MATCH (a:Answer {id: $answer_id})
MATCH p = (a)-[:USED|FROM_QUERY|INSTANCE_OF|USES|PROPERTY_OF]->{1,4}(end)
RETURN [n IN nodes(p) | {label: labels(n)[0],
                         name: coalesce(n.name, n.canonical, n.slot, n.status, n.id)}] AS nodes,
       [r IN relationships(p) | type(r)] AS types
"""
_WHY_PATH = """
MATCH (a:Answer {id: $answer_id}), (e:SchemaElement {graph: $graph, name: $name})
MATCH p = SHORTEST 1 (a)-[:FROM_QUERY|INSTANCE_OF|USES|PROPERTY_OF]->+(e)
RETURN [n IN nodes(p) | coalesce(n.name, n.canonical, n.status, labels(n)[0])] AS path,
       [r IN relationships(p) | type(r)] AS types
"""
_IMPACT = """
MATCH (e:SchemaElement {graph: $graph, name: $name})
CALL (e) {
  MATCH (e)<-[:PROPERTY_OF]-{0,1}(:SchemaElement)<-[:USES]-(t:Template)
  OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)
  RETURN t.id AS template, a.id AS answer, 'template' AS via
  UNION
  MATCH (d:Decision {choice: e.name})<-[:USED]-(a:Answer)
  RETURN null AS template, a.id AS answer, 'decision:' + d.slot AS via
}
OPTIONAL MATCH (later:Answer)-[:RECOMPILED_FROM]->+(:Answer {id: answer})
OPTIONAL MATCH (:Answer {id: answer})<-[:ANSWERED_BY]-(s:Step)<-[:HAS_STEP]-(p:Plan)
RETURN collect(DISTINCT template) AS templates,
       collect(DISTINCT answer) + collect(DISTINCT later.id) AS answers,
       collect(DISTINCT via) AS via,
       collect(DISTINCT p.id) AS plans,
       COLLECT { MATCH (e)<-[:PROPERTY_OF]-{0,1}(u:SchemaElement)<-[:USES]-(t:Template)
                 WITH DISTINCT t, u ORDER BY t.id, u.name
                 RETURN {template: t.id, question: t.canonical, through: u.name} } AS detail
"""
_RECOMPUTE = """
MATCH (fix:Decision {id: $correction_id})-[:SUPERSEDES]->+(old:Decision)
CALL (old) {
  MATCH (a:Answer)-[:USED]->(old) RETURN a, 'used' AS why
  UNION
  MATCH (old)<-[:RESTS_ON]-(:Template)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)
  RETURN a, 'template' AS why
}
WITH DISTINCT a, why
WHERE NOT EXISTS { (:Answer)-[:RECOMPILED_FROM]->(a) }
OPTIONAL MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:DEPENDS_ON]-+(s:Step)-[:ANSWERED_BY]->(down:Answer)
OPTIONAL MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan)
RETURN collect(DISTINCT a.id) AS direct, collect(DISTINCT why) AS why,
       collect(DISTINCT down.id) AS downstream, collect(DISTINCT p.id) AS plans
"""
_DEPENDANTS = """
MATCH (fix:Decision {id: $correction_id})-[:SUPERSEDES]->+(old:Decision)
CALL (old) {
  MATCH (a:Answer)-[:USED]->(old)
  OPTIONAL MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(t:Template)
  RETURN t
  UNION
  MATCH (old)<-[:RESTS_ON]-(t:Template)
  RETURN t
}
WITH DISTINCT t WHERE t IS NOT NULL
OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(served:Answer)
OPTIONAL MATCH (t)-[:APPROVED_FROM]->(src:Answer)
WITH collect(DISTINCT t.id) AS templates, collect(DISTINCT served) + collect(DISTINCT src) AS got
RETURN templates, [a IN got | a.id] AS answers,
       COLLECT { UNWIND got AS a MATCH (a)<-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan)
                 RETURN DISTINCT p.id } AS plans
"""
_PLAN_DAG = """
MATCH (p:Plan {id: $plan_id})-[:PLANS]->(cq:Question)
MATCH (p)-[:HAS_STEP]->(s:Step)
OPTIONAL MATCH (s)-[r:ANSWERED_BY]->(a:Answer)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(t:Template)
RETURN cq.text AS question, p.kind AS kind, p.method AS method, p.at AS at,
       s.ord AS ord, s.text AS sub_question, s.origin AS origin, s.status AS status,
       s.detail AS detail,
       COLLECT { MATCH (s)-[dep:DEPENDS_ON]->(n:Step)
                 RETURN {ord: n.ord, parameter: dep.parameter, value: dep.value}
                 ORDER BY n.ord } AS needs,
       a.id AS answer, a.row_count AS row_count, a.trust AS trust, a.path AS path,
       coalesce(r.reused, false) AS reused,
       t.id AS template, t.at < p.at AS template_older_than_plan,
       COUNT { (s)<-[:DEPENDS_ON]-+(:Step) } AS dependents,
       COUNT { (a)-[:USED]->(:Decision) } AS decisions,
       EXISTS { (s)-[:ROUTED_TO]->(:Template) } AS routed
ORDER BY ord
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return conn.execute(statement, params).data()
    except relate.Error as exc:
        raise LedgerError(f"provenance statement failed: {exc}") from None


def why(conn: Connection, answer_id: str) -> dict[str, Any]:
    """Everything one answer rests on, as one record (see the module docstring)."""
    rows = _run(conn, _WHY, answer_id=answer_id)
    if not rows:
        raise LedgerError(f"no answer with id {answer_id!r}")
    from shuttle.graph.meanings import MeaningStore  # how each element behind it was read

    return {**rows[0], "meanings": MeaningStore(conn, read_only=True).why(answer_id)}


def why_graph(conn: Connection, answer_id: str) -> list[dict[str, Any]]:
    """The trail as paths (node summaries and relationship types), for drawing."""
    return _run(conn, _WHY_GRAPH, answer_id=answer_id)


def why_path(conn: Connection, answer_id: str, graph: str, element: str) -> dict[str, Any] | None:
    """The shortest chain from an answer to a schema element, or None if there is none."""
    rows = _run(conn, _WHY_PATH, answer_id=answer_id, graph=graph, name=element)
    return rows[0] if rows else None


def impact(conn: Connection, graph: str, element: str) -> dict[str, Any]:
    """What renaming or removing a schema element reaches. `element` is a label, a
    relationship type or "Owner.property"; a label or type includes its properties."""
    rows = _run(conn, _IMPACT, graph=graph, name=element)
    if not rows:
        return {"templates": [], "answers": [], "via": [], "plans": [], "detail": []}
    return rows[0]


def recompute(conn: Connection, correction_id: str) -> dict[str, Any]:
    """Answers to re-derive after a correction (not yet recompiled), the answers of plan steps
    downstream of them through any number of dependencies, and the plans involved."""
    rows = _run(conn, _RECOMPUTE, correction_id=correction_id)
    return rows[0] if rows else {"direct": [], "why": [], "downstream": [], "plans": []}


def dependants(conn: Connection, correction_id: str) -> dict[str, list[str]]:
    """What a correction reaches through templates, in one path query: the templates registered
    from the corrected decision or serving an answer that used it, every answer served from
    those templates, and the plans whose steps used those answers."""
    rows = _run(conn, _DEPENDANTS, correction_id=correction_id)
    out = rows[0] if rows else {}
    return {k: sorted(set(out.get(k) or [])) for k in ("templates", "answers", "plans")}


def plan_dag(conn: Connection, plan_id: str) -> list[dict[str, Any]]:
    """A plan's steps in order with what each needs, what answered it and whether a stored
    template was reused."""
    rows = _run(conn, _PLAN_DAG, plan_id=plan_id)
    if not rows:
        raise LedgerError(f"no plan with id {plan_id!r}")
    return rows
