"""Teach-mode outcomes as plain JSON-ready dictionaries, for the MCP server and the command
line. Pure."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shuttle.contracts import Answer, Refusal
from shuttle.present import outcome_dict
from shuttle.teach.model import Brief, Miss, Remembered, RunError

NEXT = (
    "Not in memory. Write one read-only query yourself from `schema` (the part of the graph "
    "this question is about; `elsewhere` names the rest), `join_paths`, `values` (where names "
    "in the question are stored) and `examples` (stored queries for nearby questions; adapt "
    "one if it fits). Call `run` with the query, its params and the question exactly as you "
    "asked it here; when the rows answer the question, call `remember` with the `answer_id` "
    "that `run` returned, so the next agent gets this answer from memory."
)
ROW_LIMIT = 50


def brief_dict(brief: Brief) -> dict[str, Any]:
    out: dict[str, Any] = {"schema": brief.schema}
    if brief.whole_schema:
        out["schema_note"] = "this is the whole schema: nothing narrowed it for this question"
    if brief.elsewhere:
        out["elsewhere"] = brief.elsewhere
    if brief.join_paths:
        out["join_paths"] = [p.pattern for p in brief.join_paths]
    if brief.values:
        out["values"] = [{"field": field, "value": value} for field, value in brief.values]
    if brief.examples:
        out["examples"] = [
            {
                "question": e.question,
                "query": e.query,
                "params": dict(e.params),
                "trust": e.trust,
                **({"note": e.note} if e.note else {}),
            }
            for e in brief.examples
        ]
    return out


def miss_dict(miss: Miss) -> dict[str, Any]:
    return {
        "status": "not_in_memory",
        "answer_id": miss.answer_id,
        "question": miss.question.text,
        "next": NEXT,
        **brief_dict(miss.brief),
        "detail": miss.detail,
        "cost_usd": miss.cost_usd,
    }


def ask_dict(
    outcome: Answer | Refusal | Miss, related: Sequence[dict[str, Any]] = ()
) -> dict[str, Any]:
    """One outcome of `ask` in teach mode: "answered" (with `related` stored questions when
    there are any), "refused" or "not_in_memory"."""
    if isinstance(outcome, Miss):
        return miss_dict(outcome)
    out = outcome_dict(outcome)
    if related and isinstance(outcome, Answer):
        out["related"] = [{"question": r["question"], "shares": r["via"]} for r in related]
    return out


def run_dict(outcome: Answer | RunError, row_limit: int = ROW_LIMIT) -> dict[str, Any]:
    """One outcome of `run`: "ran" with the rows (at most `row_limit`, with a note when cut)
    or "error" with the store's message."""
    if isinstance(outcome, RunError):
        return {"status": "error", "reason": outcome.reason, "detail": outcome.detail}
    rows = [list(row) for row in outcome.rows.rows]
    out: dict[str, Any] = {
        "status": "ran",
        "answer_id": outcome.answer_id,
        "columns": list(outcome.rows.columns),
        "rows": rows[:row_limit],
        "row_count": len(rows),
        "trust": outcome.trust,
        "trust_reasons": list(outcome.trust_reasons),
    }
    if len(rows) > row_limit or outcome.rows.truncated:
        more = "; the store holds more" if outcome.rows.truncated else ""
        out["note"] = f"showing the first {min(row_limit, len(rows))} of {len(rows)} rows{more}"
    if not outcome.answer_id:
        out["note_recorded"] = "not recorded: pass `question` to record this run"
    return out


def remembered_dict(outcome: Remembered) -> dict[str, Any]:
    return {
        "status": "remembered" if outcome.stored else "not_stored",
        "answer_id": outcome.answer_id,
        "template_id": outcome.template_id,
        "served": outcome.served,
        "trust": outcome.trust,
        "trust_reasons": list(outcome.reasons),
        "verified": outcome.verified,
        "detail": outcome.detail,
        "cost_usd": outcome.cost_usd,
    }
