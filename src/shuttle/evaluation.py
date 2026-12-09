"""Measure the pipeline on a questions file. Results are compared, never query text.

A questions file is JSON lines with `question`, gold `cypher`, optional `params`, optional
`answerable` (default true), optional `id` and `shape_id` (questions that are paraphrases of one
query shape share it). Scoring per question:

    answered + rows equal the gold rows        -> correct
    answered + rows differ, or unanswerable    -> silently wrong (reported by trust level too:
                                                  a low-trust answer is flagged, not silent)
    ambiguous (the writers disagreed)          -> its own outcome; each candidate is scored
                                                  against the gold rows, and a stand-in for the
                                                  calling agent may resolve it (`resolve_policy`)
    refused                                    -> refusal (correct if the question is unanswerable)

Rows are compared as values only (column names and column order are ignored); row order
matters only when the gold query has an ORDER BY. `lenient` additionally accepts a result that
equals the gold rows after dropping columns from either side, as sets.
"""

from __future__ import annotations

import json
import random
import re
import statistics
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shuttle.compare import lenient_rows, overlap_rows, same_rows
from shuttle.contracts import (
    Ambiguous,
    Answer,
    CompiledQuery,
    DecisionQuestion,
    DecisionResult,
    Declined,
    GenerationResult,
    Prompt,
    QueryRows,
    QuerySource,
    Refusal,
    RefusalReason,
)
from shuttle.errors import QuotaError, ShuttleError, StoreError
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import TemplateStore
from shuttle.graph.store import run_query
from shuttle.pipeline import AskSettings, Generator, Graph, RungContext, ask, resolve
from shuttle.providers.base import Provider
from shuttle.registry import register_template
from shuttle.registry.parse import normalise


@dataclass(frozen=True)
class Item:
    id: str
    question: str
    cypher: str
    params: Mapping[str, Any]
    answerable: bool
    shape: str


def load_items(path: str | Path) -> list[Item]:
    """Read a questions file. Records whose gold is marked as failed (`status` other than
    "ok") are skipped."""
    items = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        raw = json.loads(line)
        if raw.get("status", "ok") != "ok":
            continue
        item_id = str(raw.get("id", number))
        items.append(
            Item(
                id=item_id,
                question=raw["question"],
                cypher=normalise(raw.get("cypher") or ""),
                params=raw.get("params") or {},
                answerable=bool(raw.get("answerable", True)),
                shape=str(raw.get("shape_id", item_id)),
            )
        )
    return items


@dataclass(frozen=True)
class Plan:
    """Which questions are evaluated and which gold queries seed the registry."""

    evaluate: tuple[Item, ...]
    register: tuple[Item, ...]
    held_out_shapes: frozenset[str]


def plan(
    items: Sequence[Item],
    *,
    split: str = "all",
    dev_fraction: float = 0.35,
    holdout_fraction: float = 0.2,
    register: str = "per-shape",
    sample: int = 0,
    seed: int = 7,
) -> Plan:
    """Split by shape, choose what to register, choose what to evaluate. Deterministic.

    `split`: "dev", "test" or "all"; shapes (not questions) are divided, so no query shape is
    in both. `register`: "per-shape" registers the gold of the first question of each shape
    that is not held out, and evaluates the shape's other questions; "others:N" registers the
    gold of N questions that are not evaluated (for files without paraphrases; use with
    `sample`); "none" registers nothing. `holdout_fraction` of the answerable shapes are never
    registered. `sample` caps the evaluated questions.
    """
    rng = random.Random(seed)
    shapes = sorted({item.shape for item in items})
    rng.shuffle(shapes)
    if split != "all":
        cut = round(len(shapes) * dev_fraction)
        shapes = shapes[:cut] if split == "dev" else shapes[cut:]
    chosen = set(shapes)
    pool = [item for item in items if item.shape in chosen]
    answerable_shapes = sorted({item.shape for item in pool if item.answerable and item.cypher})
    rng.shuffle(answerable_shapes)
    held = frozenset(answerable_shapes[: round(len(answerable_shapes) * holdout_fraction)])

    registered: list[Item] = []
    evaluated = list(pool)
    if register == "per-shape":
        seen: set[str] = set()
        evaluated = []
        for item in pool:
            if item.answerable and item.cypher and item.shape not in held | seen:
                seen.add(item.shape)
                registered.append(item)
            else:
                evaluated.append(item)
    if sample and sample < len(evaluated):
        evaluated = rng.sample(evaluated, sample)
    if register.startswith("others:"):
        wanted = int(register.split(":", 1)[1])
        taken = {item.id for item in evaluated}
        others = [item for item in pool if item.id not in taken and item.cypher]
        registered = rng.sample(others, min(wanted, len(others)))
        held = frozenset()
    elif register not in ("per-shape", "none"):
        raise ShuttleError(f"unknown register mode {register!r}")
    return Plan(tuple(evaluated), tuple(registered), held)


def is_ordered(cypher: str) -> bool:
    return re.search(r"\bORDER\s+BY\b", cypher, re.I) is not None


# --------------------------------------------------------------------------- running


class Meter:
    """Wraps a provider to total what one question's model calls cost and took.

    Cached calls report the original call's latency, so the per-question latency reflects a
    live run even when a rerun is served from a cache.
    """

    def __init__(self, inner: Provider):
        self.inner = inner
        self.name = inner.name
        self.reset()

    def reset(self) -> None:
        self.model_latency_s = 0.0
        self.wall_s = 0.0

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        started = time.perf_counter()
        result = self.inner.decide(state, questions)
        self.wall_s += time.perf_counter() - started
        self.model_latency_s += result.latency_s
        return result

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        started = time.perf_counter()
        result = self.inner.generate(prompt, schema)
        self.wall_s += time.perf_counter() - started
        self.model_latency_s += result.latency_s
        return result


def recorded_generator(path: str | Path) -> Generator:
    """A stand-in miss path: serves queries recorded in a JSON-lines file with `question`,
    `cypher` and optional `params`. A question not in the file is declined."""
    recorded = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            raw = json.loads(line)
            recorded[" ".join(raw["question"].split())] = raw

    def generate(context: RungContext) -> CompiledQuery | Declined:
        raw = recorded.get(" ".join(context.question.text.split()))
        if raw is None or not raw.get("cypher"):
            return Declined(RefusalReason.NOT_APPROVED, "no recorded generation for this question")
        return CompiledQuery(
            normalise(raw["cypher"]), raw.get("params") or {}, source=QuerySource.GENERATED
        )

    return generate


@dataclass(frozen=True)
class Result:
    item: Item
    status: str  # answered | ambiguous | refused
    path: str  # registry | grammar | generated (the writer) | "" when nothing was served
    exact: bool
    lenient: bool
    reason: str
    cost_usd: float
    latency_s: float
    registered_shape: bool
    template_expected: str = ""
    template_chosen: str = ""
    query: str = ""
    trust: str = ""
    reused: bool = False
    overlap: bool = False  # same row count and one column in common with the gold (loosest)
    candidates_exact: tuple[bool, ...] = ()  # ambiguous: does each candidate equal the gold?
    resolved_exact: bool | None = None  # ambiguous: the stand-in caller's pick equals the gold
    resolved_lenient: bool | None = None  # ... ignoring extra or renamed columns
    detail: str = ""

    @property
    def correct(self) -> bool:
        return self.status == "answered" and self.item.answerable and self.exact

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.item.id,
            "shape": self.item.shape,
            "question": self.item.question,
            "answerable": self.item.answerable,
            "registered_shape": self.registered_shape,
            "status": self.status,
            "path": self.path,
            "exact": self.exact,
            "lenient": self.lenient,
            "reason": self.reason,
            "cost_usd": self.cost_usd,
            "latency_s": self.latency_s,
            "template_expected": self.template_expected,
            "template_chosen": self.template_chosen,
            "query": self.query,
            "trust": self.trust,
            "reused": self.reused,
            "overlap": self.overlap,
            "candidates_exact": list(self.candidates_exact),
            "resolved_exact": self.resolved_exact,
            "resolved_lenient": self.resolved_lenient,
            "detail": self.detail,
        }


@dataclass
class Run:
    results: list[Result] = field(default_factory=list)
    registered: int = 0
    registration_errors: list[str] = field(default_factory=list)
    skipped_gold: list[str] = field(default_factory=list)
    templates: dict[str, str] = field(default_factory=dict)  # shape -> registered template id
    stopped: str = ""  # why the run ended early (a provider out of budget), else ""


def seed_registry(graph: Graph, ledger: Ledger, items: Sequence[Item], *, literals: bool) -> Run:
    """Register the gold queries of `items` as approved templates (approver "gold")."""
    run = Run()
    store = TemplateStore(ledger.conn)
    for item in items:
        try:
            record = register_template(
                store,
                graph.conn,
                graph.schema,
                item.question,
                item.cypher,
                item.params,
                proposed_by="gold",
                approved_by="gold",
                literals=literals,
            )
        except ShuttleError as exc:
            run.registration_errors.append(f"{item.id}: {exc}")
            continue
        run.registered += 1
        run.templates[item.shape] = record.id
    return run


def evaluate(
    graph: Graph,
    ledger: Ledger,
    provider: Provider,
    items: Sequence[Item],
    settings: AskSettings,
    *,
    run: Run | None = None,
    generator: Generator | None = None,
    gold_row_cap: int = 5000,
    resolve_policy: str = "",
    progress: Any = None,
) -> Run:
    """Ask every question, run its gold query on the same store, and score the outcome.

    `resolve_policy="primary"` stands in for the calling agent on an ambiguous outcome: it
    always picks candidate 1 (the primary writer's reading), which records the choice and
    registers that template. `progress`, if given, is called with each Result.
    """
    run = run or Run()
    templates = run.templates
    meter = Meter(provider)
    for item in items:
        gold: QueryRows | None = None
        if item.answerable:
            try:
                gold = run_query(
                    graph.conn,
                    CompiledQuery(item.cypher, dict(item.params)),
                    timeout_s=settings.statement_timeout_s,
                    row_cap=gold_row_cap,
                )
            except StoreError as exc:
                run.skipped_gold.append(f"{item.id}: {exc}")
                continue
        meter.reset()
        started = time.perf_counter()
        try:
            outcome = ask(item.question, graph, ledger, meter, settings, generator=generator)
        except QuotaError as exc:
            # out of budget: stop here; a rerun over the same response caches resumes for free
            run.stopped = f"stopped before question {len(run.results) + 1} ({item.id}): {exc}"
            break
        local = time.perf_counter() - started - meter.wall_s
        latency = local + meter.model_latency_s
        expected = templates.get(item.shape, "")
        ordered = is_ordered(item.cypher)
        if isinstance(outcome, Refusal):
            run.results.append(
                Result(
                    item,
                    "refused",
                    "",
                    False,
                    False,
                    str(outcome.reason),
                    outcome.cost_usd,
                    latency,
                    bool(expected),
                    expected,
                    detail=outcome.detail[:300],
                )  # fmt: skip
            )
        elif isinstance(outcome, Ambiguous):
            exact = []
            for candidate in outcome.candidates:
                try:
                    got = run_query(graph.conn, candidate.query, row_cap=gold_row_cap,
                                    timeout_s=settings.statement_timeout_s)  # fmt: skip
                except StoreError:
                    exact.append(False)
                    continue
                exact.append(gold is not None and same_rows(gold, got, ordered=ordered))
            resolved = resolved_lenient = None
            if resolve_policy == "primary":
                chosen = resolve(outcome.answer_id, "1", graph, ledger, settings)
                usable = isinstance(chosen, Answer) and gold is not None
                resolved = usable and same_rows(gold, chosen.rows, ordered=ordered)
                resolved_lenient = resolved or (usable and lenient_rows(gold, chosen.rows))
            run.results.append(
                Result(
                    item,
                    "ambiguous",
                    "",
                    False,
                    False,
                    "",
                    outcome.cost_usd,
                    latency,
                    bool(expected),
                    expected,
                    candidates_exact=tuple(exact),
                    resolved_exact=resolved,
                    resolved_lenient=resolved_lenient,
                    query=" | ".join(c.query.text for c in outcome.candidates),
                )  # fmt: skip
            )
        else:
            exact_rows = gold is not None and same_rows(gold, outcome.rows, ordered=ordered)
            lenient = exact_rows or (gold is not None and lenient_rows(gold, outcome.rows))
            run.results.append(
                Result(
                    item,
                    "answered",
                    str(outcome.query.source),
                    exact_rows,
                    lenient,
                    "",
                    outcome.cost_usd,
                    latency,
                    bool(expected),
                    expected,
                    outcome.query.template_id or "",
                    outcome.query.text,
                    outcome.trust,
                    outcome.reused,
                    lenient or (gold is not None and overlap_rows(gold, outcome.rows)),
                )  # fmt: skip
            )
        if progress is not None:
            progress(run.results[-1])
    return run


def summarise(results: Sequence[Result]) -> dict[str, Any]:
    """The headline numbers. Rates are fractions of all n questions unless named otherwise."""
    n = len(results)
    if n == 0:
        return {"n": 0}
    answered = [r for r in results if r.status == "answered"]
    ambiguous = [r for r in results if r.status == "ambiguous"]
    correct = [r for r in answered if r.correct]
    wrong = [r for r in answered if not r.correct]
    answerable = [r for r in results if r.item.answerable]
    unanswerable = [r for r in results if not r.item.answerable]
    latencies = sorted(r.latency_s for r in results)
    paths = Counter(r.path for r in results)
    return {
        "n": n,
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "coverage_answered": len(answered) / n,
        "accuracy_correct": len(correct) / n,
        "accuracy_of_answerable": len(correct) / len(answerable) if answerable else 0.0,
        "precision_of_answered": len(correct) / len(answered) if answered else 0.0,
        "lenient_correct": sum(r.lenient and r.item.answerable for r in answered) / n,
        "silent_wrong": (len(answered) - len(correct)) / n,
        "wrong_by_trust": dict(sorted(Counter(r.trust or "none" for r in wrong).items())),
        "answered_by_trust": dict(sorted(Counter(r.trust or "none" for r in answered).items())),
        "ambiguous": len(ambiguous),
        "ambiguous_rate": len(ambiguous) / n,
        "ambiguous_first_candidate_correct": sum(
            bool(r.candidates_exact and r.candidates_exact[0]) for r in ambiguous
        ),
        "ambiguous_any_candidate_correct": sum(any(r.candidates_exact) for r in ambiguous),
        "overlap_correct": sum(r.overlap for r in answered if r.item.answerable) / n,
        "wrong_overlap_by_trust": dict(
            sorted(Counter(r.trust or "none" for r in answered if not r.overlap).items())
        ),
        "ambiguous_resolved_correct": sum(bool(r.resolved_exact) for r in ambiguous),
        "ambiguous_resolved_lenient_correct": sum(bool(r.resolved_lenient) for r in ambiguous),
        "wrong_lenient_by_trust": dict(
            sorted(Counter(r.trust or "none" for r in answered if not r.lenient).items())
        ),
        "silent_wrong_lenient": sum(not (r.lenient and r.item.answerable) for r in answered) / n,
        "refusal": (n - len(answered) - len(ambiguous)) / n,
        "refused_unanswerable": sum(r.status == "refused" for r in unanswerable),
        "refused_answerable": sum(r.status == "refused" for r in answerable),
        "registry_hit_share": paths.get("registry", 0) / n,
        "paths": dict(sorted(Counter(r.path or r.status for r in results).items())),
        "correct_by_path": dict(sorted(Counter(r.path for r in correct).items())),
        "refusal_reasons": dict(sorted(Counter(r.reason for r in results if r.reason).items())),
        "cost_mean_usd": sum(r.cost_usd for r in results) / n,
        "cost_total_usd": sum(r.cost_usd for r in results),
        "latency_median_s": statistics.median(latencies),
        "latency_p95_s": latencies[min(n - 1, int(0.95 * n))],
    }
