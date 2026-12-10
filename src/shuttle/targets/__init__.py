"""Targets: the stores shuttle answers questions over (`Target`, a Relate graph, a SQLite file).

The functions here take a *handle*: a Relate connection (what the pipeline has always held) or
a `Target`. A Relate connection goes straight to `shuttle.graph`, exactly as before; anything
else goes through the `Target` protocol. Memory (ledger, registry, schema map, plans) is always
Relate, whatever the handle.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from shuttle.contracts import CompiledQuery, QueryRows, ReadOnlyCheck
from shuttle.errors import ConfigError, UnsupportedTargetError
from shuttle.graph import store as relate_store
from shuttle.graph.values import aliased_values as relate_aliased
from shuttle.graph.values import stored_values as relate_values
from shuttle.targets.base import Target
from shuttle.targets.relate import RelateTarget
from shuttle.targets.sqlite import SqliteTarget

__all__ = [
    "RelateTarget",
    "SqliteTarget",
    "Target",
    "check_read_only",
    "named_sql",
    "run_query",
    "stored_values",
]


def run_query(
    handle: Any, query: CompiledQuery, *, timeout_s: int = 10, row_cap: int = 200
) -> QueryRows:
    """Run a compiled query on a Relate connection or a `Target`, read-only checked, with the
    statement timeout and row cap. A query written for another kind of store is refused."""
    if isinstance(handle, relate_store.Connection):
        return relate_store.run_query(handle, query, timeout_s=timeout_s, row_cap=row_cap)
    if query.target != handle.target:
        raise UnsupportedTargetError(
            f"cannot run a {query.target.kind}/{query.target.dialect} query on the "
            f"{handle.target.kind} store {handle.name}"
        )
    return handle.run(query.text, query.params, timeout=timeout_s, row_cap=row_cap)


def check_read_only(
    handle: Any, query: str, params: Mapping[str, Any] | None = None
) -> ReadOnlyCheck:
    if isinstance(handle, relate_store.Connection):
        return relate_store.check_read_only(handle, query, dict(params or {}))
    return handle.check_read_only(query, params)


def stored_values(
    handle: Any, kind: str, owner: str, property: str, question: str,
    terms: tuple[str, ...] = (), *, limit: int = 8, aliases: bool = False,
) -> tuple[Any, ...]:  # fmt: skip
    """Stored values of one property (or column) that a question may refer to. With
    `aliases`, a Relate store also offers, after them, the values of nodes whose other text
    field the question names (`shuttle.graph.values.aliased_values`)."""
    if isinstance(handle, relate_store.Connection):
        found = relate_values(handle, kind, owner, property, question, terms, limit=limit)
        if not aliases:
            return found
        named = relate_aliased(handle, kind, owner, property, question)
        return tuple(dict.fromkeys((*found, *named)))
    return handle.values(owner, property, question, terms, limit=limit, kind=kind)


def named_sql(spec: str) -> tuple[str, Path]:
    """A `--sql` argument: `path.sqlite` or `name=path.sqlite` (the name defaults to the
    file's stem)."""
    name, _, path = spec.rpartition("=")
    if not path:
        raise ConfigError("--sql takes PATH or NAME=PATH")
    return (name or Path(path).stem), Path(path)
