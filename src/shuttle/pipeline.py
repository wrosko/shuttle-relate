"""The pipeline: one question in, an Answer or a Refusal out, everything recorded.

`ask` tries the rungs named in `AskSettings.order`, in order, and stops at the first one that
produces a query that runs:

    registry    an approved template matched by a decision model, parameters filled from the graph
    generator   the miss path: a callable supplied by another package (skipped when absent)
    grammar     the slot grammar (optional; off by default)

If no rung answers, the result is a Refusal that says why. Every decision, query and outcome
goes to the ledger, so `explain` can show the trail, `correct` + `recompile` can re-derive the
answers a corrected decision affected, and `replay` can re-run recorded questions with zero
model calls.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shuttle.contracts import (
    Answer,
    AnswerRecord,
    AnswerStatus,
    CompiledQuery,
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    Declined,
    GenerationResult,
    Method,
    Prompt,
    QueryRecord,
    Question,
    Refusal,
    RefusalReason,
    SchemaSummary,
    TemplateRecord,
)
from shuttle.errors import (
    ConfigError,
    NotReadOnlyError,
    ProviderError,
    QueryTimeoutError,
    RegistryError,
    StoreError,
)
from shuttle.grammar import GrammarSettings, compile_question
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import TemplateStore
from shuttle.graph.schema import read_schema
from shuttle.graph.store import Connection, connect, run_query
from shuttle.graph.values import stored_values
from shuttle.providers.base import Provider
from shuttle.providers.layered import RecordedFirstProvider
from shuttle.providers.replay import ReplayProvider
from shuttle.registry import Matched, RegistrySettings, match_template
from shuttle.text import content_tokens

REGISTRY, GRAMMAR, GENERATOR = "registry", "grammar", "generator"
RUNGS = (REGISTRY, GRAMMAR, GENERATOR)


@dataclass(frozen=True)
class AskSettings:
    """`order` lists the rungs to try. The default leaves the grammar out."""

    order: tuple[str, ...] = (REGISTRY, GENERATOR)
    registry: RegistrySettings = field(default_factory=RegistrySettings)
    grammar: GrammarSettings = field(default_factory=GrammarSettings)
    statement_timeout_s: int = 10
    row_cap: int = 200


@dataclass(frozen=True)
class Graph:
    """An open graph being questioned: its connection, its name and its schema."""

    conn: Connection
    name: str
    schema: SchemaSummary


def open_graph(path: str | Path, name: str | None = None) -> Graph:
    """Open a store read-only and read its schema. The name defaults to the file's stem."""
    conn = connect(path)
    graph_name = name if name is not None else Path(str(path)).stem
    return Graph(conn, graph_name, read_schema(conn, graph_name))


class Recorder:
    """The provider as the rungs see it: every call is recorded against one question.

    `decide` and `generate` have the provider's signatures. Judgments served from the ledger
    (method "replay") are not written again; the existing record's id is reused, so an answer
    recompiled after a correction rests on the human decision itself. With `record=False`
    nothing is written.
    """

    def __init__(self, ledger: Ledger, provider: Provider, question: Question, record: bool = True):
        self.ledger = ledger
        self.provider = provider
        self.question = question
        self.record = record
        self.decision_ids: list[str] = []
        self.cost_usd = 0.0
        self.model_calls = 0
        self._recorded: dict[str, DecisionRecord] | None = None

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        result = self.provider.decide(state, questions)
        self.cost_usd += result.cost_usd
        fresh = tuple(a for a in result.answers if a.method is not Method.REPLAY)
        if any(a.method is not Method.LOCAL for a in fresh):
            self.model_calls += 1
        new: dict[str, str] = {}
        if self.record and fresh:
            fresh_ids = {a.question_id for a in fresh}
            asked = tuple(q for q in questions if q.id in fresh_ids)
            records = self.ledger.record_decisions(
                self.question, state, asked, dataclasses.replace(result, answers=fresh)
            )
            new = {r.slot: r.id for r in records}
        for asked_question in questions:
            if asked_question.id in new:
                self.decision_ids.append(new[asked_question.id])
                continue
            existing = self._existing().get(asked_question.key(state))
            if existing is not None:
                self.decision_ids.append(existing.id)
        return result

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        result = self.provider.generate(prompt, schema)
        self.cost_usd += result.cost_usd
        if result.method is Method.REPLAY:
            existing = self._existing().get(prompt.key(schema))
            if existing is not None:
                self.decision_ids.append(existing.id)
            return result
        self.model_calls += 1
        if self.record:
            record = self.ledger.record_generation(self.question, prompt, schema, result)
            self.decision_ids.append(record.id)
        return result

    def _existing(self) -> dict[str, DecisionRecord]:
        if self._recorded is None:
            self._recorded = {r.key: r for r in self.ledger.iter_decisions(effective_only=True)}
        return self._recorded


@dataclass(frozen=True)
class RungContext:
    """What a rung (in particular the miss-path generator) is given."""

    question: Question
    graph: Graph
    recorder: Recorder  # call recorder.decide / recorder.generate so the ledger sees them
    declined: tuple[Declined, ...]  # why the earlier rungs did not answer
    settings: AskSettings


# The miss path: return a query to run (source "generated") or say why not.
Generator = Callable[[RungContext], CompiledQuery | Declined]


def ask(
    question: str,
    graph: Graph,
    ledger: Ledger,
    provider: Provider,
    settings: AskSettings | None = None,
    *,
    generator: Generator | None = None,
    record: bool = True,
    recompiled_from: str | None = None,
    as_of: str = "",
) -> Answer | Refusal:
    """Answer a question of a graph, or refuse with a reason.

    `generator` is the miss-path seam; when it is None the "generator" rung is skipped.
    `record=False` writes nothing (used by `replay`). `as_of` restricts the registry to the
    templates that existed, and were approved, at that time.
    """
    settings = settings or AskSettings()
    unknown = [rung for rung in settings.order if rung not in RUNGS]
    if unknown:
        raise ConfigError(f"unknown rung in order: {', '.join(unknown)}")
    asked = Question(question, graph.name)
    started = time.perf_counter()
    recorder = Recorder(ledger, provider, asked, record)
    if record:
        ledger.record_question(asked, graph.schema.fingerprint)
    declined: list[tuple[str, Declined]] = []

    def ground(kind: str, owner: str, prop: str, text: str) -> tuple[Any, ...]:
        return stored_values(graph.conn, kind, owner, prop, text, content_tokens(text))

    try:
        for rung in settings.order:
            if rung == REGISTRY:
                templates = TemplateStore(ledger.conn, read_only=True).list(graph.name, as_of=as_of)
                matched = match_template(
                    question, templates, graph.schema, recorder.decide, ground, settings.registry
                )
                outcome = matched.query if isinstance(matched, Matched) else matched
            elif rung == GRAMMAR:
                compiled = compile_question(
                    question, graph.schema, recorder.decide, ground, settings.grammar
                )
                outcome = compiled if isinstance(compiled, Declined) else compiled.query
            elif generator is None:
                continue
            else:
                context = RungContext(
                    asked, graph, recorder, tuple(d for _, d in declined), settings
                )
                outcome = generator(context)
            if isinstance(outcome, Declined):
                declined.append((rung, outcome))
                continue
            try:
                rows = run_query(
                    graph.conn,
                    outcome,
                    timeout_s=settings.statement_timeout_s,
                    row_cap=settings.row_cap,
                )
            except NotReadOnlyError as exc:
                declined.append((rung, Declined(RefusalReason.NOT_READ_ONLY, str(exc))))
                continue
            except QueryTimeoutError as exc:
                declined.append((rung, Declined(RefusalReason.TIMEOUT, str(exc))))
                continue
            except StoreError as exc:
                declined.append((rung, Declined(RefusalReason.INVALID_QUERY, str(exc))))
                continue
            answer = Answer(
                question=asked,
                query=outcome,
                rows=rows,
                decision_ids=tuple(dict.fromkeys(recorder.decision_ids)),
                cost_usd=recorder.cost_usd,
                latency_s=time.perf_counter() - started,
            )
            if not record:
                return answer
            query_record = ledger.record_query(asked, outcome, answer.decision_ids)
            stored = ledger.record_answer(
                answer, query_id=query_record.id, recompiled_from=recompiled_from
            )
            return dataclasses.replace(answer, answer_id=stored.id)
    except ProviderError as exc:
        declined.append(("provider", Declined(RefusalReason.PROVIDER_ERROR, str(exc))))

    if declined:
        last = declined[-1][1]
        detail = "; ".join(f"{rung}: {d.detail}" for rung, d in declined)
        missing = tuple(dict.fromkeys(m for _, d in declined for m in d.missing))
        reason = last.reason
    else:
        reason, missing = RefusalReason.OUT_OF_SCOPE, ()
        detail = "no rung was available to answer (order: " + ", ".join(settings.order) + ")"
    refusal = Refusal(
        question=asked,
        reason=reason,
        detail=detail,
        missing=missing,
        decision_ids=tuple(dict.fromkeys(recorder.decision_ids)),
        cost_usd=recorder.cost_usd,
        latency_s=time.perf_counter() - started,
    )
    if not record:
        return refusal
    stored = ledger.record_answer(refusal, recompiled_from=recompiled_from)
    return dataclasses.replace(refusal, answer_id=stored.id)


# --------------------------------------------------------------------------- explain


@dataclass(frozen=True)
class Explanation:
    """The trail behind one answer: the query, the template it came from (if any) and every
    decision it rests on, in the order they were made, each followed by its corrections."""

    answer: AnswerRecord
    query: QueryRecord | None
    template: TemplateRecord | None
    decisions: tuple[DecisionRecord, ...]


def explain(ledger: Ledger, answer_id: str) -> Explanation:
    answer = ledger.get_answer(answer_id)
    query = ledger.get_query(answer.query_id) if answer.query_id else None
    template = None
    if query is not None and query.template_id:
        try:
            template = TemplateStore(ledger.conn, read_only=True).get(query.template_id)
        except RegistryError:
            template = None
    decisions: dict[str, DecisionRecord] = {}
    for decision_id in answer.decision_ids:
        record: DecisionRecord | None = ledger.get_decision(decision_id)
        while record is not None and record.id not in decisions:
            decisions[record.id] = record
            record = ledger.get_decision(record.superseded_by) if record.superseded_by else None
    ordered = tuple(sorted(decisions.values(), key=lambda r: r.seq))
    return Explanation(answer, query, template, ordered)


# --------------------------------------------------------------------------- correct


@dataclass(frozen=True)
class Correction:
    decision: DecisionRecord  # the new human decision
    affected: tuple[AnswerRecord, ...]  # answers that rest on the corrected decision


def affected_by(ledger: Ledger, decision_id: str) -> tuple[AnswerRecord, ...]:
    """Answers that rest on a decision (or its corrections) and have not been recompiled."""
    return tuple(a for a in ledger.affected_answers(decision_id) if a.stale)


def correct(
    ledger: Ledger, decision_id: str, new_choice: str | None, *, by: str, note: str = ""
) -> Correction:
    """Record a human correction of one decision. Nothing is deleted; call `recompile` next."""
    decision = ledger.record_correction(decision_id, new_choice, by=by, note=note)
    return Correction(decision, affected_by(ledger, decision.id))


@dataclass(frozen=True)
class Recompiled:
    old: AnswerRecord
    new: Answer | Refusal


def recompile(
    decision_id: str,
    graph: Graph,
    ledger: Ledger,
    provider: Provider,
    settings: AskSettings | None = None,
    *,
    generator: Generator | None = None,
) -> tuple[Recompiled, ...]:
    """Re-derive every answer of this graph that rests on a superseded decision in the chain
    of `decision_id`.

    Decisions whose state is unchanged are served from the ledger (the correction included);
    only decisions downstream of the correction, whose menus or state changed, reach
    `provider`. Each new answer is linked to the one it replaces. Answers already up to date
    are left alone, so calling this twice does nothing the second time.
    """
    out = []
    for old in affected_by(ledger, decision_id):
        if Question(old.question_text, graph.name).id != old.question_id:
            continue  # asked of another graph
        if all(ledger.get_decision(d).effective for d in old.decision_ids):
            continue
        recorded_first = RecordedFirstProvider(ledger.iter_decisions(), provider)
        new = ask(
            old.question_text,
            graph,
            ledger,
            recorded_first,
            settings,
            generator=generator,
            recompiled_from=old.id,
        )
        out.append(Recompiled(old, new))
    return tuple(out)


# --------------------------------------------------------------------------- replay


@dataclass(frozen=True)
class ReplayItem:
    answer_id: str
    question: str
    same: bool
    recorded: str
    replayed: str


@dataclass(frozen=True)
class ReplayReport:
    items: tuple[ReplayItem, ...]
    model_calls: int  # always 0: replay has no model backend

    @property
    def diverged(self) -> tuple[ReplayItem, ...]:
        return tuple(item for item in self.items if not item.same)


def replay(
    graph: Graph,
    ledger: Ledger,
    settings: AskSettings | None = None,
    *,
    generator: Generator | None = None,
) -> ReplayReport:
    """Re-run every recorded question of this graph from the ledger alone and compare.

    The only provider is a ReplayProvider, so no model can be called; a judgment the ledger
    does not hold shows up as a divergence. Nothing is written. Each question sees the
    registry as it was when its answer was recorded. Use the same `settings.order` the
    answers were recorded with.
    """
    provider = ReplayProvider(ledger.iter_decisions())
    items = []
    for old in ledger.iter_answers():
        if not old.stale or Question(old.question_text, graph.name).id != old.question_id:
            continue
        recorded = _recorded_summary(ledger, old)
        new = ask(
            old.question_text,
            graph,
            ledger,
            provider,
            settings,
            generator=generator,
            record=False,
            as_of=old.at,
        )
        replayed = _outcome_summary(new)
        items.append(
            ReplayItem(old.id, old.question_text, recorded == replayed, recorded, replayed)
        )
    return ReplayReport(tuple(items), model_calls=0)


def _recorded_summary(ledger: Ledger, record: AnswerRecord) -> str:
    if record.status is AnswerStatus.REFUSED or record.query_id is None:
        return f"refused: {record.refusal_reason}"
    query = ledger.get_query(record.query_id)
    return _answer_summary(query.text, query.params, record.row_count, record.columns)


def _outcome_summary(outcome: Answer | Refusal) -> str:
    if isinstance(outcome, Refusal):
        return f"refused: {outcome.reason}"
    return _answer_summary(
        outcome.query.text, outcome.query.params, len(outcome.rows.rows), outcome.rows.columns
    )


def _answer_summary(
    text: str, params: Mapping[str, Any], rows: int, columns: tuple[str, ...]
) -> str:
    ordered = ", ".join(f"{k}={params[k]!r}" for k in sorted(params))
    return f"{rows} rows ({', '.join(columns)}) from {text} [{ordered}]"
