"""Optional hybrid shortlist of registry templates for large registries.

Below `RetrievalSettings.above` templates the decision model sees every template (the measured
default); above it the registry is narrowed to the templates a full-text, vector and
schema-graph search rank highest (`shuttle.graph.retrieval`). Retrieval problems never raise:
the input templates come back unchanged and the registry's own keyword shortlist applies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE, TemplateRecord
from shuttle.errors import ProviderError, RegistryError
from shuttle.graph import retrieval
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
