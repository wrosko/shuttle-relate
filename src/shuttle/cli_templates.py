"""`shuttle templates search`: the hybrid template shortlist, runnable at any registry size, and
`shuttle embed`: (re)embed the memory store's search texts. Thin: parse arguments, call
`shuttle.retrieve`, print. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from typing import Any

from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.graph import Ledger, TemplateStore
from shuttle.providers.embedding import default_embedder, planned_name
from shuttle.retrieve import RetrievalSettings, embed_memory, search_templates

ARM_NAMES = {"fulltext": "full-text", "vector": "vector", "graph": "graph"}


def add_search(sub: Any, add: Callable[..., Any]) -> None:
    command = add(sub, "search", run_search, "hybrid template search (read-only)",
                  store=False, dry_run=False)  # fmt: skip
    command.add_argument("text", help="the question or words to search the registry for")
    command.add_argument("--graph", help="the graph's templates (default: the only graph)")
    command.add_argument("--limit", type=int, default=10, help="most hits to show (default 10)")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.add_argument(
        "--index", action="store_true",
        help="first build or refresh the search indexes (the one write: derived data only)",
    )  # fmt: skip


def run_search(args: argparse.Namespace) -> None:
    settings = load_settings()
    path = args.ledger or settings.ledger_path
    if not path:
        raise ConfigError("no ledger: pass --ledger or set SHUTTLE_LEDGER to a .rl path")
    ledger = Ledger.open(path, read_only=not args.index)
    graphs = sorted({t.template.graph for t in TemplateStore(ledger.conn, read_only=True).list()})
    graph = args.graph or (graphs[0] if len(graphs) == 1 else "")
    if not graph:
        raise ConfigError(
            "pass --graph: the registry holds " + (", ".join(graphs) or "no templates")
        )
    report = search_templates(
        args.text, ledger.conn, graph, default_embedder(), RetrievalSettings(),
        build_index=args.index, limit=max(1, args.limit),
    )  # fmt: skip
    if args.json:
        print(json.dumps({
            "graph": graph,
            "arms": list(report.arms),
            "notes": list(report.notes),
            "hits": [
                {"id": h.template.id, "score": h.score, "arms": list(h.arms),
                 "question": h.template.canonical_question, "trust": h.template.trust}
                for h in report.hits
            ],
        }, ensure_ascii=False))  # fmt: skip
        return
    print("arms run: " + ", ".join(ARM_NAMES[a] for a in report.arms))
    for note in report.notes:
        print(f"note: {note}")
    for hit in report.hits:
        found = "+".join(ARM_NAMES[a] for a in hit.arms) or "fused only"
        print(f"{hit.score:.4f}  {hit.template.id}  [{found}]  {hit.template.canonical_question}")
    if not report.hits:
        print("no servable template matched")


def add_embed(commands: Any, add: Callable[..., Any]) -> None:
    command = add(commands, "embed", run_embed,
                  "(re)embed the memory's templates and recorded wordings for the search",
                  store=False, dry_run=True)  # fmt: skip
    command.add_argument(
        "--rebuild", action="store_true",
        help="re-embed everything, not only what is missing or from another embedder",
    )  # fmt: skip
    command.add_argument("--json", action="store_true", help="print the result as JSON")


def run_embed(args: argparse.Namespace) -> None:
    settings = load_settings()
    path = args.ledger or settings.ledger_path
    if not path:
        raise ConfigError("no ledger: pass --ledger or set SHUTTLE_LEDGER to a .rl path")
    from shuttle.providers.embedding import configure

    configure(settings.embedder)
    ledger = Ledger.open(path, read_only=args.dry_run)
    try:
        embedder = planned_name() if args.dry_run else default_embedder()
        report = embed_memory(ledger.conn, embedder, rebuild=args.rebuild, dry_run=args.dry_run)
    finally:
        ledger.close()
    if args.json:
        print(json.dumps(report.__dict__))
        return
    verb = "would embed" if report.dry_run else "embedded"
    print(
        f"embedder {report.embedder}: {verb} {report.templates_embedded} of "
        f"{report.templates} templates and {report.phrasings_embedded} recorded wordings"
    )
    if report.embedder.startswith("hash"):
        print(
            "note: the hash embedder matches spelling, not meaning; install a model with "
            "`uv sync --extra embed` (model2vec) or `--extra gemma` (EmbeddingGemma)"
        )
