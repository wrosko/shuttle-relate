"""Measure the whole loop on a questions file: registry -> writer -> refusal, learning as it goes.

    uv run python scripts/stream.py --store S.rl --questions Q.jsonl --split test \
        --cache-dir ~/.cache/shuttle-stream --out-dir results/

Phases, each run once, in this order, on one ledger that starts empty:

    cold        every question of the split except one held-out paraphrase per answerable
                shape, in a seeded random order; the registry fills as answers are approved
    again       the same questions, same order, a second time
    paraphrase  the held-out paraphrases (same shapes, wording never seen)
    extra       unanswerable questions of the other split (so every unanswerable one is asked)

If the cold phase stops early, `again` and `paraphrase` cover the questions and shapes it got
through. An ambiguous outcome is resolved by a stand-in for the calling agent that always picks the
primary writer's reading (`--resolve none` leaves it unresolved). Every model response is
cached on disk (decisions and generations, each with a spend cap), so a rerun is free and a
run that stopped resumes: when a provider is out of budget (its usage limit, its credit or the
cap given here) the run stops at that question, reports what it has, and the same command
picks up from the caches later. `--cached-only` makes no writer call at all: it replays the
cached prefix and stops at the first question that needs a new one. Keep the cache, the ledger
and the output outside the repository.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

from shuttle.config import load_settings
from shuttle.errors import QuotaError, ShuttleError
from shuttle.evaluation import Result, evaluate, load_items, plan, summarise
from shuttle.graph import Ledger
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import build_provider
from shuttle.providers.layered import CachedDecisions, CachedGenerations
from shuttle.registry import RegistrySettings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", required=True)
    parser.add_argument("--questions", required=True)
    parser.add_argument("--graph", help="graph name (default: the store's file name)")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="test")
    parser.add_argument("--dev-fraction", type=float, default=0.35)
    parser.add_argument("--sample", type=int, default=0, help="ask at most this many (cold)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--phases", default="cold,again,paraphrase,extra")
    parser.add_argument("--mode", choices=("agreement", "single"), default="agreement")
    parser.add_argument("--primary", default="claude-opus-5-5")
    parser.add_argument("--second", default="claude-haiku-5-5")
    parser.add_argument(
        "--second-prompt",
        choices=("same", "alternate"),
        default="same",
        help="alternate: the second writer gets reworded instructions",
    )
    parser.add_argument("--on-disagree", choices=("ambiguous", "serve_primary"),
                        default="ambiguous")  # fmt: skip
    parser.add_argument("--resolve", choices=("primary", "none"), default="primary")
    parser.add_argument("--no-gate", action="store_true", help="skip the answerability question")
    parser.add_argument("--verify-below", type=float, help="registry result check threshold")
    parser.add_argument("--min-match", type=float, help="registry match threshold")
    parser.add_argument("--cache-dir", required=True, help="response caches (outside the repo)")
    parser.add_argument("--max-spend-decide", type=float, default=1.5, help="USD cap")
    parser.add_argument("--max-spend-generate", type=float, default=10.0, help="USD cap")
    parser.add_argument("--ledger", help="ledger store to write (default: a temporary one)")
    parser.add_argument("--out-dir", help="write one JSON-lines file per phase here")
    parser.add_argument("--bin", type=int, default=25, help="learning-curve bin size")
    parser.add_argument("--row-cap", type=int, default=5000)
    parser.add_argument("--cached-only", action="store_true",
                        help="no new writer calls: stop at the first uncached one")  # fmt: skip
    parser.add_argument("--dry-run", action="store_true", help="plan only: no calls, no writes")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ShuttleError as error:
        print(f"stream: {error}", file=sys.stderr)
        return 2


def _phases(args: argparse.Namespace) -> dict[str, list]:
    items = load_items(args.questions)
    chosen = plan(items, split=args.split, dev_fraction=args.dev_fraction, register="none",
                  seed=args.seed)  # fmt: skip
    pool = list(chosen.evaluate)
    by_shape: dict[str, list] = {}
    for item in pool:
        if item.answerable:
            by_shape.setdefault(item.shape, []).append(item)
    held = {shape_items[-1].id for shape_items in by_shape.values() if len(shape_items) > 1}
    cold = [item for item in pool if item.id not in held]
    random.Random(args.seed).shuffle(cold)
    if args.sample and args.sample < len(cold):
        cold = cold[: args.sample]
    asked_shapes = {item.shape for item in cold}
    paraphrase = [item for item in pool if item.id in held and item.shape in asked_shapes]
    in_split = {item.id for item in pool}
    extra = [item for item in items if not item.answerable and item.id not in in_split]
    return {"cold": cold, "again": list(cold), "paraphrase": paraphrase, "extra": extra}


class _NoWriter:
    """Stands in for the writer backend in a cached-only run."""

    name = "cached-only"
    model = ""

    def generate(self, prompt, schema):
        raise QuotaError("the writer backend", "cached-only run: this prompt is not cached")


def _curve(results: list[Result], size: int) -> list[dict]:
    out = []
    for start in range(0, len(results), size):
        chunk = results[start : start + size]
        out.append(
            {
                "questions": f"{start + 1}-{start + len(chunk)}",
                "registry_hit_share": round(
                    sum(r.path == "registry" for r in chunk) / len(chunk), 3
                ),
                "writer_share": round(sum(r.path == "generated" for r in chunk) / len(chunk), 3),
                "ambiguous": sum(r.status == "ambiguous" for r in chunk),
                "correct": sum(r.correct for r in chunk),
                "right_required": sum(r.scored("required") for r in chunk),
                "cost_per_question_usd": round(sum(r.cost_usd for r in chunk) / len(chunk), 5),
            }
        )
    return out


def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    phases = _phases(args)
    wanted = [name.strip() for name in args.phases.split(",") if name.strip()]
    registry = RegistrySettings(answerable_gate=not args.no_gate)
    overrides = {"verify_below": args.verify_below, "min_match_probability": args.min_match}
    registry = dataclasses.replace(
        registry, **{k: v for k, v in overrides.items() if v is not None}
    )
    ask_settings = AskSettings(
        registry=registry,
        statement_timeout_s=settings.statement_timeout_s,
        row_cap=args.row_cap,
        writer=WriterSettings(
            primary_model=args.primary,
            second_model=args.second,
            second_prompt=args.second_prompt,
            mode=args.mode,
            on_disagree=args.on_disagree,
        ),  # fmt: skip
    )
    print(settings.describe())
    print(f"stream    writer mode={args.mode} primary={args.primary} second={args.second} "
          f"on_disagree={args.on_disagree} resolve={args.resolve}")  # fmt: skip
    print(f"registry  min_match={registry.min_match_probability} gate={registry.answerable_gate} "
          f"verify_below={registry.verify_below} min_trust={registry.min_trust}")  # fmt: skip
    print("phases    " + ", ".join(f"{name}: {len(phases[name])}" for name in wanted))
    if args.dry_run:
        print("dry run: nothing called, nothing written")
        return 0

    graph = open_graph(args.store, args.graph)
    ledger_path = args.ledger or str(Path(tempfile.mkdtemp(prefix="shuttle-stream-")) / "ledger.rl")
    ledger = Ledger.open(ledger_path)
    provider = build_provider(settings, ledger.iter_decisions(), lazy_generate=True)
    cache_dir = Path(args.cache_dir).expanduser()
    decider = provider.decider
    generator = _NoWriter() if args.cached_only else provider.generator
    decisions = CachedDecisions(
        decider,
        cache_dir / "decisions.jsonl",
        max_spend_usd=args.max_spend_decide,
        stop_at_cap=True,
    )
    generations = CachedGenerations(
        generator,
        cache_dir / "generations.jsonl",
        max_spend_usd=args.max_spend_generate,
        stop_at_cap=True,
    )
    provider.decider, provider.generator = decisions, generations
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else None
    if out_dir:
        out_dir.mkdir(parents=True, exist_ok=True)

    report: dict = {}
    for name in wanted:
        done = Counter()

        def progress(result: Result, name: str = name, done: Counter = done) -> None:
            done["n"] += 1
            if done["n"] % 25 == 0:
                print(f"  {name}: {done['n']} asked", file=sys.stderr, flush=True)

        run = evaluate(
            graph, ledger, provider, phases[name], ask_settings, gold_row_cap=args.row_cap,
            resolve_policy="" if args.resolve == "none" else args.resolve, progress=progress,
        )  # fmt: skip
        if out_dir:
            with (out_dir / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
                for result in run.results:
                    handle.write(json.dumps(result.as_dict(), ensure_ascii=False) + "\n")
        report[name] = summarise(run.results)
        report[name]["gold_queries_that_failed"] = len(run.skipped_gold)
        report[name]["planned"] = len(phases[name])
        if run.stopped:
            report[name]["stopped"] = run.stopped
        if name == "cold":
            report["cold_learning_curve"] = _curve(run.results, args.bin)
        if run.stopped:
            print(f"stream: {name} {run.stopped}", file=sys.stderr)
            if name != "cold":
                continue
            # the later phases cover what the cold phase got through, and say so
            asked = [result.item for result in run.results]
            shapes = {item.shape for item in asked}
            phases["again"] = asked
            phases["paraphrase"] = [i for i in phases["paraphrase"] if i.shape in shapes]
    tokens = {
        model: {
            "input": totals[0],
            "output": totals[1],
            "cache_read": totals[2],
            "cache_write": totals[3],
            "cache_read_share_of_input": round(
                totals[2] / max(1, totals[0] + totals[2] + totals[3]), 3
            ),
        }
        for model, totals in generations.usage.items()
    }
    report["spend"] = {
        "decide_this_run_usd": round(decisions.fresh_cost_usd, 5),
        "decide_cache_total_usd": round(decisions.spent_usd, 5),
        "decide_live_calls": decisions.misses,
        "decide_cache_hits": decisions.hits,
        "generate_this_run_usd": round(generations.fresh_cost_usd, 5),
        "generate_cache_total_usd": round(generations.spent_usd, 5),
        "generate_live_calls": generations.misses,
        "generate_cache_hits": generations.hits,
        "generate_tokens_by_model": tokens,
        "http_429_decide": getattr(decider, "rate_limited", 0),
        "http_429_generate": getattr(generator, "rate_limited", 0),
    }
    print(json.dumps(report, indent=2))
    print(f"ledger: {ledger_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
