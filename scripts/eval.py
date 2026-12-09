"""Run a questions file against a store and report coverage, accuracy, silent-wrong rate,
refusal rate, path taken, cost and latency. See `shuttle.evaluation` for the scoring rules.

    uv run python scripts/eval.py --store S.rl --questions Q.jsonl --split test \
        --order registry,grammar --cache ~/.cache/shuttle/decisions.jsonl --out results.jsonl

Model calls go through an on-disk cache with a hard spend cap, so a rerun is free. Keep the
cache, the ledger and the output outside the repository (or in a git-ignored folder).
`--generator FILE` plugs a recorded miss path (JSON lines: question, cypher, params) into the
"generator" rung, so registry -> generator can be measured without code changes.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
from pathlib import Path

from shuttle.config import load_settings
from shuttle.errors import ShuttleError
from shuttle.evaluation import (
    evaluate,
    load_items,
    pad_registry,
    plan,
    recorded_generator,
    seed_registry,
    summarise,
)
from shuttle.grammar import GrammarSettings
from shuttle.graph import Ledger
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import build_provider
from shuttle.providers.layered import CachedDecisions
from shuttle.registry import RegistrySettings
from shuttle.retrieve import RetrievalSettings, two_stage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", required=True)
    parser.add_argument("--questions", required=True)
    parser.add_argument("--graph", help="graph name (default: the store's file name)")
    parser.add_argument("--order", default="registry", help="rungs, e.g. registry,grammar")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="all")
    parser.add_argument("--dev-fraction", type=float, default=0.35)
    parser.add_argument("--holdout-fraction", type=float, default=0.2)
    parser.add_argument("--register", default="per-shape", help="per-shape | others:N | none")
    parser.add_argument(
        "--literals", action="store_true", help="parameterise literals of registered gold"
    )
    parser.add_argument("--sample", type=int, default=0, help="evaluate at most this many")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--cache", help="decision cache file (required for a live run)")
    parser.add_argument("--max-spend", type=float, default=1.5, help="hard cap in USD")
    parser.add_argument("--ledger", help="ledger store to write (default: a temporary one)")
    parser.add_argument("--generator", help="recorded miss path: JSON lines file")
    parser.add_argument("--out", help="write one JSON line per question here")
    parser.add_argument("--row-cap", type=int, default=5000)
    parser.add_argument("--k", type=int, help="registry shortlist size")
    parser.add_argument("--representation", help="registry candidate representation")
    parser.add_argument("--min-match", type=float, help="registry match threshold")
    parser.add_argument("--min-slot", type=float, help="registry parameter threshold")
    parser.add_argument("--serve-proposed", action="store_true")
    parser.add_argument(
        "--no-returns",
        action="store_true",
        help="match state without each template's returned columns (before fix 6)",
    )
    parser.add_argument("--min-expressible", type=float, help="grammar gate threshold")
    parser.add_argument("--min-faithful", type=float, help="grammar verification threshold")
    parser.add_argument("--min-probability", type=float, help="grammar choice threshold")
    parser.add_argument("--shortlist-above", type=int,
                        help="hybrid shortlist above this many templates (0: off)")  # fmt: skip
    parser.add_argument("--shortlist-top", type=int, help="templates the hybrid shortlist keeps")
    parser.add_argument("--shortlist-order", choices=("registry", "fused"), default="registry",
                        help="order of the shortlisted templates in the match state")  # fmt: skip
    parser.add_argument("--fallback", choices=("off", "all", "widen", "check"),
                        help="two-stage match: what an uncertain choice falls back to")  # fmt: skip
    parser.add_argument("--fallback-above", type=int,
                        help="with a fallback, the shortlist runs above this size")  # fmt: skip
    parser.add_argument("--fallback-top", type=int, help="templates the 'widen' fallback keeps")
    parser.add_argument("--fallback-on-none", choices=("yes", "no"),
                        help="a confident 'none' from the shortlist falls back too")  # fmt: skip
    parser.add_argument("--fallback-below", type=float,
                        help="a shortlist choice under this falls back too")  # fmt: skip
    parser.add_argument("--fallback-hash", choices=("yes", "no"),
                        help="the fallback also with the hashed bag-of-words embedder")  # fmt: skip
    parser.add_argument(
        "--pad-to", type=int, help="add schema-derived distractor templates up to this size"
    )
    parser.add_argument("--dry-run", action="store_true", help="plan only: no calls, no writes")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ShuttleError as error:
        print(f"eval: {error}", file=sys.stderr)
        return 2


class MatchCalls:
    """Wraps the provider to note each question's template-choice calls: how many templates
    the state listed, the choice and its probability. Everything else passes through."""

    def __init__(self, inner):
        self._inner = inner
        self._calls: list[dict] = []
        self.per_question: list[list[dict]] = []

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def decide(self, state, questions):
        result = self._inner.decide(state, questions)
        if [q.id for q in questions] == ["template"]:
            answer = result.answer("template")
            self._calls.append({
                "templates": len(questions[0].options) - 1,
                "choice": None if answer is None else answer.choice,
                "p": None if answer is None else round(answer.probability, 4),
            })  # fmt: skip
        return result

    def close(self, _result) -> None:
        self.per_question.append(self._calls)
        self._calls = []

    def summary(self, settings: AskSettings) -> dict:
        """Share of questions settled by the first template choice (no second one), and how
        many had a second."""
        floor = settings.registry.min_match_probability
        firsts = [calls[0] for calls in self.per_question if calls]
        settled = sum(c["p"] is not None and c["p"] >= floor for c in firsts)
        return {
            "questions_with_a_choice": len(firsts),
            "first_choice_at_floor": settled,
            "second_choice": sum(len(calls) > 1 for calls in self.per_question),
            "first_choice_templates_median": (
                sorted(c["templates"] for c in firsts)[len(firsts) // 2] if firsts else 0
            ),
        }


def _override(settings, **values):
    return dataclasses.replace(settings, **{k: v for k, v in values.items() if v is not None})


def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    items = load_items(args.questions)
    chosen = plan(
        items, split=args.split, dev_fraction=args.dev_fraction,
        holdout_fraction=args.holdout_fraction, register=args.register, sample=args.sample,
        seed=args.seed,
    )  # fmt: skip
    ask_settings = AskSettings(
        retrieval=_override(
            RetrievalSettings(registry_order=args.shortlist_order == "registry"),
            above=args.shortlist_above,
            top=args.shortlist_top,
            fallback={None: None, "off": ""}.get(args.fallback, args.fallback),
            fallback_above=args.fallback_above,
            fallback_top=args.fallback_top,
            fallback_hash={"yes": True, "no": False}.get(args.fallback_hash),
            fallback_on_none={"yes": True, "no": False}.get(args.fallback_on_none),
            fallback_below=args.fallback_below,
        ),  # fmt: skip
        order=tuple(part.strip() for part in args.order.split(",") if part.strip()),
        registry=_override(
            RegistrySettings(),
            shortlist_k=args.k,
            representation=args.representation,
            min_match_probability=args.min_match,
            min_slot_probability=args.min_slot,
            serve_proposed=args.serve_proposed or None,
            state_returns=False if args.no_returns else None,
        ),  # fmt: skip
        grammar=_override(
            GrammarSettings(),
            min_expressible=args.min_expressible,
            min_faithful=args.min_faithful,
            min_probability=args.min_probability,
        ),  # fmt: skip
        statement_timeout_s=settings.statement_timeout_s,
        row_cap=args.row_cap,
    )
    print(settings.describe())
    print(f"questions {len(items)} loaded; split={args.split} seed={args.seed}: evaluate "
          f"{len(chosen.evaluate)}, register {len(chosen.register)} gold templates, "
          f"{len(chosen.held_out_shapes)} shapes held out of the registry")  # fmt: skip
    print(f"order     {' -> '.join(ask_settings.order)} -> refuse")
    if args.dry_run:
        print("dry run: nothing called, nothing written")
        return 0
    if settings.decide_backend == "openrouter" and not args.cache:
        raise ShuttleError("a live run needs --cache (outside the repository)")

    graph = open_graph(args.store, args.graph)
    ledger_path = args.ledger or str(Path(tempfile.mkdtemp(prefix="shuttle-eval-")) / "ledger.rl")
    ledger = Ledger.open(ledger_path)
    provider = build_provider(
        dataclasses.replace(settings, generate_backend="fake"), ledger.iter_decisions()
    )
    cached = None
    if args.cache:
        cached = CachedDecisions(provider.decider, args.cache, max_spend_usd=args.max_spend)
        provider.decider = cached
    run = seed_registry(graph, ledger, chosen.register, literals=args.literals)
    if args.pad_to:
        padded = pad_registry(graph, ledger, args.pad_to)
        print(f"registry padded with {padded} distractor templates")
    generator = recorded_generator(args.generator) if args.generator else None
    stages = MatchCalls(provider)
    print(f"embedder  {stages.embedding_model}; two-stage match: "
          f"{two_stage(ask_settings.retrieval, stages)}")  # fmt: skip
    run = evaluate(graph, ledger, stages, chosen.evaluate, ask_settings, run=run,
                   generator=generator, gold_row_cap=args.row_cap,
                   progress=stages.close)  # fmt: skip
    if args.out:
        with Path(args.out).open("w", encoding="utf-8") as handle:
            for result, calls in zip(run.results, stages.per_question, strict=True):
                line = {**result.as_dict(), "match_calls": calls}
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    summary = {"all": summarise(run.results), "stages": stages.summary(ask_settings)}
    for name, subset in (
        ("registered_shapes", [r for r in run.results if r.registered_shape]),
        ("unregistered_answerable",
         [r for r in run.results if not r.registered_shape and r.item.answerable]),
        ("unanswerable", [r for r in run.results if not r.item.answerable]),
    ):  # fmt: skip
        if subset and len(subset) != len(run.results):
            summary[name] = summarise(subset)
    summary["registry"] = {
        "templates_registered": run.registered,
        "registration_errors": len(run.registration_errors),
        "gold_queries_that_failed": len(run.skipped_gold),
    }
    if cached is not None:
        summary["spend"] = {
            "this_run_usd": round(cached.fresh_cost_usd, 6),
            "cache_total_usd": round(cached.spent_usd, 6),
            "cache_hits": cached.hits,
            "live_calls": cached.misses,
        }
    print(json.dumps(summary, indent=2))
    for line in run.registration_errors[:5]:
        print(f"registration error: {line[:200]}", file=sys.stderr)
    print(f"ledger: {ledger_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
