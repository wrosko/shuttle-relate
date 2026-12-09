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
