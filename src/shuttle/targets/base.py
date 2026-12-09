"""The target seam: what shuttle needs from a store it answers questions over.

A target is one named data store (a Relate graph, a SQLite file). Everything shuttle learns
about any target lives in the one Relate memory store: the target's schema elements, the
templates that use them, the answers and the plans. This module has no store imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from shuttle.contracts import QueryRows, QueryTarget, ReadOnlyCheck, SchemaSummary


@runtime_checkable
class Target(Protocol):
    """One store. `name` is the id its schema elements, templates and plans carry in the
    memory graph (`SchemaElement.graph`, `Template.graph`). `target` says what kind of store
    it is and which dialect its queries are written in."""

    name: str
    target: QueryTarget

    @property
    def dialect(self) -> str:
        """The query dialect: "cypher" or "sql"."""
        ...

    def describe(self) -> SchemaSummary:
        """The store's schema, read from the store now."""
        ...

    def check_read_only(self, query: str, params: Mapping[str, Any] | None = None) -> ReadOnlyCheck:
        """Classify a query without running it."""
        ...

    def run(
        self, query: str, params: Mapping[str, Any] | None = None, *, timeout: int = 10,
        row_cap: int = 200,
    ) -> QueryRows:  # fmt: skip
        """Run a query after the read-only check, with a statement timeout (seconds) and a
        row cap. Values travel as parameters."""
        ...

    def values(
        self, owner: str, property: str, question: str, terms: tuple[str, ...] = (), *,
        limit: int = 8, kind: str = "node",
    ) -> tuple[Any, ...]:  # fmt: skip
        """Stored values of `owner.property` that the question may mean, best first."""
        ...

    def close(self) -> None: ...
