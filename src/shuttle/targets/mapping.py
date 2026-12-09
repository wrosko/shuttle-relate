"""Map stores into the memory graph: snapshot each store's schema as `SchemaElement` nodes,
record which target each belongs to, a SQL target's foreign keys, and proposed join keys
between a SQL target's columns and the Relate graph. The first run of a store takes its
baseline snapshot; later runs are the drift check (`shuttle.graph.drift`): a renamed or
dropped column demotes the stored templates that use it, exactly as for a graph property.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from shuttle.graph import targets as target_map
from shuttle.graph.drift import DriftReport, check_drift
from shuttle.graph.store import Connection
from shuttle.pipeline import Graph


@dataclass(frozen=True)
class Mapped:
    """One store's schema check: the drift report and, unless dry, the map that was written."""

    name: str
    kind: str
    report: DriftReport
    joins: tuple[dict[str, Any], ...] = ()


def map_store(
    graph: Graph, ledger: Connection, *, dry_run: bool = False, relate: Graph | None = None
) -> Mapped:
    """Snapshot or drift-check one store and record its place in the map.

    `relate` is the Relate graph to look for join keys in (for a store that is not a Relate
    graph); its own schema must already be snapshotted. A dry run only reads.
    """
    kind = graph.schema.target.kind
    if graph.target is None:
        report = check_drift(graph.conn, ledger, graph.name, dry_run=dry_run)
        if not dry_run:
            target_map.record_target(ledger, graph.name, kind, graph.schema.target.dialect)
        return Mapped(graph.name, kind, report)
    elements = graph.target.live_elements()
    report = check_drift(None, ledger, graph.name, dry_run=dry_run, elements=elements)
    if dry_run:
        return Mapped(graph.name, kind, report)
    source = getattr(graph.target, "path", None)
    target_map.record_target(
        ledger, graph.name, kind, graph.schema.target.dialect,
        source=source.name if source is not None else "",
        references=graph.target.references(),
    )  # fmt: skip
    joins: list[dict[str, Any]] = []
    if relate is not None and relate.conn is not None:
        columns = [e for e in elements if e["kind"] == "property"]
        joins = target_map.propose_joins(relate.conn, ledger, relate.name, graph.name, columns)
    return Mapped(graph.name, kind, report, tuple(joins))


def map_stores(
    graphs: Sequence[Graph], ledger: Connection, *, dry_run: bool = False
) -> tuple[Mapped, ...]:
    """Map every configured store, the Relate graph(s) first so join keys can point at them."""
    ordered = sorted(graphs, key=lambda g: g.target is not None)
    relate = next((g for g in ordered if g.target is None), None)
    return tuple(map_store(g, ledger, dry_run=dry_run, relate=relate) for g in ordered)
