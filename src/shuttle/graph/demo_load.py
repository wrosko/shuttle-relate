"""Load a generated demo graph (`shuttle.demo.builder.Graph`) into a Relate store.

Bulk writes use `UNWIND $rows` batches (about 100x faster than `executemany`). Labels and
relationship types come from the generator's fixed vocabulary and are quoted; every value is a
parameter.
"""

from __future__ import annotations

from pathlib import Path

import relate

BATCH = 5000

UNIQUE_NAMES = ["Customer", "Product", "Feature", "Service", "Team", "Employee"]
INDEXES = [
    ("Contact", "email"),
    ("Employee", "email"),
    ("Ticket", "opened_at"),
    ("Incident", "started_at"),
    ("Deployment", "deployed_at"),
    ("Invoice", "issued_on"),
]


def _q(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def load_graph(g, path: Path) -> None:
    """Create constraints, indexes, nodes and relationships of `g` in a new store at `path`."""
    from shuttle.demo import builder

    c = relate.connect(database=str(path))
    try:
        for label in g.nodes:
            c.execute(
                f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{_q(label)}) REQUIRE (n.`id`) IS UNIQUE"
            )
        for label in UNIQUE_NAMES:
            c.execute(
                f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{_q(label)}) REQUIRE (n.`name`) IS UNIQUE"
            )
        for label, prop in INDEXES:
            c.execute(f"CREATE INDEX IF NOT EXISTS FOR (n:{_q(label)}) ON (n.{_q(prop)})")
        for label, rows in builder.rows_for_load(g):
            for i in range(0, len(rows), BATCH):
                c.execute(
                    f"UNWIND $rows AS r CREATE (n:{_q(label)}) SET n = r",
                    {"rows": rows[i : i + BATCH]},
                )
        for typ, sl, dl, rows in builder.rel_rows(g):
            q = (
                f"UNWIND $rows AS r MATCH (a:{_q(sl)} {{id: r.a}}), (b:{_q(dl)} {{id: r.b}}) "
                f"CREATE (a)-[x:{_q(typ)}]->(b) SET x = r.p"
            )
            for i in range(0, len(rows), BATCH):
                c.execute(q, {"rows": rows[i : i + BATCH]})
        c.commit()
    finally:
        c.close()
