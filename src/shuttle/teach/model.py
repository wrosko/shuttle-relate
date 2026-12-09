"""Contracts of teach mode. Frozen dataclasses; no provider, graph or file imports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shuttle.contracts import Question


@dataclass(frozen=True)
class TeachSettings:
    """Named knobs of teach mode. Thresholds are probabilities in [0, 1].

    `verify_min` is the registry's result-check threshold (0.7: in the registry's own
    experiment 2% of results approved at that level were wrong); the others are unmeasured
    choices sized for the context of a calling agent.
    """

    shortlist_above: int = 15  # more stored queries than this: the one-statement search first
    shortlist_top: int = 15  # stored queries the match decision then sees
    # A match the decision model gives at least this is tried, and its result is then checked
    # (the registry checks every reuse under its `verify_below`). The registry's own floor is
    # 0.9; here a rejected match costs one check and the caller writes the query, and in the
    # one measurement (docs/measurements.md, teach mode) 0.6 served more and no more wrongly.
    match_min: float = 0.6
    slice_labels: int = 5  # labels described in full in a brief (the rest by name)
    label_floor: float = 0.3  # a label scoring under this share of the best one is left out
    path_labels: int = 3  # labels the join routes are found between
    examples: int = 3  # nearest stored queries shown in a brief
    values: bool = True  # look the question's names up in the slice's text properties
    value_properties: int = 60  # at most this many properties are searched for names
    verify: bool = True  # `remember` asks one result check; without it nothing is served
    verify_min: float = 0.7  # below this p(the result answers the question): not served
    related: int = 3  # neighbouring stored queries offered with an answer from memory


@dataclass(frozen=True)
class Example:
    """A stored query near the question: what it was asked as, the query and how far to trust
    it. An unverified one is a lead, not an answer."""

    template_id: str
    question: str
    query: str
    params: tuple[tuple[str, Any], ...] = ()
    trust: str = "low"
    note: str = ""


@dataclass(frozen=True)
class JoinPath:
    """The shortest route between two labels, as a Cypher pattern in the data's direction."""

    start: str
    end: str
    pattern: str  # "(:Ticket)-[:ABOUT_FEATURE]->(:Feature)<-[:HAS_FEATURE]-(:Product)"
    hops: int = 1


@dataclass(frozen=True)
class Brief:
    """What a calling agent needs to write the query itself: the part of the schema the
    question is about (in full), the rest by name, join routes, where the question's names are
    stored, and the nearest stored queries."""

    schema: str
    labels: tuple[str, ...] = ()  # the labels described in full
    elsewhere: str = ""  # every other label and relationship, names only
    join_paths: tuple[JoinPath, ...] = ()
    values: tuple[tuple[str, Any], ...] = ()  # ("Customer.name", "Kelpie Pharma Apex")
    examples: tuple[Example, ...] = ()
    whole_schema: bool = False  # nothing narrowed it: `schema` is all of it


@dataclass(frozen=True)
class Miss:
    """`ask` in teach mode found no stored query it could serve. Nothing was written by a
    model; the caller writes the query (`run`) from the brief and may teach it (`remember`)."""

    question: Question
    brief: Brief
    detail: str = ""
    decision_ids: tuple[str, ...] = ()
    cost_usd: float = 0.0
    latency_s: float = 0.0
    answer_id: str = ""  # the recorded miss (a refused Answer node), for `explain`


@dataclass(frozen=True)
class RunError:
    """An agent-written query that did not run: nothing is recorded; the caller fixes it."""

    reason: str  # a RefusalReason value
    detail: str


@dataclass(frozen=True)
class Remembered:
    """The outcome of `remember`: whether the query is now a stored template and whether the
    registry will serve it to later questions."""

    answer_id: str
    stored: bool
    served: bool = False
    template_id: str = ""
    trust: str = "low"
    reasons: tuple[str, ...] = ()
    verified: float | None = None  # p(the result answers the question), when it was checked
    detail: str = ""
    cost_usd: float = 0.0
