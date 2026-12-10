"""What the live session reads from the memory graph and writes to its copy of the data.

`summary` is two statements over the memory: the stored queries with how often each was
served and to whom (answers served to agents; an answer recomputed after a correction,
`RECOMPILED_FROM`, was not served and is not counted), and the stored conclusions with what
they rest on. `memory_graph` is the memory as the page draws it: the nodes of seven labels
and the relationships between them. `apply` runs one write statement on a data store the
session opened for writing; it is only ever a working copy.
"""

from __future__ import annotations

from typing import Any

import relate

from shuttle.errors import StoreError
from shuttle.graph.store import Connection, plain

QUERIES = """
MATCH (t:Template)
RETURN t.id AS id, t.canonical AS question, t.proposed_by AS written_by, t.at AS at,
       t:Servable AS served,
       COUNT { MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)
               WHERE NOT EXISTS { (a)-[:RECOMPILED_FROM]->(:Answer) } } AS answers,
       COLLECT { MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)-[:ASKED_BY]->(g:Agent)
                 WHERE NOT EXISTS { (a)-[:RECOMPILED_FROM]->(:Answer) }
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


# The labels the page draws one node each for. Everything else in the memory (the data's
# schema held as a graph, each judgment, the steps of a conclusion) is counted, not drawn.
DRAWN = ("Agent", "Question", "Answer", "Query", "Template", "Finding", "Evidence")
# Question-[:COMPILED_TO]->Query repeats Question-[:GOT]->Answer-[:FROM_QUERY]->Query.
NOT_DRAWN = ("COMPILED_TO",)

_NODES = {
    "Agent": "MATCH (n:Agent) RETURN 'agent:' + n.name AS id, n.name AS name",
    "Question": "MATCH (n:Question) RETURN n.id AS id, n.text AS text, n.at AS at",
    "Answer": """
MATCH (n:Answer)
RETURN n.id AS id, n.status AS status, n.row_count AS row_count, n.path AS path,
       n.trust AS trust, n.columns AS columns, n.refusal_reason AS refusal_reason, n.at AS at,
       COUNT { (n)-[:USED]->(:Decision) } AS judgments
""",
    "Query": """
MATCH (n:Query)
RETURN n.id AS id, n.text AS text, n.params AS params, n.source AS source, n.at AS at
""",
    "Template": """
MATCH (n:Template)
RETURN n.id AS id, n.canonical AS question, n.text AS text, n.proposed_by AS written_by,
       n.description AS description, n.at AS at, n:Servable AS served,
       COLLECT { MATCH (n)-[:USES]->(s:SchemaElement) RETURN s.name ORDER BY s.name } AS uses,
       COUNT { (m:Template)-[:CORRECTS]->(n) } AS corrected,
       COUNT { (:Evidence {kind: 'contradiction'})-[:ABOUT]->(n) } AS contradictions
""",
    "Finding": """
MATCH (n:Finding)
RETURN n.id AS id, n.title AS title, n.text AS text, n.question AS question, n.at AS at,
       COUNT { (m:Finding)-[:SUPERSEDES]->(n) } AS superseded,
       COLLECT { MATCH (n)-[:REACHED_BY]->(:Plan)-[:FLOW_STEP]->(s:Step)
                 RETURN s.text ORDER BY s.ord } AS steps
""",
    "Evidence": """
MATCH (n:Evidence)
RETURN n.id AS id, n.kind AS kind, n.by AS by, n.note AS note, n.at AS at
""",
}

_EDGES = """
MATCH (a)-[r]->(b)
WHERE any(l IN labels(a) WHERE l IN $labels) AND any(l IN labels(b) WHERE l IN $labels)
  AND NOT type(r) IN $skip
RETURN coalesce(a.id, 'agent:' + a.name) AS start, type(r) AS type,
       coalesce(b.id, 'agent:' + b.name) AS end
"""

_FOLDED = """
MATCH (n) WHERE none(l IN labels(n) WHERE l IN $labels)
UNWIND labels(n) AS label
RETURN label, count(*) AS nodes ORDER BY nodes DESC, label
"""


def memory_graph(conn: Connection) -> dict[str, Any]:
    """The memory as a graph to draw: `nodes` (id, label and that label's properties, oldest
    first), `edges` (start, type, end) between them, and `folded`, the count of nodes of every
    label that is not drawn."""
    nodes: list[dict[str, Any]] = []
    try:
        for label in DRAWN:
            for row in conn.execute(_NODES[label]).data():
                nodes.append({"label": label} | {k: plain(v) for k, v in row.items()})
        params = {"labels": list(DRAWN), "skip": list(NOT_DRAWN)}
        edges = conn.execute(_EDGES, params).data()
        folded = conn.execute(_FOLDED, {"labels": [*DRAWN, "Servable"]}).data()
    except relate.Error as exc:
        raise StoreError(f"could not read the memory graph: {exc}") from None
    nodes.sort(key=lambda n: (str(n.get("at", "")), DRAWN.index(n["label"]), str(n["id"])))
    return {
        "nodes": nodes,
        "edges": sorted(
            ({"start": e["start"], "type": e["type"], "end": e["end"]} for e in edges),
            key=lambda e: (e["start"], e["type"], e["end"]),
        ),
        "folded": {row["label"]: row["nodes"] for row in folded},
    }


def apply(conn: Connection, statement: str, params: dict[str, Any] | None = None) -> list[dict]:
    """Run one statement that may write, on a store opened for writing; its rows."""
    try:
        return conn.execute(statement, params or {}).data()
    except relate.Error as exc:
        raise StoreError(f"the change was not applied: {' '.join(str(exc).split())}") from None
