"""A Relate graph as a `Target`: the existing behaviour (`shuttle.graph`), unchanged, behind
the seam. No Cypher here."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from shuttle.contracts import CompiledQuery, QueryRows, QueryTarget, ReadOnlyCheck, SchemaSummary
from shuttle.graph.schema import read_schema
from shuttle.graph.store import TARGET, Connection, check_read_only, run_query
from shuttle.graph.values import stored_values


class RelateTarget:
    """One Relate store on an open connection."""

    target: QueryTarget = TARGET

    def __init__(self, conn: Connection, name: str = ""):
        self.conn = conn
        self.name = name

    @property
    def dialect(self) -> str:
        return self.target.dialect

    def describe(self) -> SchemaSummary:
        return read_schema(self.conn, self.name)

    def check_read_only(self, query: str, params: Mapping[str, Any] | None = None) -> ReadOnlyCheck:
        return check_read_only(self.conn, query, dict(params or {}))

    def run(
        self, query: str, params: Mapping[str, Any] | None = None, *, timeout: int = 10,
        row_cap: int = 200,
    ) -> QueryRows:  # fmt: skip
        compiled = CompiledQuery(query, dict(params or {}))
        return run_query(self.conn, compiled, timeout_s=timeout, row_cap=row_cap)

    def values(
        self, owner: str, property: str, question: str, terms: tuple[str, ...] = (), *,
        limit: int = 8, kind: str = "node",
    ) -> tuple[Any, ...]:  # fmt: skip
        return stored_values(self.conn, kind, owner, property, question, terms, limit=limit)

    def close(self) -> None:
        self.conn.close()
