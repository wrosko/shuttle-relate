"""Contracts of the live session. No provider, graph or file imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shuttle.graph.trace import Statement

# How an exchange got its answer, for the closing line.
FROM_MEMORY = "from memory"
FROM_FINDING = "from a stored conclusion"
WORKED_OUT = "worked out now"
NOT_ANSWERED = "not answered"
# The agent answered, but on nothing from the data or the memory: `ask` refused (the schema
# does not hold it), no query of its own ran and no stored conclusion was about the question.
REFUSED = "refused"


@dataclass(frozen=True)
class Step:
    """One tool call of the agent and what came back."""

    tool: str
    args: dict[str, Any]
    data: dict[str, Any] | None  # the tool's JSON result; None when it failed
    text: str = ""  # the raw result text (the error line when it failed)
    error: bool = False
    seconds: float = 0.0
    at: float = 0.0  # seconds since the question was asked, when the call returned
    statements: tuple[Statement, ...] = ()  # run on the memory graph during the call
    data_statements: tuple[Statement, ...] = ()  # run on the data during the call
    judgment_usd: float = 0.0  # what shuttle's decision model cost during the call
    judgments: int = 0
    # what the match did during the call, as it happened (`shuttle.matchlog`): the search
    # statements with their hits, whether the shortlist ran, the decisions, a repeat, the check
    observed: tuple[Any, ...] = ()
    # arguments the session filled in that the agent left out ({arg: value}): a `note` that
    # redoes a conclusion flagged out of date gets that conclusion as `supersedes`
    supplied: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        return str((self.data or {}).get("status", "")) if not self.error else "error"


@dataclass
class Exchange:
    """One question to one agent: its steps, its answer and what it cost."""

    who: str
    question: str
    steps: list[Step] = field(default_factory=list)
    says: list[str] = field(default_factory=list)  # what the agent said between tool calls
    answer: str = ""
    failure: str = ""  # why there is no answer: a stop reason, the turn cap, the budget
    seconds: float = 0.0
    turns: int = 0
    reminded: bool = False
    agent_usd: float = 0.0
    judgment_usd: float = 0.0

    @property
    def cost_usd(self) -> float:
        return self.agent_usd + self.judgment_usd

    def last(self, tool: str, status: str = "") -> Step | None:
        for step in reversed(self.steps):
            if step.tool == tool and not step.error and (not status or step.status == status):
                return step
        return None

    @property
    def source(self) -> str:
        """Where the answer came from, read off the steps. A `find` counts only when it found a
        conclusion about the question (status `found`); one that returned only conclusions
        near the question (`none`, with `nearby`) is not what the answer rests on."""
        if not self.answer:
            return NOT_ANSWERED
        if any(s.tool == "run" and s.status == "ran" for s in self.steps):
            return WORKED_OUT
        if self.last("ask", "answered"):
            return FROM_MEMORY
        if self.last("find", "found"):
            return FROM_FINDING
        if self.last("ask", "refused"):
            return REFUSED
        return NOT_ANSWERED if not self.steps else WORKED_OUT

    @property
    def template_id(self) -> str:
        """The stored query this exchange was answered from, or taught."""
        for tool, status in (("remember", "remembered"), ("ask", "answered")):
            step = self.last(tool, status)
            if step and (step.data or {}).get("template_id"):
                return str(step.data["template_id"])
        return ""

    @property
    def answer_id(self) -> str:
        """The answer a `/why` starts from: the one served from memory, else the last run."""
        for tool, status in (("ask", "answered"), ("run", "ran")):
            step = self.last(tool, status)
            if step and (step.data or {}).get("answer_id"):
                return str(step.data["answer_id"])
        return ""


@dataclass(frozen=True)
class TourStep:
    """One suggested step: a question for an agent, or a session command."""

    kind: str  # "ask" or a command name: "why", "change", "correct"
    text: str = ""  # the question, or the command's argument
    who: str = ""
    look_for: str = ""  # one line on what this step shows
    # for "correct": (a word in the stored query, what to say) pairs; the first match is used
    when: tuple[tuple[str, str], ...] = ()
    shows: str = ""  # the heading this step is listed under on the page
    label: str = ""  # for a command step, the page's short label ("The largest debtor pays")
    caption: str = ""  # the page's line under the question: at most eight words


# The headings of the page's "More to try" list, in the order it shows them: what each
# question should do against the memory the tour (or an earlier item) left behind.
TRY_HEADINGS = ("Other words", "Other value", "Near miss", "New", "Limits")


@dataclass(frozen=True)
class Try:
    """One question of "More to try": a further question for this data, under a heading that
    says what should happen (`TRY_HEADINGS`), checked live like the tour (docs/session.md)."""

    heading: str
    text: str
    who: str  # who asks it: never the asker that taught the question it depends on
    # the exact text of the question it depends on: a tour step, an example question of
    # `Tour.more` or an earlier item; "" when it depends on nothing
    after: str = ""
    short: str = ""  # that question in a few words, for the page's "after: ..." hint


@dataclass(frozen=True)
class Change:
    """A prepared change to the working copy of the data, for `/change`."""

    name: str
    says: str  # what it does, in one line


@dataclass(frozen=True)
class Edit:
    """A change the page offers on one record of the session's working copy."""

    name: str  # a key of `tours.EDITS`
    label: str  # the records it applies to
    says: str  # the button: "Mark paid"
    field: str = ""  # with `done`: a record whose `field` is `done` has it applied already
    done: str = ""
    prefix: str = ""  # a record whose key starts with this cannot take it


@dataclass(frozen=True)
class Tour:
    data: str  # the data set's name
    about: str  # one line on the data
    steps: tuple[TourStep, ...]
    change: Change | None = None
    edit: Edit | None = None
    title: str = ""  # what the page calls the data: "the company's data"
    more: tuple[str, ...] = ()  # other questions that work on this data, offered on the page
    tries: tuple[Try, ...] = ()  # "More to try": further questions, grouped by what should happen
    # (a heading of `TourStep.shows`, one short line on what to watch on the page) pairs
    watch: tuple[tuple[str, str], ...] = ()
