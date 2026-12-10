"""Trust: how much evidence stands behind a template, as a level computed at serve time.

Approval is not a gate somebody opens. Evidence about a template is stored as nodes linked to
it, and the level is derived from them by one rule:

    low     no positive evidence stands (a single writer wrote it and nothing confirmed it), or
            the latest negative evidence (a contradiction: the same template and parameters
            returned a different result; a correction of a decision it rests on) is newer than
            every positive one, or a schema element the template uses no longer exists
    medium  two independent writers agreed (their result sets matched), or a query a calling
            agent taught passed an independent result check ("verified"), and nothing newer
            contradicts it; also the ceiling while the graph's schema differs from the one the
            template was written against, even if every element it uses still exists
    high    a person or a named approver approved it, or the calling agent chose it when asked
            (`resolve`; an evaluation's stand-in for the caller is not a caller and approves
            nothing). The reasons say who: a caller that gave no id is recorded as
            "caller:anonymous" and still counts as a caller's choice, but is labelled

Reuse alone never raises trust. Two writers agreeing and the template then being reused
without contradiction stays medium; the count is shown in the reasons so a reviewer can see
it, but only a confirmation by a caller or an approver makes a template high.

Only checked reuse counts as reuse: a reuse whose result was not checked (a confident match,
an exact repeat) is no evidence. A template whose result checks on its own questions failed,
since its latest positive evidence, at least as often as its checked reuses passed is demoted
one level (high to medium, medium to low). A failed check of a reuse for another wording
("reuse_failed") blames that match or its values, not the template, and demotes nothing; a
new independent verification answers the failures before it.

Positive evidence older than the latest negative one does not count: a contradicted template
stays low until someone or something confirms it again. Pure functions; no I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from shuttle.contracts import (
    EVIDENCE_CHECK_FAILED,
    EVIDENCE_CHECKED,
    HIGH,
    LOW,
    MEDIUM,
    MEDIUM_EVIDENCE,
    NEGATIVE_EVIDENCE,
    POSITIVE_EVIDENCE,
    Evidence,
    QueryTemplate,
    SchemaSummary,
)

LEVELS = (LOW, MEDIUM, HIGH)
DRIFT_CHANGED, DRIFT_BROKEN = "changed", "broken"


@dataclass(frozen=True)
class Trust:
    level: str
    reasons: tuple[str, ...] = ()
    approved_by: str = ""  # the earliest standing positive evidence
    approved_at: str = ""


def at_least(level: str, minimum: str) -> bool:
    return LEVELS.index(level) >= LEVELS.index(minimum)


def drift(template: QueryTemplate, schema: SchemaSummary) -> str:
    """ "" when the schema is the one the template was written against; "changed" when it
    differs but every element the template uses still exists; "broken" when one is gone."""
    if template.schema_fingerprint == schema.fingerprint:
        return ""
    for name in template.uses:
        owner, _, prop = name.partition(".")
        holder = schema.node(owner) or schema.relationship(owner)
        if holder is None or (prop and holder.property(prop) is None):
            return DRIFT_BROKEN
    return DRIFT_CHANGED


def standing(evidence: Sequence[Evidence]) -> tuple[Evidence, ...]:
    """Positive evidence newer than every contradiction and correction, oldest first."""
    last_negative = max((e.at for e in evidence if e.kind in NEGATIVE_EVIDENCE), default="")
    return tuple(
        sorted(
            (e for e in evidence if e.kind in POSITIVE_EVIDENCE and e.at > last_negative),
            key=lambda e: e.at,
        )
    )


def reuses_since_approval(evidence: Sequence[Evidence], used_at: Sequence[str]) -> int:
    """Uses of the template after its earliest standing positive evidence: reuse from before
    a contradiction, or the answers that caused one, do not count towards high trust."""
    held = standing(evidence)
    return sum(at > held[0].at for at in used_at) if held else 0


def checked_reuses(evidence: Sequence[Evidence]) -> int:
    """Reuses whose result passed the result check since the standing approval: the reuse
    that counts towards high trust."""
    return reuses_since_approval(evidence, [e.at for e in evidence if e.kind == EVIDENCE_CHECKED])


def failed_checks(evidence: Sequence[Evidence]) -> int:
    """Result checks on the template's own questions that failed since its latest standing
    positive evidence (a fresh verification or approval answers the failures before it)."""
    held = standing(evidence)
    if not held:
        return 0
    return sum(e.kind == EVIDENCE_CHECK_FAILED and e.at > held[-1].at for e in evidence)


def assess(
    evidence: Sequence[Evidence],
    reuse_count: int = 0,  # checked reuses since the standing approval (`checked_reuses`)
    *,
    reuse_for_high: int = 3,  # from this many checked reuses the count is shown, never promotes
    schema_drift: str = "",
) -> Trust:
    """The trust level of a template from its evidence. See the module docstring for the rule."""
    negatives = [e for e in evidence if e.kind in NEGATIVE_EVIDENCE]
    held = standing(evidence)
    first = held[0] if held else None
    by, at = (first.by, first.at) if first else ("", "")
    if schema_drift == DRIFT_BROKEN:
        return Trust(LOW, ("a schema element the template uses no longer exists",), by, at)
    if not held:
        if negatives:
            newest = max(negatives, key=lambda e: e.at)
            return Trust(LOW, (f"{newest.kind} not yet answered by new evidence: {newest.note}",))
        return Trust(LOW, ("no agreement, caller choice or approval behind it",))
    reasons = tuple(dict.fromkeys(f"{e.kind} by {e.by}" if e.by else e.kind for e in held))
    if any(e.kind not in MEDIUM_EVIDENCE for e in held):
        level = HIGH
    else:
        level = MEDIUM
        if reuse_count >= reuse_for_high:  # visible, but never a promotion
            reasons += (
                f"reused {reuse_count} times without contradiction (reuse alone does not "
                "make a template high: no caller or approver has confirmed it)",
            )
    failed = failed_checks(evidence)
    if failed and failed >= checked_reuses(evidence) and level != LOW:
        level = LEVELS[LEVELS.index(level) - 1]
        reasons += (f"{failed} reuse(s) failed the result check",)
    if schema_drift == DRIFT_CHANGED and level == HIGH:
        level = MEDIUM
        reasons += ("the graph schema changed since it was written",)
    return Trust(level, reasons, by, at)
