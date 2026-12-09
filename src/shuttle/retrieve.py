"""Optional hybrid shortlist of registry templates for large registries.

Below `RetrievalSettings.above` templates the decision model sees every template (the measured
default); above it the registry is narrowed to the templates a full-text, vector and
schema-graph search rank highest (`shuttle.graph.retrieval`). Retrieval problems never raise:
the input templates come back unchanged and the registry's own keyword shortlist applies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE, TemplateRecord
from shuttle.errors import ProviderError, RegistryError
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.graph.store import Connection
from shuttle.providers.base import Provider


@dataclass(frozen=True)
class RetrievalSettings:
    above: int = 150  # use the shortlist only when the graph has more templates; 0 disables
    top: int = 30
    k: int = 30
    ke: int = 8
    c: int = 60
    w_bm25: float = 1.0
    w_vec: float = 1.0
    w_graph: float = 0.5
    # also search every wording that led to a template (`shuttle.graph.teach`); teach mode
    phrasings: bool = False
    w_phrasing: float = 1.0


def shortlist_templates(
    question: str,
    templates: Sequence[TemplateRecord],
    conn: Connection,
    provider: Provider,
    settings: RetrievalSettings | None,
    *,
    writable: bool,
) -> tuple[TemplateRecord, ...]:
    """The templates most relevant to the question, in fused-score order, or all of them."""
    templates = tuple(templates)
    if settings is None or settings.above <= 0 or len(templates) <= settings.above:
        return templates
    try:
        model = provider.embedding_model
        if writable:
            retrieval.ensure_indexes(conn)
            retrieval.index_templates(conn, provider.embed, model)
            retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
        state = retrieval.index_state(conn)
        if not (state["fulltext"] and state["indexed"]):
            return templates
        qvec = None
        if state["vector"] and state["embedding_model"] == model:
            qvec = provider.embed([question])[0]
        graph = templates[0].template.graph
        if settings.phrasings:
            ranked = _with_phrasings(question, graph, conn, provider, settings, qvec, writable)
        else:
            ranked = retrieval.hybrid_shortlist(
                conn, graph, question, qvec,
                k=settings.k, ke=settings.ke, c=settings.c, top=settings.top,
                w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
            )  # fmt: skip
    except (RegistryError, ProviderError, AttributeError):  # a wrapper without `embed`
        return templates
    by_id = {t.id: t for t in templates}
    chosen = tuple(by_id[i] for i, _ in ranked if i in by_id)
    return chosen or templates


@dataclass(frozen=True)
class SearchHit:
    template: TemplateRecord
    score: float  # the fused reciprocal-rank score from the one hybrid statement
    arms: tuple[str, ...]  # which of "fulltext", "vector", "graph" found it


@dataclass(frozen=True)
class SearchReport:
    hits: tuple[SearchHit, ...]
    arms: tuple[str, ...]  # the arms that ran
    notes: tuple[str, ...] = ()  # why an arm did not run, and what the embedder is


def search_templates(
    question: str,
    conn: Connection,
    graph: str,
    embedder: Any,
    settings: RetrievalSettings | None = None,
    *,
    build_index: bool = False,
    limit: int | None = None,
) -> SearchReport:
    """The hybrid shortlist at any registry size, with the arm(s) that found each hit.

    Read-only unless `build_index`: the indexes and the `:Servable` label are derived data that
    `ask` builds when the registry passes `settings.above`; without them this says so instead
    of writing. `embedder` is None when none is available: the vector arm is then left out.
    """
    settings = settings or RetrievalSettings()
    notes: list[str] = []
    model = embedder.name if embedder is not None else ""
    if build_index:
        retrieval.ensure_indexes(conn)
        if embedder is not None:
            retrieval.index_templates(conn, embedder.embed, model)
        retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    state = retrieval.index_state(conn)
    templates = TemplateStore(conn, read_only=True).list(None)
    present = len(templates)
    ids, labelled = retrieval.servable_state(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    if not (state["fulltext"] and state["indexed"] >= present and ids == labelled):
        raise RegistryError(
            "the template search indexes are missing or out of date; this command is read-only. "
            "Run it once with --index to build them (derived data only), or ask with "
            "SHUTTLE_SHORTLIST_ABOVE=1"
        )
    qvec = None
    if embedder is None:
        notes.append("vector arm skipped: no embedder is available")
    elif not state["vector"] or state["embedding_model"] != model:
        notes.append(
            f"vector arm skipped: the stored vectors were made with {state['embedding_model']}, "
            f"the embedder is {model}; run with --index to re-embed"
        )
    else:
        qvec = embedder.embed([question])[0]
        if model.startswith("hash"):
            notes.append(
                f"embedder {model} is a hashed bag of words and trigrams: its vector arm matches "
                "spelling, not meaning (install the `embed` extra for a model)"
            )
    ranked = retrieval.hybrid_arms(
        conn, graph, question, qvec,
        k=settings.k, ke=settings.ke, c=settings.c, top=limit or settings.top,
        w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
    )  # fmt: skip
    by_id = {t.id: t for t in templates if t.template.graph == graph}
    hits = tuple(SearchHit(by_id[i], score, arms) for i, score, arms in ranked if i in by_id)
    ran = ("fulltext", *(("vector",) if qvec is not None else ()), "graph")
    return SearchReport(hits, ran, tuple(notes))


def _with_phrasings(
    question: str,
    graph: str,
    conn: Connection,
    provider: Provider,
    settings: RetrievalSettings,
    qvec: Sequence[float] | None,
    writable: bool,
) -> tuple[tuple[str, float], ...]:
    """The shortlist with the wordings that led to each template searched too (one statement;
    `shuttle.graph.teach.search_templates`). The wording indexes are built when writable."""
    model = provider.embedding_model
    if writable:
        memory.ensure_indexes(conn)
        memory.index_phrasings(conn, provider.embed, model)
    state = memory.phrasing_state(conn)
    if not state["fulltext"]:
        return retrieval.hybrid_shortlist(
            conn, graph, question, qvec,
            k=settings.k, ke=settings.ke, c=settings.c, top=settings.top,
            w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
        )  # fmt: skip
    if not state["vector"] or state["embedding_model"] not in (None, model):
        qvec = None  # vectors from another embedder: text arms only
    return memory.search_templates(
        conn, graph, question, qvec,
        k=settings.k, ke=settings.ke, c=settings.c, top=settings.top,
        w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
        w_phrasing=settings.w_phrasing,
    )  # fmt: skip
