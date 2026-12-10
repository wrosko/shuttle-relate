"""See what shuttle asks Relate: a connection that keeps the statements run through it.

`Traced(conn)` behaves like the connection it wraps and appends every executed statement,
with how long it took, to `log`. `features` names the Relate features a statement uses, read
from its text. The live session (`shuttle try`) uses both to show, for each step of an agent,
the statements behind it. Nothing here changes a statement or its result.
"""

from __future__ import annotations

import re
import time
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


class Traced:
    """A Relate connection that remembers what was run through `execute`."""

    def __init__(self, conn: Any):
        self._conn = conn
        self.log: list[Statement] = []

    def execute(self, statement: str, *args: Any, **kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            return self._conn.execute(statement, *args, **kwargs)
        finally:
            params = args[0] if args and isinstance(args[0], dict) else {}
            self.log.append(
                Statement(statement, (time.perf_counter() - started) * 1000, tuple(sorted(params)))
            )

    def take(self) -> list[Statement]:
        """The statements since the last `take`."""
        taken, self.log = self.log, []
        return taken

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)
