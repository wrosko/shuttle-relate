"""The miss path: when no stored template answers a question, write a query once.

    write     one call per writer: Cypher, parameters and a one-sentence reading
    check     read-only, every label / relationship type / property exists in the schema, runs
              within the timeout; nothing runs before the read-only check passes
    repair    one revision turn when a check fails or the result is empty (setting)
    agree     a second, independent writer answers the same question; when both result sets
              match (the evaluation's order-insensitive comparison) the answer is approved by
              "agreement:<model>+<model>". When they differ the caller gets both readings.

Why agreement: in the owner's earlier measurements (9 public graphs, 270 test questions) the
automatic checks caught few wrong queries, a decision-model verifier separated right from
wrong poorly, and agreement between two independently written queries approved about 76% of
questions with an estimated 0.1% wrong and about 5.5% a different defensible reading.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from shuttle.compare import agreeing_rows, ties_at_limit
from shuttle.contracts import (
    LOW,
    MEDIUM,
    CompiledQuery,
    Declined,
    Draft,
    Prompt,
    QuerySource,
    RefusalReason,
    Written,
)
from shuttle.errors import ConfigError, NotReadOnlyError, QueryTimeoutError, StoreError
from shuttle.misspath.prompt import OUT_SCHEMA, parse_output, repair_prompt, writer_prompt
from shuttle.misspath.settings import (
    AGREEMENT,
    ALTERNATE,
    AMBIGUOUS,
    SAME,
    SERVE_PRIMARY,
    SINGLE,
    WriterSettings,
)
from shuttle.registry.match import RegistrySettings, candidates
from shuttle.registry.parse import normalise, parse
from shuttle.targets import run_query
from shuttle.targets.sqlprompt import SQL_INSTRUCTIONS, SQL_INSTRUCTIONS_ALTERNATE, SQL_OUT_SCHEMA

if TYPE_CHECKING:
    from shuttle.pipeline import RungContext

EMPTY = "returned no rows"


def check_settings(settings: WriterSettings) -> None:
    if settings.mode not in (AGREEMENT, SINGLE):
        raise ConfigError(f"writer mode must be {AGREEMENT} or {SINGLE}, got {settings.mode!r}")
    if settings.on_disagree not in (AMBIGUOUS, SERVE_PRIMARY):
        raise ConfigError(
            f"on_disagree must be {AMBIGUOUS} or {SERVE_PRIMARY}, got {settings.on_disagree!r}"
        )
    if settings.second_prompt not in (SAME, ALTERNATE):
        raise ConfigError(
            f"second_prompt must be {SAME} or {ALTERNATE}, got {settings.second_prompt!r}"
        )
    independent = settings.second_prompt == ALTERNATE and (
        settings.second_instructions != settings.instructions
    )
    if (
        settings.mode == AGREEMENT
        and settings.primary_model == settings.second_model
        and not independent
    ):
        raise ConfigError(
            "agreement needs two different writer models, or one model with a differently "
            "worded second prompt (second_prompt=alternate); or use single mode"
        )


def writer(settings: WriterSettings | None = None):
    """The miss path as a pipeline `Generator`."""
    settings = settings or WriterSettings()
    check_settings(settings)

    def generate(context: RungContext) -> Written | Declined:
        return write(context, settings)

    return generate


def write(context: RungContext, settings: WriterSettings) -> Written | Declined:
    """Ask the writer(s) and decide what the answer rests on. See the module docstring."""
    primary = _draft(context, settings.primary_model, settings)
    if not primary.answerable:
        return Declined(
            RefusalReason.MISSING_SCHEMA,
            f"the writer found the schema cannot answer this: {primary.missing or primary.reading}",
            (primary.missing,) if primary.missing else (),
        )
    if settings.mode == SINGLE:
        if not primary.usable:
            return Declined(RefusalReason.INVALID_QUERY, f"the written query {primary.problem}")
        return Written((primary,), trust=LOW, reasons=("one writer; nothing has confirmed it",))

    second = _draft(context, settings.second_model, settings, second=True)
    pair = f"{settings.primary_model}+{settings.second_model}"
    if settings.second_prompt == ALTERNATE:
        pair += "(reworded)"
    if not primary.usable and not second.usable:
        return Declined(
            RefusalReason.INVALID_QUERY,
            f"neither written query passed the checks: the first {primary.problem}; "
            f"the second {second.problem or 'was declined: ' + second.missing}",
        )
    if not primary.usable:
        reason = f"only the second writer's query passed the checks (the first {primary.problem})"
        return Written((second, primary), trust=LOW, reasons=(reason,))
    if not second.usable:
        why = second.problem or f"said the schema cannot answer it: {second.missing}"
        return Written(
            (primary, second), trust=LOW, reasons=(f"the second writer disagreed: it {why}",)
        )
    assert primary.rows is not None and second.rows is not None
    if primary.rows.truncated or second.rows.truncated:
        reason = "the results were too large to compare"
        return Written((primary, second), trust=LOW, reasons=(reason,))
    if agreeing_rows(primary.rows, second.rows, projection=settings.agree_on_projection):
        if primary.empty:
            reason = "both writers' queries returned no rows, which confirms nothing"
            return Written((primary, second), trust=LOW, reasons=(reason,))
        same = "the same result"
        if len(primary.rows.columns) != len(second.rows.columns):
            same = "the same rows (they differ only in which columns they show)"
        return Written(
            (primary, second),
            agreed=True,
            approver=f"agreement:{pair}",
            trust=MEDIUM,
            reasons=(f"two independently written queries returned {same} ({pair})",),
        )
    assert primary.query is not None and second.query is not None
    if not primary.empty and ties_at_limit(
        primary.query.text,
        primary.rows,
        second.query.text,
        second.rows,
        projection=settings.agree_on_projection,
    ):  # the same reading; only the choice among rows tied at the LIMIT differs
        return Written(
            (primary, second),
            agreed=True,
            approver=f"agreement:{pair}",
            trust=MEDIUM,
            reasons=(
                f"two independently written queries returned the same result ({pair}), "
                "except that rows tied on the sort key at the LIMIT were broken arbitrarily: "
                "which of the tied rows are shown is not determined",
            ),
        )
    if settings.on_disagree == AMBIGUOUS:
        return Written((primary, second), ambiguous=True)
    reason = "a second, independently written query returned a different result"
    return Written((primary, second), trust=LOW, reasons=(reason,))


def _draft(
    context: RungContext, model: str, settings: WriterSettings, second: bool = False
) -> Draft:
    """One writer's attempt: write, check, and at most one repair turn. The second writer
    with `second_prompt` "alternate" gets the other wording and the examples reversed."""
    alternate = second and settings.second_prompt == ALTERNATE
    examples = ()
    if settings.examples > 0:
        nearest = RegistrySettings(representation="canonical+description",
                                   shortlist_k=settings.examples)  # fmt: skip
        examples = candidates(context.question.text, context.templates, nearest)
        if alternate:
            examples = tuple(reversed(examples))
    if alternate:
        settings = dataclasses.replace(settings, instructions=settings.second_instructions)
    if context.graph.schema.target.dialect == "sql":  # a SQL store has its own instructions
        wording = SQL_INSTRUCTIONS_ALTERNATE if alternate else SQL_INSTRUCTIONS
        settings = dataclasses.replace(settings, instructions=wording)
    prompt = writer_prompt(context.graph.schema, context.question.text, model, settings, examples)
    draft, output = _attempt(context, prompt, model, settings)
    needs_repair = draft.answerable and (not draft.usable or draft.empty)
    if not (settings.repair and needs_repair and output is not None):
        return draft
    problem = draft.problem if not draft.usable else EMPTY
    revised, _ = _attempt(context, repair_prompt(prompt, output, problem), model, settings)
    if revised.usable or not draft.usable:
        return dataclasses.replace(revised, repaired=True)
    return draft  # the first query ran (empty); the revision did not: keep the first


def _attempt(
    context: RungContext, prompt: Prompt, model: str, settings: WriterSettings
) -> tuple[Draft, dict | None]:
    sql = context.graph.schema.target.dialect == "sql"
    result = context.recorder.generate(prompt, SQL_OUT_SCHEMA if sql else OUT_SCHEMA)
    model = model or result.model
    output = parse_output(result.data)
    if output is None:
        return Draft(model, problem=f"produced no usable output ({result.stop_reason})"), None
    reading = output["reading"]
    written = output["cypher"]
    if sql:  # what a repair turn shows the writer names the field as the writer did
        output = {("sql" if key == "cypher" else key): value for key, value in output.items()}
    if not output["answerable"] or not written:
        missing = output["missing"] or reading
        return Draft(model, reading, answerable=False, missing=missing), output
    text = normalise(written)
    params = output["params"]
    graph = context.graph
    parsed = parse(text, params, graph.schema)
    if sql:  # parameters are stored as :name whichever prefix the writer used
        text = parsed.text
    query = CompiledQuery(text, params, graph.schema.target, QuerySource.GENERATED)
    unbound = [p.name for p in parsed.parameters if p.name not in params]
    problem = ""
    if parsed.unknown:
        problem = "names things the schema does not have: " + ", ".join(parsed.unknown)
    elif unbound:
        problem = "uses parameters it gave no value for: $" + ", $".join(unbound)
    if problem:
        return Draft(model, reading, problem=problem), output
    try:  # run_query refuses anything that is not provably read-only before running it
        rows = run_query(
            graph.handle,
            query,
            timeout_s=context.settings.statement_timeout_s,
            row_cap=max(settings.compare_row_cap, context.settings.row_cap),
        )
    except NotReadOnlyError as exc:
        return Draft(model, reading, problem=f"is not read-only ({exc})"), output
    except QueryTimeoutError as exc:
        return Draft(model, reading, problem=f"timed out ({exc})"), output
    except StoreError as exc:
        return Draft(model, reading, problem=f"failed to run ({str(exc)[:300]})"), output
    return Draft(model, reading, query, rows), output
