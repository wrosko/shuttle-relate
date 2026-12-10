"""What happened while a question was matched to a stored query, kept as it happened.

A caller that wants to show how a match was found (the live session, `shuttle try`) opens
`recording()`. While it is open, each search statement over the stored queries
(`shuttle.graph.retrieval`, `shuttle.graph.teach`) adds a `SearchRun` with its hits, and the
match adds `Event`s: whether the shortlist search ran (`shuttle.retrieve`), each decision taken
(`shuttle.pipeline.Recorder`), an exact repeat and the result check (`shuttle.pipeline.ask`).
Nothing is reconstructed afterwards. With no recording open nothing is kept, and nothing about
a statement, a decision or an answer changes either way.

Pure: frozen dataclasses and a context variable; no provider, graph or file imports.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

# what a search was run for
MATCH_SHORTLIST = "match shortlist"  # narrows the stored queries the decision model is shown
BRIEF_EXAMPLES = "brief examples"  # finds nearby stored queries for a miss brief
CONCLUSION_SEARCH = "conclusion search"  # finds stored conclusions (`find`); hits are findings

# event kinds
SHORTLIST = "shortlist"  # facts: ran, templates, above, kept
DECISION = "decision"  # facts: slot, decision_id, method, options
REPEAT = "repeat"  # facts: template_id, of ("asked": these words before; "canonical")
CHECK = "check"  # facts: ran, reason, p, passed (when it ran), decision_id
FINDING_FIT = "finding fit"  # facts: finding_id, how ("same words" | "judged" | "declined"),
#   p and accepted (when judged)
FRESHNESS = "freshness"  # facts: finding_id, status, checks, changed (queries run again)


@dataclass(frozen=True)
class Hit:
    """One stored query a search statement returned: its fused rank (1 = best) and score, the
    arms that found it and, for the schema route, the element names that matched."""

    id: str
    rank: int
    score: float
    arms: tuple[str, ...] = ()
    via: tuple[str, ...] = ()


@dataclass(frozen=True)
class SearchRun:
    """One search statement as it ran: the text, its short parameter values (the question
    vector is left out), the arms it fused and what it returned."""

    purpose: str
    statement: str
    params: tuple[tuple[str, Any], ...] = ()
    arms: tuple[str, ...] = ()
    hits: tuple[Hit, ...] = ()
    ms: float = 0.0
    graph: str = ""


@dataclass(frozen=True)
class Event:
    kind: str
    facts: tuple[tuple[str, Any], ...] = ()

    def get(self, key: str, default: Any = None) -> Any:
        return dict(self.facts).get(key, default)


Record = SearchRun | Event
_LOG: ContextVar[list[Record] | None] = ContextVar("shuttle_matchlog", default=None)


@contextlib.contextmanager
def recording() -> Iterator[list[Record]]:
    """Keep what happens until the block ends; yields the list the records are added to."""
    log: list[Record] = []
    token = _LOG.set(log)
    try:
        yield log
    finally:
        _LOG.reset(token)


def active() -> bool:
    return _LOG.get() is not None


def add(record: Record) -> None:
    log = _LOG.get()
    if log is not None:
        log.append(record)


def event(kind: str, **facts: Any) -> None:
    if _LOG.get() is not None:
        add(Event(kind, tuple(facts.items())))


def search(
    purpose: str,
    statement: str,
    params: Mapping[str, Any],
    rows: list[Mapping[str, Any]],
    ms: float,
    arms: tuple[str, ...] = (),
) -> None:
    """Record one search statement (`arms`: the arms it fuses) from the rows it returned
    (`id`, `score`, `arms`, `vias`)."""
    if _LOG.get() is None:
        return
    hits = tuple(
        Hit(
            str(row["id"]),
            rank,
            float(row["score"]),
            tuple(dict.fromkeys(str(a) for a in row.get("arms") or ())),
            tuple(dict.fromkeys(str(n) for names in row.get("vias") or () for n in names or ())),
        )
        for rank, row in enumerate(rows, start=1)
    )
    shown = tuple(
        (k, v) for k, v in sorted(params.items()) if k != "qvec" and not isinstance(v, list)
    )
    vector = ("qvec", "(the question's vector)") if params.get("qvec") is not None else None
    add(
        SearchRun(
            purpose,
            statement,
            shown + ((vector,) if vector else ()),
            arms,
            hits,
            ms,
            str(params.get("graph", "")),
        )
    )
