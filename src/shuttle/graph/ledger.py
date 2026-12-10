"""The decision ledger: every judgment as a node in a Relate store.

    (:Question {id, text, graph, schema_fingerprint})
    (:Question)-[:HAS_DECISION]->(:Decision {id, seq, slot, kind, key, choice, probability,
                                             options, probabilities, model, backend, method,
                                             cost_usd, latency_s, at, ...})
    (:Decision {method:'human'})-[:SUPERSEDES]->(:Decision)     corrections never delete
    (:Question)-[:COMPILED_TO]->(:Query {id, text, params, target_kind, dialect, source})
    (:Decision)-[:PRODUCED]->(:Query)
    (:Question)-[:GOT]->(:Answer {id, status, row_count, refusal_reason, ...})
    (:Answer)-[:FROM_QUERY]->(:Query)        (:Answer)-[:USED]->(:Decision)
    (:Answer)-[:RECOMPILED_FROM]->(:Answer)  a recompiled answer points at the one it replaced
    (:Query)-[:INSTANCE_OF]->(:Template)     when the query came from a registry template
                                             (templates: see `shuttle.graph.registry`)
    (:Answer)-[:ASKED_WITH]->(:Settings {id, json})   the rung order and knobs used, so replay
                                                      can reproduce the run
    (:Answer {status:'ambiguous'})-[:CANDIDATE {choice, reading, model, row_count}]->(:Query)
                                             the readings offered; `resolve` records the caller's
                                             choice as a Decision (method 'caller') and the
                                             chosen answer points back with RECOMPILED_FROM

Nothing is ever deleted or updated in place. Every value is passed as a parameter.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import relate

from shuttle.contracts import (
    Ambiguous,
    Answer,
    AnswerRecord,
    AnswerStatus,
    CompiledQuery,
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    GenerationResult,
    Method,
    Prompt,
    QueryRecord,
    QuerySource,
    QueryTarget,
    Question,
    Refusal,
    SchemaNotes,
    Usage,
)
from shuttle.errors import LedgerError
from shuttle.graph.store import Connection, connect

GENERATE_KIND = "generate"

_INDEXES = (
    "CREATE INDEX ledger_question_id IF NOT EXISTS FOR (n:Question) ON (n.id)",
    "CREATE INDEX ledger_decision_id IF NOT EXISTS FOR (n:Decision) ON (n.id)",
    "CREATE INDEX ledger_decision_key IF NOT EXISTS FOR (n:Decision) ON (n.key)",
    "CREATE INDEX ledger_query_id IF NOT EXISTS FOR (n:Query) ON (n.id)",
    "CREATE INDEX ledger_answer_id IF NOT EXISTS FOR (n:Answer) ON (n.id)",
)
_MAX_SEQ = "MATCH (d:Decision) RETURN coalesce(max(d.seq), 0) AS seq"
_MERGE_QUESTION = """
MERGE (q:Question {id: $id})
ON CREATE SET q.text = $text, q.graph = $graph, q.schema_fingerprint = $fingerprint, q.at = $at
"""
_CREATE_DECISION = """
MATCH (q:Question {id: $question_id})
CREATE (q)-[:HAS_DECISION]->(d:Decision)
SET d = $props
"""
_LINK_SUPERSEDES = """
MATCH (new:Decision {id: $new}), (old:Decision {id: $old})
CREATE (new)-[:SUPERSEDES]->(old)
"""
_DECISIONS = """
MATCH (q:Question)-[:HAS_DECISION]->(d:Decision)
WHERE ($question_id IS NULL OR q.id = $question_id) AND ($id IS NULL OR d.id = $id)
OPTIONAL MATCH (d)-[:SUPERSEDES]->(old:Decision)
OPTIONAL MATCH (new:Decision)-[:SUPERSEDES]->(d)
RETURN properties(d) AS d, q.id AS question_id, old.id AS supersedes, new.id AS superseded_by
ORDER BY d.seq
"""
_HEAD = """
MATCH (head:Decision)-[:SUPERSEDES*0..]->(d:Decision {id: $id})
WHERE NOT EXISTS { (:Decision)-[:SUPERSEDES]->(head) }
RETURN head.id AS id
"""
_CREATE_QUERY = """
MATCH (q:Question {id: $question_id})
CREATE (q)-[:COMPILED_TO]->(x:Query)
SET x = $props
"""
_LINK_INSTANCE = """
MATCH (x:Query {id: $query_id}), (t:Template {id: $template_id})
CREATE (x)-[:INSTANCE_OF]->(t)
"""
_LINK_PRODUCED = """
MATCH (d:Decision), (x:Query {id: $query_id})
WHERE d.id IN $decision_ids
CREATE (d)-[:PRODUCED]->(x)
"""
_CREATE_ANSWER = """
MATCH (q:Question {id: $question_id})
CREATE (q)-[:GOT]->(a:Answer)
SET a = $props
"""
_LINK_FROM_QUERY = """
MATCH (a:Answer {id: $answer_id}), (x:Query {id: $query_id})
CREATE (a)-[:FROM_QUERY]->(x)
"""
_LINK_USED = """
MATCH (a:Answer {id: $answer_id}), (d:Decision)
WHERE d.id IN $decision_ids
CREATE (a)-[:USED]->(d)
"""
_LINK_RECOMPILED = """
MATCH (new:Answer {id: $new}), (old:Answer {id: $old})
CREATE (new)-[:RECOMPILED_FROM]->(old)
"""
_MERGE_SETTINGS = "MERGE (s:Settings {id: $id}) ON CREATE SET s.json = $json, s.at = $at"
_LINK_SETTINGS = """
MATCH (a:Answer {id: $answer_id}), (s:Settings {id: $settings_id})
CREATE (a)-[:ASKED_WITH]->(s)
"""
_SETTINGS = "MATCH (s:Settings {id: $id}) RETURN s.json AS json"
_LINK_CANDIDATE = """
MATCH (a:Answer {id: $answer_id}), (x:Query {id: $query_id})
CREATE (a)-[:CANDIDATE {choice: $choice, reading: $reading, model: $model,
                        row_count: $row_count}]->(x)
"""
_CANDIDATES = """
MATCH (a:Answer {id: $answer_id})-[c:CANDIDATE]->(x:Query)
RETURN c.choice AS choice, c.reading AS reading, c.model AS model, c.row_count AS row_count,
       x.id AS query_id
ORDER BY c.choice
"""
_SAME_QUERY_ANSWERS = """
MATCH (a:Answer)-[:FROM_QUERY]->(x:Query {fingerprint: $fingerprint})
WHERE x.template_id = $template_id AND a.rows_digest <> ''
RETURN a.id AS id, a.rows_digest AS digest
ORDER BY a.at, a.id
"""
_SCHEMA_NOTES = """
MATCH (e:SchemaElement {graph: $graph}) WHERE e.note IS NOT NULL
RETURN e.kind AS kind, e.name AS name, e.note AS note ORDER BY kind, name
"""
_SET_SCHEMA_NOTE = """
MERGE (e:SchemaElement {key: $key})
ON CREATE SET e.graph = $graph, e.kind = $kind, e.name = $name
SET e.note = $note
"""
_TEMPLATE_USES = """
MATCH (q:Question)-[:GOT]->(a:Answer)-[:FROM_QUERY]->(x:Query)
WHERE q.graph = $graph AND a.status = 'answered' AND x.template_id IS NOT NULL
  AND ($as_of = '' OR a.at <= $as_of)
  AND NOT EXISTS { MATCH (n:Answer)-[:RECOMPILED_FROM]->(a) WHERE $as_of = '' OR n.at <= $as_of }
  AND NOT EXISTS {
    MATCH (q)-[:GOT]->(later:Answer)-[:FROM_QUERY]->(own:Query)
    WHERE own.template_id IS NULL AND later.at > a.at AND ($as_of = '' OR later.at <= $as_of)
  }
OPTIONAL MATCH (a)-[:USED]->(d:Decision)
WITH q, a, x, collect(d.id) AS decision_ids
RETURN q.text AS question, x.template_id AS template_id, x.params AS params, decision_ids
ORDER BY a.at, a.id
"""
_EXISTS = {
    "Decision": "MATCH (n:Decision {id: $id}) RETURN count(n) AS n",
    "Query": "MATCH (n:Query {id: $id}) RETURN count(n) AS n",
    "Answer": "MATCH (n:Answer {id: $id}) RETURN count(n) AS n",
}
_QUERY = """
MATCH (q:Question)-[:COMPILED_TO]->(x:Query {id: $id})
OPTIONAL MATCH (d:Decision)-[:PRODUCED]->(x)
RETURN properties(x) AS x, q.id AS question_id, collect(d.id) AS decision_ids
"""
# The chain of a decision: itself, what it supersedes, and what supersedes it.
_CHAIN = """
MATCH (d:Decision {id: $id})
OPTIONAL MATCH (d)-[:SUPERSEDES*0..]->(older:Decision)
OPTIONAL MATCH (newer:Decision)-[:SUPERSEDES*0..]->(d)
RETURN collect(DISTINCT older.id) + collect(DISTINCT newer.id) AS ids
"""
_ANSWERS = """
MATCH (q:Question)-[:GOT]->(a:Answer)
WHERE ($id IS NULL OR a.id = $id)
  AND ($decision_ids IS NULL
       OR EXISTS { MATCH (a)-[:USED]->(d:Decision) WHERE d.id IN $decision_ids }
       OR EXISTS { MATCH (a)-[:FROM_QUERY]->(:Query)<-[:PRODUCED]-(d:Decision)
                   WHERE d.id IN $decision_ids })
OPTIONAL MATCH (a)-[:FROM_QUERY]->(x:Query)
OPTIONAL MATCH (a)-[:RECOMPILED_FROM]->(old:Answer)
OPTIONAL MATCH (new:Answer)-[:RECOMPILED_FROM]->(a)
OPTIONAL MATCH (a)-[:USED]->(used:Decision)
OPTIONAL MATCH (a)-[:ASKED_WITH]->(s:Settings)
RETURN properties(a) AS a, q.id AS question_id, q.text AS question_text, x.id AS query_id,
       old.id AS recompiled_from, new.id AS recompiled_by,
       collect(DISTINCT used.id) AS decision_ids, s.id AS settings_id
ORDER BY a.at, a.id
"""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


timestamp = _now  # the ledger's clock, for callers that note when a question came in


def _new_id() -> str:
    return uuid.uuid4().hex


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class Ledger:
    """Reads and writes ledger records in one Relate store.

    `Ledger.open(path)` creates the store if needed. `Ledger.open(path, read_only=True)` is
    for replaying a shipped ledger. The store holds only ledger nodes; it is separate from the
    graphs being questioned.
    """

    def __init__(self, conn: Connection, *, read_only: bool = False):
        self.conn = conn
        self.read_only = read_only
        if not read_only:
            for statement in _INDEXES:
                self._run(statement)
        self._seq = self._run(_MAX_SEQ)[0]["seq"]

    @classmethod
    def open(cls, path: str | Path, *, read_only: bool = False) -> Ledger:
        return cls(connect(path, read_only=read_only, create=not read_only), read_only=read_only)

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ writing

    def record_question(self, question: Question, schema_fingerprint: str = "") -> str:
        """Store the question once (same text + graph is the same node). Returns its id."""
        self._run(
            _MERGE_QUESTION,
            id=question.id,
            text=question.text,
            graph=question.graph,
            fingerprint=schema_fingerprint,
            at=_now(),
        )
        return question.id

    def record_decisions(
        self,
        question: Question,
        state: str,
        questions: tuple[DecisionQuestion, ...],
        result: DecisionResult,
    ) -> tuple[DecisionRecord, ...]:
        """Store every answer of one `decide` call as a Decision node linked to the question.

        The call's cost is split evenly over the answers a model produced (local answers cost
        nothing); each record carries the call's latency.
        """
        self.record_question(question)
        by_id = {q.id: q for q in questions}
        paid = [a for a in result.answers if a.method is not Method.LOCAL]
        records = []
        for answer in result.answers:
            asked = by_id.get(answer.question_id)
            if asked is None:
                raise LedgerError(
                    f"answer {answer.question_id!r} matches no question in the request"
                )
            local = answer.method is Method.LOCAL
            records.append(
                self._create_decision(
                    question.id,
                    slot=asked.id,
                    kind=str(asked.type),
                    key=asked.key(state),
                    choice=answer.choice,
                    probability=answer.probability,
                    options=asked.option_ids,
                    probabilities=answer.probabilities,
                    value=answer.value,
                    model="" if local else result.model,
                    backend="" if local else result.backend,
                    method=answer.method,
                    cost_usd=0.0 if local else result.cost_usd / len(paid),
                    latency_s=0.0 if local else result.latency_s,
                    usage=Usage() if local else result.usage,
                )
            )
        return tuple(records)

    def record_generation(
        self,
        question: Question,
        prompt: Prompt,
        schema: Mapping[str, Any],
        result: GenerationResult,
        *,
        slot: str = GENERATE_KIND,
    ) -> DecisionRecord:
        """Store one `generate` call as a Decision node of kind "generate".

        `choice` holds the JSON output (None when the model produced none), so the call can be
        replayed and corrected like any other judgment.
        """
        self.record_question(question)
        return self._create_decision(
            question.id,
            slot=slot,
            kind=GENERATE_KIND,
            key=prompt.key(schema),
            choice=_json(result.data) if result.data is not None else None,
            probability=0.0,
            options=(),
            probabilities=(),
            value=result.stop_reason,
            model=result.model,
            backend=result.backend,
            method=result.method,
            cost_usd=result.cost_usd,
            latency_s=result.latency_s,
            usage=result.usage,
        )

    def record_correction(
        self, decision_id: str, choice: str | None, *, by: str, note: str = ""
    ) -> DecisionRecord:
        """A human correction: a new Decision that SUPERSEDES the current one. Nothing is deleted.

        `decision_id` may name any record in a chain; the correction supersedes the record
        currently in force.
        """
        heads = self._run(_HEAD, id=decision_id)
        if not heads:
            raise LedgerError(f"no decision with id {decision_id!r}")
        old = self.get_decision(heads[0]["id"])
        if old.options and choice is not None and choice not in old.options:
            raise LedgerError(
                f"{choice!r} is not an option of decision {old.id}: {', '.join(old.options)}"
            )
        new = self._create_decision(
            old.question_id,
            slot=old.slot,
            kind=old.kind,
            key=old.key,
            choice=choice,
            probability=1.0,
            options=old.options,
            probabilities=((choice, 1.0),) if choice is not None and old.options else (),
            value=None,
            model="",
            backend="",
            method=Method.HUMAN,
            cost_usd=0.0,
            latency_s=0.0,
            usage=Usage(),
            by=by,
            note=note,
        )
        self._run(_LINK_SUPERSEDES, new=new.id, old=old.id)
        return self.get_decision(new.id)

    def record_caller_choice(
        self,
        question_id: str,
        slot: str,
        key: str,
        options: tuple[str, ...],
        choice: str,
        *,
        by: str = "caller",
        note: str = "",
    ) -> DecisionRecord:
        """Store a choice the calling agent made (method "caller") as a Decision node."""
        if choice not in options:
            raise LedgerError(f"{choice!r} is not one of the choices: {', '.join(options)}")
        return self._create_decision(
            question_id,
            slot=slot,
            kind="choice",
            key=key,
            choice=choice,
            probability=1.0,
            options=options,
            probabilities=((choice, 1.0),),
            value=None,
            model="",
            backend="",
            method=Method.CALLER,
            cost_usd=0.0,
            latency_s=0.0,
            usage=Usage(),
            by=by,
            note=note,
        )

    def record_settings(self, text: str) -> str:
        """Store one settings snapshot (JSON text) once; returns its id (a hash of the text)."""
        settings_id = hashlib.sha256(text.encode()).hexdigest()[:24]
        self._run(_MERGE_SETTINGS, id=settings_id, json=text, at=_now())
        return settings_id

    def get_settings(self, settings_id: str) -> str:
        rows = self._run(_SETTINGS, id=settings_id)
        if not rows:
            raise LedgerError(f"no settings with id {settings_id!r}")
        return rows[0]["json"]

    def record_query(
        self, question: Question, query: CompiledQuery, decision_ids: tuple[str, ...] = ()
    ) -> QueryRecord:
        """Store a compiled query, linked to its question and to the decisions that produced it."""
        self.record_question(question)
        self._require("Decision", decision_ids)
        record = QueryRecord(
            id=_new_id(),
            question_id=question.id,
            text=query.text,
            params=dict(query.params),
            target=query.target,
            source=query.source,
            template_id=query.template_id,
            decision_ids=tuple(decision_ids),
            at=_now(),
        )
        self._run(
            _CREATE_QUERY,
            question_id=question.id,
            props={
                "id": record.id,
                "fingerprint": query.id,
                "text": record.text,
                "params": _json(record.params),
                "target_kind": record.target.kind,
                "dialect": record.target.dialect,
                "source": str(record.source),
                "template_id": record.template_id,
                "at": record.at,
            },
        )
        if decision_ids:
            self._run(_LINK_PRODUCED, query_id=record.id, decision_ids=list(decision_ids))
        if record.template_id:  # no-op when the template is not in this store
            self._run(_LINK_INSTANCE, query_id=record.id, template_id=record.template_id)
        return record

    def record_answer(
        self,
        outcome: Answer | Refusal | Ambiguous,
        *,
        query_id: str | None = None,
        recompiled_from: str | None = None,
        settings_id: str = "",
        rows_digest: str = "",
        candidate_query_ids: tuple[str, ...] = (),
        asked_at: str = "",
    ) -> AnswerRecord:
        """Store an outcome (rows, a refusal, or the candidates of an ambiguous question),
        linked to the question, the query it came from and every decision it rests on.
        `recompiled_from` names the answer it replaces. `candidate_query_ids` are the recorded
        queries of an Ambiguous outcome's candidates, in order."""
        question = outcome.question
        self.record_question(question)
        self._require("Decision", outcome.decision_ids)
        if query_id is not None:
            self._require("Query", (query_id,))
        if recompiled_from is not None:
            self._require("Answer", (recompiled_from,))
        answered = isinstance(outcome, Answer)
        ambiguous = isinstance(outcome, Ambiguous)
        if ambiguous:
            status = AnswerStatus.AMBIGUOUS
            self._require("Query", candidate_query_ids)
            if len(candidate_query_ids) != len(outcome.candidates):
                raise LedgerError("an ambiguous outcome needs one recorded query per candidate")
        else:
            status = AnswerStatus.ANSWERED if answered else AnswerStatus.REFUSED
        answer_id = _new_id()
        self._run(
            _CREATE_ANSWER,
            question_id=question.id,
            props={
                "id": answer_id,
                "status": str(status),
                "row_count": len(outcome.rows.rows) if answered else 0,
                "columns": list(outcome.rows.columns) if answered else [],
                "truncated": outcome.rows.truncated if answered else False,
                "refusal_reason": str(outcome.reason) if isinstance(outcome, Refusal) else "",
                "detail": "" if answered else outcome.detail,
                "missing": list(outcome.missing) if isinstance(outcome, Refusal) else [],
                "path": outcome.path if answered else "",
                "reused": outcome.reused if answered else False,
                "reading": outcome.reading if answered else "",
                "trust": outcome.trust if answered else "",
                "rows_digest": rows_digest,
                "asked_at": asked_at,
                "cost_usd": outcome.cost_usd,
                "latency_s": outcome.latency_s,
                "at": _now(),
            },
        )
        if query_id is not None:
            self._run(_LINK_FROM_QUERY, answer_id=answer_id, query_id=query_id)
        if outcome.decision_ids:
            self._run(_LINK_USED, answer_id=answer_id, decision_ids=list(outcome.decision_ids))
        if recompiled_from is not None:
            self._run(_LINK_RECOMPILED, new=answer_id, old=recompiled_from)
        if settings_id:
            self._run(_LINK_SETTINGS, answer_id=answer_id, settings_id=settings_id)
        if ambiguous:
            for candidate, candidate_query in zip(
                outcome.candidates, candidate_query_ids, strict=True
            ):
                self._run(
                    _LINK_CANDIDATE, answer_id=answer_id, query_id=candidate_query,
                    choice=candidate.choice, reading=candidate.reading, model=candidate.model,
                    row_count=candidate.row_count,
                )  # fmt: skip
        return self.get_answer(answer_id)

    # ------------------------------------------------------------------ reading

    def iter_decisions(
        self, *, question_id: str | None = None, effective_only: bool = False
    ) -> Iterator[DecisionRecord]:
        """Decisions in write order. `effective_only` skips superseded records, so a human
        correction appears instead of the decision it replaced."""
        for row in self._run(_DECISIONS, question_id=question_id, id=None):
            record = _decision(row)
            if record.effective or not effective_only:
                yield record

    def get_decision(self, decision_id: str) -> DecisionRecord:
        rows = self._run(_DECISIONS, question_id=None, id=decision_id)
        if not rows:
            raise LedgerError(f"no decision with id {decision_id!r}")
        return _decision(rows[0])

    def get_query(self, query_id: str) -> QueryRecord:
        rows = self._run(_QUERY, id=query_id)
        if not rows:
            raise LedgerError(f"no query with id {query_id!r}")
        row = rows[0]
        x = row["x"]
        return QueryRecord(
            id=x["id"],
            question_id=row["question_id"],
            text=x["text"],
            params=json.loads(x["params"]),
            target=QueryTarget(x["target_kind"], x["dialect"]),
            source=QuerySource(x["source"]),
            template_id=x.get("template_id"),
            decision_ids=tuple(sorted(row["decision_ids"])),
            at=x["at"],
        )

    def get_answer(self, answer_id: str) -> AnswerRecord:
        rows = self._run(_ANSWERS, id=answer_id, decision_ids=None)
        if not rows:
            raise LedgerError(f"no answer with id {answer_id!r}")
        return _answer(rows[0])

    def iter_answers(self) -> Iterator[AnswerRecord]:
        for row in self._run(_ANSWERS, id=None, decision_ids=None):
            yield _answer(row)

    def candidates(self, answer_id: str) -> tuple[dict[str, Any], ...]:
        """The candidates of an ambiguous answer, in choice order: `choice`, `reading`,
        `model`, `row_count` and the recorded `query_id` of each."""
        return tuple(self._run(_CANDIDATES, answer_id=answer_id))

    def same_query_answers(self, template_id: str, fingerprint: str) -> tuple[tuple[str, str], ...]:
        """(answer id, result digest) of earlier answers served from the same template with the
        same parameter values, oldest first."""
        rows = self._run(_SAME_QUERY_ANSWERS, template_id=template_id, fingerprint=fingerprint)
        return tuple((row["id"], row["digest"]) for row in rows)

    def schema_notes(self, graph: str) -> SchemaNotes:
        """What this graph's schema elements mean: the notes people recorded on its
        SchemaElement nodes (their `note` property, which schema snapshots never overwrite),
        over the current `Meaning` nodes attached to them."""
        rows = self._run(_SCHEMA_NOTES, graph=graph)
        tables: dict[str, dict[str, str]] = {"label": {}, "relationship": {}, "property": {}}
        for row in rows:
            if row["kind"] in tables and row["note"]:
                tables[row["kind"]][row["name"]] = str(row["note"])
        notes = SchemaNotes(tables["label"], tables["relationship"], tables["property"])
        # recorded meanings (drafted, learned from use, corrected) come under what a person
        # wrote as a note: `shuttle.graph.meanings`
        from shuttle.graph.meanings import MeaningStore

        meanings = MeaningStore(self.conn, read_only=True).notes(graph)
        return meanings.merged(notes) if meanings else notes

    def set_schema_note(self, graph: str, kind: str, name: str, note: str) -> None:
        """Record what a label, relationship type or property ("Owner.property") means."""
        if kind not in ("label", "relationship", "property"):
            raise LedgerError(f"unknown schema element kind {kind!r}")
        self._run(_SET_SCHEMA_NOTE, key=f"{graph}|{kind}|{name}", graph=graph, kind=kind,
                  name=name, note=" ".join(note.split()))  # fmt: skip

    def template_uses(
        self, graph: str, as_of: str = ""
    ) -> tuple[tuple[str, str, dict[str, Any], tuple[str, ...]], ...]:
        """(question text, template id, parameter values, decision ids it rested on) of every
        answer served from a template on this graph and not since recompiled, oldest first;
        `as_of` keeps those recorded (and recompiled) by then. An answer the same question got
        a query of its own for afterwards (the caller ran one, or a writer wrote one) is left
        out: the served one was not taken, so its values are not this wording's to repeat."""
        rows = self._run(_TEMPLATE_USES, graph=graph, as_of=as_of)
        return tuple(
            (r["question"], r["template_id"], json.loads(r["params"]),
             tuple(sorted(r["decision_ids"])))
            for r in rows
        )  # fmt: skip

    def affected_answers(self, decision_id: str) -> tuple[AnswerRecord, ...]:
        """Answers that rest on a decision or on anything in its correction chain.

        An answer rests on a decision if it used it directly or came from a query the decision
        produced. Call it with the corrected decision (or the correction); recompile each
        answer whose `stale` is true and record the new one with `recompiled_from`.
        """
        chain = self._run(_CHAIN, id=decision_id)
        if not chain or not chain[0]["ids"]:
            raise LedgerError(f"no decision with id {decision_id!r}")
        rows = self._run(_ANSWERS, id=None, decision_ids=sorted(set(chain[0]["ids"])))
        return tuple(_answer(row) for row in rows)

    # ------------------------------------------------------------------ internals

    def _run(self, statement: str, **params: Any) -> list[dict[str, Any]]:
        try:
            return self.conn.execute(statement, params).data()
        except relate.Error as exc:
            raise LedgerError(f"ledger statement failed: {exc}") from None

    def _require(self, label: str, ids: tuple[str, ...]) -> None:
        for node_id in ids:
            if not self._run(_EXISTS[label], id=node_id)[0]["n"]:
                raise LedgerError(f"no {label.lower()} with id {node_id!r} in the ledger")

    def _create_decision(self, question_id: str, **fields: Any) -> DecisionRecord:
        self._seq += 1
        record = DecisionRecord(
            id=_new_id(), question_id=question_id, at=_now(), seq=self._seq, **fields
        )
        self._run(
            _CREATE_DECISION,
            question_id=question_id,
            props={
                "id": record.id,
                "seq": record.seq,
                "slot": record.slot,
                "kind": record.kind,
                "key": record.key,
                "choice": record.choice,
                "probability": float(record.probability),
                "options": _json(list(record.options)),
                "probabilities": _json([list(p) for p in record.probabilities]),
                "value": _json(record.value),
                "model": record.model,
                "backend": record.backend,
                "method": str(record.method),
                "cost_usd": float(record.cost_usd),
                "latency_s": float(record.latency_s),
                "input_tokens": record.usage.input_tokens,
                "output_tokens": record.usage.output_tokens,
                "cache_read_input_tokens": record.usage.cache_read_input_tokens,
                "cache_creation_input_tokens": record.usage.cache_creation_input_tokens,
                "at": record.at,
                "by": record.by,
                "note": record.note,
            },
        )
        return record


def _decision(row: Mapping[str, Any]) -> DecisionRecord:
    d = row["d"]
    return DecisionRecord(
        id=d["id"],
        question_id=row["question_id"],
        slot=d["slot"],
        kind=d["kind"],
        key=d["key"],
        choice=d.get("choice"),
        probability=d["probability"],
        options=tuple(json.loads(d["options"])),
        probabilities=tuple((k, float(p)) for k, p in json.loads(d["probabilities"])),
        value=json.loads(d["value"]),
        model=d["model"],
        backend=d["backend"],
        method=Method(d["method"]),
        cost_usd=d["cost_usd"],
        latency_s=d["latency_s"],
        usage=Usage(
            d["input_tokens"],
            d["output_tokens"],
            d["cache_read_input_tokens"],
            d["cache_creation_input_tokens"],
        ),
        at=d["at"],
        seq=d["seq"],
        by=d["by"],
        note=d["note"],
        supersedes=row["supersedes"],
        superseded_by=row["superseded_by"],
    )


def _answer(row: Mapping[str, Any]) -> AnswerRecord:
    a = row["a"]
    return AnswerRecord(
        id=a["id"],
        question_id=row["question_id"],
        question_text=row["question_text"],
        status=AnswerStatus(a["status"]),
        query_id=row["query_id"],
        row_count=a["row_count"],
        columns=tuple(a.get("columns") or ()),
        refusal_reason=a["refusal_reason"],
        detail=a["detail"],
        decision_ids=tuple(sorted(row["decision_ids"])),
        at=a["at"],
        recompiled_from=row["recompiled_from"],
        recompiled_by=row["recompiled_by"],
        path=a.get("path") or "",
        reused=bool(a.get("reused")),
        reading=a.get("reading") or "",
        trust=a.get("trust") or "",
        rows_digest=a.get("rows_digest") or "",
        settings_id=row.get("settings_id") or "",
        asked_at=a.get("asked_at") or "",
    )
