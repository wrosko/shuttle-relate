"""See what shuttle asks Relate: a connection that keeps the statements run through it.

`Traced(conn)` behaves like the connection it wraps and appends every executed statement,
with how long it took, to `log`. `features` names the Relate features a statement uses, read
from its text. The live session (`shuttle try`) uses both to show, for each step of an agent,
the statements behind it. Nothing here changes a statement or its result.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_WRITE = re.compile(r"\b(CREATE|MERGE|SET|DELETE|REMOVE|DROP)\b")
_SEARCH = re.compile(r"\bSEARCH\s+\w+\s+IN\s*\(\s*(FULLTEXT|VECTOR) INDEX")
_FEATURES = (
    ("full-text search", re.compile(r"SEARCH\s+\w+\s+IN\s*\(\s*FULLTEXT INDEX")),
    ("vector search", re.compile(r"SEARCH\s+\w+\s+IN\s*\(\s*VECTOR INDEX")),
    ("shortest path", re.compile(r"\bSHORTEST\b")),
    ("variable-length path", re.compile(r"\]\s*-\s*>?\s*(\+|\{\s*\d+\s*,\s*\d*\s*\})")),
)


@dataclass(frozen=True)
class Statement:
    text: str
    ms: float
    params: tuple[str, ...] = ()
    # the short string values among the parameters, as (name, value): ids, labels, names.
    # Long values (texts, vectors) are left out.
    values: tuple[tuple[str, str], ...] = ()

    @property
    def writes(self) -> bool:
        return is_write(self.text)

    @property
    def features(self) -> tuple[str, ...]:
        return features(self.text)


def is_write(text: str) -> bool:
    return bool(_WRITE.search(text))


def features(text: str) -> tuple[str, ...]:
    """The Relate features a statement's text uses, in a fixed order: index searches, and how
    many of them one statement fuses; shortest and variable-length paths."""
    found = [name for name, pattern in _FEATURES if pattern.search(text)]
    searches = len(_SEARCH.findall(text))
    if searches > 1 and "UNION" in text:
        found.append(f"{searches} searches fused by rank in one statement")
    return tuple(found)


def headline(statements: list[Statement] | tuple[Statement, ...]) -> list[Statement]:
    """The statements of a step worth reading first: the reads that use a named feature, the
    richest first, each text once. Index maintenance and bookkeeping writes are left out."""
    seen: set[str] = set()
    picked = []
    for statement in statements:
        if statement.writes or not statement.features or statement.text in seen:
            continue
        seen.add(statement.text)
        picked.append(statement)
    return sorted(picked, key=lambda s: (-len(s.features), -len(s.text)))


VALUE_CHARS = 80  # a parameter value longer than this is text, not an id or a name


def _short_values(params: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (name, value)
        for name, value in sorted(params.items())
        if isinstance(value, str) and 0 < len(value) <= VALUE_CHARS
    )


class Traced:
    """A Relate connection that remembers what was run through `execute`. `on_statement`,
    when set, is called with each statement as it finishes."""

    def __init__(self, conn: Any, on_statement: Callable[[Statement], None] | None = None):
        self._conn = conn
        self.log: list[Statement] = []
        self.on_statement = on_statement

    def _ran(self, statement: str, args: tuple[Any, ...], started: float) -> None:
        params = args[0] if args and isinstance(args[0], dict) else {}
        ran = Statement(
            statement,
            (time.perf_counter() - started) * 1000,
            tuple(sorted(params)),
            _short_values(params),
        )
        self.log.append(ran)
        if self.on_statement is not None:
            self.on_statement(ran)

    def execute(self, statement: str, *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            return self._conn.execute(statement, *args, **kwargs)
        finally:
            self._ran(statement, args, started)

    def take(self) -> list[Statement]:
        """The statements since the last `take`."""
        taken, self.log = self.log, []
        return taken

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


class Watch:
    """The statements run on a connection that `watch` instrumented."""

    def __init__(self, on_statement: Callable[[Statement], None] | None = None):
        self.log: list[Statement] = []
        self.on_statement = on_statement

    def ran(self, statement: str, params: Any, started: float) -> None:
        params = params if isinstance(params, dict) else {}
        ran = Statement(
            statement,
            (time.perf_counter() - started) * 1000,
            tuple(sorted(params)),
            _short_values(params),
        )
        self.log.append(ran)
        if self.on_statement is not None:
            self.on_statement(ran)

    def take(self) -> list[Statement]:
        taken, self.log = self.log, []
        return taken


def watch(conn: Any, on_statement: Callable[[Statement], None] | None = None) -> Watch:
    """Keep every statement run on `conn`, through `execute` or through a cursor, without
    wrapping it: the connection stays a Relate connection for code that checks its type. Each
    cursor the connection hands out reports what it executes."""
    seen = Watch(on_statement)
    make_cursor = conn.cursor

    def cursor(*args: Any, **kwargs: Any) -> Any:
        made = make_cursor(*args, **kwargs)
        execute = made.execute

        def traced(statement: str, params: Any = None, *rest: Any, **more: Any) -> Any:
            started = time.perf_counter()
            try:
                return execute(statement, params, *rest, **more)
            finally:
                seen.ran(statement, params, started)

        made.execute = traced
        return made

    conn.cursor = cursor
    return seen
