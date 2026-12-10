"""Outcomes and records as plain JSON-ready dictionaries, for the command line and the MCP
server. Pure."""

from __future__ import annotations

from typing import Any

from shuttle.contracts import Ambiguous, Answer, Refusal, TemplateRecord


def outcome_dict(outcome: Answer | Refusal | Ambiguous) -> dict[str, Any]:
    """One outcome of `ask` or `resolve`. `status` is "answered", "ambiguous" or "refused"."""
    if isinstance(outcome, Refusal):
        return {
            "status": "refused",
            "answer_id": outcome.answer_id,
            "reason": str(outcome.reason),
            "detail": outcome.detail,
            "missing": list(outcome.missing),
            "cost_usd": outcome.cost_usd,
        }
    if isinstance(outcome, Ambiguous):
        return {
            "status": "ambiguous",
            "answer_id": outcome.answer_id,
            "detail": outcome.detail,
            "candidates": [
                {
                    "choice": c.choice,
                    "reading": c.reading,
                    "query": c.query.text,
                    "params": dict(c.query.params),
                    "columns": list(c.columns),
                    "preview": [list(row) for row in c.preview],
                    "row_count": c.row_count,
                    "written_by": c.model,
                }
                for c in outcome.candidates
            ],
            "cost_usd": outcome.cost_usd,
        }
    out = {
        "status": "answered",
        "answer_id": outcome.answer_id,
        "path": outcome.path or str(outcome.query.source),
        "reused": outcome.reused,
        "trust": outcome.trust,
        "trust_reasons": list(outcome.trust_reasons),
        "reading": outcome.reading,
        "template_id": outcome.template_id or outcome.query.template_id,
        "query": outcome.query.text,
        "params": dict(outcome.query.params),
        "columns": list(outcome.rows.columns),
        "rows": [list(row) for row in outcome.rows.rows],
        "row_count": len(outcome.rows.rows),
        "truncated": outcome.rows.truncated,
        "cost_usd": outcome.cost_usd,
    }
    if outcome.served_reading:  # the stored query has other readings: whose was served
        out.update(outcome.served_reading)
    return out


def template_dict(record: TemplateRecord) -> dict[str, Any]:
    return {
        "template_id": record.id,
        "question": record.canonical_question,
        "reading": record.reading,
        "description": record.template.description,
        "query": record.template.text,
        "graph": record.template.graph,
        "trust": record.trust,
        "trust_reasons": list(record.trust_reasons),
        "status": record.status,
        "written_by": record.proposed_by,
        "approved_by": record.approved_by,
        "reused": record.usage_count,
        "evidence": [
            {"kind": e.kind, "by": e.by, "note": e.note, "at": e.at} for e in record.evidence
        ],
    }
