"""Optional hybrid shortlist of registry templates for large registries.

Below `RetrievalSettings.above` templates the decision model sees every template (the measured
default); above it the registry is narrowed to the templates a full-text, vector and
schema-graph search rank highest (`shuttle.graph.retrieval`). With a `fallback` the match is
two-stage and the shortlist starts at `fallback_above` (`two_stage`). Retrieval problems never
raise: the input templates come back unchanged and the registry's own keyword shortlist applies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from shuttle import matchlog
from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE, TemplateRecord
from shuttle.errors import ConfigError, ProviderError, RegistryError
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.graph.store import Connection
from shuttle.providers.base import Provider
from shuttle.providers.embedding import embed_question


@dataclass(frozen=True)
class RetrievalSettings:
    above: int = 150  # use the shortlist only when the graph has more templates; 0 disables
    top: int = 15  # measured at 60 and 150 templates (docs/measurements.md); was 30
    k: int = 30
    ke: int = 8
    c: int = 60
    w_bm25: float = 1.0
    w_vec: float = 1.0
    w_graph: float = 0.5
    # also search every wording that led to a template (`shuttle.graph.teach`); teach mode
    phrasings: bool = False
    w_phrasing: float = 1.0
    # hand the shortlist on in registry order rather than fused-score order: with the
    # shortlist in the match state, fused order lost 8 of 120 questions (docs/measurements.md)
    registry_order: bool = True
    # Two-stage match: the shortlist is asked first, and an uncertain choice (a template or
    # "none" under the match floor) falls back: "all" asks again with every servable template,
    # "widen" with the top `fallback_top`, "check" accepts the named template from
    # `check_min` if its result passes the result check; "" is one stage (the shortlist alone).
    # "all" with `fallback_on_none` is the measured default (docs/measurements.md, two-stage
    # match): at 60 and 150 templates within a point of every template at 25-43% less cost.
    fallback: str = "all"
    fallback_above: int = 20  # with a fallback, the shortlist runs above this many templates
    fallback_top: int = 40  # "widen"
    check_min: float = 0.6  # "check": teach mode's floor (`TeachSettings.match_min`)
    # the fallback (and its lower threshold) also with the hashed bag-of-words embedder: it
    # passed the same rule (95 of 120 at 60 templates, 90 at 150; docs/measurements.md)
    fallback_hash: bool = True
    # "all" / "widen": a "none" from the shortlist falls back too, however confident (a
    # shortlist cannot establish that no template fits: 3 of 4 losses at 60 without it)
    fallback_on_none: bool = True
    # "all" / "widen": a shortlist choice under this also falls back (0: the match floor);
    # e.g. the result check's `verify_below`, so a stage-1 match is never only result-checked
    fallback_below: float = 0.0


FALLBACKS = ("", "all", "widen", "check")


def two_stage(settings: RetrievalSettings | None, provider: Any) -> bool:
    """Whether the match is two-stage: the shortlist is on, a fallback is set, and the
    embedder is a model (or `fallback_hash`)."""
    if settings is None or settings.above <= 0 or not settings.fallback:
        return False
    if settings.fallback not in FALLBACKS:
        raise ConfigError(f"unknown match fallback: {settings.fallback!r}")
    model = str(getattr(provider, "embedding_model", "") or "")
    return settings.fallback_hash or not model.startswith("hash")


def shortlist_above(settings: RetrievalSettings | None, provider: Any) -> int:
    """The registry size above which the shortlist runs (0: never)."""
    if settings is None or settings.above <= 0:
        return 0
    return settings.fallback_above if two_stage(settings, provider) else settings.above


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
    above = shortlist_above(settings, provider)

    def skipped(reason: str) -> tuple[TemplateRecord, ...]:
        matchlog.event(matchlog.SHORTLIST, ran=False, reason=reason, templates=len(templates),
                       above=above)  # fmt: skip
        return templates

    if settings is None or above <= 0:
        return skipped("off")
    if len(templates) <= above:
        return skipped("few")
    try:
        model = provider.embedding_model
        if writable:
            retrieval.ensure_indexes(conn)
            retrieval.index_templates(conn, provider.embed, model)
            retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
        state = retrieval.index_state(conn)
        if not (state["fulltext"] and state["indexed"]):
            return skipped("no index")
        qvec = None
        if state["vector"] and state["embedding_model"] == model:
            qvec = embed_question(provider, question)
        graph = templates[0].template.graph
        if settings.phrasings:
            ranked = _with_phrasings(question, graph, conn, provider, settings, qvec, writable)
        else:
            ranked = retrieval.hybrid_shortlist(
                conn, graph, question, qvec,
                k=settings.k, ke=settings.ke, c=settings.c, top=settings.top,
                w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
                purpose=matchlog.MATCH_SHORTLIST,
            )  # fmt: skip
    except (RegistryError, ProviderError, AttributeError):  # a wrapper without `embed`
        return skipped("the search failed")
    by_id = {t.id: t for t in templates}
    chosen = tuple(by_id[i] for i, _ in ranked if i in by_id)
    if settings.registry_order:  # the decision state lists them as the registry does
        keep = {t.id for t in chosen}
        chosen = tuple(t for t in templates if t.id in keep)
    matchlog.event(matchlog.SHORTLIST, ran=True, templates=len(templates), above=above,
                   kept=len(chosen or templates), top=settings.top)  # fmt: skip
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
        qvec = embed_question(embedder, question)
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
            purpose=matchlog.MATCH_SHORTLIST,
        )  # fmt: skip
    if not state["vector"] or state["embedding_model"] not in (None, model):
        qvec = None  # vectors from another embedder: text arms only
    return memory.search_templates(
        conn, graph, question, qvec,
        k=settings.k, ke=settings.ke, c=settings.c, top=settings.top,
        w_bm25=settings.w_bm25, w_vec=settings.w_vec, w_graph=settings.w_graph,
        w_phrasing=settings.w_phrasing, purpose=matchlog.MATCH_SHORTLIST,
    )  # fmt: skip


@dataclass(frozen=True)
class EmbedReport:
    embedder: str
    templates: int  # templates in the memory store
    templates_embedded: int  # (re)embedded now, or that would be with --dry-run
    phrasings_embedded: int  # recorded wordings (re)embedded, or that would be
    dry_run: bool = False


def embed_memory(
    conn: Connection, embedder: Any, *, rebuild: bool = False, dry_run: bool = False
) -> EmbedReport:
    """(Re)embed the memory store's search texts with `embedder`: every template's text and
    every recorded wording that led to one, plus the derived `:Servable` label. Only what is
    missing or was made by another embedder, unless `rebuild`. With `dry_run` it only counts
    (and `embedder` may be a bare name: nothing is loaded or written)."""
    name = embedder if isinstance(embedder, str) else embedder.name
    total = len(TemplateStore(conn, read_only=True).list(None))
    if dry_run:
        stale = retrieval.stale_templates(conn, name, force=rebuild)
        phrasings = memory.stale_phrasings(conn, name, force=rebuild)
        return EmbedReport(name, total, len(stale), len(phrasings), dry_run=True)
    dims = getattr(embedder, "dims", retrieval.DEFAULT_DIMS)
    retrieval.ensure_indexes(conn, dims)
    count = retrieval.index_templates(conn, embedder.embed, name, dims, force=rebuild)
    retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    memory.ensure_indexes(conn, dims)
    phrased = memory.index_phrasings(conn, embedder.embed, name, dims, force=rebuild)
    return EmbedReport(name, total, count, phrased)
