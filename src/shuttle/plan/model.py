"""Contracts of compound questions. Frozen dataclasses and pure helpers; no provider, graph or
file imports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shuttle.contracts import HIGH, LOW, MEDIUM, Ambiguous, Answer, QueryRows, Refusal

SINGLE, COMPOUND = "single", "compound"
ROUTED, PROPOSED = "routed", "proposed"  # how the steps were found
ANSWERED, REFUSED, AMBIGUOUS, SKIPPED = "answered", "refused", "ambiguous", "skipped"
UNLISTED = "unlisted"
_TRUST_ORDER = (LOW, MEDIUM, HIGH)


@dataclass(frozen=True)
class Dependency:
    """A value a step took from an earlier step's result."""

    step: int  # ord of the earlier step
    parameter: str
    value: Any = None


@dataclass(frozen=True)
class PlannedStep:
    """One sub-question before it is asked.

    `text` may hold `{{sN.column}}` placeholders (proposed steps); `open_parameters` are
    template parameters whose value must come from an earlier result (routed steps).
    """

    ord: int
    text: str
    origin: str = ROUTED  # routed | proposed | single
    template_id: str = ""
    values: tuple[tuple[str, Any], ...] = ()
    open_parameters: tuple[str, ...] = ()
    depends_on: tuple[int, ...] = ()


@dataclass(frozen=True)
class Decomposition:
    """What the router (and, if needed, the proposer) made of a question."""

    kind: str  # single | compound
    method: str = ROUTED
    steps: tuple[PlannedStep, ...] = ()
    p_compound: float | None = None
    routed_templates: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepAnswer:
    """One sub-question and its outcome (an ordinary `ask` outcome, recorded in the ledger)."""

    ord: int
    question: str
    outcome: Answer | Refusal | Ambiguous | None  # None: skipped (a dependency had no value)
    origin: str = ROUTED
    template_id: str = ""  # the template the router chose, if any
    depends_on: tuple[Dependency, ...] = ()
    detail: str = ""

    @property
    def status(self) -> str:
        if isinstance(self.outcome, Answer):
            return ANSWERED
        if isinstance(self.outcome, Ambiguous):
            return AMBIGUOUS
        return REFUSED if isinstance(self.outcome, Refusal) else SKIPPED

    @property
    def reused(self) -> bool:
        """True when a stored template answered the step (the judgment was paid for earlier)."""
        return isinstance(self.outcome, Answer) and self.outcome.reused


@dataclass(frozen=True)
class Joined:
    """Two step results combined by the plan runner on a declared key: the rows of step `left`
    joined ("inner" or "left") with the rows of step `right` where `left_key` equals
    `right_key` (column names of the two results). `fed` is the parameter of the right step
    that was filled with the left key's values; `overlap` is the share of those values the
    right step's store holds. `left_element` / `right_element` are the memory-graph schema
    element keys the two key columns stand for, when known."""

    left: int
    right: int
    left_key: str
    right_key: str
    how: str
    rows: QueryRows
    fed: str = ""
    overlap: float = 0.0
    left_element: str = ""
    right_element: str = ""

    def as_dict(self, row_cap: int) -> dict[str, Any]:
        return {
            "left_step": self.left,
            "right_step": self.right,
            "left_key": self.left_key,
            "right_key": self.right_key,
            "how": self.how,
            "fed_parameter": self.fed,
            "key_overlap": self.overlap,
            "columns": list(self.rows.columns),
            "rows": [list(row) for row in self.rows.rows[:row_cap]],
            "row_count": len(self.rows.rows),
        }


@dataclass(frozen=True)
class CompoundAnswer:
    """The result of `ask_compound`: every sub-answer with its path, trust, reading and rows.

    `bundle` is the compact machine-readable form for the calling agent. `synthesis` is empty
    unless a prose answer was asked for. `model_calls` counts calls that reached a model, by
    verb, over the decomposition and every sub-question.
    """

    question: str
    kind: str
    method: str
    steps: tuple[StepAnswer, ...]
    plan_id: str = ""
    decision_ids: tuple[str, ...] = ()
    cost_usd: float = 0.0
    latency_s: float = 0.0
    model_calls: tuple[tuple[str, int], ...] = ()
    notes: tuple[str, ...] = ()
    synthesis: str = ""
    bundle_rows: int = 50
    joins: tuple[Joined, ...] = ()  # cross-store plans: step results combined on a key

    @property
    def complete(self) -> bool:
        return bool(self.steps) and all(s.status == ANSWERED for s in self.steps)

    @property
    def trust(self) -> str:
        """The lowest trust level among the answered steps ("" when none answered)."""
        levels = [s.outcome.trust for s in self.steps if isinstance(s.outcome, Answer)]
        levels = [level for level in levels if level in _TRUST_ORDER]
        return min(levels, key=_TRUST_ORDER.index) if levels else ""

    @property
    def bundle(self) -> dict[str, Any]:
        out = self._bundle()
        if self.joins:  # only a cross-store plan has them; other bundles are unchanged
            out["joins"] = [j.as_dict(self.bundle_rows) for j in self.joins]
        return out

    def _bundle(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "kind": self.kind,
            "method": self.method,
            "plan_id": self.plan_id,
            "complete": self.complete,
            "trust": self.trust,
            "steps": [_step_dict(s, self.bundle_rows) for s in self.steps],
            "notes": list(self.notes),
            "synthesis": self.synthesis,
            "cost_usd": self.cost_usd,
            "model_calls": dict(self.model_calls),
        }


def _step_dict(step: StepAnswer, row_cap: int) -> dict[str, Any]:
    out: dict[str, Any] = {
        "step": step.ord,
        "question": step.question,
        "status": step.status,
        "origin": step.origin,
        "depends_on": [
            {"step": d.step, "parameter": d.parameter, "value": d.value} for d in step.depends_on
        ],
    }
    outcome = step.outcome
    if isinstance(outcome, Answer):
        rows = outcome.rows.rows
        out.update(
            answer_id=outcome.answer_id,
            path=outcome.path or str(outcome.query.source),
            reused=outcome.reused,
            trust=outcome.trust,
            reading=outcome.reading,
            columns=list(outcome.rows.columns),
            rows=[list(row) for row in rows[:row_cap]],
            row_count=len(rows),
            truncated=outcome.rows.truncated or len(rows) > row_cap,
        )
    elif isinstance(outcome, Refusal):
        out.update(
            answer_id=outcome.answer_id,
            reason=str(outcome.reason),
            detail=outcome.detail,
            missing=list(outcome.missing),
        )
    elif isinstance(outcome, Ambiguous):
        out.update(
            answer_id=outcome.answer_id,
            detail=outcome.detail,
            candidates=[
                {"choice": c.choice, "reading": c.reading, "row_count": c.row_count}
                for c in outcome.candidates
            ],
        )
    else:
        out["detail"] = step.detail
    return out
