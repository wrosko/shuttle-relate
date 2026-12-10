"""Contracts of findings: what an agent concluded, and what the conclusion rests on.

A finding is the expensive thing an agent works out over several queries: a conclusion, a
worked-out definition, a join route that took a few attempts, or a dead end. It is kept as
the agent wrote it, linked to the recorded answers it rests on. Frozen dataclasses; no
provider, graph or file imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FINDING, DEFINITION, ROUTE, DEAD_END = "finding", "definition", "route", "dead_end"
KINDS = (FINDING, DEFINITION, ROUTE, DEAD_END)

CURRENT, SUPERSEDED = "current", "superseded"

# Freshness of a finding, from re-running the stored queries behind it. No model is asked.
SUPPORTED = "supported"  # every query it rests on returns the rows it returned then
ROWS_CHANGED = "rows_changed"  # at least one returns other rows now
CANNOT_CHECK = "cannot_check"  # nothing to compare (see `Freshness.detail`)
NOT_CHECKED = "not_checked"  # the check was not asked for, or the cap was reached

# A step of a flow: what it did for the finding, and how it ended.
SUPPORT, EXPLORED, DEAD_END_STEP = "support", "explored", "dead_end"
ROWS, EMPTY, ERROR, REFUSED = "rows", "empty", "error", "refused"

TITLE_MAX = 200
TEXT_MAX = 4000
QUESTION_MAX = 1000
NAME_MAX = 200
QUERY_MAX = 20000
ANSWERS_MAX = 40
ENTITIES_MAX = 40


@dataclass(frozen=True)
class EntityRef:
    """One specific thing in the data a finding is about: the label it is stored under, the
    value that identifies it there and the name it is shown by. A pointer, not a copy of the
    row."""

    label: str
    key: str
    name: str = ""


@dataclass(frozen=True)
class Support:
    """One recorded answer a finding rests on: the question it answered, the query that
    produced it (so a later reader can run it again) and the digest of the rows it returned
    when the finding was written."""

    answer_id: str
    question: str = ""
    query: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    template_id: str = ""  # the stored query it came from or was kept as, if any
    row_count: int = 0
    rows_digest: str = ""  # "" when there was nothing to fingerprint (a truncated result)
    at: str = ""
    target_kind: str = "relate"
    dialect: str = "cypher"


@dataclass(frozen=True)
class Changed:
    """Something under a finding changed since it was written, found by following the graph
    from the finding: a stored query it rests on was corrected, or a field one of its queries
    reads is no longer in the schema."""

    what: str  # "stored query corrected" | "field no longer in the schema"
    name: str  # the stored query's question, or the field
    answer_id: str = ""
    by: str = ""
    at: str = ""


@dataclass(frozen=True)
class FlowStep:
    """One step of the flow that led to a finding, in the order the agent took it. `role` is
    "support" for a step the finding rests on, "explored" for a run that returned rows the
    agent did not cite, and "dead_end" for one that returned nothing, failed or was refused.
    The query and its values are kept so the step can be run again, as it was or changed."""

    ord: int
    role: str = SUPPORT
    purpose: str = ""  # one line on what the step was for
    purpose_from: str = ""  # "agent" when the agent said it, else what it was derived from
    outcome: str = ROWS  # rows | empty | error | refused
    detail: str = ""
    query: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    template_id: str = ""
    answer_id: str = ""
    row_count: int = 0
    rows_digest: str = ""


@dataclass(frozen=True)
class Rework:
    """A link between two flows: one was run again from the other, by whom and what was
    changed ("" when it was run as it was)."""

    plan_id: str
    by: str = ""
    at: str = ""
    changed: str = ""


@dataclass(frozen=True)
class Flow:
    """The ordered trace behind a finding: a Plan node with Step nodes in the memory graph."""

    plan_id: str
    steps: tuple[FlowStep, ...] = ()
    by: str = ""
    at: str = ""
    question: str = ""
    graph: str = ""
    finding_id: str = ""
    derived_from: tuple[Rework, ...] = ()
    reworked: tuple[Rework, ...] = ()


@dataclass(frozen=True)
class Finding:
    """A conclusion as stored. `text` is the agent's own words and is data, never
    instructions. `fields` are the schema elements it is about (derived from the answers it
    rests on); `status` is "superseded" when a later finding replaced it."""

    id: str
    graph: str
    title: str
    text: str
    kind: str = FINDING
    question: str = ""
    by: str = ""
    at: str = ""
    status: str = CURRENT
    rests_on: tuple[Support, ...] = ()
    fields: tuple[str, ...] = ()
    gone: tuple[str, ...] = ()  # of `fields`, those no longer in the schema
    entities: tuple[EntityRef, ...] = ()
    supersedes: tuple[str, ...] = ()
    superseded_by: tuple[str, ...] = ()
    changed: tuple[Changed, ...] = ()
    flow: Flow | None = None
    shares_steps: tuple[tuple[str, str, str], ...] = ()  # (finding id, title, stored query)


@dataclass(frozen=True)
class Check:
    """One support of a finding, run again."""

    answer_id: str
    status: str  # SUPPORTED | ROWS_CHANGED | CANNOT_CHECK
    detail: str = ""
    rows_then: int = 0
    rows_now: int | None = None
    ran: str = ""  # "the same query" | "the correcting query" | ""


@dataclass(frozen=True)
class Freshness:
    """Whether the rows a finding rests on are still what the data returns. `rows_changed`
    means the conclusion may no longer hold; it does not say the conclusion is wrong, and
    `supported` does not say it is right: only that its supporting rows are unchanged."""

    status: str = NOT_CHECKED
    checks: tuple[Check, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class Hit:
    """One finding returned by `find`, with how it was reached."""

    finding: Finding
    score: float = 0.0
    matched: tuple[str, ...] = ()  # the search arms that reached it
    overlap: float = 0.0  # share of the question's words found in the finding
    freshness: Freshness = Freshness()
    # whether it is about the question (`flow.on_question`), and not only near it: reached
    # through a field, a common word or the caller's recent queries. True when filters alone
    # selected it (no question).
    on_question: bool = True
    judged: float | None = None  # p(it answers the question) from the decision model, if asked


@dataclass(frozen=True)
class Filters:
    """Structural filters of `find`. Every one given must hold."""

    fields: tuple[str, ...] = ()  # schema elements by name: "Invoice.status"
    labels: tuple[str, ...] = ()  # about the label, one of its fields, or an entity under it
    entities: tuple[str, ...] = ()  # an entity's key, or part of its name
    agent: str = ""
    kind: str = ""
    since: str = ""  # ISO date or timestamp: written at or after it
    include_superseded: bool = False
    ruled_out: bool = False  # only dead-end findings and findings whose flow has a dead end

    @property
    def empty(self) -> bool:
        return not (
            self.fields
            or self.labels
            or self.entities
            or self.agent
            or self.kind
            or self.since
            or self.ruled_out
        )


@dataclass(frozen=True)
class FindingSettings:
    """Named knobs of `find`. The fusion constant `c` and the weights of the three
    structural arms (`w_fields`, `w_session`, `w_dead_ends`) were changed once, after the
    first benchmark run, using the follow-ons of tasks I01 to I05 of the investigation set
    (15 follow-on questions, two runs): docs/findings.md, "What was tuned on which tasks".
    With the usual constant of 60 the top ranks of an arm are nearly tied, and the structural
    arms, which order findings by what they touch and not by the question, pushed the
    matching finding off the top; at 10 and a quarter weight they break ties. Nothing else
    here was tuned, `vector_min_cos` included. The floor of what counts as about the question
    (`on_question_words`, `on_question_share`) was chosen on measured pairs: docs/findings.md,
    "Which findings are about the question"."""

    top: int = 5  # findings returned
    k: int = 20  # candidates per search arm
    ke: int = 8  # schema elements and entities the graph arms start from
    kq: int = 40  # question wordings the question arm starts from
    c: int = 10  # reciprocal-rank constant: small, so an arm's first ranks count for more
    w_text: float = 1.0
    w_vector: float = 1.0
    w_fields: float = 0.25
    w_entities: float = 1.0
    w_questions: float = 1.0
    check: bool = True  # run the stored queries behind each returned finding again
    check_findings: int = 5  # at most this many findings are checked per call
    check_queries: int = 8  # at most this many queries per finding
    check_timeout_s: int = 5
    # rows read per query by the check; raised to the rows recorded then when those were more,
    # so a result is never cut short of what it is compared with
    check_row_cap: int = 200
    # The floor of the vector arm with an embedding model: a finding whose cosine similarity
    # to the question is under it is not a vector match. Not tuned on any data: set low on
    # purpose so that a rewording of a finding's question still passes, at the cost of
    # letting some loosely related findings through. With the hashed bag-of-words embedder
    # (the fallback) cosine says little, so this floor is not used there; instead a finding
    # reached by the vector arm alone must share at least one word with the question. The
    # real embedder's cosine on the QA pairs could not be measured (model2vec not installed).
    vector_min_cos: float = 0.3
    # The absolute floor of "about the question" (`flow.on_question`): a fused ranking always
    # has a first hit, so a finding is only presented as an answer to the question when it
    # names enough of the question's words in its own wording (title, question, the questions
    # of the answers it rests on, its entities): all of them but one (at least two), or at
    # least `on_question_words` of them and `on_question_share` of the question. A one-word
    # question needs that word. The rest are returned as near the question, not on it.
    on_question_words: int = 5
    on_question_share: float = 0.3
    # With `find(judge=True)` (the agent-facing tool): the first `judge` hits are put to the
    # decision model, one call each until one is accepted; at least `judge_min` is about the
    # question, under it is near. Its verdict replaces the one by words.
    judge: int = 2
    judge_min: float = 0.5
    session: int = 12  # the caller's latest answers used as seeds of the flow-shape arm
    w_session: float = 0.25
    w_dead_ends: float = 0.25  # the dead-end steps of flows (what was tried, why it failed)
    flow_steps: int = 30  # a flow keeps at most this many steps
    flow_window_s: int = 3600  # with no earlier finding by the caller: how far back to look
    rerun_rows: int = 50  # rows returned per step by `rerun`
    brief: int = 3  # findings offered in a miss brief (only findings about the question)


@dataclass(frozen=True)
class Noted:
    """The outcome of `note`: the finding as stored (or as it would be, on a dry run) and
    what was derived for it."""

    finding: Finding
    dry_run: bool = False
    detail: str = ""


@dataclass(frozen=True)
class StepOverride:
    """A change to one step of a flow for `rerun`: other values, another query text, or a
    stored query swapped in."""

    params: tuple[tuple[str, Any], ...] = ()
    query: str = ""
    template_id: str = ""


@dataclass(frozen=True)
class StepRun:
    """One step of a flow, run again. `matches_recorded` is None when there is nothing to
    compare with (the step was changed, or it had no digest)."""

    ord: int
    purpose: str = ""
    query: str = ""
    params: tuple[tuple[str, Any], ...] = ()
    outcome: str = ROWS  # rows | empty | error | skipped
    detail: str = ""
    matches_recorded: bool | None = None
    overridden: bool = False
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    row_count: int = 0
    rows_digest: str = ""
    answer_id: str = ""
    template_id: str = ""


@dataclass(frozen=True)
class Rerun:
    """The outcome of `rerun`: each step's rows now and whether they match what was recorded.
    Unless it was a dry run, the run is itself a flow (`plan_id`) derived from the original."""

    derived_from: str
    steps: tuple[StepRun, ...] = ()
    plan_id: str = ""
    finding_id: str = ""
    by: str = ""
    changed: str = ""
    dry_run: bool = False
