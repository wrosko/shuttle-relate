"""A schema change for the demo: rename one property on every node of a label. Only ever run
on a throwaway copy of the demo graph. Names travel as parameters."""

from __future__ import annotations

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection

_RENAME = """
MATCH (n:$($label)) WHERE n[$old] IS NOT NULL
SET n[$new] = n[$old]
REMOVE n[$old]
RETURN count(n) AS changed
"""


def rename_property(conn: Connection, label: str, old: str, new: str) -> int:
    """Move `old` to `new` on every `label` node that has it; returns how many changed."""
    try:
        return conn.execute(_RENAME, {"label": label, "old": old, "new": new}).data()[0]["changed"]
    except relate.Error as exc:
        raise StoreError(f"could not rename {label}.{old}: {exc}") from None


def label_counts(conn: Connection) -> list[tuple[str, int]]:
    """How many nodes of each label a store holds, largest first."""
    statement = (
        "MATCH (n) UNWIND labels(n) AS label "
        "RETURN label, count(*) AS nodes ORDER BY nodes DESC, label"
    )
    try:
        return [(row["label"], row["nodes"]) for row in conn.execute(statement, {}).data()]
    except relate.Error as exc:
        raise StoreError(f"could not count nodes: {exc}") from None


_PAY_LARGEST = """
MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $from})
WITH c, sum(i.amount) AS owed ORDER BY owed DESC, c.name LIMIT 1
MATCH (c)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->(i:Invoice {status: $from})
SET i.status = $to, i.paid_on = date($on)
RETURN c.name AS customer, count(i) AS invoices, owed
"""


def pay_largest_overdue(conn: Connection, on: str) -> dict | None:
    """A data change for the live session: the customer with the largest overdue balance pays
    every overdue invoice (`on` is the payment date, ISO). Returns who paid, how many invoices
    and how much, or None when nothing is overdue. Run on a working copy only."""
    try:
        rows = conn.execute(_PAY_LARGEST, {"from": "overdue", "to": "paid", "on": on}).data()
    except relate.Error as exc:
        raise StoreError(f"could not apply the payment: {exc}") from None
    return rows[0] if rows else None
