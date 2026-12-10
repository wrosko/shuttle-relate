"""The pipeline: one question in; an Answer, a Refusal or an Ambiguous outcome out; everything
recorded.

`ask` tries the rungs named in `AskSettings.order`, in order, and stops at the first one that
produces a query that runs:

    registry    a trusted template matched by a decision model, parameters filled from the graph
    generator   the miss path (`AskSettings.writer`, or a callable passed as `generator`): one or
                two LLM writers, approved by agreement; skipped when neither is given
    grammar     the slot grammar (optional; off by default)

Every Answer carries its path, whether a stored template was reused, the reading it implements
and a trust level. When two writers disagree the outcome is `Ambiguous`: the caller picks a
reading with `resolve`. If no rung answers, the result is a Refusal that says why. Every
decision, query and outcome goes to the ledger together with the settings used, so `explain`
can show the trail, `correct` + `recompile` can re-derive the answers a corrected decision
affected, and `replay` can re-run recorded questions with zero model calls.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shuttle import matchlog, readings
from shuttle.compare import rows_digest
from shuttle.contracts import (
    EVIDENCE_CHECK_FAILED,
    EVIDENCE_CHECKED,
    EVIDENCE_CONTRADICTION,
    EVIDENCE_CORRECTION,
    EVIDENCE_REUSE_FAILED,
    EVIDENCE_TAUGHT,
    HIGH,
    LOW,
    PATH_AGENT,
    PATH_GRAMMAR,
    PATH_REGISTRY,
    PATH_WRITER,
    Ambiguous,
    Answer,
    AnswerRecord,
    AnswerStatus,
    Candidate,
    CompiledQuery,
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    Declined,
    Draft,
    GenerationResult,
    Method,
    Prompt,
    QueryRecord,
    QuerySource,
    Question,
    Refusal,
    RefusalReason,
    SchemaSummary,
    TemplateRecord,
    Written,
    _digest,
)
from shuttle.errors import (
    ConfigError,
    LedgerError,
    NotReadOnlyError,
    ProviderError,
    QueryTimeoutError,
    QuotaError,
    RegistryError,
    ShuttleError,
    StoreError,
)
from shuttle.grammar import GrammarSettings, compile_question
from shuttle.graph import provenance
from shuttle.graph import readings as held_readings
from shuttle.graph.ledger import Ledger, timestamp
from shuttle.graph.meanings import CHOSEN_STEP, NOT_CHOSEN_STEP, MeaningStore
from shuttle.graph.registry import TemplateStore, caller_approver
from shuttle.graph.schema import load_schema_notes, notes_beside, read_schema
from shuttle.graph.store import Connection, connect
from shuttle.meanings.model import (
    EVIDENCE_CHOSEN,
    EVIDENCE_NOT_CHOSEN,
    EVIDENCE_USAGE,
    READING,
    Use,
)
from shuttle.meanings.usage import uses_of
from shuttle.misspath import WriterSettings, writer
from shuttle.providers.base import Provider
from shuttle.providers.layered import RecordedFirstProvider
from shuttle.providers.replay import GENERATE_KIND, ReplayProvider
from shuttle.registry import (
    Matched,
    RegistrySettings,
    match_template,
    register_from_answer,
    template_trust,
    verify_result,
)
from shuttle.registry.match import STATE, same_question
from shuttle.registry.parse import parse
from shuttle.retrieve import RetrievalSettings, shortlist_templates, two_stage
from shuttle.targets import SqliteTarget, run_query, stored_values
from shuttle.text import content_tokens
from shuttle.trust import at_least, standing

REGISTRY, GRAMMAR, GENERATOR = "registry", "grammar", "generator"
RUNGS = (REGISTRY, GRAMMAR, GENERATOR)
# What the "generator" rung does on a registry miss: call the writers (the default), or hand
# the question back to the calling agent, who writes the query itself (`shuttle.teach`).
MISS_WRITERS, MISS_TEACH = "writers", "teach"
NOT_IN_MEMORY = "not in memory: the caller writes the query (`run`) and may teach it (`remember`)"


@dataclass(frozen=True)
class AskSettings:
    """`order` lists the rungs to try. The default leaves the grammar out. `writer` configures
    the built-in miss path; None leaves the "generator" rung to a callable passed to `ask`
    (or skips it). The whole object is stored with every answer (see `settings_json`)."""

    order: tuple[str, ...] = (REGISTRY, GENERATOR)
    registry: RegistrySettings = field(default_factory=RegistrySettings)
    grammar: GrammarSettings = field(default_factory=GrammarSettings)
    statement_timeout_s: int = 10
    row_cap: int = 200
    writer: WriterSettings | None = None
    retrieval: RetrievalSettings | None = field(default_factory=RetrievalSettings)
    miss: str = MISS_WRITERS  # "teach": no writer is called on a miss (see `shuttle.teach`)


def settings_json(settings: AskSettings) -> str:
    """The settings as deterministic JSON text, as stored in the ledger."""
    return json.dumps(dataclasses.asdict(settings), sort_keys=True, ensure_ascii=False)


def settings_from_json(text: str) -> AskSettings:
    """Rebuild stored settings. Knobs this version no longer has are ignored; new ones take
    their defaults."""

    def build(kind: Any, values: dict[str, Any]) -> Any:
        names = {f.name for f in dataclasses.fields(kind)}
        return kind(**{k: v for k, v in values.items() if k in names})

    raw = json.loads(text)
    return AskSettings(
        order=tuple(raw["order"]),
        registry=build(RegistrySettings, raw.get("registry") or {}),
        grammar=build(GrammarSettings, raw.get("grammar") or {}),
        statement_timeout_s=raw.get("statement_timeout_s", 10),
        row_cap=raw.get("row_cap", 200),
        writer=build(WriterSettings, raw["writer"]) if raw.get("writer") else None,
        retrieval=build(RetrievalSettings, raw["retrieval"]) if raw.get("retrieval") else None,
        miss=raw.get("miss", MISS_WRITERS),
    )


@dataclass(frozen=True)
class Graph:
    """An open store being questioned: its connection, its name and its schema.

    For a Relate graph `conn` is its connection and `target` is None, as it has always been.
    For any other store (`open_sql`) `conn` is None and `target` is the `shuttle.targets.Target`
    that runs its queries. `handle` is whichever of the two runs queries.
    """

    conn: Connection | None
    name: str
    schema: SchemaSummary
    target: Any = None

    @property
    def handle(self) -> Any:
        return self.target if self.target is not None else self.conn


def open_sql(path: str | Path, name: str | None = None) -> Graph:
    """Open a SQLite file read-only as a store to question. The name (default: the file's
    stem) is the target id its schema elements and templates carry in the memory graph."""
    target = SqliteTarget(path, name)
    return Graph(None, target.name, target.describe(), target)


def open_graph(
    path: str | Path, name: str | None = None, notes: str | Path | bool | None = None
) -> Graph:
    """Open a store read-only and read its schema. The name defaults to the file's stem.

    Schema notes (what labels, relationship types and properties mean) are attached from
    `notes`: a path; False for none; None to use `$SHUTTLE_SCHEMA_NOTES` if set ("off" for
    none), else a `<stem>.schema-notes.toml` or `schema-notes.toml` beside the store. No notes
    file means the schema text is exactly what it was before notes existed."""
    conn = connect(path)
    graph_name = name if name is not None else Path(str(path)).stem
    schema = read_schema(conn, graph_name)
    if notes is None:
        configured = os.environ.get("SHUTTLE_SCHEMA_NOTES", "").strip()
        notes = False if configured.lower() == "off" else (configured or notes_beside(path))
    if notes:
        schema = schema.with_notes(load_schema_notes(notes))
    return Graph(conn, graph_name, schema)


def with_ledger_notes(graph: Graph, ledger: Ledger) -> Graph:
    """The graph with notes recorded on the memory store's SchemaElement nodes attached
    (they take precedence over a notes file); the graph itself when there are none."""
    notes = ledger.schema_notes(graph.name)
    if not notes:
        return graph
    return dataclasses.replace(graph, schema=graph.schema.with_notes(notes))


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
                self._observed(asked_question, new[asked_question.id], result)
                continue
            existing = self._existing().get(asked_question.key(state))
            if existing is not None:
                self.decision_ids.append(existing.id)
                self._observed(asked_question, existing.id, result)
        return result

    @staticmethod
    def _observed(asked: DecisionQuestion, decision_id: str, result: DecisionResult) -> None:
        """Tell an open `shuttle.matchlog` recording which decision this call rests on, and
        whether the model was asked now or the ledger's earlier record was replayed."""
        if not matchlog.active():
            return
        answer = result.answer(asked.id)
        matchlog.event(
            matchlog.DECISION, slot=asked.id, decision_id=decision_id,
            method=str(answer.method) if answer is not None else "",
            options=len(asked.options),
        )  # fmt: skip

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        # A writer is paid once per prompt: the same prompt asked again (a question whose
        # template is not served yet, or an unresolved ambiguous one) is read from the ledger.
        existing = self._existing().get(prompt.key(schema))
        if existing is not None and existing.kind == GENERATE_KIND:
            self.decision_ids.append(existing.id)
            return ReplayProvider([existing]).generate(prompt, schema)
        result = self.provider.generate(prompt, schema)
        self.cost_usd += result.cost_usd
        if result.method is Method.REPLAY:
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
    templates: tuple[TemplateRecord, ...] = ()  # the registry as the question saw it


# The miss path: return what the writers produced (`Written`), a bare query to run (source
# "generated"; served at low trust), or say why not.
Generator = Callable[[RungContext], Written | CompiledQuery | Declined]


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
    prior_decisions: tuple[str, ...] = (),
    asker: str = "",
) -> Answer | Refusal | Ambiguous:
    """Answer a question of a graph, refuse with a reason, or return the readings to choose from.

    `asker` names who asks. When the stored query the registry matched has other readings
    (`shuttle.readings`), the asker's own reading is served, then their team's, then
    everyone's; the answer says whose (`Answer.served_reading`).

    `prior_decisions` are ledger decisions made before this call that the outcome also rests on
    (the choice of this store among several: `shuttle.targets.router`).

    The "generator" rung is `generator` if given, else the built-in miss path when
    `settings.writer` is set, else skipped. `record=False` writes nothing (used by `replay`).
    `as_of` restricts the registry to the templates, evidence and usage that existed then.
    """
    settings = settings or AskSettings()
    unknown = [rung for rung in settings.order if rung not in RUNGS]
    if unknown:
        raise ConfigError(f"unknown rung in order: {', '.join(unknown)}")
    if settings.miss not in (MISS_WRITERS, MISS_TEACH):
        raise ConfigError(f"unknown miss mode: {settings.miss}")
    teach = settings.miss == MISS_TEACH and generator is None
    built_in = generator is None and settings.writer is not None and not teach
    if built_in:
        generator = writer(settings.writer)
    elif teach:
        generator = _not_in_memory
    graph = with_ledger_notes(graph, ledger)  # notes people recorded in the memory store
    asked = Question(question, graph.name)
    asked_at = timestamp()
    started = time.perf_counter()
    recorder = Recorder(ledger, provider, asked, record)
    recorder.decision_ids.extend(prior_decisions)
    settings_id = ""
    if record:
        ledger.record_question(asked, graph.schema.fingerprint)
        settings_id = ledger.record_settings(settings_json(settings))
    declined: list[tuple[str, Declined]] = []
    templates = TemplateStore(ledger.conn, read_only=True).list(graph.name, as_of=as_of)
    # another reading of a wording is served only through the asker's preference (below)
    alternatives = held_readings.alternatives(ledger.conn)
    by_id = {t.id: t for t in templates}
    if alternatives:
        templates = tuple(t for t in templates if t.id not in alternatives)
    served_reading: dict[str, Any] | None = None
    repeats = settings.registry.exact_repeats and recompiled_from is None  # re-derive on recompile
    uses = ledger.template_uses(graph.name, as_of) if repeats else ()
    every = templates
    templates = shortlist_templates(
        question, templates, ledger.conn, provider, settings.retrieval,
        writable=record and not ledger.read_only,
    )  # fmt: skip
    fallback, registry_floor = _fallback(
        question, every, templates, ledger, provider, settings.retrieval
    )
    order = settings.order
    gate = (  # one more decision after a registry miss, before a writer (or the caller) writes
        (built_in or teach)
        and settings.registry.answerable_gate
        and settings.registry.representation == STATE
        and REGISTRY in order
        and GENERATOR in order[order.index(REGISTRY) :]
    )
    answerable: float | None = None
    registry_settings = dataclasses.replace(settings.registry, exact_repeats=repeats)
    on_none = bool(fallback and settings.retrieval and settings.retrieval.fallback_on_none)
    below = settings.retrieval.fallback_below if fallback and settings.retrieval else 0.0
    if registry_floor is not None:  # "check": teach mode's lower floor, then the result check
        registry_settings = dataclasses.replace(
            registry_settings,
            min_match_probability=min(registry_settings.min_match_probability, registry_floor),
        )

    def ground(kind: str, owner: str, prop: str, text: str) -> tuple[Any, ...]:
        return stored_values(
            graph.handle, kind, owner, prop, text, content_tokens(text), aliases=True
        )

    def elapsed() -> float:
        return time.perf_counter() - started

    def decisions() -> tuple[str, ...]:
        return tuple(dict.fromkeys(recorder.decision_ids))

    try:
        for rung in order:
            matched: Matched | None = None
            written: Written | None = None
            if rung == REGISTRY:
                result = match_template(
                    question, templates, graph.schema, recorder.decide, ground,
                    registry_settings, ask_answerable=gate, uses=uses, fallback=fallback,
                    fallback_on_none=on_none, fallback_below=below,
                )  # fmt: skip
                answerable = result.answerable
                matched = result if isinstance(result, Matched) else None
                if matched is not None and alternatives:
                    matched, served_reading = readings.choose(
                        ledger.conn, matched, asker, question, by_id, graph.schema,
                        registry_settings, recorder.decide, ground,
                    )  # fmt: skip
                    result = matched
                if matched is not None and matched.repeat:  # rests on what the earlier did
                    recorder.decision_ids.extend(matched.decision_ids)
                    matchlog.event(matchlog.REPEAT, template_id=matched.template.id,
                                   of=matched.repeat_of)  # fmt: skip
                outcome = result.query if isinstance(result, Matched) else result
            elif rung == GRAMMAR:
                compiled = compile_question(
                    question, graph.schema, recorder.decide, ground, settings.grammar
                )
                outcome = compiled if isinstance(compiled, Declined) else compiled.query
            elif generator is None:
                continue
            elif answerable is not None and answerable < settings.registry.min_answerable:
                detail = (
                    "the schema does not seem to hold what the question asks for "
                    f"(p(answerable)={answerable:.2f}); no writer was called"
                )
                declined.append((rung, Declined(RefusalReason.OUT_OF_SCOPE, detail)))
                continue
            else:
                context = RungContext(
                    asked, graph, recorder, tuple(d for _, d in declined), settings, templates
                )
                produced = generator(context)
                if isinstance(produced, Written):
                    written = produced
                    if written.ambiguous:
                        return _ambiguous(
                            asked, written, ledger, record, settings, settings_id,
                            decisions(), recorder.cost_usd, elapsed(), recompiled_from, asked_at,
                        )  # fmt: skip
                    outcome = written.drafts[0].query or Declined(
                        RefusalReason.INVALID_QUERY, "the writer returned no query"
                    )
                else:
                    outcome = produced
            if isinstance(outcome, Declined):
                declined.append((rung, outcome))
                continue
            try:
                rows = run_query(
                    graph.handle,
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
            checked = False
            if matched is not None:
                _observe_check(matched, rows, settings.registry)
            if (
                matched is not None
                and rows.rows
                and matched.probability < (settings.registry.verify_below)
            ):
                p = verify_result(question, outcome, rows, recorder.decide, settings.registry)
                floor = settings.registry.verify_min
                matchlog.event(matchlog.CHECK, ran=True, p=p, min=floor,
                               below=settings.registry.verify_below,
                               passed=p is not None and p >= floor)  # fmt: skip
                if p is None or p < settings.registry.verify_min:
                    detail = (
                        "the closest template's result did not pass the cross-check "
                        f"(p={0.0 if p is None else p:.2f})"
                    )
                    declined.append((rung, Declined(RefusalReason.LOW_CONFIDENCE, detail)))
                    if record and not ledger.read_only:
                        TemplateStore(ledger.conn).add_evidence(
                            matched.template.id, _failed_kind(question, matched.template),
                            by="result-check",
                            note=f"{question[:200]} with {_values(outcome.params)} "
                            f"(p={0.0 if p is None else p:.2f})",
                        )  # fmt: skip
                    continue
                checked = True
            answer = Answer(
                question=asked,
                query=outcome,
                rows=rows,
                decision_ids=decisions(),
                cost_usd=recorder.cost_usd,
                latency_s=elapsed(),
                **_standing(rung, matched, written),
                served_reading=served_reading if matched is not None else None,
            )
            if not record:
                return answer
            return _record_answer(
                answer, graph, ledger, settings, settings_id, written, recompiled_from, asked_at,
                checked=checked,
            )  # fmt: skip
    except QuotaError:
        raise  # the provider is out of budget: not an answer to this question, so no refusal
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
        decision_ids=decisions(),
        cost_usd=recorder.cost_usd,
        latency_s=elapsed(),
    )
    if not record:
        return refusal
    stored = ledger.record_answer(
        refusal, recompiled_from=recompiled_from, settings_id=settings_id, asked_at=asked_at
    )
    return dataclasses.replace(refusal, answer_id=stored.id)


def _observe_check(matched: Matched, rows: Any, registry: Any) -> None:
    """Tell an open `shuttle.matchlog` recording why the result check is skipped, when it is
    (the same conditions as the check itself in `ask`)."""
    if matched.repeat:
        reason = "repeat"
    elif not rows.rows:
        reason = "no rows"
    elif matched.probability >= registry.verify_below:
        reason = "certain"
    else:
        return
    matchlog.event(matchlog.CHECK, ran=False, reason=reason, p=matched.probability,
                   below=registry.verify_below)  # fmt: skip


def _fallback(
    question: str,
    every: Sequence[TemplateRecord],
    shortlisted: Sequence[TemplateRecord],
    ledger: Ledger,
    provider: Provider,
    settings: RetrievalSettings | None,
) -> tuple[Callable[[], Sequence[TemplateRecord]] | None, float | None]:
    """The second stage of a two-stage match (`shuttle.retrieve.two_stage`), when the
    shortlist narrowed the registry: the templates an uncertain choice is asked again over
    ("all", "widen"), or the lower match floor ("check"; the result check then decides)."""
    if settings is None or len(shortlisted) >= len(every) or not two_stage(settings, provider):
        return None, None
    if settings.fallback == "check":
        return None, settings.check_min
    if settings.fallback == "all":
        return (lambda: every), None
    wider = dataclasses.replace(settings, top=settings.fallback_top)
    return (
        lambda: shortlist_templates(question, every, ledger.conn, provider, wider, writable=False)
    ), None


def _failed_kind(question: str, template: TemplateRecord) -> str:
    """Whom a failed result check on a reuse blames. The template, when the question is one it
    was written or taught for: it does not answer its own question. Otherwise the match or the
    values chosen for this wording ("reuse_failed"), which demotes nothing."""
    own = same_question(question, template.canonical_question) or any(
        e.kind == EVIDENCE_TAUGHT and same_question(e.note, question[:200])
        for e in template.evidence
    )
    return EVIDENCE_CHECK_FAILED if own else EVIDENCE_REUSE_FAILED


def _values(params: Mapping[str, Any]) -> str:
    shown = ", ".join(f"${k} = {json.dumps(v, ensure_ascii=False, default=str)}"
                      for k, v in params.items())  # fmt: skip
    return shown or "no values"


def _not_in_memory(context: RungContext) -> Declined:
    """The "generator" rung in teach mode: no writer is called. The refusal keeps the reason
    the registry gave and says the caller may write the query."""
    reason = context.declined[-1].reason if context.declined else RefusalReason.NOT_APPROVED
    return Declined(reason, NOT_IN_MEMORY)


def serve_template(
    question: str,
    template: TemplateRecord,
    params: Mapping[str, Any],
    graph: Graph,
    ledger: Ledger,
    settings: AskSettings | None = None,
    *,
    decision_ids: tuple[str, ...] = (),
    record: bool = True,
    recompiled_from: str | None = None,
) -> Answer | Refusal:
    """Serve one stored template with the given parameter values, as a plan step does when
    the plan (not the registry rung) chose the template and its values: a list parameter fed
    from an earlier step's rows cannot be re-derived from question text. The template must be
    servable (trust at or above the registry's minimum). The outcome is an ordinary recorded
    answer (path "registry", `INSTANCE_OF` the template), so `why`, `impact`, contradiction
    detection and reuse counting treat it like any other. No model is called."""
    settings = settings or AskSettings()
    asked = Question(question, graph.name)
    asked_at = timestamp()
    started = time.perf_counter()
    settings_id = ""
    if record:
        ledger.record_question(asked, graph.schema.fingerprint)
        settings_id = ledger.record_settings(settings_json(settings))

    def refuse(reason: RefusalReason, detail: str) -> Refusal:
        refusal = Refusal(asked, reason, detail, decision_ids=decision_ids,
                          latency_s=time.perf_counter() - started)  # fmt: skip
        if not record:
            return refusal
        stored = ledger.record_answer(refusal, settings_id=settings_id, asked_at=asked_at)
        return dataclasses.replace(refusal, answer_id=stored.id)

    trust = template_trust(template, graph.schema, settings.registry)
    servable = settings.registry.serve_proposed or at_least(
        trust.level, settings.registry.min_trust
    )
    if not servable:
        return refuse(
            RefusalReason.NOT_APPROVED,
            f"template {template.id} is not trusted enough to serve "
            f"(trust {trust.level}: {'; '.join(trust.reasons)})",
        )
    query = CompiledQuery(
        template.template.text, dict(params), template.template.target, QuerySource.REGISTRY,
        template.id,
    )  # fmt: skip
    try:
        rows = run_query(
            graph.handle, query, timeout_s=settings.statement_timeout_s, row_cap=settings.row_cap
        )
    except NotReadOnlyError as exc:
        return refuse(RefusalReason.NOT_READ_ONLY, str(exc))
    except QueryTimeoutError as exc:
        return refuse(RefusalReason.TIMEOUT, str(exc))
    except StoreError as exc:
        return refuse(RefusalReason.INVALID_QUERY, str(exc))
    scalars = {k: v for k, v in params.items() if not isinstance(v, list | tuple)}
    reading = reading_for(template, scalars)
    lists = [f"{k}: {len(v)} values" for k, v in params.items() if isinstance(v, list | tuple)]
    if lists:
        reading += f" ({'; '.join(lists)} taken from an earlier step)"
    answer = Answer(
        question=asked,
        query=query,
        rows=rows,
        decision_ids=tuple(dict.fromkeys(decision_ids)),
        latency_s=time.perf_counter() - started,
        path=PATH_REGISTRY,
        reused=True,
        reading=reading,
        trust=trust.level,
        trust_reasons=("the plan chose this stored template for the step", *trust.reasons),
        template_id=template.id,
    )
    if not record:
        return answer
    return _record_answer(
        answer, graph, ledger, settings, settings_id, None, recompiled_from, asked_at
    )


STORED_FOR = 'The stored query for "'  # the reading teach mode gives a taught query


def reading_for(template: TemplateRecord, params: Mapping[str, Any]) -> str:
    """A template's reading for the values it was used with now: each value it was written
    with is replaced in the sentence where it occurs; a changed value that does not occur is
    listed after it, so the reading never names the first question's values as this one's."""
    text = template.reading or template.template.description
    if text.startswith(STORED_FOR):  # quotes a question: never rewrite what was asked
        changed = [
            f"${spec.name} = {_shown(params[spec.name])}"
            for spec in template.parameters
            if spec.name in params and params[spec.name] != spec.example
        ]
        return text + (f", run with {', '.join(changed)}" if changed else "")
    unplaced = []
    for spec in template.parameters:
        if spec.name not in params or params[spec.name] == spec.example:
            continue
        old, new = _shown(spec.example), _shown(params[spec.name])
        pattern = rf"(?<!\w){re.escape(old)}(?!\w)"
        if old and re.search(pattern, text, flags=re.I):
            text = re.sub(pattern, lambda _m, v=new: v, text, flags=re.I)
        else:
            unplaced.append(f"{(spec.property or spec.name).replace('_', ' ')}: {new}")
    if unplaced:
        text += f" (the template's reading; values used now: {'; '.join(unplaced)})"
    return text


def _shown(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "" if value is None else str(value).lower()
    if isinstance(value, list | tuple):
        return ", ".join(_shown(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _standing(rung: str, matched: Matched | None, written: Written | None) -> dict[str, Any]:
    """Path, reuse, reading and trust of an answer, from the rung that produced it."""
    if matched is not None:
        template = matched.template
        reasons = matched.trust.reasons
        if matched.repeat:
            reasons = ("a question this template answered before: no model call", *reasons)
        return {
            "path": PATH_REGISTRY,
            "reused": True,
            "reading": reading_for(template, matched.query.params),
            "trust": matched.trust.level,
            "trust_reasons": reasons,
            "template_id": template.id,
        }
    if rung == GRAMMAR:
        reasons = ("compiled by the slot grammar; nothing has confirmed it",)
        return {"path": PATH_GRAMMAR, "trust": LOW, "trust_reasons": reasons}
    if written is not None:
        return {
            "path": PATH_WRITER,
            "reading": written.drafts[0].reading,
            "trust": written.trust,
            "trust_reasons": written.reasons,
        }
    reasons = ("written once; nothing has confirmed it",)
    return {"path": PATH_WRITER, "trust": LOW, "trust_reasons": reasons}


def _record_answer(
    answer: Answer,
    graph: Graph,
    ledger: Ledger,
    settings: AskSettings,
    settings_id: str,
    written: Written | None,
    recompiled_from: str | None,
    asked_at: str = "",
    *,
    checked: bool = False,
) -> Answer:
    """Write an answer to the ledger and update the evidence it bears on: a registry answer
    that differs from the last one for the same template and parameters is a contradiction
    (the template is demoted and this answer is low trust); a registry answer whose result
    passed the result check (`checked`) is a checked reuse; a writer's answer becomes a
    template, with agreement evidence when two writers agreed."""
    store = TemplateStore(ledger.conn)
    query = answer.query
    digest = "" if answer.rows.truncated else rows_digest(answer.rows)
    earlier: tuple[tuple[str, str], ...] = ()
    if query.template_id and digest:
        earlier = ledger.same_query_answers(query.template_id, query.id)
    contradicts = bool(earlier) and earlier[-1][1] != digest
    if contradicts:
        reason = f"an earlier answer ({earlier[-1][0]}) to the same query returned something else"
        answer = dataclasses.replace(answer, trust=LOW, trust_reasons=(reason,))
    query_record = ledger.record_query(answer.question, query, answer.decision_ids)
    stored = ledger.record_answer(
        answer,
        query_id=query_record.id,
        recompiled_from=recompiled_from,
        settings_id=settings_id,
        rows_digest=digest,
        asked_at=asked_at,
    )
    answer = dataclasses.replace(answer, answer_id=stored.id)
    if contradicts and query.template_id:
        store.add_evidence(
            query.template_id,
            EVIDENCE_CONTRADICTION,
            by="pipeline",
            note=f"answers {earlier[-1][0]} and {stored.id} differ for the same parameters",
            answer_ids=(earlier[-1][0], stored.id),
        )
    if checked and not contradicts and query.template_id:
        store.add_evidence(
            query.template_id, EVIDENCE_CHECKED, by="result-check", answer_ids=(stored.id,)
        )
    if written is not None:
        template_id = _register(
            store, ledger, graph, stored.id, written.drafts[0], written.approver, settings
        )
        answer = dataclasses.replace(answer, template_id=template_id)
        if template_id and written.approver:  # agreement is evidence about the fields used
            learn_from_use(ledger, graph, store, template_id, answer.question.text,
                           by=written.approver, kind=EVIDENCE_USAGE)  # fmt: skip
    return answer


UNNAMED = ("", "caller", "anonymous")  # ids that name nobody
CONSOLIDATE_EVERY = 100  # recorded uses after which prompts show the usage (see below)


def learn_from_use(
    ledger: Ledger, graph: Graph, store: TemplateStore, template_id: str, question: str, *,
    by: str, kind: str, step: float | None = None,
) -> int:  # fmt: skip
    """Record on the meanings of the schema elements a template uses that an approved query
    used them (and in which role). Nothing happens on a graph without recorded meanings."""
    if not (graph.schema.notes_drafted or _has_value_notes(graph.schema)):
        return 0
    record = store.get(template_id)
    uses = uses_of(record.template.uses, record.parameters, graph.schema)
    extra = {} if step is None else {"step": step}
    meanings = MeaningStore(ledger.conn)
    recorded = meanings.record_uses(
        graph.name, uses, template_id=template_id, question=question, by=by, kind=kind, **extra
    )
    # Usage reaches the prompts in steps, not one use at a time: the schema text is the cached
    # part of every writer prompt, and each change to it is paid for once.
    if recorded and meanings.pending(graph.name) >= CONSOLIDATE_EVERY:
        meanings.consolidate(graph.name)
    return recorded


def _has_value_notes(schema: Any) -> bool:
    owners = (*schema.nodes, *schema.relationships)
    return schema.described and any(p.value_notes for o in owners for p in o.properties)


def _register(
    store: TemplateStore,
    ledger: Ledger,
    graph: Graph,
    answer_id: str,
    draft: Draft,
    approver: str,
    settings: AskSettings,
) -> str:
    """Register a writer's answer as a template (literals become parameters). Without an
    approver it has no evidence and stays unserved at the default trust level. Returns the
    template id, or "" when the query cannot be read as a template."""
    try:
        record = register_from_answer(
            ledger, store, graph.handle, graph.schema, answer_id,
            proposed_by=f"writer:{draft.model}", approved_by=approver, literals=True,
            reading=draft.reading, timeout_s=settings.statement_timeout_s,
        )  # fmt: skip
        if approver and not any(e.by == approver for e in standing(record.evidence)):
            # it existed already, and this approver has nothing standing behind it (never
            # approved it, or a contradiction or correction came since)
            store.approve(record.id, by=approver, note=f"answer {answer_id}")
    except RegistryError:
        return ""
    return record.id


def _candidates(written: Written, preview_rows: int) -> tuple[Candidate, ...]:
    out = []
    for draft in written.drafts:
        if draft.query is None or draft.rows is None:
            continue
        out.append(
            Candidate(
                choice=str(len(out) + 1),
                reading=draft.reading,
                query=draft.query,
                columns=draft.rows.columns,
                preview=draft.rows.rows[:preview_rows],
                row_count=len(draft.rows.rows),
                model=draft.model,
            )
        )
    return tuple(out)


def _ambiguous(
    asked: Question,
    written: Written,
    ledger: Ledger,
    record: bool,
    settings: AskSettings,
    settings_id: str,
    decision_ids: tuple[str, ...],
    cost_usd: float,
    latency_s: float,
    recompiled_from: str | None,
    asked_at: str = "",
) -> Ambiguous:
    preview = settings.writer.preview_rows if settings.writer else 5
    outcome = Ambiguous(
        question=asked,
        candidates=_candidates(written, preview),
        detail="two independently written queries read the question differently and returned "
        "different results; choose one with resolve(answer_id, choice), or 'none'",
        decision_ids=decision_ids,
        cost_usd=cost_usd,
        latency_s=latency_s,
    )
    if not record:
        return outcome
    query_ids = tuple(
        ledger.record_query(asked, candidate.query, decision_ids).id
        for candidate in outcome.candidates
    )
    stored = ledger.record_answer(
        outcome,
        recompiled_from=recompiled_from,
        settings_id=settings_id,
        candidate_query_ids=query_ids,
        asked_at=asked_at,
    )
    return dataclasses.replace(outcome, answer_id=stored.id)


# --------------------------------------------------------------------------- resolve

NONE_OF_THESE = "none"


def resolve(
    answer_id: str,
    choice: str,
    graph: Graph,
    ledger: Ledger,
    settings: AskSettings | None = None,
    *,
    by: str = "caller",
    note: str = "",
    stand_in: bool = False,
) -> Answer | Refusal:
    """Record the caller's choice between the readings of an ambiguous question and serve it.

    `choice` is a candidate's number ("1", "2", ...) or "none". The choice is a Decision in
    the ledger (method "caller", `by` = the caller's id). The chosen query runs again, its
    answer replaces the ambiguous outcome, and its template is registered with the approver
    "caller:<by>" (high trust; "caller:anonymous" when `by` is empty, and labelled as such).
    "none" records a refusal. Limits come from the settings the question was asked
    with unless `settings` is given.

    `stand_in=True` marks a choice made by an evaluation's stand-in for the caller (for
    example "always the primary writer's reading"), not by a caller: it is recorded under
    `by` (default "stand-in"), the answer is low trust and the template is registered with no
    approval, so it is not served to later questions.
    """
    if stand_in and by == "caller":
        by = "stand-in"
    by = by or "anonymous"
    old = ledger.get_answer(answer_id)
    if old.status is not AnswerStatus.AMBIGUOUS:
        raise ShuttleError(f"answer {answer_id} is not ambiguous: there is nothing to resolve")
    if old.recompiled_by is not None:
        raise ShuttleError(f"answer {answer_id} was already resolved (see {old.recompiled_by})")
    asked = Question(old.question_text, graph.name)
    if asked.id != old.question_id:
        raise ShuttleError(f"answer {answer_id} was asked of another graph than {graph.name!r}")
    if settings is None:
        settings = (
            settings_from_json(ledger.get_settings(old.settings_id))
            if old.settings_id
            else AskSettings()
        )
    offered = ledger.candidates(answer_id)
    options = (*(c["choice"] for c in offered), NONE_OF_THESE)
    started = time.perf_counter()
    try:
        decision = ledger.record_caller_choice(
            old.question_id, "resolve", _digest("resolve", answer_id), options, str(choice),
            by=by, note=note,
        )  # fmt: skip
    except LedgerError as exc:
        raise ShuttleError(str(exc)) from None
    decision_ids = (*old.decision_ids, decision.id)

    def refuse(reason: RefusalReason, detail: str) -> Refusal:
        refusal = Refusal(asked, reason, detail, decision_ids=decision_ids,
                          latency_s=time.perf_counter() - started)  # fmt: skip
        stored = ledger.record_answer(
            refusal, recompiled_from=answer_id, settings_id=old.settings_id
        )
        return dataclasses.replace(refusal, answer_id=stored.id)

    if decision.choice == NONE_OF_THESE:
        return refuse(RefusalReason.NOT_APPROVED, "the caller chose none of the offered readings")
    chosen = next(c for c in offered if c["choice"] == decision.choice)
    recorded = ledger.get_query(chosen["query_id"])
    query = CompiledQuery(recorded.text, recorded.params, recorded.target, QuerySource.GENERATED)
    try:
        rows = run_query(
            graph.handle, query, timeout_s=settings.statement_timeout_s, row_cap=settings.row_cap
        )
    except StoreError as exc:
        return refuse(RefusalReason.INVALID_QUERY, str(exc))
    answer = Answer(
        question=asked,
        query=query,
        rows=rows,
        decision_ids=decision_ids,
        latency_s=time.perf_counter() - started,
        path=PATH_WRITER,
        reading=chosen["reading"],
        trust=LOW if stand_in else HIGH,
        trust_reasons=(
            f"an evaluation stand-in for the caller picked this reading ({by}); no caller did"
            if stand_in
            else f"the caller chose this reading ({_who(by)})",
        ),
    )
    stored = ledger.record_answer(
        answer,
        query_id=recorded.id,
        recompiled_from=answer_id,
        settings_id=old.settings_id,
        rows_digest="" if rows.truncated else rows_digest(rows),
    )
    draft = Draft(chosen["model"], chosen["reading"], query, rows)
    approver = "" if stand_in else caller_approver(by)
    templates = TemplateStore(ledger.conn)
    template_id = _register(templates, ledger, graph, stored.id, draft, approver, settings)
    if template_id and approver:  # the caller's choice is evidence about the fields it used
        # ... and, from a named caller, a definition: the reading they chose for the
        # question, over the elements the query uses, so "who decided this means that" is a
        # path in the graph. A definition needs an owner: an unnamed choice approves the
        # template and no more.
        if by not in UNNAMED:
            MeaningStore(ledger.conn).define(
                graph.name, asked.text, chosen["reading"] or draft.query.text, by=by,
                kind=READING, reads=templates.get(template_id).template.uses, note=note,
                template_id=template_id,
            )  # fmt: skip
        graph = with_ledger_notes(graph, ledger)
        learn_from_use(ledger, graph, templates, template_id, asked.text, by=by,
                       kind=EVIDENCE_CHOSEN, step=CHOSEN_STEP)  # fmt: skip
        _learn_not_chosen(ledger, graph, templates, template_id, offered, decision.choice,
                          asked.text, by)  # fmt: skip
    return dataclasses.replace(answer, answer_id=stored.id, template_id=template_id)


def _who(by: str) -> str:
    return by if by and by != "anonymous" else "anonymous: the caller gave no id"


def _learn_not_chosen(
    ledger: Ledger, graph: Graph, templates: TemplateStore, chosen_template: str,
    offered: Sequence[Mapping[str, Any]], choice: str, question: str, by: str,
) -> None:  # fmt: skip
    """Properties only the passed-over readings used get a note (and a small step down) on
    their meanings: the caller did not read the question as being about them."""
    if not (graph.schema.notes_drafted or _has_value_notes(graph.schema)):
        return
    kept = set(templates.get(chosen_template).template.uses)
    passed: set[str] = set()
    for candidate in offered:
        if candidate["choice"] == choice:
            continue
        recorded = ledger.get_query(candidate["query_id"])
        parsed = parse(recorded.text, dict(recorded.params), graph.schema)
        passed.update(name for name in parsed.properties if name not in kept)
    if passed:
        MeaningStore(ledger.conn).record_uses(
            graph.name,
            [Use(name, "in a reading the caller passed over") for name in sorted(passed)],
            template_id="", question=question, by=by, kind=EVIDENCE_NOT_CHOSEN,
            step=NOT_CHOSEN_STEP,
        )  # fmt: skip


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
    # templates demoted by it, the answers served from them and the plans that used those
    # answers (`provenance.dependants`): the dependants of the corrected decision
    dependants: Mapping[str, Any] = field(default_factory=dict)


def affected_by(ledger: Ledger, decision_id: str) -> tuple[AnswerRecord, ...]:
    """Answers that rest on a decision (or its corrections) and have not been recompiled."""
    return tuple(a for a in ledger.affected_answers(decision_id) if a.stale)


def correct(
    ledger: Ledger, decision_id: str, new_choice: str | None, *, by: str, note: str = ""
) -> Correction:
    """Record a correction of one decision. Nothing is deleted; call `recompile` next.

    A template registered from the corrected decision (for example from a writer's output)
    gets "correction" evidence, which demotes it until something confirms it again.
    """
    decision = ledger.record_correction(decision_id, new_choice, by=by, note=note)
    store = TemplateStore(ledger.conn)
    corrected = tuple(i for i in (decision_id, decision.supersedes) if i)
    # only templates registered from the decision are demoted: a corrected value or match on
    # one served answer says nothing against the template itself (the demo recording corrects
    # exactly such a decision and keeps serving the template)
    for template_id in store.resting_on(corrected):
        store.add_evidence(
            template_id,
            EVIDENCE_CORRECTION,
            by=by,
            note=f"decision {decision.supersedes} was corrected ({decision.id})",
        )
    return Correction(
        decision, affected_by(ledger, decision.id), provenance.dependants(ledger.conn, decision.id)
    )


@dataclass(frozen=True)
class Recompiled:
    old: AnswerRecord
    new: Answer | Refusal | Ambiguous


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
    order: tuple[str, ...] | None = None,
) -> ReplayReport:
    """Re-run every recorded question of this graph from the ledger alone and compare.

    The only provider is a ReplayProvider, so no model can be called; a judgment the ledger
    does not hold shows up as a divergence. Nothing is written. Each question is asked with
    the settings stored with its answer (rung order, thresholds, writer models) and sees the
    registry as it was then; writer calls, their checks and the agreement comparison all run
    again. An answer that came from `resolve` replays the ambiguous outcome and then applies
    the recorded choice. Path and trust are compared too, for answers that recorded them.
    Pass `order` to change only the rung order of the stored settings, or `settings` to
    replace them (to see what another configuration would have done).
    """
    provider = ReplayProvider(ledger.iter_decisions())
    items = []
    for old in ledger.iter_answers():
        if not old.stale or Question(old.question_text, graph.name).id != old.question_id:
            continue
        if old.path == PATH_AGENT:  # the calling agent's own query: nothing to re-derive
            continue
        origin = old
        resolved_from = ledger.get_answer(old.recompiled_from) if old.recompiled_from else None
        if resolved_from is not None and resolved_from.status is AnswerStatus.AMBIGUOUS:
            origin = resolved_from
        used = settings
        if used is None:
            used = (
                settings_from_json(ledger.get_settings(origin.settings_id))
                if origin.settings_id
                else AskSettings()
            )
            if order is not None:
                used = dataclasses.replace(used, order=order)
        recorded = _recorded_summary(ledger, old)
        new = ask(
            old.question_text,
            graph,
            ledger,
            provider,
            used,
            generator=generator,
            record=False,
            as_of=origin.asked_at or origin.at,
            # a recompiled answer re-derived its decisions: no exact-repeat shortcut, as then
            recompiled_from=old.recompiled_from if origin is old else None,
        )
        if origin is not old and isinstance(new, Ambiguous):
            new = _apply_choice(new, _recorded_choice(ledger, old), graph, used)
        replayed = _outcome_summary(new, with_trust=bool(old.trust) and not old.recompiled_from)
        items.append(
            ReplayItem(old.id, old.question_text, recorded == replayed, recorded, replayed)
        )
    return ReplayReport(tuple(items), model_calls=0)


def _recorded_choice(ledger: Ledger, record: AnswerRecord) -> str:
    for decision_id in record.decision_ids:
        decision = ledger.get_decision(decision_id)
        if decision.slot == "resolve" and decision.method is Method.CALLER:
            return decision.choice or NONE_OF_THESE
    return NONE_OF_THESE


def _apply_choice(
    outcome: Ambiguous, choice: str, graph: Graph, settings: AskSettings
) -> Answer | Refusal:
    """What `resolve` would serve for a choice, without recording anything."""
    chosen = next((c for c in outcome.candidates if c.choice == choice), None)
    if chosen is None:
        return Refusal(outcome.question, RefusalReason.NOT_APPROVED)
    try:
        rows = run_query(
            graph.handle, chosen.query, timeout_s=settings.statement_timeout_s,
            row_cap=settings.row_cap,
        )  # fmt: skip
    except StoreError:
        return Refusal(outcome.question, RefusalReason.INVALID_QUERY)
    return Answer(outcome.question, chosen.query, rows)


def _recorded_summary(ledger: Ledger, record: AnswerRecord) -> str:
    if record.status is AnswerStatus.AMBIGUOUS:
        texts = [ledger.get_query(c["query_id"]).text for c in ledger.candidates(record.id)]
        return "ambiguous: " + " | ".join(texts)
    if record.status is AnswerStatus.REFUSED or record.query_id is None:
        return f"refused: {record.refusal_reason}"
    query = ledger.get_query(record.query_id)
    summary = _answer_summary(query.text, query.params, record.row_count, record.columns)
    if record.trust and not record.recompiled_from:
        summary += f" ({record.path}, trust {record.trust})"
    return summary


def _outcome_summary(outcome: Answer | Refusal | Ambiguous, with_trust: bool = False) -> str:
    if isinstance(outcome, Ambiguous):
        return "ambiguous: " + " | ".join(c.query.text for c in outcome.candidates)
    if isinstance(outcome, Refusal):
        return f"refused: {outcome.reason}"
    summary = _answer_summary(
        outcome.query.text, outcome.query.params, len(outcome.rows.rows), outcome.rows.columns
    )
    if with_trust:
        summary += f" ({outcome.path}, trust {outcome.trust})"
    return summary


def _answer_summary(
    text: str, params: Mapping[str, Any], rows: int, columns: tuple[str, ...]
) -> str:
    ordered = ", ".join(f"{k}={params[k]!r}" for k in sorted(params))
    return f"{rows} rows ({', '.join(columns)}) from {text} [{ordered}]"
