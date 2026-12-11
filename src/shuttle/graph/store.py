"""Open a Relate store, check a query is read-only, and run it with a timeout and row cap."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

import relate

from shuttle.contracts import CompiledQuery, QueryRows, QueryTarget, ReadOnlyCheck
from shuttle.errors import (
    NotReadOnlyError,
    QueryTimeoutError,
    StoreError,
    UnsupportedTargetError,
)

Connection = relate.Connection
TARGET = QueryTarget(kind="relate", dialect="cypher")
MEMORY = ":memory:"


def connect(path: str | Path, *, read_only: bool = True, create: bool = False) -> Connection:
    """Open a Relate store. Graphs being questioned are opened read-only (the default).

    A store path must end in `.rl`. A missing store is an error unless `create` is set.
    """
    database = str(path)
    if database != MEMORY:
        if not database.endswith(".rl"):
            raise StoreError(f"a Relate store path must end in .rl: {database}")
        if not Path(database).exists() and (read_only or not create):
            raise StoreError(f"Relate store not found: {database}")
    try:
        return relate.connect(database=database, read_only=read_only)
    except relate.Error as exc:
        if "locked" in str(exc).lower():
            raise StoreError(
                f"{database} is open in another process (a Relate file admits one open "
                "connection). Stop the other shuttle process using it (`shuttle try`, `shuttle "
                "ui` or an MCP server), then run this again."
            ) from None
        raise StoreError(f"could not open Relate store {database}: {exc}") from None


def check_read_only(
    conn: Connection, query: str, params: dict[str, Any] | None = None
) -> ReadOnlyCheck:
    """Classify a query without running it. Only query type "r" passes.

    Writes ("w", "rw"), schema changes ("s") and queries that do not parse all fail; a parse
    failure is reported in `error` rather than raised.
    """
    try:
        query_type = conn.classify(query, dict(params or {})).query_type
    except relate.Error as exc:
        return ReadOnlyCheck(ok=False, query_type="", error=str(exc))
    if query_type != "r":
        kinds = {"w": "writes data", "rw": "reads and writes data", "s": "changes the schema"}
        return ReadOnlyCheck(
            ok=False,
            query_type=query_type,
            error=f"query {kinds.get(query_type, 'is not read-only')}",
        )
    return ReadOnlyCheck(ok=True, query_type="r")


def run_query(
    conn: Connection, query: CompiledQuery, *, timeout_s: int = 10, row_cap: int = 200
) -> QueryRows:
    """Run a compiled query after checking it is read-only.

    Values travel as parameters. At most `row_cap` rows are returned; `truncated` says whether
    more existed. Raises NotReadOnlyError before anything runs if the check fails,
    QueryTimeoutError past `timeout_s`, StoreError for other failures.
    """
    if query.target != TARGET:
        raise UnsupportedTargetError(
            f"cannot run a {query.target.kind}/{query.target.dialect} query on a Relate store"
        )
    params = dict(query.params)
    check = check_read_only(conn, query.text, params)
    if not check.ok:
        raise NotReadOnlyError(f"refusing to run: {check.error}")
    previous = conn.statement_timeout
    conn.statement_timeout = timeout_s
    started = time.perf_counter()
    cursor = conn.cursor()
    try:
        cursor.execute(query.text, params)
        columns = tuple(cursor.keys())
        fetched = cursor.fetchmany(row_cap + 1)
    except relate.Error as exc:
        if "timed out" in str(exc):
            raise QueryTimeoutError(f"query exceeded the {timeout_s}s statement timeout") from None
        raise StoreError(f"query failed: {exc}") from None
    finally:
        cursor.close()
        conn.statement_timeout = previous
    rows = tuple(tuple(plain(row[c]) for c in columns) for row in fetched[:row_cap])
    return QueryRows(
        columns=columns,
        rows=rows,
        truncated=len(fetched) > row_cap,
        elapsed_s=time.perf_counter() - started,
    )


def plain(value: Any) -> Any:
    """A stored value as plain JSON-friendly data (temporals become ISO strings)."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, relate.Node):
        return {"labels": list(value.labels), "properties": plain(dict(value.items()))}
    if isinstance(value, relate.Relationship):
        return {"type": value.type, "properties": plain(dict(value.items()))}
    return str(value)


def now() -> str:
    """The memory store's clock: the current UTC time as ISO text, to the microsecond."""
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
