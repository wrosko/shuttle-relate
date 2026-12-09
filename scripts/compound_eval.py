"""Measure compound questions: decomposition accuracy, registry reuse at the sub-question
level, key-fact completeness of the bundle, cost, latency and model calls by type.

    uv run python scripts/compound_eval.py --store S.rl --seed-questions Q.jsonl \
        --compound compound.jsonl [--exclude-sources other.jsonl ...] --passes 2 \
        --cache ~/.cache/shuttle-eval/compound-decisions.jsonl --out compound.jsonl

The registry is seeded with the gold query of one question per shape from `--seed-questions`
(never one whose id appears as `source_id` in an `--exclude-sources` file). Each pass asks
every compound question once, in file order, against the same ledger: pass 2 shows what a
repeat costs. `--follow FILE` then asks a second compound file (other entities, same kinds)
once. Decisions go through an on-disk cache with a hard spend cap; `--generate-cache` does the
same for the proposer and the writer. Without `--writer` the writer is off and the proposer is
only used when `--proposer` is given, so the run needs no generative model. Keep caches,
ledgers and output outside the repository. Scoring: `shuttle.plan.measure`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
import time
from pathlib import Path

from shuttle.config import load_settings
from shuttle.errors import ShuttleError
from shuttle.evaluation import Meter, load_items, seed_registry
from shuttle.graph import Ledger
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.plan import CompoundSettings, ask_compound, replay_plans
from shuttle.plan.measure import score, summarise
from shuttle.providers import build_provider
from shuttle.providers.layered import CachedDecisions, CachedGenerations
from shuttle.registry import RegistrySettings


def _lines(path: str) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", required=True)
    parser.add_argument("--graph")
    parser.add_argument("--seed-questions", required=True, help="questions with gold queries")
    parser.add_argument("--compound", required=True, help="compound questions with gold")
    parser.add_argument("--follow", help="a second compound file asked once after the passes")
    parser.add_argument("--exclude-sources", nargs="*", default=[])
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--cache", help="decision cache file (required for a live run)")
    parser.add_argument("--generate-cache", help="generation cache file")
    parser.add_argument("--max-spend", type=float, default=0.8, help="decision cap in USD")
    parser.add_argument("--max-generate-spend", type=float, default=3.0)
    parser.add_argument("--proposer", action="store_true", help="allow the proposer call")
    parser.add_argument("--writer", action="store_true", help="allow the miss-path writer")
    parser.add_argument("--ledger", help="ledger store to write (default: a temporary one)")
    parser.add_argument("--out", help="write one JSON line per question and pass here")
    parser.add_argument("--dry-run", action="store_true", help="plan only: no calls, no writes")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ShuttleError as error:
        print(f"compound_eval: {error}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    excluded = {
        row["source_id"] for path in args.exclude_sources for row in _lines(path)
        if row.get("source_id")
    }  # fmt: skip
    seeds = {}
    for item in load_items(args.seed_questions):
        if item.answerable and item.cypher and item.id not in excluded:
            seeds.setdefault(item.shape, item)
    compound = [row for row in _lines(args.compound) if row.get("subs")]
    follow = [row for row in _lines(args.follow) if row.get("subs")] if args.follow else []
    if args.limit:
        compound, follow = compound[: args.limit], follow[: args.limit]
    print(settings.describe())
    print(f"seed      {len(seeds)} shapes, one gold query each ({len(excluded)} source ids "
          "excluded)")  # fmt: skip
    print(f"questions {len(compound)} compound x {args.passes} passes"
          + (f", then {len(follow)} follow-up" if follow else "")
          + f"; proposer {'on' if args.proposer else 'off'}; "
          f"writer {'on' if args.writer else 'off'}")  # fmt: skip
    if args.dry_run:
        print("dry run: nothing called, nothing written")
        return 0
    if settings.decide_backend == "openrouter" and not args.cache:
        raise ShuttleError("a live run needs --cache (outside the repository)")

    graph = open_graph(args.store, args.graph)
    ledger_path = args.ledger or str(Path(tempfile.mkdtemp(prefix="shuttle-eval-")) / "ledger.rl")
    ledger = Ledger.open(ledger_path)
    generative = args.proposer or args.writer
    provider = build_provider(
        settings if generative else dataclasses.replace(settings, generate_backend="fake"),
        ledger.iter_decisions(),
        lazy_generate=True,
    )
    decisions = generations = None
    if args.cache:
        decisions = CachedDecisions(provider.decider, args.cache, max_spend_usd=args.max_spend)
        provider.decider = decisions
    if args.generate_cache and generative:
        generations = CachedGenerations(
            provider.generator, args.generate_cache, max_spend_usd=args.max_generate_spend
        )
        provider.generator = generations
    seeded = seed_registry(graph, ledger, list(seeds.values()), literals=False)
    shape_of = {template: shape for shape, template in seeded.templates.items()}
    print(f"registry  {seeded.registered} templates registered, "
          f"{len(seeded.registration_errors)} rejected")  # fmt: skip
    writer = None
    if args.writer:
        writer = WriterSettings(
            primary_model=settings.writer_primary, second_model=settings.writer_second,
            mode=settings.writer_mode, on_disagree=settings.on_disagree,
            second_prompt=settings.writer_second_prompt,
        )  # fmt: skip
    knobs = CompoundSettings(
        ask=AskSettings(
            registry=RegistrySettings(min_trust=settings.min_trust),
            statement_timeout_s=settings.statement_timeout_s,
            row_cap=settings.row_cap,
            writer=writer,
        ),
        proposer=args.proposer,
    )
    meter = Meter(provider)
    meter.embed, meter.embedding_model = provider.embed, provider.embedding_model
    lines = []
    summary = {}
    runs = [(f"pass {n}", compound) for n in range(1, args.passes + 1)]
    if follow:
        runs.append(("follow-up", follow))
    for name, items in runs:
        results = []
        for item in items:
            meter.reset()
            started = time.perf_counter()
            answer = ask_compound(item["question"], graph, ledger, meter, knobs)
            wall = time.perf_counter() - started
            row = score(item, answer, shape_of)
            # cached calls report the original call's latency: local time + model time
            row["latency_s"] = wall - meter.wall_s + meter.model_latency_s
            row["pass"] = name
            row["sub_questions"] = [s.question for s in answer.steps]
            results.append(row)
            lines.append(json.dumps(row, ensure_ascii=False, default=str))
        summary[name] = summarise(results)
    replayed = replay_plans(graph, ledger)
    summary["plan replay"] = {
        "plans": len(replayed.items),
        "diverged": len(replayed.diverged),
        "model_calls": replayed.model_calls,
    }
    spend = {}
    for label, cache in (("decisions", decisions), ("generations", generations)):
        if cache is not None:
            spend[label] = {
                "fresh_usd": round(cache.fresh_cost_usd, 5),
                "recorded_in_cache_usd": round(cache.spent_usd, 5),
                "cache_hits": cache.hits,
                "cache_misses": cache.misses,
            }
    summary["spend"] = spend
    summary["ledger"] = ledger_path
    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
