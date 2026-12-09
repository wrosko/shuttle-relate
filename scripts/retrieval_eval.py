"""Offline recall of the template search: each arm alone and the fused one-statement hybrid,
per embedder, per template text, per registry size. No decision model is called.

    uv run python scripts/retrieval_eval.py --store S.rl --questions Q.jsonl \
        --work ~/.cache/shuttle-embed/company --embedders hash,model2vec,embeddinggemma \
        --sizes natural,150,500 --split test --out results.json

Per query shape (answerable, with gold Cypher): the first question's gold query is registered
as an approved template, the next one or two questions are recorded as wordings that led to it
(used only by the `phrasings` text), and the remaining questions are the queries. Shapes are
split into dev and test (35/65, seed 7) as `scripts/eval.py` does; choices were made on dev.
Registries larger than the question set gives are padded with distractor templates written
from the schema alone (`shuttle.graph.search_eval.schema_distractors`).

Texts: `question` (the canonical question), `phrasings` (that, plus every recorded wording as
its own searchable node linked to the template), `fields` (the question plus the names and
meanings of the fields the template uses). Embedders are loaded one at a time and freed
before the next. Stores, copies and results stay under --work, outside the repository.
"""

from __future__ import annotations

import argparse
import gc
import json
import random
import resource
import shutil
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

from shuttle.contracts import NEGATIVE_EVIDENCE, POSITIVE_EVIDENCE, Question
from shuttle.evaluation import load_items, pad_registry, seed_registry
from shuttle.graph import Ledger, TemplateStore, retrieval, teach
from shuttle.graph.search_eval import arm_ranking
from shuttle.pipeline import open_graph
from shuttle.providers.embedding import embed_question, load_embedder

TEXTS = ("question", "phrasings", "fields")
KS = (5, 8, 10, 15)
DEPTH = 30  # each arm's LIMIT and the fused list's length, as on the ask path


def plan_shapes(items, seed: int, dev_fraction: float):
    by_shape = defaultdict(list)
    for item in items:
        if item.answerable and item.cypher:
            by_shape[item.shape].append(item)
    shapes = sorted(by_shape)
    rng = random.Random(seed)
    rng.shuffle(shapes)
    cut = round(len(shapes) * dev_fraction)
    split = {s: ("dev" if i < cut else "test") for i, s in enumerate(shapes)}
    registered, phrasings, queries = [], [], []
    for shape in sorted(by_shape):
        group = by_shape[shape]
        n_phrasings = min(2, len(group) - 2)
        registered.append(group[0])
        phrasings.extend((shape, item.question) for item in group[1 : 1 + n_phrasings])
        queries.extend((split[shape], shape, item.question) for item in group[1 + n_phrasings :])
    return registered, phrasings, queries


def build_base(args, path: Path, size: int | None, registered, phrasings):
    """A ledger with the gold templates, their wordings and `size - natural` distractors."""
    graph = open_graph(args.store, args.graph)
    ledger = Ledger.open(path)
    run = seed_registry(graph, ledger, registered, literals=False)
    teach.map_schema(ledger.conn, graph.schema)
    for shape, text in phrasings:
        if shape in run.templates:
            asked = Question(text, graph.name)
            ledger.record_question(asked, graph.schema.fingerprint)
            teach.link_phrasing(ledger.conn, asked.id, run.templates[shape])
    added = pad_registry(graph, ledger, size) if size is not None else 0
    count = len(TemplateStore(ledger.conn, read_only=True).list(graph.name))
    ledger.close()
    graph.conn.close()
    return run.templates, count, added, graph.name


def rrf(rankings, weights, c=60):
    scores: dict[str, float] = defaultdict(float)
    for ranking, weight in zip(rankings, weights, strict=True):
        for r, tid in enumerate(ranking):
            scores[tid] += weight / (c + r + 1)
    return [t for t, _ in sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))][:DEPTH]


def score(ranks):
    n = len(ranks)
    out = {f"r@{k}": round(100 * sum(1 for r in ranks if r and r <= k) / n, 1) for k in KS}
    out["mrr"] = round(sum(1 / r for r in ranks if r) / n, 3)
    out["n"] = n
    return out


def evaluate(args, base: Path, gold, graph_name, embedder, text, queries, split):
    work = base.with_name(f"{base.stem}-{embedder.name.replace('@', '-')}-{text}.rl")
    shutil.copyfile(base, work)
    ledger = Ledger.open(work)
    conn = ledger.conn
    dims = embedder.dims
    started = time.perf_counter()
    retrieval.ensure_indexes(conn, dims)
    retrieval.index_templates(conn, embedder.embed, embedder.name, dims,
                              text="fields" if text == "fields" else "question")  # fmt: skip
    retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)
    if text == "phrasings":
        teach.ensure_indexes(conn, dims)
        teach.index_phrasings(conn, embedder.embed, embedder.name, dims)
    build_s = time.perf_counter() - started
    methods = ("fulltext", "vector", "graph", "hybrid")
    ranks: dict[str, list[int]] = {m: [] for m in methods}
    embed_ms, search_ms = [], []
    chosen = [(shape, q) for s, shape, q in queries if split == "all" or s == split]
    for shape, question in chosen:
        target = gold.get(shape)
        t0 = time.perf_counter()
        qvec = embed_question(embedder, question)
        t1 = time.perf_counter()
        if text == "phrasings":
            fused = teach.search_templates(conn, graph_name, question, qvec, k=DEPTH, top=DEPTH,
                                           w_vec=args.w_vec, w_graph=args.w_graph,
                                           w_phrasing=args.w_phrasing)  # fmt: skip
        else:
            fused = retrieval.hybrid_shortlist(conn, graph_name, question, qvec, k=DEPTH,
                                               top=DEPTH, w_vec=args.w_vec,
                                               w_graph=args.w_graph)  # fmt: skip
        t2 = time.perf_counter()
        embed_ms.append(1000 * (t1 - t0))
        search_ms.append(1000 * (t2 - t1))
        arms = {a: arm_ranking(conn, a, graph_name, question, qvec, k=DEPTH)
                for a in ("fulltext", "vector", "graph")}  # fmt: skip
        if text == "phrasings":
            for a in ("phrasing_text", "phrasing_vector"):
                arms[a] = arm_ranking(conn, a, graph_name, question, qvec, k=DEPTH)
            lists = {
                "fulltext": rrf([arms["fulltext"], arms["phrasing_text"]], [1, 1]),
                "vector": rrf([arms["vector"], arms["phrasing_vector"]], [1, 1]),
            }
        else:
            lists = {"fulltext": list(arms["fulltext"]), "vector": list(arms["vector"])}
        lists["graph"] = list(arms["graph"])
        lists["hybrid"] = [tid for tid, _ in fused]
        for method in methods:
            ranking = lists[method]
            ranks[method].append(ranking.index(target) + 1 if target in ranking else 0)
    ledger.close()
    work.unlink(missing_ok=True)
    for extra in work.parent.glob(work.name + "*"):
        extra.unlink(missing_ok=True) if extra.is_file() else shutil.rmtree(extra, True)
    return {
        "methods": {m: score(r) for m, r in ranks.items()},
        "build_s": round(build_s, 2),
        "embed_ms_median": round(statistics.median(embed_ms), 1),
        "search_ms_median": round(statistics.median(search_ms), 1),
        "search_ms_p90": round(sorted(search_ms)[int(0.9 * (len(search_ms) - 1))], 1),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", required=True)
    parser.add_argument("--questions", required=True)
    parser.add_argument("--graph")
    parser.add_argument("--work", required=True, help="folder for ledgers (outside the repo)")
    parser.add_argument("--embedders", default="hash,model2vec,embeddinggemma")
    parser.add_argument("--gemma-dims", default="256", help="e.g. 256,768")
    parser.add_argument("--gemma-docs", default="query", help="prompt for stored texts")
    parser.add_argument("--sizes", default="natural,150,500")
    parser.add_argument("--texts", default=",".join(TEXTS))
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--dev-fraction", type=float, default=0.35)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out")
    parser.add_argument("--w-vec", type=float, default=1.0, help="fused weight of vector arms")
    parser.add_argument("--w-graph", type=float, default=0.5)
    parser.add_argument("--w-phrasing", type=float, default=1.0)
    parser.add_argument("--reuse", action="store_true", help="reuse registries already built")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    work = Path(args.work).expanduser()
    registered, phrasings, queries = plan_shapes(
        load_items(args.questions), args.seed, args.dev_fraction
    )
    n_split = sum(1 for s, _, _ in queries if args.split == "all" or s == args.split)
    print(f"{len(registered)} gold templates, {len(phrasings)} recorded wordings, "
          f"{len(queries)} queries ({n_split} in split {args.split})")  # fmt: skip
    if args.dry_run:
        print("dry run: nothing loaded, nothing written")
        return 0
    work.mkdir(parents=True, exist_ok=True)
    bases = {}
    for size in args.sizes.split(","):
        path, meta = work / f"base-{size}.rl", work / f"base-{size}.json"
        if args.reuse and path.exists() and meta.exists():
            gold, count, added, graph_name = json.loads(meta.read_text())
        else:
            if path.exists():
                path.unlink()
            target = None if size == "natural" else int(size)
            built = build_base(args, path, target, registered, phrasings)
            gold, count, added, graph_name = built
            meta.write_text(json.dumps(built))
        bases[size] = (path, gold, count, graph_name)
        print(f"registry {size}: {count} templates ({added} distractors)", flush=True)
    results = []
    for choice in args.embedders.split(","):
        variants = [None] if choice != "embeddinggemma" else args.gemma_dims.split(",")
        for dims in variants:
            started = time.perf_counter()
            rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if dims is None:
                embedder = load_embedder(choice)
            else:
                from shuttle.providers.embedding import SentenceTransformerEmbedder

                embedder = SentenceTransformerEmbedder(dims=int(dims),
                                                       document_prompt=args.gemma_docs)  # fmt: skip
            embedder.embed(["warm up"])
            load_s = time.perf_counter() - started
            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            print(f"loaded {embedder.name} in {load_s:.1f} s; peak RSS {rss / 2**20:.0f} MB "
                  f"(+{(rss - rss0) / 2**20:.0f} MB)", flush=True)  # fmt: skip
            for path, gold, count, graph_name in bases.values():
                for text in args.texts.split(","):
                    row = evaluate(args, path, gold, graph_name, embedder, text, queries,
                                   args.split)  # fmt: skip
                    row.update(
                        embedder=embedder.name,
                        size=count,
                        text=text,
                        load_s=round(load_s, 1),
                        peak_rss_mb=round(rss / 2**20),
                    )
                    results.append(row)
                    m = row["methods"]
                    print(f"{embedder.name:24} {count:4} {text:9} " + "  ".join(
                        f"{k}: {v['r@5']:5.1f} {v['r@10']:5.1f} {v['r@15']:5.1f} "
                        f"{v['mrr']:.3f}" for k, v in m.items()
                    ) + f"  build {row['build_s']} s search {row['search_ms_median']} ms "
                        f"embed {row['embed_ms_median']} ms", flush=True)  # fmt: skip
            if hasattr(embedder, "close"):
                embedder.close()
            del embedder
            gc.collect()
    if args.out:
        Path(args.out).expanduser().write_text(json.dumps(results, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
