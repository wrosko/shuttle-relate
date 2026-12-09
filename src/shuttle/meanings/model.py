"""Contracts for field meanings: what a describer proposes and what the memory graph holds.

Frozen dataclasses and pure helpers; no provider, graph or file imports.

A meaning is a plain-language reading of one schema element (a label, a relationship type, a
property written "Owner.property") or of one coded value of a property. It is data about the
data: it carries a confidence and the evidence it rests on, it is shown to models as a quoted
description and never as an instruction, and it is superseded (not deleted) when corrected.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass

DRAFTED, CORRECTED = "drafted", "corrected"
TERM, READING = "term", "reading"  # definition kinds beside label | relationship | property
EVIDENCE_SET = "set"  # a named caller set a term's definition or chose a reading
EVIDENCE_PROFILE = "profile"  # the value profile a drafted meaning was read from
EVIDENCE_USAGE = "usage"  # an approved query used the element in a role
EVIDENCE_CHOSEN = "chosen"  # the caller picked a reading that uses the element
EVIDENCE_NOT_CHOSEN = "not-chosen"  # ... or passed over one that does
EVIDENCE_CORRECTED = "correction"  # a caller or person replaced the meaning
EVIDENCE_PROFILE_CHANGED = "profile-changed"  # schema drift: the element's values changed
LEVELS = {"high": 0.9, "medium": 0.6, "low": 0.3}
UNSURE_BELOW = 0.5
MAX_TEXT = 240
COMPLETE_BELOW = 20  # fewer distinct sampled values than this is taken as the whole value set


def one_line(text: object, limit: int = MAX_TEXT) -> str:
    """Model or caller text as one bounded line (it will be quoted inside a prompt)."""
    return " ".join(str(text or "").split())[:limit]


def fingerprint(values: Sequence[object]) -> str:
    """A digest of a property's distinct sampled values when they are few enough to be the
    whole set (a coded field); "" otherwise, so a growing free-text field never looks
    changed."""
    distinct = sorted({str(v).lower() if isinstance(v, bool) else str(v) for v in values})
    if not distinct or len(distinct) >= COMPLETE_BELOW:
        return ""
    return hashlib.sha256(json.dumps(distinct).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class MeaningDraft:
    """One proposed meaning. `value` is "" for the element itself, else the coded value it
    explains. `because` is the describer's one-sentence reason; `evidence` the profile text
    it was shown; `profile` the element's value fingerprint at drafting time."""

    kind: str  # label | relationship | property
    name: str
    text: str
    confidence: float = 0.6
    because: str = ""
    value: str = ""
    evidence: str = ""
    profile: str = ""


@dataclass(frozen=True)
class MeaningEvidence:
    kind: str
    note: str = ""
    by: str = ""
    at: str = ""
    template_id: str = ""


@dataclass(frozen=True)
class MeaningRecord:
    """A stored meaning. `uses` counts approved queries that used the element since the
    meaning was recorded; `uses_shown` and `example_shown` are what prompts currently show
    (they move only when meanings are consolidated, so the cached schema prompt stays
    stable between consolidations)."""

    id: str
    graph: str
    kind: str
    name: str
    text: str
    value: str = ""
    confidence: float = 0.6
    source: str = DRAFTED
    model: str = ""
    by: str = ""
    at: str = ""
    current: bool = True
    stale: bool = False
    uses: int = 0
    uses_shown: int = 0
    example_shown: str = ""
    evidence: tuple[MeaningEvidence, ...] = ()
    replaces: tuple[str, ...] = ()  # texts of the meanings this one superseded, newest first

    def shown(self) -> str:
        """The meaning as a description in a prompt: its text, a doubt marker when the
        confidence is low or its values have changed, and the consolidated usage note."""
        text = self.text
        if self.stale:
            text += " (may be out of date: the stored values changed)"
        elif self.confidence < UNSURE_BELOW:
            text += " (unsure)"
        if self.uses_shown and not self.value:
            text += f" [used in {self.uses_shown} approved "
            text += "query" if self.uses_shown == 1 else "queries"
            if self.example_shown:
                text += f', e.g. for "{self.example_shown}"'
            text += "]"
        return text


@dataclass(frozen=True)
class Use:
    """One use of a schema element by an approved query: `note` says in which role."""

    name: str  # element name as in `QueryTemplate.uses`
    note: str = ""
    value: str = ""  # a coded value the query compared the property with, if any
