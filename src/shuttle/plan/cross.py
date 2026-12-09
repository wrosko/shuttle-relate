"""Cross-store plans: one question, steps that run on different stores, combined on a key.

    route     one decision call over the stored templates of every store (each line says which
              store it runs on): is the question compound, and which template does lookup i
    expand    per store, one decision call: which grounded values the question gives each
              routed template's parameters (`shuttle.plan.decompose.expand`)
    feed      a step whose template takes a list (`column IN (:ids)`) that the question does
              not state gets it from an earlier step's result column: the column whose values
              the later step's store holds for that parameter's column. Values travel as bound
              parameters; a list is never written into query text.
    join      the plan runner joins the two results in Python on that key (inner or left) and
              records the join, its key columns and the schema elements they stand for in the
              plan graph, so `why` and `plan show` explain the combined table.

Every step is an ordinary recorded answer served from a stored template
(`shuttle.pipeline.serve_template`), so one path query over the memory graph finds the plans
that depend on a column of any store. Limits, on purpose: dependencies are sequential (a step
is fed by one earlier step) and there is one join kind per plan.

A step no stored template covers is written when writers are configured (`_ask_written`): one
recorded `generate` call proposes the steps (`shuttle.plan.crosswrite`), each goes through the
ordinary pipeline of its store, and the fed step's registered template is served again with its
list parameter bound to the whole earlier column, after the proposed key passes the overlap check.
With writers off a part no template covers is reported, as before.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from shuttle.compare import rows_digest
from shuttle.contracts import (
    Answer,
    DecisionQuestion,
    DecisionType,
    Option,
    ParameterSpec,
    QueryRows,
    Question,
    TemplateRecord,
)
from shuttle.errors import ConfigError, ProviderError, QuotaError, StoreError
from shuttle.graph.ledger import Ledger
from shuttle.graph.plans import PlanStore
from shuttle.graph.registry import PROPERTY, TemplateStore, element_key
from shuttle.pipeline import (
    GENERATOR,
    AskSettings,
    Graph,
    Recorder,
    ask,
    serve_template,
    with_ledger_notes,
)
from shuttle.plan.crosswrite import PlanStep, parse_plan, plan_prompt, plan_schema, with_sample
from shuttle.plan.decompose import DecomposeSettings, aliases, expand
from shuttle.plan.model import (
    COMPOUND,
    PROPOSED,
    ROUTED,
    SINGLE,
    UNLISTED,
    CompoundAnswer,
    Dependency,
    Joined,
    PlannedStep,
    StepAnswer,
)
from shuttle.plan.run import CompoundSettings, _Counting, _step_record, ask_compound
from shuttle.providers.base import Provider
from shuttle.providers.layered import RecordedFirstProvider
from shuttle.providers.replay import ReplayProvider
from shuttle.registry import candidates
from shuttle.registry.match import NONE, STATE, STATE_GUARD, represent
from shuttle.registry.parse import returned
from shuttle.targets import stored_values
from shuttle.targets.router import joint_name
from shuttle.text import content_tokens

INNER, LEFT = "inner", "left"
CROSS_HEADER = "Registered query templates (id [store]: canonical question (what it returns)):"


@dataclass(frozen=True)
class CrossSettings:
    """`join` is the one join kind of a plan: "inner" keeps the rows both steps have, "left"
    keeps every row of the earlier step. `max_list` caps the values fed into a list parameter;
    `min_key_overlap` is the share of an earlier column's values the later store must hold
    for that column to be taken as the key (an unmeasured default)."""

    ask: AskSettings = field(default_factory=AskSettings)
    decompose: DecomposeSettings = field(default_factory=DecomposeSettings)
    join: str = INNER
    max_list: int = 500
    min_key_overlap: float = 0.5
    key_sample: int = 40
    reuse_recorded: bool = True
    bundle_rows: int = 50


# --------------------------------------------------------------------------- pure parts


def join_rows(
    left: QueryRows, right: QueryRows, left_key: str, right_key: str, how: str = INNER
) -> QueryRows:
    """Join two results on `left_key` = `right_key`. "inner" keeps matching pairs; "left" also
    keeps left rows without a match (right columns None). The right key column is dropped; a
    right column whose name the left already has is prefixed "right_". Row order: the left
    result's, then the right result's within one key."""
    if how not in (INNER, LEFT):
        raise ConfigError(f"join must be {INNER} or {LEFT}, got {how!r}")
    if left_key not in left.columns or right_key not in right.columns:
        raise StoreError(f"cannot join: no column {left_key!r} / {right_key!r} in the results")
    li, ri = left.columns.index(left_key), right.columns.index(right_key)
    kept = [i for i in range(len(right.columns)) if i != ri]
    names = [
        f"right_{right.columns[i]}" if right.columns[i] in left.columns else right.columns[i]
        for i in kept
    ]
    by_key: dict[Any, list[tuple[Any, ...]]] = {}
    for row in right.rows:
        if row[ri] is not None:
            by_key.setdefault(_key(row[ri]), []).append(tuple(row[i] for i in kept))
    rows: list[tuple[Any, ...]] = []
    for row in left.rows:
        matches = by_key.get(_key(row[li]), []) if row[li] is not None else []
        if matches:
            rows.extend((*row, *match) for match in matches)
        elif how == LEFT:
            rows.append((*row, *(None for _ in kept)))
    return QueryRows(
        (*left.columns, *names), tuple(rows), truncated=left.truncated or right.truncated
    )


def _key(value: Any) -> Any:
    """Join keys compare as stored values; a whole number and its float form are one key."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def fed_parameters(record: TemplateRecord) -> tuple[ParameterSpec, ...]:
    """A template's list parameters that compare a column (`column IN (:name)`)."""
    return tuple(
        p for p in record.parameters
        if p.type == "LIST" and p.role == "compare" and p.owner and p.property and not p.fixed
    )  # fmt: skip


def route_state(
    question: str, graphs: Sequence[Graph], templates: Sequence[tuple[Graph, TemplateRecord]]
) -> str:
    """The routing state: every store's compact schema, every template on a line tagged with
    its store, then the question. Deterministic."""
    parts = ["Data stores:"]
    for graph in graphs:
        kind = f"{graph.schema.target.kind}, queried in {graph.schema.target.dialect}"
        parts.append(f"Store {graph.name} ({kind}):\n{graph.schema.compact()}")
    if templates:
        lines = [
            f"T{n:02d} [{graph.name}]: {represent(record, STATE)}"
            for n, (graph, record) in enumerate(templates, 1)
        ]
        parts.append("\n".join([CROSS_HEADER, *lines]))
    parts.append(f"User question: {question}")
    parts.append(STATE_GUARD)
    return "\n\n".join(parts)


# --------------------------------------------------------------------------- the runner


def ask_cross(
    question: str,
    graphs: Sequence[Graph],
    ledger: Ledger,
    provider: Provider,
    settings: CrossSettings | None = None,
    *,
    record: bool = True,
) -> CompoundAnswer:
    """Answer a question that may need lookups in several stores. Always returns a
    `CompoundAnswer`; `joins` holds the combined table when a later step was fed by an earlier
    one. With one store, or when every routed template is on one store and nothing is fed,
    this is `ask_compound` on that store."""
    settings = settings or CrossSettings()
    compound = CompoundSettings(
        ask=settings.ask, decompose=settings.decompose, reuse_recorded=settings.reuse_recorded,
        bundle_rows=settings.bundle_rows,
    )  # fmt: skip
    if len(graphs) == 1:
        return ask_compound(question, graphs[0], ledger, provider, compound, record=record)
    if settings.join not in (INNER, LEFT):
        raise ConfigError(f"join must be {INNER} or {LEFT}, got {settings.join!r}")
    started = time.perf_counter()
    started_at = dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")
    asked = Question(question, joint_name(graphs))
    inner = provider
    if settings.reuse_recorded and not isinstance(provider, ReplayProvider):
        inner = RecordedFirstProvider(ledger.iter_decisions(), provider)
    counting = _Counting(inner)
    recorder = Recorder(ledger, counting, asked, record)
    if record:
        ledger.record_question(asked)
    registry = settings.ask.registry
    knobs = dataclasses.replace(settings.decompose, registry=registry)
    store = TemplateStore(ledger.conn, read_only=True)
    listed: list[tuple[Graph, TemplateRecord]] = []
    for graph in graphs:
        servable = candidates(question, store.list(graph.name), registry, graph.schema)
        listed.extend((graph, record_) for record_ in servable)
    notes: list[str] = []

    # route: the compound gate and one template choice per lookup, over every store's templates
    p_compound: float | None = None
    picks: list[tuple[Graph, TemplateRecord]] = []
    unlisted = 0
    try:
        alias = aliases([t for _, t in listed])
        by_id = {t.id: (g, t) for g, t in listed}
        asked_questions = [
            DecisionQuestion("compound", DecisionType.NOUL, knobs.compound_instructions)
        ]
        if listed:
            options = (
                *(Option(short, short) for short in alias),
                Option(UNLISTED, "a lookup that none of the templates does"),
                Option(NONE, "no further part"),
            )
            for i in range(1, knobs.max_steps + 1):
                text = knobs.step_instructions.format(i=i, n=knobs.max_steps)
                asked_questions.append(
                    DecisionQuestion(f"step{i}", DecisionType.CHOICE, text, options)
                )
        result = recorder.decide(route_state(question, graphs, listed), tuple(asked_questions))
        gate = result.answer("compound")
        p_compound = None if gate is None or gate.declined else gate.p_true
        for i in range(1, knobs.max_steps + 1):
            answer = result.answer(f"step{i}") if listed else None
            if answer is None or answer.declined or answer.choice == NONE:
                continue
            chosen = alias.get(str(answer.choice))
            if chosen is None or answer.probability < knobs.min_step:
                unlisted += 1
            elif by_id[chosen] not in picks:
                picks.append(by_id[chosen])
    except ProviderError as exc:
        notes.append(f"routing failed: {exc}")
    if (
        settings.ask.writer is not None
        and GENERATOR in settings.ask.order
        and (unlisted or not picks)
    ):
        # a step no stored template covers: the writers of each store write it
        written = _ask_written(
            question, graphs, ledger, counting, recorder, settings, notes,
            (asked, started, started_at, p_compound), record,
        )  # fmt: skip
        if written is not None:
            return written
    if unlisted:
        notes.append(
            f"{unlisted} part(s) of the question have no stored template in any store; ask "
            "that part of its store first so a template is registered"
        )
    fed_somewhere = any(fed_parameters(t) for _, t in picks)
    stores_used = list(dict.fromkeys(g.name for g, _ in picks))
    if not picks or (len(stores_used) == 1 and not fed_somewhere):
        # nothing to combine across stores: the single-store machinery handles it (and its
        # writers and proposer, when configured)
        graph = picks[0][0] if picks else graphs[0]
        if not picks:
            notes.append(f"no stored template was routed; asked of {graph.name} as one store")
        out = ask_compound(question, graph, ledger, provider, compound, record=record)
        return dataclasses.replace(out, notes=(*notes, *out.notes))

    # expand: values the question states, per store (a fed list parameter is held constant
    # here and filled from an earlier step below)
    planned: list[tuple[Graph, TemplateRecord, PlannedStep]] = []
    for graph in graphs:
        mine = [t for g, t in picks if g is graph]
        if not mine:
            continue
        held = [
            dataclasses.replace(
                t,
                parameters=tuple(
                    dataclasses.replace(p, fixed=True) if p in fed_parameters(t) else p
                    for p in t.parameters
                ),
            )
            for t in mine
        ]

        def ground(kind: str, owner: str, prop: str, text: str, graph: Graph = graph) -> tuple:
            return stored_values(graph.handle, kind, owner, prop, text, content_tokens(text))

        try:
            steps, problems = expand(question, held, graph.schema, recorder.decide, ground, knobs)
        except ProviderError as exc:
            steps, problems = (), (f"{graph.name}: could not read the question's values: {exc}",)
        notes.extend(problems)
        originals = {t.id: t for t in mine}
        planned.extend((graph, originals[s.template_id], s) for s in steps)
    order = {t.id: n for n, (_, t) in enumerate(picks)}
    planned.sort(key=lambda item: order[item[1].id])

    done: list[tuple[StepAnswer, Graph, TemplateRecord]] = []
    joins: list[Joined] = []
    for number, (graph, template, step) in enumerate(planned, 1):
        values = dict(step.values)
        dependencies: list[Dependency] = []
        feeds: list[tuple[ParameterSpec, StepAnswer, str, float]] = []
        problem = ""
        if step.open_parameters:
            problem = "the question gives no value for " + ", ".join(step.open_parameters)
        for spec in fed_parameters(template):
            source = _source(spec, graph, [d[0] for d in done], settings)
            if source is None:
                problem = problem or (
                    f"no earlier result holds values of {spec.owner}.{spec.property} "
                    f"for ${spec.name}"
                )
                continue
            earlier, column, overlap = source
            rows = earlier.outcome.rows  # type: ignore[union-attr]
            index = rows.columns.index(column)
            fed = list(dict.fromkeys(r[index] for r in rows.rows if r[index] is not None))
            if len(fed) > settings.max_list or rows.truncated:
                notes.append(
                    f"step {number}: only the first {min(len(fed), settings.max_list)} values of "
                    f"step {earlier.ord} were used"
                )
            values[spec.name] = fed[: settings.max_list]
            dependencies.append(
                Dependency(earlier.ord, spec.name, f"{len(fed)} values of column {column}")
            )
            feeds.append((spec, earlier, column, overlap))
        text = step.text
        if feeds and all(p in fed_parameters(template) or p.fixed for p in template.parameters):
            text = template.canonical_question  # nothing but the fed list varies
        if dependencies:
            text += " (" + "; ".join(
                f"{d.parameter}: {d.value} of step {d.step}" for d in dependencies
            ) + ")"  # fmt: skip
        if problem:
            answered = StepAnswer(number, text, None, ROUTED, template.id, detail=problem)
            done.append((answered, graph, template))
            continue
        outcome = serve_template(
            text, template, values, graph, ledger, settings.ask,
            decision_ids=tuple(dict.fromkeys(recorder.decision_ids)), record=record,
        )  # fmt: skip
        answered = StepAnswer(number, text, outcome, ROUTED, template.id, tuple(dependencies))
        done.append((answered, graph, template))
        if not isinstance(outcome, Answer):
            continue
        for spec, earlier, column, overlap in feeds:
            joined = _join(earlier, column, answered, spec, overlap, settings, done, graph)
            if joined is None:
                notes.append(
                    f"step {number}: its result has no column holding {spec.property}; the "
                    "results were not joined"
                )
            else:
                joins.append(joined)

    return _conclude(
        question, ledger, counting, recorder, settings, notes, done, joins, ROUTED,
        (asked, started, started_at, p_compound), record,
    )  # fmt: skip


def _conclude(
    question: str,
    ledger: Ledger,
    counting: _Counting,
    recorder: Recorder,
    settings: CrossSettings,
    notes: list[str],
    done: Sequence[tuple[StepAnswer, Graph, TemplateRecord | None]],
    joins: Sequence[Joined],
    method: str,
    clock: tuple[Question, float, str, float | None],
    record: bool,
) -> CompoundAnswer:
    """The answer of a plan, and its record in the plan graph: steps, dependencies, joins and
    the schema elements the join keys stand for."""
    asked, started, started_at, p_compound = clock
    steps = tuple(d[0] for d in done)
    answer = CompoundAnswer(
        question=question,
        kind=COMPOUND if len(steps) > 1 else SINGLE,
        method=method,
        steps=steps,
        notes=tuple(notes),
        bundle_rows=settings.bundle_rows,
        joins=tuple(joins),
        decision_ids=tuple(dict.fromkeys(recorder.decision_ids)),
        cost_usd=counting.cost_usd,
        latency_s=time.perf_counter() - started,
        model_calls=(("decide", counting.decide_calls), ("generate", counting.generate_calls)),
    )
    if not record:
        return answer
    plans = PlanStore(ledger.conn)
    plan_id = plans.record(
        asked.id,
        {
            "at": started_at,
            "graph": asked.graph,
            "kind": answer.kind,
            "method": answer.method,
            "status": "complete" if answer.complete else "partial",
            "p_compound": p_compound,
            "notes": list(answer.notes),
            "cost_usd": answer.cost_usd,
            "latency_s": answer.latency_s,
            "decide_calls": counting.decide_calls,
            "generate_calls": counting.generate_calls,
            "stores": list(dict.fromkeys(g.name for _, g, _ in done)),
            "join": settings.join,
        },
        [_step_record(step) for step in steps],
        answer.decision_ids,
    )
    plans.record_joins(
        plan_id,
        [
            {
                "left": j.left, "right": j.right, "how": j.how, "left_key": j.left_key,
                "right_key": j.right_key, "fed": j.fed, "overlap": j.overlap,
                "row_count": len(j.rows.rows), "columns": list(j.rows.columns),
                "rows_digest": "" if j.rows.truncated else rows_digest(j.rows),
                "keys": [
                    (side, key)
                    for side, key in (("left", j.left_element), ("right", j.right_element))
                    if key
                ],
            }
            for j in joins
        ],
    )  # fmt: skip
    return dataclasses.replace(answer, plan_id=plan_id)


def _ask_written(
    question: str,
    graphs: Sequence[Graph],
    ledger: Ledger,
    counting: _Counting,
    recorder: Recorder,
    settings: CrossSettings,
    notes: list[str],
    clock: tuple[Question, float, str, float | None],
    record: bool,
) -> CompoundAnswer | None:
    """Steps no stored template covers, written by each store's writers.

    One `generate` call (recorded like any other judgment, so a repeat is read from the ledger)
    proposes the plan: per step its store and a self-contained sub-question, and for a fed step
    the column of the earlier result that carries the key and the column of its own store that
    holds it. Every sub-question then goes through the ordinary pipeline (`ask`: registry, then
    that store's writers; agreement registers a template). A fed step is asked with a few of the
    fed values named, which lets the writers write `column IN (:ids)`; the template they
    register is then served again with its list parameter bound to the full list of the earlier
    step's column. The proposed column is checked by value overlap against the store before
    anything is fed (never trusted). Returns None when the proposal is unusable or names one
    store only: the caller then asks the question as one store, as it did before."""
    by_name = {g.name: g for g in graphs}
    described = []
    for graph in graphs:
        graph = with_ledger_notes(graph, ledger)
        kind = f"{graph.schema.target.kind}, queried in {graph.schema.target.dialect}"
        described.append((graph.name, f"({kind})\n{graph.schema.describe()}"))
    model = settings.ask.writer.primary_model if settings.ask.writer else ""
    steps_max = settings.decompose.max_steps
    try:
        result = recorder.generate(
            plan_prompt(question, described, steps_max, model), plan_schema(list(by_name))
        )
    except QuotaError:
        raise
    except ProviderError as exc:
        notes.append(f"the writer could not plan the question across stores: {exc}")
        return None
    plan = parse_plan(result.data, list(by_name), steps_max)
    if isinstance(plan, str):
        notes.append(plan)
        return None
    if len({s.store for s in plan}) < 2:
        return None  # one store holds it all: the single-store machinery answers
    store = TemplateStore(ledger.conn, read_only=True)
    done: list[tuple[StepAnswer, Graph, TemplateRecord | None]] = []
    joins: list[Joined] = []
    for step in plan:
        graph = by_name[step.store]
        if step.feed_from:
            _fed_step(step, plan[step.feed_from - 1], graph, done, joins, ledger, counting,
                      recorder, settings, notes, store, record)  # fmt: skip
            continue
        outcome = ask(step.question, graph, ledger, counting, settings.ask, record=record)
        done.append((StepAnswer(step.ord, step.question, outcome, PROPOSED), graph, None))
        _remember_template(done, store)
    return _conclude(
        question, ledger, counting, recorder, settings, notes, done, joins, PROPOSED, clock, record
    )


def _remember_template(
    done: list[tuple[StepAnswer, Graph, TemplateRecord | None]], store: TemplateStore
) -> None:
    """Attach the template that served (or was registered by) the last step to its entry."""
    answered, graph, _ = done[-1]
    template_id = getattr(answered.outcome, "template_id", "")
    if not template_id:
        return
    try:
        template = store.get(template_id)
    except StoreError:
        return
    done[-1] = (dataclasses.replace(answered, template_id=template_id), graph, template)


def _fed_step(
    step: PlanStep,
    source: PlanStep,
    graph: Graph,
    done: list[tuple[StepAnswer, Graph, TemplateRecord | None]],
    joins: list[Joined],
    ledger: Ledger,
    counting: _Counting,
    recorder: Recorder,
    settings: CrossSettings,
    notes: list[str],
    store: TemplateStore,
    record: bool,
) -> None:
    """Ask a step that is fed by the one before it, then serve its template with the full list."""
    earlier = done[-1][0]

    def skip(detail: str) -> None:
        done.append(
            (StepAnswer(step.ord, step.question, None, PROPOSED, detail=detail), graph, None)
        )
        notes.append(f"step {step.ord}: {detail}")

    if not isinstance(earlier.outcome, Answer) or not earlier.outcome.rows.rows:
        return skip(f"step {earlier.ord} returned no rows to feed it")
    rows = earlier.outcome.rows
    column = next((c for c in rows.columns if c.lower() == source.key_column.lower()), "")
    if not column:
        return skip(
            f"step {earlier.ord} did not return the proposed key column {source.key_column!r} "
            f"(it returned {', '.join(rows.columns)}); nothing was fed"
        )
    index = rows.columns.index(column)
    fed = list(dict.fromkeys(r[index] for r in rows.rows if r[index] is not None))
    text = with_sample(step.question, step.join_column or column, fed[:3])
    outcome = ask(text, graph, ledger, counting, settings.ask, record=record)
    if not isinstance(outcome, Answer):
        done.append((StepAnswer(step.ord, text, outcome, PROPOSED), graph, None))
        return
    template = None
    if outcome.template_id:
        try:
            template = store.get(outcome.template_id)
        except StoreError:
            template = None
    lists = fed_parameters(template) if template else ()
    if not lists:
        return skip(
            "the writers' query for this step has no list parameter to bind the earlier "
            "step's values to, so it was not used"
        )
    spec = lists[0]
    overlap = _overlap(fed, graph, spec.owner, spec.property, settings.key_sample)
    if overlap < settings.min_key_overlap:
        return skip(
            f"the proposed key {column!r} of step {earlier.ord} does not match "
            f"{spec.owner}.{spec.property} (only {overlap:.0%} of its values are held there, "
            f"below {settings.min_key_overlap:.0%}); the results were not joined"
        )
    if len(fed) > settings.max_list or rows.truncated:
        notes.append(
            f"step {step.ord}: only the first {min(len(fed), settings.max_list)} values of "
            f"step {earlier.ord} were used"
        )
    values = {**dict(outcome.query.params), spec.name: fed[: settings.max_list]}
    dependency = Dependency(earlier.ord, spec.name, f"{len(fed)} values of column {column}")
    label = f"{step.question} ({spec.name}: {dependency.value} of step {earlier.ord})"
    served = serve_template(
        label, template, values, graph, ledger, settings.ask,
        decision_ids=tuple(dict.fromkeys(recorder.decision_ids)), record=record,
    )  # fmt: skip
    answered = StepAnswer(step.ord, label, served, PROPOSED, template.id, (dependency,))
    done.append((answered, graph, template))
    if not isinstance(served, Answer):
        return
    joined = _join(
        earlier, column, answered, spec, overlap, settings, done, graph, step.join_column
    )
    if joined is None:
        notes.append(
            f"step {step.ord}: its result has no column holding {spec.property}; the results "
            "were not joined"
        )
    else:
        joins.append(joined)


def _overlap(values: Sequence[Any], graph: Graph, owner: str, prop: str, sample: int) -> float:
    """The share of (a sample of) `values` that `graph` stores in `owner.prop`."""
    distinct = [v for v in dict.fromkeys(values) if v is not None and not isinstance(v, bool)]
    distinct = distinct[:sample]
    if not distinct:
        return 0.0
    kind = "node" if graph.schema.node(owner) is not None else "relationship"
    text = " ; ".join(str(v) for v in distinct)
    try:
        held = stored_values(graph.handle, kind, owner, prop, text, limit=len(distinct))
    except StoreError:
        return 0.0
    known = {str(v).lower() for v in held}
    return sum(1 for v in distinct if str(v).lower() in known) / len(distinct)


def _source(
    spec: ParameterSpec, graph: Graph, earlier: Sequence[StepAnswer], settings: CrossSettings
) -> tuple[StepAnswer, str, float] | None:
    """The earlier step and result column to feed a list parameter from: the column whose
    values `graph` holds most fully in the parameter's column (latest step first on a tie)."""
    best: tuple[StepAnswer, str, float] | None = None
    for step in reversed(earlier):
        if not isinstance(step.outcome, Answer) or not step.outcome.rows.rows:
            continue
        rows = step.outcome.rows
        for index, column in enumerate(rows.columns):
            values = [r[index] for r in rows.rows]
            share = _overlap(values, graph, spec.owner, spec.property, settings.key_sample)
            if share >= settings.min_key_overlap and (best is None or share > best[2]):
                best = (step, column, share)
    return best


def _join(
    earlier: StepAnswer,
    column: str,
    later: StepAnswer,
    spec: ParameterSpec,
    overlap: float,
    settings: CrossSettings,
    done: Sequence[tuple[StepAnswer, Graph, TemplateRecord | None]],
    graph: Graph,
    hint: str = "",
) -> Joined | None:
    """Join the feeding step's rows with the fed step's rows on the key they share."""
    left, right = earlier.outcome.rows, later.outcome.rows  # type: ignore[union-attr]
    index = left.columns.index(column)
    fed = {_key(r[index]) for r in left.rows if r[index] is not None}
    right_key = next((c for c in right.columns if hint and c.lower() == hint.lower()), "")
    right_key = right_key or (spec.property if spec.property in right.columns else "")
    if not right_key:  # the result names the key column differently: find it by its values
        scores = [
            (sum(1 for r in right.rows if _key(r[i]) in fed), name)
            for i, name in enumerate(right.columns)
        ]
        hits, name = max(scores, default=(0, ""))
        right_key = name if right.rows and hits == len(right.rows) else ""
    if not right_key:
        return None
    left_graph, left_template = next((g, t) for s, g, t in done if s.ord == earlier.ord)
    left_element = ""
    for item in returned(left_template.template.text) if left_template else ():  # "a = A.id"
        name, _, origin = item.partition(" = ")
        owner, _, prop = origin.partition(".")
        holder = left_graph.schema.node(owner) if name == column and prop else None
        if holder is not None and holder.property(prop) is not None:
            left_element = element_key(left_graph.name, PROPERTY, origin)
    return Joined(
        left=earlier.ord,
        right=later.ord,
        left_key=column,
        right_key=right_key,
        how=settings.join,
        rows=join_rows(left, right, column, right_key, settings.join),
        fed=spec.name,
        overlap=overlap,
        left_element=left_element,
        right_element=element_key(graph.name, PROPERTY, f"{spec.owner}.{spec.property}"),
    )
