"""Seed the registry with the demo's gold templates for the SQL store and the cross-store
plans: one per SQL shape (canonical question = the shape's first question), the list templates
a cross-store plan feeds, and the graph lookups that feed them. Used by tests and by
`scripts/sql_eval.py`; a write to the memory store, so it has a dry run."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from shuttle.contracts import TemplateRecord
from shuttle.graph import TemplateStore
from shuttle.graph.demo_cross import GRAPH_STEPS
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import Graph
from shuttle.registry import register_template
from shuttle.targets.demo_sql import LIST_EXAMPLE, LIST_TEMPLATES

SEEDER = "demo-gold"


def seed_templates(
    graph: Graph,
    sql: Graph,
    ledger: Ledger,
    sql_questions: Sequence[dict[str, Any]],
    cross_questions: Sequence[dict[str, Any]],
    *,
    dry_run: bool = False,
) -> dict[str, TemplateRecord]:
    """Register (approved) every gold template; returns them by shape / template name. A dry
    run registers nothing and returns {}."""
    if dry_run:
        return {}
    store = TemplateStore(ledger.conn)
    out: dict[str, TemplateRecord] = {}

    def add(key: str, where: Graph, question: str, text: str, params: dict[str, Any]) -> None:
        out[key] = register_template(
            store, where.handle, where.schema, question, text, params,
            proposed_by=SEEDER, approved_by=SEEDER,
        )  # fmt: skip

    for record in sql_questions:
        if record["shape_id"] not in out:
            add(record["shape_id"], sql, record["question"], record["sql"], record["params"])
    for name, listed in LIST_TEMPLATES.items():
        add(name, sql, listed["question"], listed["sql"], LIST_EXAMPLE)
    for record in cross_questions:
        step = record["steps"][0]
        if step["template"] not in out:
            gold = GRAPH_STEPS[step["template"]]
            add(step["template"], graph, step["question"], gold["cypher"], step["params"])
    return out
