"""Plan graphs: a compound question, its steps and what answered them, in the ledger store.

    (:Plan {id, at, graph, kind, method, status, cost_usd, latency_s, decide_calls,
            generate_calls})                     kind: single | compound
                                                 method: routed | proposed | single
    (:Plan)-[:PLANS]->(:Question)                the question as asked
    (:Plan)-[:RESTS_ON]->(:Decision)             the decomposition judgments
    (:Plan)-[:HAS_STEP]->(:Step {id, ord, text, origin, status, detail})
    (:Step)-[:ROUTED_TO]->(:Template)            the template the router chose for the step
    (:Step)-[:ANSWERED_BY {reused, path, trust}]->(:Answer)
    (:Step)-[:DEPENDS_ON {parameter, value}]->(:Step)   a value taken from an earlier result
    (:Plan)-[:HAS_JOIN]->(:Join {id, how, left_key, right_key, fed, overlap, row_count,
                                 columns, rows_digest})   two step results combined on a key
    (:Join)-[:LEFT]->(:Step)   (:Join)-[:RIGHT]->(:Step)
    (:Join)-[:ON_KEY {side}]->(:SchemaElement)          the schema elements the key stands for

Sub-answers are ordinary ledger answers, written by the pipeline; a plan only links to them.
Nothing is updated in place. Every value is passed as a parameter.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import relate

from shuttle.errors import LedgerError
from shuttle.graph.store import Connection

_INDEXES = (
    "CREATE INDEX plan_id IF NOT EXISTS FOR (n:Plan) ON (n.id)",
    "CREATE INDEX plan_step_id IF NOT EXISTS FOR (n:Step) ON (n.id)",
)
_CREATE_PLAN = """
MATCH (q:Question {id: $question_id})
CREATE (p:Plan)-[:PLANS]->(q)
SET p = $props
WITH p
CALL (p) {
  MATCH (d:Decision) WHERE d.id IN $decision_ids
  CREATE (p)-[:RESTS_ON]->(d)
  RETURN count(d) AS linked
}
RETURN p.id AS id, linked
"""
_CREATE_STEPS = """
MATCH (p:Plan {id: $plan_id})
UNWIND $steps AS s
CREATE (p)-[:HAS_STEP]->(step:Step)
SET step = s.props
WITH step, s
CALL (step, s) {
  OPTIONAL MATCH (t:Template {id: s.template_id})
  FOREACH (_ IN CASE WHEN t IS NULL THEN [] ELSE [1] END | CREATE (step)-[:ROUTED_TO]->(t))
  WITH step, s
  OPTIONAL MATCH (a:Answer {id: s.answer_id})
  FOREACH (_ IN CASE WHEN a IS NULL THEN [] ELSE [1] END |
    CREATE (step)-[:ANSWERED_BY {reused: s.reused, path: s.path, trust: s.trust}]->(a))
  RETURN count(*) AS done
}
RETURN count(step) AS steps
"""
_LINK_DEPENDENCIES = """
UNWIND $edges AS e
MATCH (later:Step {id: e.later}), (earlier:Step {id: e.earlier})
CREATE (later)-[:DEPENDS_ON {parameter: e.parameter, value: e.value}]->(earlier)
"""
_CREATE_JOINS = """
MATCH (p:Plan {id: $plan_id})
UNWIND $joins AS j
MATCH (left:Step {id: j.left}), (right:Step {id: j.right})
CREATE (p)-[:HAS_JOIN]->(x:Join)
SET x = j.props
CREATE (x)-[:LEFT]->(left)
CREATE (x)-[:RIGHT]->(right)
WITH x, j
CALL (x, j) {
  UNWIND j.keys AS k
  MATCH (e:SchemaElement {key: k.key})
  CREATE (x)-[:ON_KEY {side: k.side}]->(e)
  RETURN count(e) AS keyed
}
RETURN count(x) AS joins
"""
_JOINS = """
MATCH (p:Plan {id: $plan_id})-[:HAS_JOIN]->(x:Join)
MATCH (x)-[:LEFT]->(left:Step), (x)-[:RIGHT]->(right:Step)
RETURN properties(x) AS join, left.ord AS left_step, right.ord AS right_step,
       COLLECT { MATCH (x)-[k:ON_KEY]->(e:SchemaElement)
                 RETURN {side: k.side, target: e.graph, element: e.name} } AS keys
ORDER BY right_step
"""
_PLANS = """
MATCH (p:Plan)-[:PLANS]->(q:Question)
WHERE ($id IS NULL OR p.id = $id) AND ($graph IS NULL OR p.graph = $graph)
RETURN properties(p) AS plan, q.id AS question_id, q.text AS question,
       COLLECT { MATCH (p)-[:RESTS_ON]->(d:Decision) RETURN d.id ORDER BY d.seq } AS decision_ids,
       COLLECT {
         MATCH (p)-[:HAS_STEP]->(s:Step)
         OPTIONAL MATCH (s)-[r:ANSWERED_BY]->(a:Answer)
         OPTIONAL MATCH (s)-[:ROUTED_TO]->(t:Template)
         RETURN {step: properties(s), answer_id: a.id, answered_at: a.at, reused: r.reused,
                 template_id: t.id,
                 needs: COLLECT { MATCH (s)-[:DEPENDS_ON]->(n:Step) RETURN n.id }}
         ORDER BY s.ord
       } AS steps
ORDER BY p.at, p.id
"""


class PlanStore:
    """Reads and writes plans on a ledger store's connection (`Ledger.conn`)."""

    def __init__(self, conn: Connection, *, read_only: bool = False):
        self.conn = conn
        self.read_only = read_only
        if not read_only:
            for statement in _INDEXES:
                self._run(statement)

    def record(
        self,
        question_id: str,
        plan: Mapping[str, Any],
        steps: Sequence[Mapping[str, Any]],
        decision_ids: Sequence[str] = (),
    ) -> str:
        """Store one plan with its steps; returns the plan id.

        `plan` holds the Plan properties (without id; `at` defaults to now). Each step is a
        mapping with `ord`, `text`, `origin`, `status`, `detail` and optionally `template_id`,
        `answer_id`, `reused`, `path`, `trust` and `depends_on`: a list of
        `(ord of the earlier step, parameter, value)`. The question must already be in the ledger.
        """
        plan_id = uuid.uuid4().hex
        rows = self._run(
            _CREATE_PLAN,
            question_id=question_id,
            decision_ids=list(decision_ids),
            props={"at": _now(), **plan, "id": plan_id},
        )
        if not rows:
            raise LedgerError(f"no question with id {question_id!r} in the ledger")
        step_ids = {step["ord"]: f"{plan_id}-{step['ord']}" for step in steps}
        self._run(
            _CREATE_STEPS,
            plan_id=plan_id,
            steps=[
                {
                    "props": {
                        "id": step_ids[step["ord"]],
                        "ord": step["ord"],
                        "text": step["text"],
                        "origin": step.get("origin", ""),
                        "status": step.get("status", ""),
                        "detail": step.get("detail", ""),
                    },
                    "template_id": step.get("template_id") or "",
                    "answer_id": step.get("answer_id") or "",
                    "reused": bool(step.get("reused")),
                    "path": step.get("path", ""),
                    "trust": step.get("trust", ""),
                }
                for step in steps
            ],
        )
        edges = [
            {
                "later": step_ids[step["ord"]],
                "earlier": step_ids[earlier],
                "parameter": parameter,
                "value": str(value),
            }
            for step in steps
            for earlier, parameter, value in step.get("depends_on", ())
            if earlier in step_ids
        ]
        if edges:
            self._run(_LINK_DEPENDENCIES, edges=edges)
        return plan_id

    def record_joins(self, plan_id: str, joins: Sequence[Mapping[str, Any]]) -> int:
        """Store the joins of a recorded plan. Each is a mapping with `left` and `right` (step
        ords), `how`, `left_key`, `right_key`, `fed`, `overlap`, `row_count`, `columns`,
        `rows_digest` and `keys`: (side, schema element key) pairs for the key columns."""
        if not joins:
            return 0
        rows = self._run(
            _CREATE_JOINS,
            plan_id=plan_id,
            joins=[
                {
                    "left": f"{plan_id}-{j['left']}",
                    "right": f"{plan_id}-{j['right']}",
                    "props": {
                        "id": f"{plan_id}-join-{n}",
                        "how": j["how"],
                        "left_key": j["left_key"],
                        "right_key": j["right_key"],
                        "fed": j.get("fed", ""),
                        "overlap": float(j.get("overlap", 0.0)),
                        "row_count": int(j.get("row_count", 0)),
                        "columns": list(j.get("columns", ())),
                        "rows_digest": j.get("rows_digest", ""),
                    },
                    "keys": [{"side": side, "key": key} for side, key in j.get("keys", ())],
                }
                for n, j in enumerate(joins, 1)
            ],
        )
        return rows[0]["joins"] if rows else 0

    def joins(self, plan_id: str) -> list[dict[str, Any]]:
        """The joins of a plan, with the steps they combine and their key elements."""
        return self._run(_JOINS, plan_id=plan_id)

    def get(self, plan_id: str) -> dict[str, Any]:
        rows = self._run(_PLANS, id=plan_id, graph=None)
        if not rows:
            raise LedgerError(f"no plan with id {plan_id!r}")
        return rows[0]

    def list(self, graph: str | None = None) -> list[dict[str, Any]]:
        """Plans (of one graph, or all), oldest first, each with its steps in order."""
        return self._run(_PLANS, id=None, graph=graph)

    def _run(self, statement: str, **params: Any) -> list[dict[str, Any]]:
        try:
            return self.conn.execute(statement, params).data()
        except relate.Error as exc:
            raise LedgerError(f"plan statement failed: {exc}") from None


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")
