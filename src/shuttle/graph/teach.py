"""Memory-graph queries for teach mode: the schema as a graph, phrasings, and what agents taught.

    (:SchemaElement {kind:'label'})-[:JOINS {type}]->(:SchemaElement {kind:'label'})
                                  one edge per (start label, relationship type, end label) of
                                  the data graph, in the data relationship's direction: the join
                                  route between two labels is a `SHORTEST` path over these edges
    (:SchemaMap {graph, fingerprint, digest, at})   which schema the map was written from
    (:Question)-[:PHRASING_OF]->(:Template)         every wording that led to a stored query
    (:Query)-[:TOUCHES]->(:SchemaElement)           elements an agent-written query used
    (:Answer)-[:ASKED_BY]->(:Agent {name})          who ran an agent-written query, or who
                                                    asked, when the caller gave its id

`SchemaElement` keys are the registry's (`graph|kind|name`), so the map, a template's `USES`
edges and drift snapshots land on the same nodes. Retrieval is one statement: full-text and
vector search over the wordings people used (`Question.text`, `Question.e`) and over the
templates themselves, plus the schema-element route, fused by reciprocal rank. Every value is a
parameter.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable, Sequence
from typing import Any

import relate

from shuttle import matchlog
from shuttle.contracts import SchemaSummary, _digest
from shuttle.errors import RegistryError
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, element_key
from shuttle.graph.retrieval import DEFAULT_DIMS, element_text, lucene_text
from shuttle.graph.store import Connection

QUESTION_TEXT, QUESTION_VECTOR = "question_text", "question_vec"
MAX_HOPS = 4

_FULLTEXT = (
    "CREATE FULLTEXT INDEX question_text IF NOT EXISTS FOR (n:Question) ON EACH [n.text] "
    "OPTIONS {indexConfig: {`fulltext.analyzer`: 'english'}}"
)
_VECTOR = (
    "CREATE VECTOR INDEX question_vec IF NOT EXISTS FOR (n:Question) ON (n.e) OPTIONS "
    "{{indexConfig: {{`vector.dimensions`: {dims}, `vector.similarity_function`: 'cosine'}}}}"
)
_MAPPED = "MATCH (m:SchemaMap {graph: $graph}) RETURN m.digest AS digest"
_MAP_ELEMENTS = """
UNWIND $elements AS el
MERGE (e:SchemaElement {key: el.key})
ON CREATE SET e.graph = $graph, e.kind = el.kind, e.name = el.name
SET e.type = el.type, e.description = el.description, e.text = el.text,
    // values a drift snapshot sampled stay: rename inference compares against them
    e.values = CASE WHEN size(coalesce(e.values, [])) > 0 THEN e.values ELSE el.values END
WITH e, el WHERE el.owner_key IS NOT NULL
MATCH (owner:SchemaElement {key: el.owner_key})
MERGE (e)-[:PROPERTY_OF]->(owner)
"""
_MAP_JOINS = """
UNWIND $joins AS j
MATCH (a:SchemaElement {key: j.start}), (b:SchemaElement {key: j.end})
MERGE (a)-[:JOINS {type: j.type}]->(b)
"""
_MAP_DONE = """
MERGE (m:SchemaMap {graph: $graph})
SET m.fingerprint = $fingerprint, m.digest = $digest, m.at = $at
"""
_SEARCH_ELEMENTS = """
MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $k) SCORE AS s
WHERE e.graph = $graph AND coalesce(e.present, true)
RETURN e.kind AS kind, e.name AS name, s AS score
ORDER BY s DESC, name
"""
_JOIN_PATHS = f"""
UNWIND $pairs AS pair
MATCH (a:SchemaElement {{key: pair[0]}}), (b:SchemaElement {{key: pair[1]}})
MATCH p = SHORTEST 1 (a)-[:JOINS]-{{1,{MAX_HOPS}}}(b)
RETURN a.name AS start, b.name AS end, [n IN nodes(p) | n.name] AS labels,
       [r IN relationships(p) | [startNode(r).name, r.type, endNode(r).name]] AS hops
"""
_LINK_PHRASING = """
MATCH (q:Question {id: $question_id}), (t:Template {id: $template_id})
MERGE (q)-[:PHRASING_OF]->(t)
"""
_PHRASINGS = """
MATCH (q:Question)-[:PHRASING_OF]->(t:Template {id: $template_id})
RETURN q.text AS text ORDER BY q.at, q.id
"""
_STALE_PHRASINGS = """
MATCH (q:Question)-[:PHRASING_OF]->(:Template)
WHERE q.embedding_model IS NULL OR q.embedding_model <> $model
RETURN DISTINCT q.id AS id, q.text AS text ORDER BY id
"""
_ALL_PHRASINGS = """
MATCH (q:Question)-[:PHRASING_OF]->(:Template)
RETURN DISTINCT q.id AS id, q.text AS text ORDER BY id
"""
_SET_PHRASINGS = """
UNWIND $rows AS r
MATCH (q:Question {id: r.id})
SET q.e = vector(r.e, $dims, FLOAT32), q.embedding_model = $model
"""
_PHRASING_MODELS = (
    "MATCH (q:Question) WHERE q.embedding_model IS NOT NULL "
    "RETURN DISTINCT q.embedding_model AS model ORDER BY model"
)
_SHOW = "SHOW INDEXES"

# The five arms of the one-statement search. `$all` also admits templates the registry does
# not serve (used to find examples for a caller that will write its own query).
_ARM_TEMPLATE_TEXT = """
  MATCH (t:Template) SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k) SCORE AS s
  WHERE t.graph = $graph AND ($all OR t:Servable)
  WITH t ORDER BY s DESC
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_bm25 / ($c + r + 1) AS part, 'text' AS arm, [] AS via
"""
_ARM_TEMPLATE_VECTOR = """
  MATCH (t:Template) SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k) SCORE AS s
  WHERE t.graph = $graph AND ($all OR t:Servable)
  WITH t ORDER BY s DESC
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_vec / ($c + r + 1) AS part, 'vector' AS arm, [] AS via
"""
_ARM_ELEMENTS = """
  MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $ke) SCORE AS es
  MATCH (t:Template)-[:USES]->(e)
  WHERE t.graph = $graph AND ($all OR t:Servable)
  WITH t, sum(es) AS g, collect(e.name) AS names ORDER BY g DESC LIMIT $k
  WITH collect(t) AS ts, collect(names) AS found
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_graph / ($c + r + 1) AS part, 'graph' AS arm, found[r] AS via
"""
_ARM_PHRASING_TEXT = """
  MATCH (q:Question) SEARCH q IN (FULLTEXT INDEX question_text FOR $qtext LIMIT $kq) SCORE AS s
  WHERE q.graph = $graph
  MATCH (q)-[:PHRASING_OF]->(t:Template)
  WHERE $all OR t:Servable
  WITH t, max(s) AS best ORDER BY best DESC LIMIT $k
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_phrasing / ($c + r + 1) AS part, 'wording text' AS arm, [] AS via
"""
_ARM_PHRASING_VECTOR = """
  MATCH (q:Question) SEARCH q IN (VECTOR INDEX question_vec FOR $qvec LIMIT $kq) SCORE AS s
  WHERE q.graph = $graph
  MATCH (q)-[:PHRASING_OF]->(t:Template)
  WHERE $all OR t:Servable
  WITH t, max(s) AS best ORDER BY best DESC LIMIT $k
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_phrasing / ($c + r + 1) AS part, 'wording vector' AS arm, [] AS via
"""
_FUSE = """
WITH t, sum(part) AS score, collect(arm) AS arms, collect(via) AS vias
RETURN t.id AS id, score, arms, vias
ORDER BY score DESC, id
LIMIT $top
"""
_TEXT_ARMS = (_ARM_TEMPLATE_TEXT, _ARM_ELEMENTS, _ARM_PHRASING_TEXT)
_VECTOR_ARMS = (_ARM_TEMPLATE_VECTOR, _ARM_PHRASING_VECTOR)
SEARCH = "CALL {" + "\n  UNION ALL\n".join((*_TEXT_ARMS, *_VECTOR_ARMS)) + "}" + _FUSE
SEARCH_NO_VECTOR = "CALL {" + "\n  UNION ALL\n".join(_TEXT_ARMS) + "}" + _FUSE

# Stored queries that share schema elements with one template, closest first (Jaccard overlap
# of the elements they use).
_RELATED = """
MATCH (t:Template {id: $id})-[:USES]->(e:SchemaElement)<-[:USES]-(o:Template)
WHERE o.id <> t.id AND o.graph = t.graph AND ($all OR o:Servable)
WITH t, o, count(DISTINCT e) AS shared, collect(DISTINCT e.name) AS via
WITH o, shared, via,
     toFloat(shared) / (COUNT { (t)-[:USES]->() } + COUNT { (o)-[:USES]->() } - shared) AS overlap
RETURN o.id AS id, o.canonical AS question, shared, overlap, via[..5] AS via
ORDER BY overlap DESC, shared DESC, id
LIMIT $limit
"""
_LINK_TOUCHES = """
MATCH (x:Query {id: $query_id})
UNWIND $keys AS key
MATCH (e:SchemaElement {key: key})
MERGE (x)-[:TOUCHES]->(e)
"""
_LINK_AGENT = """
MATCH (a:Answer {id: $answer_id})
MERGE (g:Agent {name: $name})
MERGE (a)-[:ASKED_BY]->(g)
"""
_ANSWER_AGENT = "MATCH (:Answer {id: $answer_id})-[:ASKED_BY]->(g:Agent) RETURN g.name AS name"
_TAUGHT = """
MATCH (t:Template) WHERE t.graph = $graph AND t.proposed_by STARTS WITH 'agent:'
OPTIONAL MATCH (x:Query)-[:INSTANCE_OF]->(t)
WHERE NOT EXISTS { MATCH (x)<-[:FROM_QUERY]-(:Answer)-[:RECOMPILED_FROM]->(:Answer) }
WITH t, count(x) AS served
RETURN t.id AS id, t.canonical AS question, t.proposed_by AS taught_by, served,
       COUNT { (:Question)-[:PHRASING_OF]->(t) } AS phrasings
ORDER BY served DESC, id
"""


def _run(conn: Connection, statement: str, params: dict[str, Any] | None = None) -> list[Any]:
    try:
        return conn.execute(statement, params or {}).data()
    except relate.Error as exc:
        raise RegistryError(f"memory statement failed: {exc}") from None


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


# --------------------------------------------------------------------------- the schema map


def schema_rows(schema: SchemaSummary) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The schema as memory-graph rows: one element per label, relationship type and property
    (with its search text), and one join per (start label, type, end label). Pure."""
    graph = schema.graph
    elements: list[dict[str, Any]] = []

    def add(kind: str, name: str, type_name: str, description: str, values: Sequence[Any],
            owner_key: str | None) -> None:  # fmt: skip
        shown = [str(v) for v in values]
        elements.append(
            {
                "key": element_key(graph, kind, name),
                "kind": kind,
                "name": name,
                "type": type_name,
                "description": description,
                "values": shown,
                "text": element_text(name, shown, description),
                "owner_key": owner_key,
            }
        )

    for node in schema.nodes:
        add(LABEL, node.label, "", node.description, (), None)
    for rel in schema.relationships:
        add(RELATIONSHIP, rel.type, "", rel.description, (), None)
    for kind, owners in ((LABEL, schema.nodes), (RELATIONSHIP, schema.relationships)):
        for owner in owners:
            name = owner.label if kind == LABEL else owner.type
            for prop in owner.properties:
                add(PROPERTY, f"{name}.{prop.name}", prop.type, prop.description,
                    prop.values, element_key(graph, kind, name))  # fmt: skip
    labels = set(schema.labels)
    joins = [
        {"start": element_key(graph, LABEL, start), "end": element_key(graph, LABEL, end),
         "type": rel.type}
        for rel in schema.relationships
        for start, end in rel.endpoints
        if start in labels and end in labels
    ]  # fmt: skip
    return elements, joins


def map_schema(conn: Connection, schema: SchemaSummary) -> bool:
    """Write the schema into the memory graph as elements and `JOINS` edges, once per schema
    text (descriptions and sampled values included). Returns whether anything was written."""
    digest = _digest("schema-map", schema.fingerprint, schema.describe())
    known = _run(conn, _MAPPED, {"graph": schema.graph})
    if known and known[0]["digest"] == digest:
        return False
    elements, joins = schema_rows(schema)
    _run(conn, _MAP_ELEMENTS, {"graph": schema.graph, "elements": elements})
    if joins:
        _run(conn, _MAP_JOINS, {"joins": joins})
    _run(conn, _MAP_DONE, {"graph": schema.graph, "fingerprint": schema.fingerprint,
                           "digest": digest, "at": _now()})  # fmt: skip
    return True


def search_elements(
    conn: Connection, graph: str, question: str, k: int = 24
) -> tuple[tuple[str, str, float], ...]:
    """(kind, name, score) of the schema elements whose names, meanings or stored values the
    question's words match, best first. Needs the `el_text` index (`retrieval.ensure_indexes`)."""
    rows = _run(conn, _SEARCH_ELEMENTS, {"graph": graph, "qtext": lucene_text(question), "k": k})
    return tuple((row["kind"], row["name"], float(row["score"])) for row in rows)


def join_paths(
    conn: Connection, graph: str, pairs: Sequence[tuple[str, str]]
) -> tuple[dict[str, Any], ...]:
    """The shortest join route between each pair of labels, over the schema map: `labels` in
    path order and `hops` as (start label, relationship type, end label) in the data's
    direction. A pair with no route within the hop limit is left out."""
    if not pairs:
        return ()
    keyed = [[element_key(graph, LABEL, a), element_key(graph, LABEL, b)] for a, b in pairs]
    rows = _run(conn, _JOIN_PATHS, {"pairs": keyed})
    return tuple(
        {"start": r["start"], "end": r["end"], "labels": list(r["labels"]),
         "hops": [tuple(h) for h in r["hops"]]}
        for r in rows
    )  # fmt: skip


# --------------------------------------------------------------------------- phrasings


def link_phrasing(conn: Connection, question_id: str, template_id: str) -> None:
    """Record that this wording led to this stored query."""
    _run(conn, _LINK_PHRASING, {"question_id": question_id, "template_id": template_id})


def phrasings(conn: Connection, template_id: str) -> tuple[str, ...]:
    return tuple(r["text"] for r in _run(conn, _PHRASINGS, {"template_id": template_id}))


def ensure_indexes(conn: Connection, dims: int = DEFAULT_DIMS) -> None:
    """The full-text and vector indexes over question wordings (idempotent)."""
    _run(conn, _FULLTEXT)
    _run(conn, _VECTOR.format(dims=int(dims)))


def index_phrasings(
    conn: Connection,
    embed: Callable[[Sequence[str]], Sequence[Sequence[float]]],
    embedding_model: str,
    dims: int = DEFAULT_DIMS,
    *,
    force: bool = False,
) -> int:
    """Embed the wordings linked to a template that have no vector from this model yet (every
    one with `force`)."""
    stale = stale_phrasings(conn, embedding_model, force=force)
    if not stale:
        return 0
    vectors = embed([r["text"] for r in stale])
    if len(vectors) != len(stale) or any(len(v) != dims for v in vectors):
        raise RegistryError(f"the embedder must return {dims}-dimensional vectors")
    rows = [
        {"id": r["id"], "e": [float(x) for x in vector]}
        for r, vector in zip(stale, vectors, strict=True)
    ]
    _run(conn, _SET_PHRASINGS, {"rows": rows, "dims": dims, "model": embedding_model})
    return len(rows)


def stale_phrasings(
    conn: Connection, embedding_model: str, *, force: bool = False
) -> list[dict[str, Any]]:
    """The wordings (id, text) without a vector from this model (all of them with `force`)."""
    if force:
        return _run(conn, _ALL_PHRASINGS)
    return _run(conn, _STALE_PHRASINGS, {"model": embedding_model})


def phrasing_state(conn: Connection) -> dict[str, Any]:
    """Which phrasing indexes exist and the one embedding model their vectors share (None
    when there are none or they mix models)."""
    present = {row["name"] for row in _run(conn, _SHOW)}
    models = [row["model"] for row in _run(conn, _PHRASING_MODELS)]
    return {
        "fulltext": QUESTION_TEXT in present,
        "vector": QUESTION_VECTOR in present,
        "embedding_model": models[0] if len(models) == 1 else None,
    }


def search_templates(
    conn: Connection,
    graph: str,
    question: str,
    qvec: Sequence[float] | None,
    *,
    servable_only: bool = True,
    k: int = 30,
    kq: int = 60,
    ke: int = 8,
    c: int = 60,
    top: int = 10,
    w_bm25: float = 1.0,
    w_vec: float = 1.0,
    w_graph: float = 0.5,
    w_phrasing: float = 1.0,
    purpose: str = "",
) -> tuple[tuple[str, float], ...]:
    """(template id, fused score), best first, from one statement: full-text and vector search
    over the templates and over every wording that led to one, plus the schema-element route.
    With `qvec` None the vector arms are left out. `purpose` names the search for an open
    `shuttle.matchlog` recording, which also gets the arms that found each template."""
    params: dict[str, Any] = {
        "graph": graph, "qtext": lucene_text(question), "all": not servable_only,
        "k": k, "kq": kq, "ke": ke, "c": c, "top": top,
        "w_bm25": w_bm25, "w_graph": w_graph, "w_phrasing": w_phrasing,
    }  # fmt: skip
    if qvec is not None:
        params["qvec"] = [float(x) for x in qvec]
        params["w_vec"] = w_vec
    statement = SEARCH if qvec is not None else SEARCH_NO_VECTOR
    started = time.perf_counter()
    rows = _run(conn, statement, params)
    elapsed = (time.perf_counter() - started) * 1000
    arms = ("text", "graph", "wording text")
    if qvec is not None:
        arms += ("vector", "wording vector")
    matchlog.search(purpose, statement, params, rows, elapsed, arms)
    return tuple((row["id"], float(row["score"])) for row in rows)


# --------------------------------------------------------------------------- what agents did


def related(
    conn: Connection, template_id: str, *, limit: int = 3, servable_only: bool = True
) -> tuple[dict[str, Any], ...]:
    """Stored queries that share schema elements with this one, closest first."""
    rows = _run(conn, _RELATED, {"id": template_id, "limit": limit, "all": not servable_only})
    return tuple(
        {"template_id": r["id"], "question": r["question"], "shared": r["shared"],
         "overlap": round(float(r["overlap"]), 3), "via": list(r["via"])}
        for r in rows
    )  # fmt: skip


def link_run(
    conn: Connection, graph: str, answer_id: str, query_id: str, agent: str,
    elements: Sequence[tuple[str, str]],
) -> None:  # fmt: skip
    """Attribute an agent-written query's answer to the agent and link the query to the schema
    elements it used (`elements`: (kind, name) pairs)."""
    _run(conn, _LINK_AGENT, {"answer_id": answer_id, "name": agent})
    keys = [element_key(graph, kind, name) for kind, name in elements]
    if keys:
        _run(conn, _LINK_TOUCHES, {"query_id": query_id, "keys": keys})


def link_asker(conn: Connection, answer_id: str, agent: str) -> None:
    """Record which agent an answer was given to: `(:Answer)-[:ASKED_BY]->(:Agent)`. Derived
    data: it changes nothing about how the answer was made or how far it is trusted."""
    if answer_id and agent:
        _run(conn, _LINK_AGENT, {"answer_id": answer_id, "name": agent})


def answer_agent(conn: Connection, answer_id: str) -> str:
    rows = _run(conn, _ANSWER_AGENT, {"answer_id": answer_id})
    return rows[0]["name"] if rows else ""


_TOUCHED = (
    "MATCH (:Query {id: $query_id})-[:TOUCHES]->(e:SchemaElement) RETURN e.name AS name "
    "ORDER BY name"
)


def touched(conn: Connection, query_id: str) -> tuple[str, ...]:
    """The schema elements a recorded agent query uses."""
    return tuple(row["name"] for row in _run(conn, _TOUCHED, {"query_id": query_id}))


def taught(conn: Connection, graph: str) -> tuple[dict[str, Any], ...]:
    """The stored queries agents taught, with who taught each, how often it was served since
    (answers recomputed after a correction are not served, and not counted) and how many
    wordings lead to it."""
    return tuple(dict(r) for r in _run(conn, _TAUGHT, {"graph": graph}))
