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

The headline scorer is `required`: the answer must hold the values of the columns the question
asks for (the gold result's *required* columns), matched by value; extra columns are fine,
order matters only when the question asks for one, and a superlative question ("the most ...")
also passes with the gold top row. Required columns come from the question file (`required`
per question), else from a sidecar `<questions>.required.json` (`{"shapes": {shape: [cols]},
"questions": {id: [cols]}}`), else the scorer falls back to `exact`. A refused unanswerable
question is correct under every scorer. An ambiguous outcome is reported three ways: as the
stand-in caller resolved it, unresolved (not answered), and by an oracle that picks the better
reading.
"""

from __future__ import annotations

import itertools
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
    required: tuple[str, ...] = ()  # gold columns the answer must hold; () -> exact scoring


def load_items(path: str | Path) -> list[Item]:
    """Read a questions file. Records whose gold is marked as failed (`status` other than
    "ok") are skipped. Required columns: the record's `required`, else the sidecar
    `<file stem>.required.json` beside it (per question id, then per shape), else none."""
    path = Path(path)
    sidecar = path.with_suffix(".required.json")
    by_question: dict[str, list[str]] = {}
    by_shape: dict[str, list[str]] = {}
    if sidecar.is_file():
        raw_sidecar = json.loads(sidecar.read_text(encoding="utf-8"))
        by_question = raw_sidecar.get("questions") or {}
        by_shape = raw_sidecar.get("shapes") or {}
    items = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        raw = json.loads(line)
        if raw.get("status", "ok") != "ok":
            continue
        item_id = str(raw.get("id", number))
        shape = str(raw.get("shape_id", item_id))
        required = raw.get("required") or by_question.get(item_id) or by_shape.get(shape) or ()
        items.append(
            Item(
                id=item_id,
                question=raw["question"],
                cypher=normalise(raw.get("cypher") or ""),
                params=raw.get("params") or {},
                answerable=bool(raw.get("answerable", True)),
                shape=shape,
                required=tuple(required),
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


# --------------------------------------------------------------------------- required columns

# Evaluation-only heuristics over the question's wording (English): does it ask for an order,
# or for "the most" without a count?
ASKS_ORDER = re.compile(
    r"\brank|\bin order\b|\bfirst\b|walk me up|shortest (dependency )?(chain|path)", re.I
)
SUPERLATIVE = re.compile(r"\b(most|best|top|biggest|largest|heaviest|highest)\b", re.I)
EXPLICIT_K = re.compile(r"\b(top|the)\s+(\d+|five|three|ten)\b|\b\d+\s+[a-z]+s\b", re.I)
_ROUND = re.compile(r"round\((.+?),\s*(\d+)\)\s+AS\s+(\w+)", re.I)
MAX_COLUMN_ORDERS = 20000


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value).strip().strip("'\"").casefold())


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").rstrip("%").strip()
    try:
        return float(text)
    except ValueError:
        return None


def _day(text: str) -> tuple[str, str]:
    """(date, minute) parts of an ISO-like string, or ("", "")."""
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}))?", text.strip())
    return (m.group(1), m.group(2) or "") if m else ("", "")


def cell_equal(got: Any, gold: Any, digits: int | None = None) -> bool:
    """One answer cell against one gold cell: numbers within 1e-6 (or equal after the gold
    query's own rounding), text case- and space-insensitive, dates by day (or minute)."""
    if isinstance(gold, bool):
        return got is gold or _norm(got) in (("true", "yes") if gold else ("false", "no"))
    if isinstance(gold, int | float):
        number = _number(got)
        if number is None:
            return False
        if digits is not None and abs(round(number, digits) - gold) <= 1e-9:
            return True
        return abs(number - gold) <= max(1e-6, 1e-6 * abs(gold))
    if isinstance(gold, list):
        if isinstance(got, list):
            return [_norm(x) for x in got] == [_norm(x) for x in gold]
        hay, at = _norm(got), 0
        for part in (_norm(x) for x in gold):
            at = hay.find(part, at)
            if at < 0:
                return False
            at += len(part)
        return True
    if gold is None:
        return got is None or _norm(got) in ("", "null", "none")
    gold_day, gold_minute = _day(str(gold))
    if gold_day:
        got_day, got_minute = _day(str(got))
        return got_day == gold_day and (not gold_minute or got_minute == gold_minute)
    return _norm(got) == _norm(gold)


def _rows_equal(got: list[tuple], gold: list[tuple], ordered: bool, digits: list) -> bool:
    if len(got) != len(gold):
        return False

    def same(a: tuple, g: tuple) -> bool:
        return all(cell_equal(x, y, d) for x, y, d in zip(a, g, digits, strict=True))

    if ordered:
        return all(same(a, g) for a, g in zip(got, gold, strict=True))
    left = list(got)
    for g in gold:
        hit = next((i for i, a in enumerate(left) if same(a, g)), None)
        if hit is None:
            return False
        del left[hit]
    return True


def _distinct(rows: list[tuple]) -> list[tuple]:
    seen, out = set(), []
    for row in rows:
        key = tuple(_norm(x) for x in row)
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


def required_rows(
    gold: QueryRows, got: QueryRows, required: Sequence[str], question: str, gold_cypher: str = ""
) -> bool | None:
    """The answer holds the required gold columns, matched by value (extra columns are fine).

    Order counts only when the question asks for one. When every required column is an
    entity (no numbers) duplicate rows collapse on both sides. A superlative question without
    a count also passes when the answer holds the gold top row (or one tied with it) and no
    row contradicts the gold. None when a required column is not in the gold result (the
    caller falls back to exact scoring). Ported from the head-to-head harness's scorer.
    """
    names = list(gold.columns)
    if not required or any(c not in names for c in required):
        return None
    index = [names.index(c) for c in required]
    rounded = {m.group(3): int(m.group(2)) for m in _ROUND.finditer(gold_cypher)}
    digits = [rounded.get(c) for c in required]
    wanted = [tuple(row[i] for i in index) for row in gold.rows]
    if not got.rows or not got.columns:
        return not wanted and not got.rows
    numeric = [any(_number(r[k]) is not None and not isinstance(r[k], str) for r in wanted)
               for k in range(len(required))]  # fmt: skip
    entity_only = not any(numeric)
    if entity_only:
        wanted = _distinct(wanted)
    ordered = ASKS_ORDER.search(question) is not None
    width = len(got.columns)
    if width < len(required):
        return False
    orders = itertools.permutations(range(width), len(required))
    for order in itertools.islice(orders, MAX_COLUMN_ORDERS):
        rows = [tuple(row[j] for j in order) for row in got.rows]
        if entity_only:
            rows = _distinct(rows)
        if _rows_equal(rows, wanted, ordered, digits):
            return True
    if len(wanted) == 1 and len(got.rows) == 1 and _values_in_row(got.rows[0], wanted[0], digits):
        return True
    if SUPERLATIVE.search(question) and not EXPLICIT_K.search(question) and wanted:
        return _top_row(got, wanted, numeric, digits)
    return False


def _values_in_row(row: tuple, wanted: tuple, digits: list) -> bool:
    """A one-row answer that holds every required value, a text value possibly inside a
    longer cell (a service named in an incident's title)."""

    def held(value: Any, digit: int | None) -> bool:
        if any(cell_equal(cell, value, digit) for cell in row):
            return True
        return isinstance(value, str) and any(_norm(value) in _norm(cell) for cell in row)

    return all(held(v, d) for v, d in zip(wanted, digits, strict=True))


def _top_row(got: QueryRows, wanted: list[tuple], numeric: list[bool], digits: list) -> bool:
    top = wanted[0]
    tied = [w for w in wanted if all(w[k] == top[k] for k in range(len(top)) if numeric[k])]
    width = len(top)
    for order in itertools.islice(itertools.permutations(range(len(got.columns)), width), 5000):
        rows = [tuple(row[j] for j in order) for row in got.rows]
        if not any(all(cell_equal(a, b, d) for a, b, d in zip(r, t, digits, strict=True))
                   for r in rows for t in tied):  # fmt: skip
            continue
        if all(
            all(cell_equal(a, b, d) for a, b, d in zip(r, w, digits, strict=True))
            for r in rows
            for w in wanted
            if cell_equal(r[0], w[0], digits[0])
        ):
            return True
    return False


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

    # The hybrid template shortlist embeds the question with the provider's local embedder.
    @property
    def embedding_model(self) -> str:
        return self.inner.embedding_model  # type: ignore[attr-defined]

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return self.inner.embed(texts)  # type: ignore[attr-defined]

    def embed_query(self, texts: Sequence[str]) -> list[list[float]]:
        return (getattr(self.inner, "embed_query", None) or self.inner.embed)(texts)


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
    required: bool = False  # the headline scorer (falls back to exact without required columns)
    scorer: str = ""  # "required" or "exact" (no required columns known for the question)
    candidates_required: tuple[bool, ...] = ()
    candidates_lenient: tuple[bool, ...] = ()
    candidates_overlap: tuple[bool, ...] = ()
    resolved_required: bool | None = None
    resolved_overlap: bool | None = None

    @property
    def refused_correctly(self) -> bool:
        return self.status == "refused" and not self.item.answerable

    @property
    def correct(self) -> bool:
        """Exact rows, or a refused unanswerable question."""
        return self.refused_correctly or (
            self.status == "answered" and self.item.answerable and self.exact
        )

    def scored(self, scorer: str, ambiguous: str = "unresolved") -> bool:
        """Right under one scorer ("required", "exact", "lenient", "overlap"). An ambiguous
        outcome counts as `ambiguous`: "unresolved" (not answered: wrong), "resolved" (as
        the stand-in caller resolved it) or "oracle" (either reading right)."""
        if self.refused_correctly:
            return True
        if not self.item.answerable:
            return False
        if self.status == "answered":
            return {"required": self.required, "exact": self.exact,
                    "lenient": self.lenient, "overlap": self.overlap}[scorer]  # fmt: skip
        if self.status != "ambiguous" or ambiguous == "unresolved":
            return False
        if ambiguous == "resolved":
            return bool({"required": self.resolved_required, "exact": self.resolved_exact,
                         "lenient": self.resolved_lenient,
                         "overlap": self.resolved_overlap}[scorer])  # fmt: skip
        return any({"required": self.candidates_required, "exact": self.candidates_exact,
                    "lenient": self.candidates_lenient,
                    "overlap": self.candidates_overlap}[scorer])  # fmt: skip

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
            "required": self.required,
            "scorer": self.scorer,
            "candidates_required": list(self.candidates_required),
            "resolved_required": self.resolved_required,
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


def pad_registry(graph: Graph, ledger: Ledger, size: int, *, seed: int = 11) -> int:
    """Register distractor templates written from the schema alone
    (`shuttle.graph.search_eval.schema_distractors`, approver "distractor") until the graph's
    registry holds `size` templates or the distractors run out. Returns how many were added."""
    from shuttle.graph.search_eval import schema_distractors

    store = TemplateStore(ledger.conn)
    present = {t.id for t in store.list(graph.name)}
    candidates = schema_distractors(graph.schema)
    random.Random(seed).shuffle(candidates)
    added: set[str] = set()
    for question, cypher, params in candidates:
        if len(present | added) >= size:
            break
        try:
            record = register_template(
                store, graph.conn, graph.schema, question, cypher, params,
                proposed_by="distractor", approved_by="distractor",
            )  # fmt: skip
        except ShuttleError:
            continue
        if record.id not in present:
            added.add(record.id)
    return len(added)


@dataclass(frozen=True)
class Scores:
    """One result against the gold under every scorer (all False when nothing ran)."""

    exact: bool = False
    lenient: bool = False
    overlap: bool = False
    required: bool = False


def score_rows(item: Item, gold: QueryRows | None, got: QueryRows, ordered: bool) -> Scores:
    if gold is None:
        return Scores()
    exact = same_rows(gold, got, ordered=ordered)
    lenient = exact or lenient_rows(gold, got)
    overlap = lenient or overlap_rows(gold, got)
    required = required_rows(gold, got, item.required, item.question, item.cypher)
    return Scores(exact, lenient, overlap, exact if required is None else required)


def _scorer(item: Item, gold: QueryRows | None) -> str:
    known = gold is not None and item.required and set(item.required) <= set(gold.columns)
    return "required" if known else "exact"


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
    always picks candidate 1 (the primary writer's reading). The choice is recorded as a
    stand-in's ("stand-in:primary"), never as a caller's: the served answer is low trust and
    the template it registers has no approval, so the stand-in mints nothing that later
    questions are served from. `progress`, if given, is called with each Result.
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
                    scorer=_scorer(item, gold),
                )  # fmt: skip
            )
        elif isinstance(outcome, Ambiguous):
            scores = []
            for candidate in outcome.candidates:
                try:
                    got = run_query(graph.conn, candidate.query, row_cap=gold_row_cap,
                                    timeout_s=settings.statement_timeout_s)  # fmt: skip
                except StoreError:
                    scores.append(Scores())
                    continue
                scores.append(score_rows(item, gold, got, ordered))
            resolved: Scores | None = None
            if resolve_policy == "primary":
                chosen = resolve(
                    outcome.answer_id, "1", graph, ledger, settings,
                    by="stand-in:primary", stand_in=True,
                )  # fmt: skip
                resolved = (
                    score_rows(item, gold, chosen.rows, ordered)
                    if isinstance(chosen, Answer)
                    else Scores()
                )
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
                    candidates_exact=tuple(s.exact for s in scores),
                    resolved_exact=None if resolved is None else resolved.exact,
                    resolved_lenient=None if resolved is None else resolved.lenient,
                    query=" | ".join(c.query.text for c in outcome.candidates),
                    scorer=_scorer(item, gold),
                    candidates_required=tuple(s.required for s in scores),
                    candidates_lenient=tuple(s.lenient for s in scores),
                    candidates_overlap=tuple(s.overlap for s in scores),
                    resolved_required=None if resolved is None else resolved.required,
                    resolved_overlap=None if resolved is None else resolved.overlap,
                )  # fmt: skip
            )
        else:
            got = score_rows(item, gold, outcome.rows, ordered)
            run.results.append(
                Result(
                    item,
                    "answered",
                    str(outcome.query.source),
                    got.exact,
                    got.lenient,
                    "",
                    outcome.cost_usd,
                    latency,
                    bool(expected),
                    expected,
                    outcome.query.template_id or "",
                    outcome.query.text,
                    outcome.trust,
                    outcome.reused,
                    got.overlap,
                    required=got.required,
                    scorer=_scorer(item, gold),
                )  # fmt: skip
            )
        if progress is not None:
            progress(run.results[-1])
    return run


SCORERS = ("required", "exact", "lenient", "overlap")
AMBIGUOUS_COUNTED = ("resolved", "unresolved", "oracle")


def summarise(results: Sequence[Result]) -> dict[str, Any]:
    """The headline numbers. Rates are fractions of all n questions unless named otherwise.

    `headline` is the required-columns scorer with ambiguous outcomes counted three ways;
    `scores` gives every scorer the same way. A refused unanswerable question counts as
    correct in every accuracy figure."""
    n = len(results)
    if n == 0:
        return {"n": 0}
    answered = [r for r in results if r.status == "answered"]
    ambiguous = [r for r in results if r.status == "ambiguous"]
    correct = [r for r in results if r.correct]
    answered_correct = [r for r in answered if r.correct]
    wrong = [r for r in answered if not r.correct]
    answerable = [r for r in results if r.item.answerable]
    unanswerable = [r for r in results if not r.item.answerable]
    refused_right = sum(r.refused_correctly for r in results)
    latencies = sorted(r.latency_s for r in results)
    paths = Counter(r.path for r in results)
    scores = {
        scorer: {how: sum(r.scored(scorer, how) for r in results) / n for how in AMBIGUOUS_COUNTED}
        for scorer in SCORERS
    }
    return {
        "n": n,
        "answerable": len(answerable),
        "unanswerable": len(unanswerable),
        "headline": {"scorer": "required", **scores["required"]},
        "scores": scores,
        "scored_by_required_columns": sum(r.scorer == "required" for r in answerable),
        "coverage_answered": len(answered) / n,
        "accuracy_correct": len(correct) / n,
        "accuracy_of_answerable": len(answered_correct) / len(answerable) if answerable else 0.0,
        "precision_of_answered": len(answered_correct) / len(answered) if answered else 0.0,
        "lenient_correct": (sum(r.lenient and r.item.answerable for r in answered) + refused_right)
        / n,
        "silent_wrong": len(wrong) / n,
        "wrong_by_trust": dict(sorted(Counter(r.trust or "none" for r in wrong).items())),
        "answered_by_trust": dict(sorted(Counter(r.trust or "none" for r in answered).items())),
        "wrong_required_by_trust": dict(
            sorted(Counter(r.trust or "none" for r in answered if not r.scored("required")).items())
        ),
        "ambiguous": len(ambiguous),
        "ambiguous_rate": len(ambiguous) / n,
        "ambiguous_first_candidate_correct": sum(
            bool(r.candidates_exact and r.candidates_exact[0]) for r in ambiguous
        ),
        "ambiguous_any_candidate_correct": sum(any(r.candidates_exact) for r in ambiguous),
        "overlap_correct": (sum(r.overlap for r in answered if r.item.answerable) + refused_right)
        / n,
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
        "correct_by_path": dict(sorted(Counter(r.path or r.status for r in correct).items())),
        "refusal_reasons": dict(sorted(Counter(r.reason for r in results if r.reason).items())),
        "cost_mean_usd": sum(r.cost_usd for r in results) / n,
        "cost_total_usd": sum(r.cost_usd for r in results),
        "latency_median_s": statistics.median(latencies),
        "latency_p95_s": latencies[min(n - 1, int(0.95 * n))],
    }
