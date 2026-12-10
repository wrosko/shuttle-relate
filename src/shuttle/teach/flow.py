"""Teach mode: the calling agent writes the query on a miss, and what it works out is kept.

    ask       registry first, as always; on a miss no writer is called: the caller gets a
              `Miss` with a brief (schema slice, join routes, stored names, example queries)
    run       run a read-only query the caller wrote (classified read-only, statement timeout,
              row cap) and, when it says which question the query answers, record question ->
              query -> result profile -> schema elements used, attributed to the caller
    remember  turn a recorded run into a stored template (literals become parameters, linked
              to its fields). The author keeping its own query confirms nothing ("taught"
              evidence, trust low, not served); one independent result check by the decision
              model makes it "verified" (trust medium, served). Later checked reuse, failed
              checks, contradictions and corrections move its trust like any other template.

The two-writer path stays available (`AskSettings.miss = "writers"`, or `deep` on the MCP
tool); it is no longer what a miss costs by default when teach mode is on.
"""

from __future__ import annotations

import contextlib
import dataclasses
import time
from collections.abc import Mapping
from typing import Any

from shuttle.compare import rows_digest
from shuttle.contracts import (
    APPROVED,
    EVIDENCE_CHECK_FAILED,
    EVIDENCE_TAUGHT,
    EVIDENCE_VERIFIED,
    LOW,
    NEGATIVE_EVIDENCE,
    PATH_AGENT,
    POSITIVE_EVIDENCE,
    Answer,
    AnswerStatus,
    CompiledQuery,
    QuerySource,
    Question,
    Refusal,
    RefusalReason,
)
from shuttle.errors import (
    NotReadOnlyError,
    ProviderError,
    QueryTimeoutError,
    QuotaError,
    RegistryError,
    ShuttleError,
    StoreError,
)
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP
from shuttle.pipeline import (
    MISS_TEACH,
    NOT_IN_MEMORY,
    STORED_FOR,
    AskSettings,
    Graph,
    Recorder,
    with_ledger_notes,
)
from shuttle.pipeline import ask as pipeline_ask
from shuttle.providers.base import Provider
from shuttle.registry import register_from_answer, template_trust, verify_result
from shuttle.registry.parse import parse
from shuttle.retrieve import RetrievalSettings
from shuttle.targets import check_read_only, run_query
from shuttle.teach.brief import build_brief
from shuttle.teach.model import Miss, Remembered, RunError, TeachSettings
from shuttle.trust import at_least

ANONYMOUS = "anonymous"
CHECK_BY = "result-check"


def ask_settings(settings: AskSettings, teach: TeachSettings) -> AskSettings:
    """The pipeline settings teach mode asks with: no writer on a miss, and the registry
    narrowed by the search over every wording once it holds more than a few queries."""
    retrieval_settings = dataclasses.replace(
        settings.retrieval or RetrievalSettings(),
        above=teach.shortlist_above,
        top=teach.shortlist_top,
        phrasings=True,
        registry_order=False,  # as teach mode was measured: fused-score order
        fallback="",  # one stage: teach mode's own floor and result check (`TeachSettings`)
    )
    registry = dataclasses.replace(
        settings.registry,
        min_match_probability=min(settings.registry.min_match_probability, teach.match_min),
    )
    return dataclasses.replace(
        settings, miss=MISS_TEACH, retrieval=retrieval_settings, registry=registry
    )


def prepare(graph: Graph, ledger: Ledger, provider: Provider) -> None:
    """Keep the memory graph's derived data current: the schema map, the search indexes and
    the servable label. Idempotent; a read-only memory store is left alone. A problem here
    never stops a question: search then finds less and the brief falls back to the whole
    schema."""
    if ledger.read_only:
        return
    conn = ledger.conn
    try:
        TemplateStore(conn)  # its indexes
        memory.map_schema(conn, graph.schema)
        retrieval.ensure_indexes(conn)
        memory.ensure_indexes(conn)
        model = provider.embedding_model
        retrieval.index_templates(conn, provider.embed, model)
        memory.index_phrasings(conn, provider.embed, model)
        retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    except (RegistryError, ProviderError, AttributeError):
        return


def ask(
    question: str,
    graph: Graph,
    ledger: Ledger,
    provider: Provider,
    settings: AskSettings | None = None,
    teach: TeachSettings | None = None,
    *,
    asker: str = "",
) -> Answer | Refusal | Miss:
    """Answer from memory, refuse (the graph cannot answer), or hand the question back with a
    brief. No writer model is called. `asker`: who asks, for their reading of a wording
    (`shuttle.readings`)."""
    settings = settings or AskSettings()
    teach = teach or TeachSettings()
    started = time.perf_counter()
    graph = with_ledger_notes(graph, ledger)  # stored field meanings belong in the brief
    prepare(graph, ledger, provider)
    outcome = pipeline_ask(
        question, graph, ledger, provider, ask_settings(settings, teach), asker=asker
    )
    if isinstance(outcome, Answer):
        if outcome.reused and outcome.template_id and outcome.trust != LOW:
            _link(ledger, outcome.question, outcome.template_id)
        return outcome
    if not isinstance(outcome, Refusal):
        return outcome
    handed_back = outcome.detail.endswith(NOT_IN_MEMORY)
    if not handed_back and outcome.reason is not RefusalReason.PROVIDER_ERROR:
        return outcome  # the answerability check said the graph does not hold this
    brief = build_brief(question, graph, ledger, provider, teach)
    return Miss(
        question=outcome.question,
        brief=brief,
        detail=outcome.detail,
        decision_ids=outcome.decision_ids,
        cost_usd=outcome.cost_usd,
        latency_s=time.perf_counter() - started,
        answer_id=outcome.answer_id,
    )


def run(
    query: str,
    params: Mapping[str, Any] | None,
    question: str,
    graph: Graph,
    ledger: Ledger,
    settings: AskSettings | None = None,
    *,
    caller: str = "",
) -> Answer | RunError:
    """Run a query the calling agent wrote. The query is untrusted input: it is classified
    and refused unless read-only, runs under the statement timeout and the row cap, and its
    values travel as parameters. With a `question` the run is recorded as an answer to it (path
    "agent", trust low) and attributed to `caller`; without one nothing is written."""
    settings = settings or AskSettings()
    if not isinstance(query, str) or not query.strip():
        return RunError(str(RefusalReason.INVALID_QUERY), "query must be a non-empty string")
    if params is not None and not isinstance(params, Mapping):
        return RunError(str(RefusalReason.INVALID_QUERY), "params must be an object")
    compiled = CompiledQuery(
        query.strip(), dict(params or {}), graph.schema.target, QuerySource.AGENT
    )
    started = time.perf_counter()
    try:
        rows = run_query(
            graph.handle, compiled, timeout_s=settings.statement_timeout_s,
            row_cap=settings.row_cap,
        )  # fmt: skip
    except NotReadOnlyError as exc:  # raised for a query that does not parse, too
        parsed = check_read_only(graph.handle, compiled.text, compiled.params).query_type
        reason = RefusalReason.NOT_READ_ONLY if parsed else RefusalReason.INVALID_QUERY
        return RunError(str(reason), str(exc))
    except QueryTimeoutError as exc:
        return RunError(str(RefusalReason.TIMEOUT), str(exc))
    except StoreError as exc:
        return RunError(str(RefusalReason.INVALID_QUERY), str(exc))
    who = caller or ANONYMOUS
    asked = Question(" ".join(question.split()), graph.name)
    answer = Answer(
        question=asked,
        query=compiled,
        rows=rows,
        latency_s=time.perf_counter() - started,
        path=PATH_AGENT,
        trust=LOW,
        trust_reasons=(f"written by the calling agent ({who}); nothing has confirmed it",),
    )
    if not asked.text or ledger.read_only:
        return answer
    ledger.record_question(asked, graph.schema.fingerprint)
    recorded = ledger.record_query(asked, compiled)
    stored = ledger.record_answer(
        answer, query_id=recorded.id, rows_digest="" if rows.truncated else rows_digest(rows)
    )
    with contextlib.suppress(RegistryError):  # attribution is derived data
        memory.link_run(ledger.conn, graph.name, stored.id, recorded.id, who,
                        _elements(compiled, graph))  # fmt: skip
    return dataclasses.replace(answer, answer_id=stored.id)


def remember(
    answer_id: str,
    graph: Graph,
    ledger: Ledger,
    provider: Provider,
    settings: AskSettings | None = None,
    teach: TeachSettings | None = None,
    *,
    caller: str = "",
) -> Remembered:
    """Keep the query of a recorded run as a stored template and check it once.

    The template is registered as `register_from_answer` registers any answer (schema
    elements must exist, read-only, runs with its values; literals become parameters; a value
    the question does not state stays a constant). The agent keeping its own query is recorded
    as "taught" evidence, which confirms nothing: the template is not served. Then one result
    check by the decision model (question, query, parameters, first rows) decides: at or above
    `verify_min` the template gets "verified" evidence (trust medium, served from now on);
    below it, or with no rows to judge, it stays unserved and is offered to later callers only
    as an unverified example."""
    settings = settings or AskSettings()
    teach = teach or TeachSettings()
    record = ledger.get_answer(answer_id)
    if record.status is not AnswerStatus.ANSWERED or record.query_id is None:
        raise ShuttleError(f"answer {answer_id} has no query to remember")
    asked = Question(record.question_text, graph.name)
    if asked.id != record.question_id:
        raise ShuttleError(f"answer {answer_id} was asked of another graph than {graph.name!r}")
    query = ledger.get_query(record.query_id)
    store = TemplateStore(ledger.conn)
    if query.template_id:
        existing = store.get(query.template_id)
        return Remembered(
            answer_id, True, existing.status == APPROVED, existing.id, existing.trust,
            existing.trust_reasons, detail="this answer already came from a stored query",
        )  # fmt: skip
    who = caller or memory.answer_agent(ledger.conn, answer_id) or ANONYMOUS
    try:
        template = register_from_answer(
            ledger, store, graph.handle, graph.schema, answer_id,
            proposed_by=f"agent:{who}", literals=True, timeout_s=settings.statement_timeout_s,
            reading=f'{STORED_FOR}{record.question_text}"',
        )  # fmt: skip
    except RegistryError as exc:
        return Remembered(answer_id, False, detail=f"not stored: {exc}")
    note = record.question_text[:200]
    taught_by = f"agent:{who}"
    if not any(
        e.kind == EVIDENCE_TAUGHT and e.by == taught_by and e.note == note
        for e in template.evidence
    ):
        template = store.add_evidence(
            template.id, EVIDENCE_TAUGHT, by=taught_by, note=note, answer_ids=(answer_id,)
        )
    _link(ledger, asked, template.id)

    def done(detail: str, p: float | None = None, cost: float = 0.0) -> Remembered:
        current = store.get(template.id)
        trust = template_trust(current, graph.schema, settings.registry)
        served = settings.registry.serve_proposed or at_least(
            trust.level, settings.registry.min_trust
        )
        if served:
            _refresh(ledger)
        elif p is not None and p >= teach.verify_min:  # say why a passed check is not enough
            detail = (
                f"the result check passed (p={p:.2f}), but it is still not served: "
                + "; ".join(trust.reasons)
            )
        return Remembered(
            answer_id, True, served, template.id, trust.level, trust.reasons, p, detail, cost
        )

    trust = template_trust(template, graph.schema, settings.registry)
    if at_least(trust.level, settings.registry.min_trust):
        return done("this query was already stored and confirmed; your wording now leads to it")
    if not teach.verify:
        return done("stored unverified: not served until a result check confirms it")
    compiled = CompiledQuery(query.text, dict(query.params), query.target, QuerySource.AGENT)
    try:
        rows = run_query(
            graph.handle, compiled, timeout_s=settings.statement_timeout_s,
            row_cap=settings.row_cap,
        )  # fmt: skip
    except StoreError as exc:
        return done(f"stored unverified: the query no longer runs ({exc})")
    if not rows.rows:
        return done(
            "stored unverified: the query returned no rows, so there is no result to check; "
            "it is not served, only shown to later callers as an unverified example"
        )
    recorder = Recorder(ledger, provider, asked)
    try:
        p = verify_result(record.question_text, compiled, rows, recorder.decide, settings.registry)
    except QuotaError:
        raise  # out of budget is not a verdict on this query
    except ProviderError as exc:
        return done(f"stored unverified: the result check could not run ({exc})")
    shown = 0.0 if p is None else p
    if p is not None and p >= teach.verify_min:
        store.add_evidence(
            template.id, EVIDENCE_VERIFIED, by=f"{CHECK_BY} of a query taught by {taught_by}",
            note=f"p={shown:.2f} that the result answers: {note}", answer_ids=(answer_id,),
        )  # fmt: skip
        return done("stored and verified: served to later questions", p, recorder.cost_usd)
    store.add_evidence(
        template.id, EVIDENCE_CHECK_FAILED, by=CHECK_BY,
        note=f"p={shown:.2f} that the result answers: {note}", answer_ids=(answer_id,),
    )  # fmt: skip
    return done(
        f"stored unverified: the result check did not confirm it (p={shown:.2f}); it is not "
        "served, only shown to later callers as an unverified example",
        p, recorder.cost_usd,
    )  # fmt: skip


def related(
    ledger: Ledger, template_id: str, teach: TeachSettings | None = None
) -> tuple[dict[str, Any], ...]:
    """Stored queries next to this one in the memory graph (they share schema elements): what
    agents who asked this also asked. Empty when there are none or the walk fails."""
    limit = (teach or TeachSettings()).related
    if not template_id or limit <= 0:
        return ()
    try:
        return memory.related(ledger.conn, template_id, limit=limit)
    except RegistryError:
        return ()


def _link(ledger: Ledger, asked: Question, template_id: str) -> None:
    if ledger.read_only:
        return
    with contextlib.suppress(RegistryError):
        memory.link_phrasing(ledger.conn, asked.id, template_id)


def _refresh(ledger: Ledger) -> None:
    with contextlib.suppress(RegistryError):
        retrieval.refresh_servable(ledger.conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)


def _elements(query: CompiledQuery, graph: Graph) -> tuple[tuple[str, str], ...]:
    """(kind, name) of the schema elements a query names, as far as the pattern reader sees."""
    try:
        parsed = parse(query.text, dict(query.params), graph.schema)
    except (RegistryError, ValueError, KeyError):
        return ()
    return (
        *((LABEL, name) for name in parsed.labels),
        *((RELATIONSHIP, name) for name in parsed.relationship_types),
        *((PROPERTY, name) for name in parsed.properties),
    )
