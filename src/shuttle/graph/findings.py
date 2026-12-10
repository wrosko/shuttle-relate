"""Findings in the memory graph: what an agent concluded and what the conclusion rests on.

    (:Finding {id, graph, title, text, kind, question, at, search_text, e, embedding_model})
    (:Finding)-[:WRITTEN_BY]->(:Agent {name})
    (:Finding)-[:RESTS_ON {rows_digest, row_count}]->(:Answer)   the recorded answers the agent
                                             relied on, each with the digest of the rows it
                                             returned when the finding was written
    (:Finding)-[:ABOUT {via}]->(:SchemaElement)   derived by following each answer to its query
                                             and the fields that query reads ('answers')
    (:Finding)-[:ABOUT]->(:Entity {key, graph, label, ref, name, text})   a specific thing in
                                             the data the agent named: a pointer (label, key,
                                             display name), never a copy of the row
    (:Entity)-[:OF_LABEL]->(:SchemaElement {kind:'label'})
    (:Finding)-[:ANSWERS]->(:Question)       the question it answers
    (:Finding)-[:SUPERSEDES]->(:Finding)     a later finding that replaces it
    (:Finding)-[:REACHED_BY]->(:Plan {kind:'flow', method:'noted', by})   the flow that led to
                                             it: the caller's recorded steps in order, the
                                             ones that support the finding and the ones that
                                             did not (other runs, empty results, errors)
    (:Plan)-[:FLOW_FOR]->(:Question)         the question the flow was for
    (:Plan)-[:FLOW_STEP]->(:Step {ord, text, origin, status, detail, role, query, params,
                                  row_count, rows_digest})   the existing Plan and Step labels,
                                             with the query kept on the step so the flow can
                                             be run again; `text` is what the step was for.
                                             A flow hangs off its own two relationship types
                                             (not PLANS and HAS_STEP), so the statements that
                                             list, replay and count compound plans do not see
                                             it and read what they read before
    (:Step)-[:ANSWERED_BY]->(:Answer)   (:Step)-[:ROUTED_TO]->(:Template)   as for any plan
    (:Step)-[:READS]->(:SchemaElement)       the fields the step's query reads
    (:Plan {method:'rerun'})-[:DERIVED_FROM {by, at, changed}]->(:Plan)   a flow run again,
                                             as it was or with a component changed
    (:Attempt {id, graph, at, question, query, params, reason, detail})-[:TRIED_BY]->(:Agent)
                                             a query an agent ran for a question that did not
                                             run (an error): kept so a flow can show it

Nothing is updated in place or deleted. Whether a finding is superseded, and whether
something under it changed (a stored query it rests on was corrected, a field one of its
queries reads is gone), is read along the graph each time, not stored on the finding.

`FIND` is one statement: full-text and vector search over the findings, the schema elements
and entities the question names (and the findings about them), and the wordings of the
questions the findings rest on, fused by reciprocal rank, filtered, and returned with
everything each finding rests on. Every value is a parameter.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import relate

from shuttle import matchlog
from shuttle.errors import LedgerError
from shuttle.graph.registry import LABEL, element_key
from shuttle.graph.retrieval import DEFAULT_DIMS, ELEMENT_TEXT, lucene_text
from shuttle.graph.store import Connection, plain
from shuttle.graph.teach import QUESTION_TEXT

FINDING_TEXT, FINDING_VECTOR, ENTITY_TEXT = "finding_text", "finding_vec", "entity_text"
DEAD_END_TEXT = "dead_end_text"

_INDEXES = (
    "CREATE INDEX finding_id IF NOT EXISTS FOR (n:Finding) ON (n.id)",
    "CREATE INDEX entity_key IF NOT EXISTS FOR (n:Entity) ON (n.key)",
    "CREATE FULLTEXT INDEX finding_text IF NOT EXISTS FOR (n:Finding) ON EACH [n.search_text] "
    "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}",
    "CREATE FULLTEXT INDEX entity_text IF NOT EXISTS FOR (n:Entity) ON EACH [n.text] "
    "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}",
    # what was tried and why it led nowhere: set only on the dead-end steps of a flow
    "CREATE FULLTEXT INDEX dead_end_text IF NOT EXISTS FOR (n:Step) ON EACH [n.ruled_out] "
    "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}",
)
_VECTOR = (
    "CREATE VECTOR INDEX finding_vec IF NOT EXISTS FOR (n:Finding) ON (n.e) OPTIONS "
    "{{indexConfig: {{`vector.dimensions`: {dims}, `vector.similarity_function`: 'cosine'}}}}"
)
_SHOW = "SHOW INDEXES"
_MODELS = (
    "MATCH (f:Finding) WHERE f.embedding_model IS NOT NULL "
    "RETURN DISTINCT f.embedding_model AS model ORDER BY model"
)
_COUNT = "MATCH (f:Finding) RETURN count(f) AS n"

# What `note` reads about the answers it is given: the question, the query and the rows digest
# recorded with each, so the finding can be checked later.
ANSWERS = """
UNWIND $ids AS id
OPTIONAL MATCH (a:Answer {id: id})<-[:GOT]-(q:Question)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
WITH id, a, q, x,
     COLLECT { MATCH (x)-[:INSTANCE_OF]->(t:Template)
               RETURN {id: t.id, canonical: t.canonical} ORDER BY t.id }
       + COLLECT { MATCH (t:Template)-[:APPROVED_FROM]->(a)
                   RETURN {id: t.id, canonical: t.canonical} ORDER BY t.id } AS stored
RETURN id, a.id AS answer, a.status AS status, q.graph AS graph, q.text AS question,
       x.id AS query_id, x.text AS query, x.params AS params, x.target_kind AS target_kind,
       x.dialect AS dialect, a.row_count AS row_count, a.rows_digest AS rows_digest, a.at AS at,
       a.detail AS detail, a.path AS path, a.trust AS trust, a.truncated AS truncated,
       stored[0].id AS template, stored[0].canonical AS template_question,
       COLLECT { MATCH (x)-[:TOUCHES]->(e:SchemaElement) RETURN e.key ORDER BY e.key }
         + COLLECT { MATCH (x)-[:INSTANCE_OF]->(:Template)-[:USES]->(e:SchemaElement)
                     RETURN e.key ORDER BY e.key }
         + COLLECT { MATCH (a)<-[:APPROVED_FROM]-(:Template)-[:USES]->(e:SchemaElement)
                     RETURN e.key ORDER BY e.key } AS reads
"""
# The caller's recorded steps since a time: the answers it was given and the queries of its
# own that did not run. `note` builds the flow from these.
WINDOW = """
MATCH (g:Agent {name: $by})<-[:ASKED_BY]-(a:Answer)<-[:GOT]-(q:Question)
WHERE a.at > $since AND q.graph = $graph AND NOT a.id IN $cited
  AND NOT (a.status = 'refused' AND a.detail ENDS WITH $miss)
  AND NOT EXISTS { (a)<-[:ANSWERED_BY]-(:Step)<-[:FLOW_STEP]-(:Plan {method: 'rerun'}) }
RETURN a.id AS id ORDER BY a.at DESC LIMIT $cap
"""
_ANSWER_STARTS = """
UNWIND $starts AS start
OPTIONAL MATCH (a:Answer) WHERE a.id STARTS WITH start
RETURN start, collect(a.id)[0..2] AS ids
"""
ATTEMPTS = """
MATCH (g:Agent {name: $by})<-[:TRIED_BY]-(n:Attempt)
WHERE n.at > $since AND n.graph = $graph
RETURN n.id AS id, n.at AS at, n.question AS question, n.query AS query, n.params AS params,
       n.reason AS reason, n.detail AS detail
ORDER BY n.at DESC LIMIT $cap
"""
_LAST_NOTE = """
MATCH (:Agent {name: $by})<-[:WRITTEN_BY]-(f:Finding {graph: $graph})
RETURN max(f.at) AS at
"""
_CREATE_ATTEMPT = """
MERGE (g:Agent {name: $by})
CREATE (n:Attempt)-[:TRIED_BY]->(g)
SET n = $props
"""
_CREATE_FLOW = """
MATCH (q:Question {id: $question_id})
CREATE (p:Plan)-[:FLOW_FOR]->(q)
SET p = $props
WITH p
OPTIONAL MATCH (f:Finding {id: $finding_id})
FOREACH (_ IN CASE WHEN f IS NULL THEN [] ELSE [1] END | CREATE (f)-[:REACHED_BY]->(p))
WITH p
OPTIONAL MATCH (old:Plan {id: $derived_from})
FOREACH (_ IN CASE WHEN old IS NULL THEN [] ELSE [1] END |
  CREATE (p)-[:DERIVED_FROM {by: $by, at: p.at, changed: $changed}]->(old))
RETURN p.id AS id
"""
_CREATE_FLOW_STEPS = """
MATCH (p:Plan {id: $plan_id})
UNWIND $steps AS s
CREATE (p)-[:FLOW_STEP]->(step:Step)
SET step = s.props
WITH step, s
CALL (step, s) {
  OPTIONAL MATCH (t:Template {id: s.template_id})
  FOREACH (_ IN CASE WHEN t IS NULL THEN [] ELSE [1] END | CREATE (step)-[:ROUTED_TO]->(t))
  WITH step, s
  OPTIONAL MATCH (a:Answer {id: s.answer_id})
  FOREACH (_ IN CASE WHEN a IS NULL THEN [] ELSE [1] END |
    CREATE (step)-[:ANSWERED_BY {reused: false, path: s.path, trust: s.trust}]->(a))
  WITH step, s
  UNWIND s.reads AS key
  MATCH (e:SchemaElement {key: key})
  MERGE (step)-[:READS]->(e)
  RETURN count(*) AS done
}
RETURN count(DISTINCT step) AS steps
"""
_FLOW_STEPS = """
       COLLECT { MATCH (p)-[:FLOW_STEP]->(s:Step)
                 OPTIONAL MATCH (s)-[:ANSWERED_BY]->(a:Answer)
                 OPTIONAL MATCH (s)-[:ROUTED_TO]->(t:Template)
                 RETURN {step: s.ord, role: s.role, purpose: s.text, purpose_from: s.origin,
                         outcome: s.status, detail: s.detail, query: s.query,
                         params: s.params, row_count: s.row_count,
                         rows_digest: s.rows_digest, answer: a.id, template: t.id}
                 ORDER BY s.ord }"""
# One flow by its plan id, or the flow of one finding: its steps in order and what it was
# derived from or reworked as.
FLOW = (
    """
MATCH (p:Plan {kind: 'flow'})
WHERE p.id = $id OR EXISTS { (:Finding {id: $id})-[:REACHED_BY]->(p) }
OPTIONAL MATCH (p)-[:FLOW_FOR]->(q:Question)
RETURN p.id AS plan, p.by AS by, p.at AS at, p.graph AS graph, p.method AS method,
       q.text AS question,
       COLLECT { MATCH (f:Finding)-[:REACHED_BY]->(p) RETURN f.id }[0] AS finding,
       COLLECT { MATCH (p)-[d:DERIVED_FROM]->(o:Plan)
                 RETURN {plan: o.id, by: d.by, at: d.at, changed: d.changed} } AS derived_from,
       COLLECT { MATCH (n:Plan)-[d:DERIVED_FROM]->(p)
                 RETURN {plan: n.id, by: d.by, at: d.at, changed: d.changed}
                 ORDER BY d.at } AS reworked,"""
    + _FLOW_STEPS
    + """ AS steps
ORDER BY p.at LIMIT 1
"""
)
# The fields a finding would be about: every schema element reached from its answers through
# the query each came from (read directly, through the stored query it is an instance of, or
# through the stored query kept from that answer).
DERIVE = """
MATCH (a:Answer) WHERE a.id IN $ids
CALL (a) {
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:TOUCHES]->(e:SchemaElement) RETURN e
  UNION
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(:Template)-[:USES]->(e:SchemaElement)
  RETURN e
  UNION
  MATCH (a)<-[:APPROVED_FROM]-(:Template)-[:USES]->(e:SchemaElement) RETURN e
}
RETURN DISTINCT e.key AS key, e.name AS name, e.kind AS kind,
       coalesce(e.present, true) AS present
ORDER BY name
"""
_LINK_TOUCHES = """
MATCH (x:Query {id: $query_id})
UNWIND $keys AS key
MATCH (e:SchemaElement {key: key})
MERGE (x)-[:TOUCHES]->(e)
"""
_CREATE = "CREATE (f:Finding) SET f = $props"
_LINK_AGENT = """
MATCH (f:Finding {id: $id})
MERGE (g:Agent {name: $name})
MERGE (f)-[:WRITTEN_BY]->(g)
"""
_LINK_QUESTION = """
MATCH (f:Finding {id: $id}), (q:Question {id: $question_id})
MERGE (f)-[:ANSWERS]->(q)
"""
_LINK_ANSWERS = """
MATCH (f:Finding {id: $id})
UNWIND $rows AS r
MATCH (a:Answer {id: r.answer})
MERGE (f)-[x:RESTS_ON]->(a)
SET x.rows_digest = r.rows_digest, x.row_count = r.row_count
"""
_LINK_ELEMENTS = """
MATCH (f:Finding {id: $id})
UNWIND $keys AS key
MATCH (e:SchemaElement {key: key})
MERGE (f)-[x:ABOUT]->(e)
ON CREATE SET x.via = 'answers'
"""
_LINK_ENTITIES = """
MATCH (f:Finding {id: $id})
UNWIND $rows AS r
MERGE (n:Entity {key: r.key})
ON CREATE SET n.graph = $graph, n.label = r.label, n.ref = r.ref, n.name = r.name,
              n.text = r.text
MERGE (f)-[:ABOUT]->(n)
"""
_LINK_ENTITY_LABELS = """
UNWIND $rows AS r
MATCH (n:Entity {key: r.key}), (l:SchemaElement {key: r.label_key})
MERGE (n)-[:OF_LABEL]->(l)
"""
_LINK_SUPERSEDES = """
MATCH (new:Finding {id: $new}), (old:Finding {id: $old})
MERGE (new)-[:SUPERSEDES]->(old)
"""
_SET_VECTOR = """
MATCH (f:Finding {id: $id})
SET f.e = vector($e, $dims, FLOAT32), f.embedding_model = $model
"""
_IDS = "MATCH (f:Finding) WHERE f.id STARTS WITH $ref RETURN f.id AS id ORDER BY id LIMIT 3"

# Everything one finding carries, read along the graph. `changed` is the mark "rests on
# something that changed": a path from the finding through an answer to a stored query that
# has since been corrected, or to a field that is no longer in the schema.
_CARRY = (
    """
       f.id AS id, f.graph AS graph, f.title AS title, f.text AS text, f.kind AS kind,
       f.question AS question, f.at AS at,
       COLLECT { MATCH (f)-[:WRITTEN_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS by,
       COLLECT { MATCH (f)-[r:RESTS_ON]->(a:Answer)<-[:GOT]-(q:Question)
                 OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
                 RETURN {answer: a.id, question: q.text, query: x.text, params: x.params,
                         target_kind: x.target_kind, dialect: x.dialect,
                         template: (COLLECT { MATCH (x)-[:INSTANCE_OF]->(t:Template)
                                              RETURN t.id ORDER BY t.id }
                                    + COLLECT { MATCH (t:Template)-[:APPROVED_FROM]->(a)
                                                RETURN t.id ORDER BY t.id })[0],
                         row_count: r.row_count,
                         rows_digest: r.rows_digest, at: a.at}
                 ORDER BY a.at, a.id } AS rests_on,
       COLLECT { MATCH (f)-[:ABOUT]->(e:SchemaElement)
                 RETURN {name: e.name, kind: e.kind, key: e.key,
                         present: coalesce(e.present, true)}
                 ORDER BY e.name } AS fields,
       COLLECT { MATCH (f)-[:ABOUT]->(n:Entity)
                 RETURN {label: n.label, key: n.ref, name: n.name}
                 ORDER BY n.label, n.ref } AS entities,
       COLLECT { MATCH (f)-[:SUPERSEDES]->(o:Finding) RETURN o.id ORDER BY o.at } AS supersedes,
       COLLECT { MATCH (n:Finding)-[:SUPERSEDES]->(f) RETURN n.id ORDER BY n.at }
         AS superseded_by,
       COLLECT { MATCH (f)-[:RESTS_ON]->(a:Answer)
                 CALL (a) {
                   MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(t:Template)
                         <-[c:CORRECTS]-(:Template)
                   RETURN 'stored query corrected' AS what, t.canonical AS name, c.by AS by,
                          c.at AS at
                   UNION
                   MATCH (a)<-[:APPROVED_FROM]-(t:Template)<-[c:CORRECTS]-(:Template)
                   RETURN 'stored query corrected' AS what, t.canonical AS name, c.by AS by,
                          c.at AS at
                   UNION
                   MATCH (a)-[:FROM_QUERY]->(:Query)-[:TOUCHES]->(e:SchemaElement)
                   WHERE e.present = false
                   RETURN 'field no longer in the schema' AS what, e.name AS name, '' AS by,
                          e.retired_at AS at
                   UNION
                   MATCH (a)-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(:Template)-[:USES]->
                         (e:SchemaElement)
                   WHERE e.present = false
                   RETURN 'field no longer in the schema' AS what, e.name AS name, '' AS by,
                          e.retired_at AS at
                   UNION
                   MATCH (a)<-[:APPROVED_FROM]-(:Template)-[:USES]->(e:SchemaElement)
                   WHERE e.present = false
                   RETURN 'field no longer in the schema' AS what, e.name AS name, '' AS by,
                          e.retired_at AS at
                 }
                 RETURN DISTINCT {what: what, name: name, by: by, at: at, answer: a.id} }
         AS changed,
       COLLECT { MATCH (f)-[:REACHED_BY]->(p:Plan)
                 RETURN {plan: p.id, by: p.by, at: p.at,
                         reworked: COLLECT { MATCH (n:Plan)-[d:DERIVED_FROM]->(p)
                                             RETURN {plan: n.id, by: d.by, at: d.at,
                                                     changed: d.changed}
                                             ORDER BY d.at },
                         steps:"""
    + _FLOW_STEPS.replace("\n       COLLECT", " COLLECT")
    + """}
                 ORDER BY p.at LIMIT 1 } AS flow,
       COLLECT { MATCH (f)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(:Step)-[:ROUTED_TO]->(t:Template)
                       <-[:ROUTED_TO]-(:Step)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(o:Finding)
                 WHERE o <> f
                 RETURN DISTINCT {id: o.id, title: o.title, through: t.canonical} }
         AS shares_steps
"""
)
# The structural filters of `find` and `list`: each one given must hold. `find` applies them
# inside every search arm, before the arm is cut to its `k` candidates, so a finding that
# passes them is not lost behind ones that do not. The names inside (`fx`, `fe`, `fn`) are not
# used by any arm, so the subqueries do not bind to an arm's own variables.
_FILTERS = """
      f.graph = $graph
  AND ($kind = '' OR f.kind = $kind)
  AND ($since = '' OR f.at >= $since)
  AND ($agent = '' OR EXISTS { (f)-[:WRITTEN_BY]->(:Agent {name: $agent}) })
  AND ($superseded OR NOT EXISTS { (:Finding)-[:SUPERSEDES]->(f) })
  AND (NOT $ruled_out OR f.kind = 'dead_end'
       OR EXISTS { (f)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(:Step {role: 'dead_end'}) })
  AND all(fx IN $fields WHERE EXISTS { (f)-[:ABOUT]->(:SchemaElement {name: fx}) })
  AND all(fx IN $labels WHERE
        EXISTS { (f)-[:ABOUT]->(fe:SchemaElement)
                 WHERE fe.name = fx OR fe.name STARTS WITH fx + '.' }
        OR EXISTS { (f)-[:ABOUT]->(:Entity {label: fx}) })
  AND all(fx IN $entities WHERE
        EXISTS { (f)-[:ABOUT]->(fn:Entity)
                 WHERE fn.ref = fx OR toLower(fn.name) CONTAINS toLower(fx) })
"""
# The search arms of `find`. Each ranks findings and contributes weight / (c + rank + 1).
# A WHERE right after SEARCH is applied by the index search before its LIMIT.
_ARM_TEXT = (
    """
  MATCH (f:Finding) SEARCH f IN (FULLTEXT INDEX finding_text FOR $qtext LIMIT $k) SCORE AS s
  WHERE"""
    + _FILTERS
    + """  WITH f ORDER BY s DESC
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_text / ($c + r + 1) AS part, 'text' AS arm
"""
)
# Only findings embedded by the question's model, and only above the score floor (the store's
# vector score is (1 + cosine) / 2).
_ARM_VECTOR = (
    """
  MATCH (f:Finding) SEARCH f IN (VECTOR INDEX finding_vec FOR $qvec LIMIT $k) SCORE AS s
  WHERE f.embedding_model = $embedding_model AND"""
    + _FILTERS
    + """  WITH f, s WHERE s >= $vector_min
  WITH f ORDER BY s DESC
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_vector / ($c + r + 1) AS part, 'vector' AS arm
"""
)
# Graph proximity: the schema elements the question's words match, then the findings about
# them (directly, or about a field of a matching label or relationship type).
_ARM_FIELDS = (
    """
  MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $ke) SCORE AS es
  WHERE e.graph = $graph
  MATCH (f:Finding)-[:ABOUT]->(:SchemaElement)-[:PROPERTY_OF]->{0,1}(e)
  WHERE"""
    + _FILTERS
    + """  WITH f, sum(es) AS g ORDER BY g DESC LIMIT $k
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_fields / ($c + r + 1) AS part, 'fields' AS arm
"""
)
_ARM_ENTITIES = (
    """
  MATCH (n:Entity) SEARCH n IN (FULLTEXT INDEX entity_text FOR $qtext LIMIT $ke) SCORE AS es
  WHERE n.graph = $graph
  MATCH (f:Finding)-[:ABOUT]->(n)
  WHERE"""
    + _FILTERS
    + """  WITH f, sum(es) AS g ORDER BY g DESC LIMIT $k
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_entities / ($c + r + 1) AS part, 'entities' AS arm
"""
)
# The wordings of the question a finding answers and of the questions its answers answered.
_ARM_QUESTIONS = (
    """
  MATCH (q:Question) SEARCH q IN (FULLTEXT INDEX question_text FOR $qtext LIMIT $kq) SCORE AS s
  WHERE q.graph = $graph
  MATCH (q)-[:GOT]->{0,1}()<-[:ANSWERS|RESTS_ON]-(f:Finding)
  WHERE"""
    + _FILTERS
    + """  WITH f, max(s) AS best ORDER BY best DESC LIMIT $k
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_questions / ($c + r + 1) AS part, 'questions' AS arm
"""
)
# Flow shape: the fields and stored queries the asking agent has touched in its recent answers,
# then the findings whose flow steps read the same fields or used the same stored queries.
_ARM_SESSION = (
    """
  MATCH (:Agent {name: $caller})<-[:ASKED_BY]-(a:Answer)
  WITH a ORDER BY a.at DESC LIMIT $ks
  MATCH (a)-[:FROM_QUERY]->(:Query)-[:TOUCHES|INSTANCE_OF]->(n)
  MATCH (n)<-[:READS|ROUTED_TO]-(:Step)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(f:Finding)
  WHERE"""
    + _FILTERS
    + """  WITH f, count(DISTINCT n) AS g ORDER BY g DESC LIMIT $k
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_session / ($c + r + 1) AS part, 'session' AS arm
"""
)
# Ruled out: the dead-end steps of flows (what was tried, the query, why it led nowhere),
# then the findings those flows led to.
_ARM_DEAD_ENDS = (
    """
  MATCH (s:Step) SEARCH s IN (FULLTEXT INDEX dead_end_text FOR $qtext LIMIT $kq) SCORE AS ss
  MATCH (s)<-[:FLOW_STEP]-(:Plan)<-[:REACHED_BY]-(f:Finding)
  WHERE"""
    + _FILTERS
    + """  WITH f, max(ss) AS best ORDER BY best DESC LIMIT $k
  WITH collect(f) AS fs
  UNWIND range(0, size(fs) - 1) AS r
  RETURN fs[r] AS f, $w_dead_ends / ($c + r + 1) AS part, 'dead_ends' AS arm
"""
)
_FUSE = (
    """
WITH f, sum(part) AS score, collect(DISTINCT arm) AS matched
RETURN score, matched,"""
    + _CARRY
    + "ORDER BY score DESC, id\nLIMIT $top\n"
)
_TEXT_ARMS = (_ARM_TEXT, _ARM_FIELDS, _ARM_ENTITIES, _ARM_QUESTIONS)


def find_statement(*, vector: bool, session: bool, dead_ends: bool = True) -> str:
    """The one statement of `find`: the text arms, the vector arm when the question has a
    vector, the flow-shape arm when the caller gave its id, and the dead-end arm when the
    store has its index."""
    arms = (
        *_TEXT_ARMS,
        *((_ARM_VECTOR,) if vector else ()),
        *((_ARM_SESSION,) if session else ()),
        *((_ARM_DEAD_ENDS,) if dead_ends else ()),
    )
    return "CALL {" + "\n  UNION ALL\n".join(arms) + "}" + _FUSE


FIND = find_statement(vector=True, session=True)
LIST = (
    "MATCH (f:Finding)\nWHERE"
    + _FILTERS
    + "RETURN 0.0 AS score, [] AS matched,"
    + _CARRY
    + "ORDER BY at DESC, id\nLIMIT $top\n"
)
GET = "MATCH (f:Finding {id: $id})\nRETURN 0.0 AS score, [] AS matched," + _CARRY

# Why: the paths from one finding down to the fields, for drawing and for `why`.
WHY_PATHS = """
MATCH (f:Finding {id: $id})
MATCH p = (f)-[:RESTS_ON]->(:Answer)-[:FROM_QUERY|INSTANCE_OF|TOUCHES|USES|PROPERTY_OF]->{0,4}()
RETURN [n IN nodes(p) | {label: labels(n)[0], id: coalesce(n.id, n.key),
                         name: coalesce(n.title, n.name, n.canonical, n.text, n.status)}]
         AS nodes,
       [r IN relationships(p) | type(r)] AS types
"""
# For each answer a finding rests on: the query to run again now. When the stored query the
# answer came from was corrected and the answer recomputed, that is the latest recomputed
# answer's query; otherwise the answer's own.
CURRENT_QUERIES = """
MATCH (f:Finding {id: $id})-[r:RESTS_ON]->(a:Answer)
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
RETURN a.id AS answer, r.rows_digest AS rows_digest, r.row_count AS row_count,
       x.text AS query, x.params AS params, x.target_kind AS target_kind, x.dialect AS dialect,
       COLLECT { MATCH (n:Answer)-[:RECOMPILED_FROM]->+(a)
                 WHERE NOT EXISTS { (:Answer)-[:RECOMPILED_FROM]->(n) }
                 MATCH (n)-[:FROM_QUERY]->(y:Query)
                 RETURN {answer: n.id, query: y.text, params: y.params,
                         target_kind: y.target_kind, dialect: y.dialect}
                 ORDER BY n.at DESC LIMIT 1 } AS recomputed
ORDER BY a.at, a.id
"""
# Findings that rest on one schema element: a path from the element through a query that reads
# it (directly or through a stored query) to an answer and the finding that rests on it.
ON_ELEMENT = """
MATCH (e:SchemaElement {graph: $graph, name: $name})
MATCH (e)<-[:PROPERTY_OF]-{0,1}(u:SchemaElement)
CALL (u) {
  MATCH (u)<-[:TOUCHES]-(:Query)<-[:FROM_QUERY]-(a:Answer) RETURN a
  UNION
  MATCH (u)<-[:USES]-(:Template)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer) RETURN a
  UNION
  MATCH (u)<-[:USES]-(:Template)-[:APPROVED_FROM]->(a:Answer) RETURN a
}
MATCH (a)<-[:RESTS_ON]-(f:Finding)
RETURN f.id AS id, f.title AS title, f.kind AS kind, f.at AS at,
       collect(DISTINCT u.name) AS through, collect(DISTINCT a.id) AS answers,
       COLLECT { MATCH (f)-[:WRITTEN_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS by
ORDER BY at, id
"""
# Findings that rest on an answer of one stored query (served from it, or the answer it was
# kept from).
ON_TEMPLATE = """
MATCH (t:Template {id: $id})
CALL (t) {
  MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer) RETURN a
  UNION
  MATCH (t)-[:APPROVED_FROM]->(a:Answer) RETURN a
}
MATCH (a)<-[:RESTS_ON]-(f:Finding)
RETURN f.id AS id, f.graph AS graph, f.title AS title, f.kind AS kind, f.at AS at,
       collect(DISTINCT a.id) AS answers,
       COLLECT { MATCH (f)-[:WRITTEN_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS by
ORDER BY at, id
"""
# Findings that rest on one answer.
ON_ANSWER = """
MATCH (:Answer {id: $id})<-[:RESTS_ON]-(f:Finding)
RETURN f.id AS id, f.title AS title, f.kind AS kind, f.at AS at,
       COLLECT { MATCH (f)-[:WRITTEN_BY]->(g:Agent) RETURN g.name ORDER BY g.name } AS by
ORDER BY at, id
"""


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return plain(conn.execute(statement, params).data())
    except relate.Error as exc:
        raise LedgerError(f"findings statement failed: {exc}") from None


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def new_id() -> str:
    return uuid.uuid4().hex


def ensure_indexes(conn: Connection, dims: int = DEFAULT_DIMS) -> None:
    """The indexes over findings and entities (idempotent)."""
    for statement in _INDEXES:
        _run(conn, statement)
    _run(conn, _VECTOR.format(dims=int(dims)))


def state(conn: Connection) -> dict[str, Any]:
    """Which search indexes exist, how many findings there are, and the embedding models
    their vectors were made by (`models`; a store may mix them: the vector arm of `find`
    reads the findings of the question's model only)."""
    present = {row["name"] for row in _run(conn, _SHOW)}
    models = [row["model"] for row in _run(conn, _MODELS)]
    return {
        "fulltext": FINDING_TEXT in present and ENTITY_TEXT in present,
        "vector": FINDING_VECTOR in present,
        "elements": ELEMENT_TEXT in present,
        "questions": QUESTION_TEXT in present,
        "dead_ends": DEAD_END_TEXT in present,
        "findings": _run(conn, _COUNT)[0]["n"],
        "models": models,
    }


def graph_of(conn: Connection, finding_id: str) -> str:
    """The graph a finding is about."""
    rows = _run(conn, "MATCH (f:Finding {id: $id}) RETURN f.graph AS graph", id=finding_id)
    if not rows:
        raise LedgerError(f"no finding with id {finding_id!r}")
    return rows[0]["graph"] or ""


def graphs(conn: Connection) -> list[str]:
    """The graphs that have findings."""
    rows = _run(conn, "MATCH (f:Finding) RETURN DISTINCT f.graph AS graph ORDER BY graph")
    return [row["graph"] for row in rows if row["graph"]]


def answer_ids(conn: Connection, refs: Sequence[str]) -> list[str]:
    """Each reference as a full answer id: itself when it is one, else the one answer id it
    starts (the short form `findings show` prints). A start that matches none is returned as
    given; one that matches several is an error."""
    short = [r for r in refs if len(r) < 32]
    found = (
        {r["start"]: r["ids"] for r in _run(conn, _ANSWER_STARTS, starts=short)} if short else {}
    )
    out = []
    for ref in refs:
        ids = found.get(ref) or []
        if len(ids) > 1:
            raise LedgerError(f"several answers start with {ref}: give more of the id")
        out.append(ids[0] if ids else ref)
    return out


def answers(conn: Connection, ids: Sequence[str]) -> list[dict[str, Any]]:
    """One row per id asked for, in order; `answer` is None for an id that names no answer."""
    return _run(conn, ANSWERS, ids=list(ids)) if ids else []


def link_touches(conn: Connection, query_id: str, keys: Sequence[str]) -> None:
    """Link a recorded query to the schema elements it reads, where the link is missing (a
    query run before the schema was mapped into the memory graph). Idempotent."""
    if query_id and keys:
        _run(conn, _LINK_TOUCHES, query_id=query_id, keys=list(keys))


def derive(conn: Connection, answer_ids: Sequence[str]) -> list[dict[str, Any]]:
    """The schema elements reached from these answers through their queries."""
    return _run(conn, DERIVE, ids=list(answer_ids)) if answer_ids else []


def resolve(conn: Connection, ref: str) -> str:
    """The id of the finding `ref` names: an id, or a unique start of one."""
    rows = _run(conn, _IDS, ref=ref) if ref else []
    if not rows:
        raise LedgerError(f"no finding with id {ref!r}")
    if len(rows) > 1 and rows[0]["id"] != ref:
        raise LedgerError(f"{ref!r} is the start of more than one finding id: give more of it")
    return rows[0]["id"]


def write(
    conn: Connection,
    *,
    graph: str,
    title: str,
    text: str,
    kind: str,
    question: str,
    question_id: str,
    by: str,
    supports: Sequence[dict[str, Any]],
    element_keys: Sequence[str],
    entities: Sequence[dict[str, str]],
    supersedes: Sequence[str] = (),
    search_text: str = "",
) -> str:
    """Create one finding and its relationships; returns its id. `supports` rows carry
    `answer`, `rows_digest` and `row_count`; `entities` rows carry `label`, `ref`, `name`.
    The caller has checked that every answer and superseded finding exists."""
    finding_id = new_id()
    props = {
        "id": finding_id, "graph": graph, "title": title, "text": text, "kind": kind,
        "question": question, "at": now(), "search_text": search_text or f"{title} {text}",
    }  # fmt: skip
    _run(conn, _CREATE, props=props)
    _run(conn, _LINK_AGENT, id=finding_id, name=by)
    if question_id:
        _run(conn, _LINK_QUESTION, id=finding_id, question_id=question_id)
    if supports:
        _run(conn, _LINK_ANSWERS, id=finding_id, rows=list(supports))
    if element_keys:
        _run(conn, _LINK_ELEMENTS, id=finding_id, keys=list(element_keys))
    if entities:
        rows = [
            {
                "key": f"{graph}|{e['label']}|{e['ref']}",
                "label": e["label"],
                "ref": e["ref"],
                "name": e["name"],
                "text": " ".join(f"{e['name']} {e['ref']}".split()),
                "label_key": element_key(graph, LABEL, e["label"]),
            }
            for e in entities
        ]
        _run(conn, _LINK_ENTITIES, id=finding_id, graph=graph, rows=rows)
        _run(conn, _LINK_ENTITY_LABELS, rows=rows)
    for old in supersedes:
        _run(conn, _LINK_SUPERSEDES, new=finding_id, old=old)
    return finding_id


def set_vector(
    conn: Connection,
    finding_id: str,
    embed: Callable[[Sequence[str]], Sequence[Sequence[float]]],
    embedding_model: str,
    text: str,
    dims: int = DEFAULT_DIMS,
) -> None:
    """Embed one finding's search text and store the vector with the model that made it."""
    vector = embed([text])[0]
    if len(vector) != dims:
        raise LedgerError(f"the embedder must return {dims}-dimensional vectors")
    _run(conn, _SET_VECTOR, id=finding_id, e=[float(x) for x in vector], dims=dims,
         model=embedding_model)  # fmt: skip


def _filters(
    graph: str, *, fields: Sequence[str], labels: Sequence[str], entities: Sequence[str],
    agent: str, kind: str, since: str, superseded: bool, top: int, ruled_out: bool = False,
) -> dict[str, Any]:  # fmt: skip
    return {
        "ruled_out": bool(ruled_out),
        "graph": graph, "fields": list(fields), "labels": list(labels),
        "entities": list(entities), "agent": agent, "kind": kind, "since": since,
        "superseded": superseded, "top": top,
    }  # fmt: skip


def find(
    conn: Connection,
    graph: str,
    question: str,
    qvec: Sequence[float] | None,
    *,
    fields: Sequence[str] = (),
    labels: Sequence[str] = (),
    entities: Sequence[str] = (),
    agent: str = "",
    kind: str = "",
    since: str = "",
    superseded: bool = False,
    top: int = 5,
    k: int = 20,
    ke: int = 8,
    kq: int = 40,
    c: int = 60,
    w_text: float = 1.0,
    w_vector: float = 1.0,
    w_fields: float = 0.5,
    w_entities: float = 1.0,
    w_questions: float = 1.0,
    caller: str = "",
    ks: int = 12,
    w_session: float = 0.5,
    ruled_out: bool = False,
    dead_ends: bool = True,
    w_dead_ends: float = 0.5,
    embedding_model: str = "",
    vector_min: float = 0.0,
) -> list[dict[str, Any]]:
    """Findings for a question, best first, each with what it rests on: one statement. With
    `qvec` None the vector arm is left out; otherwise it reads the findings embedded by
    `embedding_model` whose score is at least `vector_min` ((1 + cosine) / 2). With a `caller`
    the flow-shape arm is added (the fields and stored queries of the caller's last `ks`
    answers). The structural filters hold inside every arm. Needs the indexes
    (`ensure_indexes`, and the schema-element and question indexes teach mode keeps)."""
    params = _filters(graph, fields=fields, labels=labels, entities=entities, agent=agent,
                      kind=kind, since=since, superseded=superseded, top=top,
                      ruled_out=ruled_out)  # fmt: skip
    if dead_ends:
        params.update(w_dead_ends=w_dead_ends)
    params.update(qtext=lucene_text(question), k=k, ke=ke, kq=kq, c=c, w_text=w_text,
                  w_fields=w_fields, w_entities=w_entities, w_questions=w_questions)  # fmt: skip
    if qvec is not None:
        params.update(qvec=[float(x) for x in qvec], w_vector=w_vector,
                      embedding_model=embedding_model, vector_min=float(vector_min))  # fmt: skip
    if caller:
        params.update(caller=caller, ks=ks, w_session=w_session)
    statement = find_statement(vector=qvec is not None, session=bool(caller), dead_ends=dead_ends)
    started = time.perf_counter()
    rows = _run(conn, statement, **params)
    elapsed = (time.perf_counter() - started) * 1000
    arms = ("text",) + (("vector",) if qvec is not None else ()) + ("fields", "entities")
    arms += ("questions",) + (("session",) if caller else ())
    arms += ("dead_ends",) if dead_ends else ()
    matchlog.search(
        matchlog.CONCLUSION_SEARCH,
        statement,
        params,
        [{"id": r["id"], "score": r["score"], "arms": r.get("matched") or ()} for r in rows],
        elapsed,
        arms,
    )
    return rows


def list_(
    conn: Connection,
    graph: str,
    *,
    fields: Sequence[str] = (),
    labels: Sequence[str] = (),
    entities: Sequence[str] = (),
    agent: str = "",
    kind: str = "",
    since: str = "",
    superseded: bool = True,
    top: int = 200,
    ruled_out: bool = False,
) -> list[dict[str, Any]]:
    """Findings that pass the filters, newest first."""
    params = _filters(graph, fields=fields, labels=labels, entities=entities, agent=agent,
                      kind=kind, since=since, superseded=superseded, top=top,
                      ruled_out=ruled_out)  # fmt: skip
    return _run(conn, LIST, **params)


def get(conn: Connection, finding_id: str) -> dict[str, Any]:
    rows = _run(conn, GET, id=finding_id)
    if not rows:
        raise LedgerError(f"no finding with id {finding_id!r}")
    return rows[0]


def why_paths(conn: Connection, finding_id: str) -> list[dict[str, Any]]:
    """Every path from a finding through its answers and queries to the fields they read."""
    return _run(conn, WHY_PATHS, id=finding_id)


def current_queries(conn: Connection, finding_id: str) -> list[dict[str, Any]]:
    """Per answer a finding rests on: the recorded digest and the query to run again now."""
    return _run(conn, CURRENT_QUERIES, id=finding_id)


def on_element(conn: Connection, graph: str, element: str) -> list[dict[str, Any]]:
    """Findings that rest on a schema element (a label or type includes its fields)."""
    return _run(conn, ON_ELEMENT, graph=graph, name=element)


def on_template(conn: Connection, template_id: str) -> list[dict[str, Any]]:
    """Findings that rest on an answer of one stored query."""
    return _run(conn, ON_TEMPLATE, id=template_id)


def on_answer(conn: Connection, answer_id: str) -> list[dict[str, Any]]:
    return _run(conn, ON_ANSWER, id=answer_id)


# --------------------------------------------------------------------------- flows


def last_note(conn: Connection, graph: str, by: str) -> str:
    """When this agent last wrote a finding on this graph ("" when it has not)."""
    rows = _run(conn, _LAST_NOTE, graph=graph, by=by)
    return (rows[0]["at"] if rows else "") or ""


def window(
    conn: Connection, graph: str, by: str, since: str, cap: int,
    cited: Sequence[str] = (), miss: str = "\x00",
) -> list[str]:  # fmt: skip
    """Ids of the answers this agent was given after `since`, newest first, at most `cap`:
    not the `cited` ones, not a refusal whose detail ends with `miss` (nothing stored
    matched: not a step of the agent's own), and not a step of a rerun (that run has its own
    flow; cite its answers to rest a finding on them)."""
    rows = _run(conn, WINDOW, graph=graph, by=by, since=since, cap=cap, cited=list(cited),
                miss=miss)  # fmt: skip
    return [r["id"] for r in rows]


def attempts(conn: Connection, graph: str, by: str, since: str, cap: int) -> list[dict[str, Any]]:
    """This agent's queries that did not run after `since`, newest first."""
    return _run(conn, ATTEMPTS, graph=graph, by=by, since=since, cap=cap)


def record_attempt(
    conn: Connection, *, graph: str, by: str, question: str, query: str, params: str,
    reason: str, detail: str,
) -> str:  # fmt: skip
    """Keep a query that did not run, with who tried it and for which question. Derived data
    for flows: nothing else reads it."""
    attempt_id = new_id()
    props = {"id": attempt_id, "graph": graph, "at": now(), "question": question,
             "query": query, "params": params, "reason": reason, "detail": detail}  # fmt: skip
    _run(conn, _CREATE_ATTEMPT, by=by, props=props)
    return attempt_id


def write_flow(
    conn: Connection,
    *,
    graph: str,
    question_id: str,
    by: str,
    steps: Sequence[dict[str, Any]],
    finding_id: str = "",
    derived_from: str = "",
    changed: str = "",
    method: str = "noted",
) -> str:
    """Store one flow as a Plan with its Steps; returns the plan id. Each step carries `ord`,
    `purpose`, `purpose_from`, `outcome`, `detail`, `role`, `query`, `params` (JSON text),
    `row_count`, `rows_digest` and optionally `answer_id`, `template_id`, `path`, `trust`,
    `reads` (schema element keys). The question must already be in the store."""
    plan_id = new_id()
    props = {
        "id": plan_id, "at": now(), "graph": graph, "kind": "flow", "method": method,
        "status": "complete", "by": by, "cost_usd": 0.0, "latency_s": 0.0, "decide_calls": 0,
        "generate_calls": 0,
    }  # fmt: skip
    rows = _run(conn, _CREATE_FLOW, question_id=question_id, props=props, by=by,
                finding_id=finding_id, derived_from=derived_from, changed=changed)  # fmt: skip
    if not rows:
        raise LedgerError(f"no question with id {question_id!r} in the store")
    if steps:
        _run(
            conn,
            _CREATE_FLOW_STEPS,
            plan_id=plan_id,
            steps=[
                {
                    "props": {
                        "id": f"{plan_id}-{step['ord']}",
                        "ord": step["ord"],
                        "text": step.get("purpose", ""),
                        "origin": step.get("purpose_from", ""),
                        "status": step.get("outcome", ""),
                        "detail": step.get("detail", ""),
                        "role": step.get("role", ""),
                        **(
                            {
                                "ruled_out": " ".join(
                                    str(step.get(k) or "") for k in ("purpose", "query", "detail")
                                )
                            }
                            if step.get("role") == "dead_end"
                            else {}
                        ),
                        "query": step.get("query", ""),
                        "params": step.get("params", "{}"),
                        "row_count": int(step.get("row_count") or 0),
                        "rows_digest": step.get("rows_digest", ""),
                    },
                    "template_id": step.get("template_id") or "",
                    "answer_id": step.get("answer_id") or "",
                    "path": step.get("path", ""),
                    "trust": step.get("trust", ""),
                    "reads": list(step.get("reads") or ()) or [""],
                }
                for step in steps
            ],
        )
    return plan_id


def flow(conn: Connection, ref: str) -> dict[str, Any]:
    """One flow, by its plan id or by the id of the finding it led to."""
    rows = _run(conn, FLOW, id=ref)
    if not rows:
        raise LedgerError(f"no flow with id {ref!r} (a finding id or a plan id)")
    return rows[0]
