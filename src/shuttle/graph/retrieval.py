"""Hybrid template retrieval over the registry, in one Cypher statement.

Three sources each rank servable templates of one graph and contribute `weight / (c + rank + 1)`
(reciprocal rank fusion); the outer aggregation sums the parts:

    BM25      full-text index over `Template.search_text` (canonical question + description)
    vector    vector index over `Template.e` (an embedding of the same text)
    graph     full-text index over `SchemaElement.text` (name words, sample values), then the
              templates that use the matching elements

Relate applies the `WHERE` that follows `SCORE AS` before the search `LIMIT`, so the servable
filter shrinks the candidate set instead of emptying a window. The filter is the derived label
`:Servable`, kept by `refresh_servable` (an `EXISTS` subquery per candidate is far slower). The
label is only a retrieval pre-filter; the registry re-checks trust before it serves anything.

Everything here is a read or an idempotent index write; every value is a parameter.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any

import relate

from shuttle.errors import RegistryError
from shuttle.graph.store import Connection

TEMPLATE_TEXT, ELEMENT_TEXT, TEMPLATE_VECTOR = "tpl_text", "el_text", "tpl_vec"
SERVABLE = "Servable"
DEFAULT_DIMS = 256
VALUES_USED = 12
STOP = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "to",
        "in",
        "on",
        "for",
        "by",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "what",
        "which",
        "who",
        "whom",
        "how",
        "many",
        "much",
        "do",
        "does",
        "did",
        "with",
        "from",
        "at",
        "as",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "their",
        "there",
        "me",
        "us",
        "our",
        "we",
        "show",
        "list",
        "give",
        "tell",
        "find",
        "all",
        "any",
        "each",
        "per",
    }
)

_FULLTEXT = (
    "CREATE FULLTEXT INDEX {name} IF NOT EXISTS FOR (n:{label}) ON EACH [n.{prop}] "
    "OPTIONS {{indexConfig: {{`fulltext.analyzer`: 'english'}}}}"
)
_VECTOR = (
    "CREATE VECTOR INDEX tpl_vec IF NOT EXISTS FOR (t:Template) ON (t.e) OPTIONS "
    "{{indexConfig: {{`vector.dimensions`: {dims}, `vector.similarity_function`: 'cosine'}}}}"
)
_SHOW = "SHOW INDEXES"
_INDEXED = "MATCH (t:Template) WHERE t.search_text IS NOT NULL RETURN count(t) AS n"
_MODELS = (
    "MATCH (t:Template) WHERE t.embedding_model IS NOT NULL "
    "RETURN DISTINCT t.embedding_model AS model ORDER BY model"
)
_STALE_TEMPLATES = """
MATCH (t:Template)
WHERE t.search_text IS NULL OR t.embedding_model IS NULL OR t.embedding_model <> $model
RETURN t.id AS id, t.canonical AS canonical, t.description AS description
ORDER BY t.at, t.id
"""
_SET_TEMPLATES = """
UNWIND $rows AS r
MATCH (t:Template {id: r.id})
SET t.search_text = r.text, t.e = vector(r.e, $dims, FLOAT32), t.embedding_model = $model
"""
_ELEMENTS = """
MATCH (e:SchemaElement)
RETURN e.key AS key, e.name AS name, e.values AS vals, e.description AS description,
       e.text AS text
"""
_SET_ELEMENTS = """
UNWIND $rows AS r
MATCH (e:SchemaElement {key: r.key})
SET e.text = r.text
"""
# Templates with standing positive evidence (newer than every negative one) that use no
# element known to be gone. Mirrors `shuttle.trust.assess` at level medium or above.
_SERVABLE_IDS = """
MATCH (t:Template)
WHERE EXISTS {
    (p:Evidence)-[:ABOUT]->(t)
    WHERE p.kind IN $positive
      AND NOT EXISTS { (n:Evidence)-[:ABOUT]->(t) WHERE n.kind IN $negative AND n.at >= p.at }
  }
  AND NOT EXISTS { (t)-[:USES]->(x:SchemaElement) WHERE x.present = false }
RETURN t.id AS id
"""
_SET_SERVABLE = "MATCH (t:Template) WHERE t.id IN $ids SET t:Servable"
_CLEAR_SERVABLE = "MATCH (t:Template:Servable) WHERE NOT t.id IN $ids REMOVE t:Servable"

_BM25 = """
  MATCH (t:Template) SEARCH t IN (FULLTEXT INDEX tpl_text FOR $qtext LIMIT $k) SCORE AS s
  WHERE t.graph = $graph AND t:Servable
  WITH t ORDER BY s DESC
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_bm25 / ($c + r + 1) AS part
"""
_VEC = """
  MATCH (t:Template) SEARCH t IN (VECTOR INDEX tpl_vec FOR $qvec LIMIT $k) SCORE AS s
  WHERE t.graph = $graph AND t:Servable
  WITH t ORDER BY s DESC
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_vec / ($c + r + 1) AS part
"""
_GRAPH = """
  MATCH (e:SchemaElement) SEARCH e IN (FULLTEXT INDEX el_text FOR $qtext LIMIT $ke) SCORE AS es
  MATCH (t:Template)-[:USES]->(e)
  WHERE t.graph = $graph AND t:Servable
  WITH t, sum(es) AS g ORDER BY g DESC LIMIT $k
  WITH collect(t) AS ts
  UNWIND range(0, size(ts) - 1) AS r
  RETURN ts[r] AS t, $w_graph / ($c + r + 1) AS part
"""
_FUSE = """
WITH t, sum(part) AS score
RETURN t.id AS id, score
ORDER BY score DESC, id
LIMIT $top
"""
HYBRID = "CALL {" + "\n  UNION ALL\n".join((_BM25, _VEC, _GRAPH)) + "}" + _FUSE
HYBRID_NO_VECTOR = "CALL {" + "\n  UNION ALL\n".join((_BM25, _GRAPH)) + "}" + _FUSE


_ARM_PARAMS = {
    "fulltext": (_BM25, ("graph", "qtext", "k", "c", "w_bm25")),
    "vector": (_VEC, ("graph", "qvec", "k", "c", "w_vec")),
    "graph": (_GRAPH, ("graph", "qtext", "ke", "k", "c", "w_graph")),
}


def lucene_text(question: str) -> str:
    """The question as a safe Lucene OR-query: lower-case words, no operators or quotes."""
    words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in STOP]
    return " ".join(words) or "nothing"


def humanize(name: str) -> str:
    """`Customer.signupDate` and `HAS_INVOICE` as words: "customer signup date"."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return " ".join(re.sub(r"[_.\W]+", " ", spaced).lower().split())


def element_text(
    name: str, values: Sequence[Any] | None = None, description: str | None = None
) -> str:
    parts = [humanize(name)]
    if description:
        parts.append(" ".join(str(description).split()))
    if values:
        parts.extend(str(v) for v in list(values)[:VALUES_USED])
    return " ".join(parts)


def template_text(canonical: str, description: str | None) -> str:
    return " ".join(f"{canonical or ''} {description or ''}".split())


def _run(conn: Connection, statement: str, params: dict[str, Any] | None = None) -> list[Any]:
    try:
        return conn.execute(statement, params or {}).data()
    except relate.Error as exc:
        raise RegistryError(f"retrieval statement failed: {exc}") from None


def ensure_indexes(conn: Connection, dims: int = DEFAULT_DIMS) -> None:
    """Create the two full-text indexes and the vector index when absent (idempotent)."""
    _run(conn, _FULLTEXT.format(name=TEMPLATE_TEXT, label="Template", prop="search_text"))
    _run(conn, _FULLTEXT.format(name=ELEMENT_TEXT, label="SchemaElement", prop="text"))
    _run(conn, _VECTOR.format(dims=int(dims)))


def index_state(conn: Connection) -> dict[str, Any]:
    """Which indexes exist, how many templates are indexed and with which embedding model.

    `embedding_model` is the one model every stored vector was built with, or None when there
    are no vectors or they mix models (the vector branch must then not be used).
    """
    present = {row["name"] for row in _run(conn, _SHOW)}
    models = [row["model"] for row in _run(conn, _MODELS)]
    return {
        "fulltext": TEMPLATE_TEXT in present and ELEMENT_TEXT in present,
        "vector": TEMPLATE_VECTOR in present,
        "indexed": _run(conn, _INDEXED)[0]["n"],
        "embedding_model": models[0] if len(models) == 1 else None,
    }


def index_templates(
    conn: Connection,
    embed: Callable[[Sequence[str]], Sequence[Sequence[float]]],
    embedding_model: str,
    dims: int = DEFAULT_DIMS,
) -> int:
    """Index templates lacking search text or built with another embedding model, and give
    every schema element its search text. Returns how many templates were (re)indexed."""
    stale = _run(conn, _STALE_TEMPLATES, {"model": embedding_model})
    count = 0
    if stale:
        texts = [template_text(r["canonical"], r["description"]) for r in stale]
        vectors = embed(texts)
        if len(vectors) != len(stale) or any(len(v) != dims for v in vectors):
            raise RegistryError(f"the embedder must return {dims}-dimensional vectors")
        rows = [
            {"id": r["id"], "text": text, "e": [float(x) for x in vector]}
            for r, text, vector in zip(stale, texts, vectors, strict=True)
        ]
        _run(conn, _SET_TEMPLATES, {"rows": rows, "dims": dims, "model": embedding_model})
        count = len(rows)
    changed = []
    for row in _run(conn, _ELEMENTS):
        text = element_text(row["name"] or "", row["vals"], row["description"])
        if text != row["text"]:
            changed.append({"key": row["key"], "text": text})
    if changed:
        _run(conn, _SET_ELEMENTS, {"rows": changed})
    return count


def refresh_servable(
    conn: Connection, positive_kinds: Sequence[str], negative_kinds: Sequence[str]
) -> int:
    """Set `:Servable` on templates the trust rule would serve (standing positive evidence, no
    gone schema element) and remove it from the rest. Returns the number servable."""
    ids = [
        row["id"]
        for row in _run(
            conn,
            _SERVABLE_IDS,
            {"positive": list(positive_kinds), "negative": list(negative_kinds)},
        )
    ]
    _run(conn, _CLEAR_SERVABLE, {"ids": ids})
    if ids:
        _run(conn, _SET_SERVABLE, {"ids": ids})
    return len(ids)


def hybrid_shortlist(
    conn: Connection,
    graph: str,
    question: str,
    qvec: Sequence[float] | None,
    *,
    k: int = 30,
    ke: int = 8,
    c: int = 60,
    top: int = 30,
    w_bm25: float = 1.0,
    w_vec: float = 1.0,
    w_graph: float = 0.5,
) -> tuple[tuple[str, float], ...]:
    """(template id, fused score) for servable templates of `graph`, best first.

    With `qvec` None the vector branch is left out (full-text and schema-graph only).
    """
    params: dict[str, Any] = {
        "graph": graph,
        "qtext": lucene_text(question),
        "k": k,
        "ke": ke,
        "c": c,
        "top": top,
        "w_bm25": w_bm25,
        "w_graph": w_graph,
    }
    if qvec is not None:
        params["qvec"] = [float(x) for x in qvec]
        params["w_vec"] = w_vec
    rows = _run(conn, HYBRID if qvec is not None else HYBRID_NO_VECTOR, params)
    return tuple((row["id"], float(row["score"])) for row in rows)


def servable_state(conn: Connection, positive_kinds: Sequence[str], negative_kinds: Sequence[str]):
    """(servable by the trust rule now, carrying the `:Servable` label): a read, so a caller
    that may not write can tell whether the label is current."""
    ids = {
        row["id"]
        for row in _run(
            conn,
            _SERVABLE_IDS,
            {"positive": list(positive_kinds), "negative": list(negative_kinds)},
        )
    }
    labelled = {row["id"] for row in _run(conn, "MATCH (t:Template:Servable) RETURN t.id AS id")}
    return ids, labelled


def hybrid_arms(
    conn: Connection,
    graph: str,
    question: str,
    qvec: Sequence[float] | None,
    *,
    k: int = 30,
    ke: int = 8,
    c: int = 60,
    top: int = 30,
    w_bm25: float = 1.0,
    w_vec: float = 1.0,
    w_graph: float = 0.5,
) -> tuple[tuple[str, float, tuple[str, ...]], ...]:
    """`hybrid_shortlist` with the arms that found each template: (id, fused score, arms),
    arms drawn from "fulltext", "vector", "graph". The fused scores come from the one hybrid
    statement; each arm's own statement (a read) says which arms found a template."""
    params: dict[str, Any] = {
        "graph": graph, "qtext": lucene_text(question), "k": k, "ke": ke, "c": c,
        "w_bm25": w_bm25, "w_vec": w_vec, "w_graph": w_graph,
    }  # fmt: skip
    if qvec is not None:
        params["qvec"] = [float(x) for x in qvec]
    found: dict[str, list[str]] = {}
    for arm, (statement, names) in _ARM_PARAMS.items():
        if arm == "vector" and qvec is None:
            continue
        rows = _run(
            conn,
            "CALL {" + statement + "} RETURN t.id AS id",
            {n: params[n] for n in names},
        )
        for row in rows:
            found.setdefault(row["id"], []).append(arm)
    fused = hybrid_shortlist(
        conn, graph, question, qvec,
        k=k, ke=ke, c=c, top=top, w_bm25=w_bm25, w_vec=w_vec, w_graph=w_graph,
    )  # fmt: skip
    return tuple((i, score, tuple(found.get(i, ()))) for i, score in fused)
