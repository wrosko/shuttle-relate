"""What the live session reads from the memory graph and writes to its copy of the data.

`summary` is two statements over the memory: the stored queries with how often each was
served and to whom, and the stored conclusions with what they rest on. `apply` runs one write
statement on a data store the session opened for writing; it is only ever a working copy.
"""

from __future__ import annotations

from typing import Any

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection

QUERIES = """
MATCH (t:Template)
RETURN t.id AS id, t.canonical AS question, t.proposed_by AS written_by, t.at AS at,
       t:Servable AS served,
       COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS answers,
       COLLECT { MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer)-[:ASKED_BY]->(g:Agent)
                 RETURN DISTINCT g.name ORDER BY g.name } AS agents,
       COLLECT { MATCH (n:Template)-[:CORRECTS]->(t) RETURN n.id } AS corrected_by,
       COUNT { (:Evidence {kind: 'contradiction'})-[:ABOUT]->(t) } AS contradictions
ORDER BY at, id
"""

FINDINGS = """
MATCH (f:Finding)
RETURN f.id AS id, f.title AS title, f.kind AS kind, f.at AS at,
       COLLECT { MATCH (f)-[:WRITTEN_BY]->(g:Agent) RETURN g.name } AS by,
       COUNT { (f)-[:RESTS_ON]->(:Answer) } AS rests_on,
       COLLECT { MATCH (n:Finding)-[:SUPERSEDES]->(f) RETURN n.id } AS superseded_by
ORDER BY at, id
"""

SIZE = """
MATCH (n)
RETURN count(n) AS nodes, COUNT { ()-[]->() } AS relationships
"""


def summary(conn: Connection) -> dict[str, Any]:
    """The memory in three statements: its size, its stored queries, its stored conclusions."""
    try:
        size = conn.execute(SIZE).data()
        queries = conn.execute(QUERIES).data()
        findings = conn.execute(FINDINGS).data()
    except relate.Error as exc:
        raise StoreError(f"could not read the memory graph: {exc}") from None
    return {
        "nodes": size[0]["nodes"] if size else 0,
        "relationships": size[0]["relationships"] if size else 0,
        "queries": queries,
        "findings": findings,
    }


def apply(conn: Connection, statement: str, params: dict[str, Any] | None = None) -> list[dict]:
    """Run one statement that may write, on a store opened for writing; its rows."""
    try:
        return conn.execute(statement, params or {}).data()
    except relate.Error as exc:
        raise StoreError(f"the change was not applied: {' '.join(str(exc).split())}") from None
