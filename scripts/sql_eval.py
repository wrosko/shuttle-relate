"""Measure shuttle over two stores without a writer: store routing, the SQL registry path and
cross-store plans, from seeded gold templates. Decision-model calls only.

    uv run python scripts/sql_eval.py --store data/company.rl --sql data/finance.sqlite \\
        --cache ~/.cache/shuttle-sql-eval/decisions.jsonl --out results/sql-eval.jsonl

Three measurements, each question asked `--passes` times (a later pass reuses the recorded
decisions, so it shows what a repeat costs):

  routing   one decision per question: which store (or "several")? SQL-only questions should
            go to the SQL store, graph questions to the graph, cross-store ones to "several".
  sql       SQL-only questions through `ask` with the registry rung only: right template,
            right parameters, rows equal to gold. When the store decision says "several",
            `ask` tries each store's registry (most probable first), then the plan runner.
  cross     cross-store questions through the cross-store plan runner: the right two
            templates, a fed list, and the joined rows equal to gold.
  cross-ask the same cross-store questions through `ask`, to check that the fallback hands
            them to the plan runner instead of serving one store's template.

With `--writer` no gold template is seeded: the registry starts empty, the query writers
(the configured pair, `SHUTTLE_WRITERS`) write each SQL-only question's query, and what they
agree on is registered and reused by later passes and by the cross-store plans. "Right" is
then rows equal to gold only (no template or parameter check); `--generate-cache` keeps the
writer responses with their own spend cap.

Prints the resolved configuration first. A live run needs --cache (kept outside the
repository); the cache carries a hard spend cap. Nothing is written to the repository.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import tempfile
import time
from pathlib import Path

from shuttle.config import load_settings
from shuttle.contracts import Answer, QueryRows, Question, Refusal
from shuttle.demo.storequestions import CROSS_QUESTIONS, SQL_QUESTIONS
from shuttle.demo.storeseed import seed_templates
from shuttle.errors import ShuttleError
from shuttle.evaluation import Meter, load_items, required_rows
from shuttle.graph import Ledger
from shuttle.misspath import WriterSettings
from shuttle.pipeline import GENERATOR, REGISTRY, AskSettings, Recorder, open_graph, open_sql
from shuttle.plan.cross import CrossSettings, ask_cross
from shuttle.plan.model import CompoundAnswer
from shuttle.providers import build_provider
from shuttle.providers.layered import CachedDecisions, CachedGenerations
from shuttle.registry import RegistrySettings
from shuttle.targets.mapping import map_stores
from shuttle.targets.router import FALLBACK, SEVERAL, ask_routed, choose_target, joint_name


class _Costed(Meter):
    """A `Meter` that also totals what the model calls of one question cost."""

    def reset(self) -> None:
        super().reset()
        self.cost_usd = 0.0

    def decide(self, state, questions):
        result = super().decide(state, questions)
        self.cost_usd += result.cost_usd
        return result

    def generate(self, prompt, schema):
        result = super().generate(prompt, schema)
        self.cost_usd += result.cost_usd
        return result


def _lines(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _same(gold: QueryRows, got: QueryRows, required: list[str], question: str, sql: str) -> bool:
    verdict = required_rows(gold, got, required, question, sql)
    return bool(verdict) if verdict is not None else gold.rows == got.rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--store", required=True, help="the company graph (.rl)")
    parser.add_argument("--sql", required=True, help="the finance SQLite file")
    parser.add_argument("--data", default="data", help="folder of the question files")
    parser.add_argument("--graph-questions", type=int, default=40,
                        help="how many graph questions to route (spread over the set)")  # fmt: skip
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--limit", type=int, default=0, help="at most this many per set")
    parser.add_argument("--cache", help="decision cache file (required for a live run)")
    parser.add_argument("--max-spend", type=float, default=0.5, help="decision cap in USD")
    parser.add_argument("--writer", action="store_true",
                        help="seed nothing: the query writers write the queries")  # fmt: skip
    parser.add_argument("--generate-cache", help="writer response cache (needed with --writer)")
    parser.add_argument("--max-generate-spend", type=float, default=2.0, help="writer cap, USD")
    parser.add_argument("--out", help="write one JSON line per question and pass here")
    parser.add_argument("--dry-run", action="store_true", help="plan only: no calls, no writes")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except ShuttleError as exc:
        print(f"sql_eval: {exc}")
        return 2


def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    data = Path(args.data)
    sql_items, cross_items = _lines(data / SQL_QUESTIONS), _lines(data / CROSS_QUESTIONS)
    graph_items = [i for i in load_items(data / "questions.jsonl") if i.answerable]
    step = max(1, len(graph_items) // max(1, args.graph_questions))
    graph_items = graph_items[::step][: args.graph_questions]
    if args.limit:
        sql_items, cross_items = sql_items[: args.limit], cross_items[: args.limit]
        graph_items = graph_items[: args.limit]
    print(settings.describe())
    print(f"questions {len(sql_items)} SQL-only, {len(graph_items)} graph, {len(cross_items)} "
          f"cross-store; {args.passes} passes; "
          + ("writers, nothing seeded" if args.writer else "no writer, no proposer"))  # fmt: skip
    if args.dry_run:
        print("dry run: nothing called, nothing written")
        return 0
    if settings.decide_backend == "openrouter" and not args.cache:
        raise ShuttleError("a live run needs --cache (outside the repository)")
    if args.writer and settings.generate_backend == "anthropic" and not args.generate_cache:
        raise ShuttleError("a live writer run needs --generate-cache (outside the repository)")

    graph, sql = open_graph(args.store), open_sql(args.sql)
    stores = [graph, sql]
    ledger_path = str(Path(tempfile.mkdtemp(prefix="shuttle-sql-eval-")) / "ledger.rl")
    ledger = Ledger.open(ledger_path)
    provider = build_provider(
        settings if args.writer else dataclasses.replace(settings, generate_backend="fake"),
        ledger.iter_decisions(), lazy_generate=True,
    )  # fmt: skip
    cache = None
    if args.cache:
        Path(args.cache).expanduser().parent.mkdir(parents=True, exist_ok=True)
        cache = CachedDecisions(provider.decider, Path(args.cache).expanduser(),
                                max_spend_usd=args.max_spend, stop_at_cap=True)  # fmt: skip
        provider.decider = cache
    generations = None
    if args.writer and args.generate_cache:
        Path(args.generate_cache).expanduser().parent.mkdir(parents=True, exist_ok=True)
        generations = CachedGenerations(
            provider.generator, Path(args.generate_cache).expanduser(),
            max_spend_usd=args.max_generate_spend, stop_at_cap=True,
        )  # fmt: skip
        provider.generator = generations
    map_stores(stores, ledger.conn)
    seeded = {}
    if not args.writer:
        seeded = seed_templates(graph, sql, ledger, _lines(data / SQL_QUESTIONS),
                                _lines(data / CROSS_QUESTIONS))  # fmt: skip
    print(f"registry  {len(seeded)} gold templates seeded over {graph.name} and {sql.name}")
    writer = None
    if args.writer:
        writer = WriterSettings(
            primary_model=settings.writer_primary, second_model=settings.writer_second,
            second_prompt=settings.writer_second_prompt, mode=settings.writer_mode,
            on_disagree=settings.on_disagree,
        )  # fmt: skip
    meter = _Costed(provider)
    meter.embed, meter.embedding_model = provider.embed, provider.embedding_model
    knobs = AskSettings(
        order=(REGISTRY, GENERATOR) if args.writer else (REGISTRY,),
        registry=RegistrySettings(min_trust=settings.min_trust),
        statement_timeout_s=settings.statement_timeout_s, row_cap=max(settings.row_cap, 200),
        writer=writer,
    )  # fmt: skip
    lines: list[str] = []
    summary: dict = {}

    def timed(run):
        meter.reset()
        started = time.perf_counter()
        out = run()
        wall = time.perf_counter() - started
        # a cached call reports the original call's latency: local time + model time
        return out, wall - meter.wall_s + meter.model_latency_s, meter.cost_usd

    # ---- routing: one decision per question
    expected = (
        [(r["question"], sql.name, "sql") for r in sql_items]
        + [(i.question, graph.name, "graph") for i in graph_items]
        + [(r["question"], SEVERAL, "cross") for r in cross_items]
    )
    routing: dict[str, list[dict]] = {}
    for question, want, kind in expected:
        recorder = Recorder(ledger, meter, Question(question, joint_name(stores)), True)
        ledger.record_question(recorder.question)
        chosen, latency, cost = timed(lambda q=question, r=recorder: choose_target(q, stores, r))
        row = {
            "measure": "routing", "kind": kind, "question": question, "expected": want,
            "chosen": chosen.target, "probability": round(chosen.probability, 4),
            "correct": chosen.target == want, "latency_s": latency, "cost_usd": cost,
        }  # fmt: skip
        routing.setdefault(kind, []).append(row)
        lines.append(json.dumps(row, ensure_ascii=False))
    summary["routing"] = {
        kind: {
            "n": len(rows), "correct": sum(r["correct"] for r in rows),
            "chosen": {c: sum(r["chosen"] == c for r in rows)
                       for c in sorted({r["chosen"] for r in rows})},
            "confident_and_wrong": sum(not r["correct"] and r["probability"] >= 0.5
                                       for r in rows),
            "median_latency_s": _median([r["latency_s"] for r in rows]),
            "mean_cost_usd": _mean([r["cost_usd"] for r in rows]),
        }
        for kind, rows in routing.items()
    }  # fmt: skip

    # ---- SQL-only questions through the registry, routed by the same decision
    for number in range(1, args.passes + 1):
        rows = []
        for item in sql_items:
            out, latency, cost = timed(
                lambda q=item["question"]: ask_routed(q, stores, ledger, meter, knobs)
            )
            gold = sql.target.run(item["sql"], item["params"], row_cap=5000)
            planned = isinstance(out, CompoundAnswer)
            if planned:  # handed to the plan runner: score its one answered step, if any
                done = [s.outcome for s in out.steps if isinstance(s.outcome, Answer)]
                out = done[0] if len(out.steps) == 1 and done else out
            answered = isinstance(out, Answer)
            row = {
                "measure": "sql", "pass": number, "id": item["id"], "shape": item["shape_id"],
                "question": item["question"], "answered": answered, "planned": planned,
                "store": out.question.graph if answered or isinstance(out, Refusal) else SEVERAL,
                "fallback": answered and any(
                    ledger.get_decision(d).slot == FALLBACK for d in out.decision_ids
                ),
                # with --writer nothing is seeded: only the rows are checked
                "template_right": answered and bool(seeded)
                and out.template_id == seeded[item["shape_id"]].id,
                "params_right": answered and bool(seeded)
                and dict(out.query.params) == item["params"],
                "correct": answered and _same(gold, out.rows, item["required"],
                                              item["question"], item["sql"]),
                "outcome": type(out).__name__,
                "query": out.query.text if answered else "",
                "path": getattr(out, "path", ""), "trust": getattr(out, "trust", ""),
                "refusal": out.reason.value if isinstance(out, Refusal) else "",
                "detail": getattr(out, "detail", "")[:200] if isinstance(out, Refusal) else "",
                "latency_s": latency, "cost_usd": cost,
            }  # fmt: skip
            rows.append(row)
            lines.append(json.dumps(row, ensure_ascii=False, default=str))
        summary[f"sql pass {number}"] = _summary(rows) | {
            "template_right": sum(r["template_right"] for r in rows),
            "params_right": sum(r["params_right"] for r in rows),
            "answered_after_fallback": sum(r["fallback"] for r in rows),
            "planned": sum(r["planned"] for r in rows),
            "wrong": sum(r["answered"] and not r["correct"] for r in rows),
            "outcomes": _count(r["outcome"] for r in rows),
            "answered_by_path": _count(r["path"] for r in rows if r["answered"]),
            "refusals": _count(r["refusal"] for r in rows if r["refusal"]),
        }

    # ---- cross-store questions through the plan runner
    cross = CrossSettings(ask=knobs)
    for number in range(1, args.passes + 1):
        rows = []
        for item in cross_items:
            out, latency, cost = timed(
                lambda q=item["question"]: ask_cross(q, stores, ledger, meter, cross)
            )
            want = [seeded[s["template"]].id for s in item["steps"]] if seeded else None
            gold = QueryRows(tuple(item["columns"]), tuple(tuple(r) for r in item["rows"]))
            joined = out.joins[0].rows if out.joins else None
            row = {
                "measure": "cross", "pass": number, "id": item["id"], "shape": item["shape_id"],
                "question": item["question"], "complete": out.complete,
                "steps": len(out.steps),
                "plan_right": want is not None and [s.template_id for s in out.steps] == want,
                "stores": [s.outcome.question.graph for s in out.steps if s.outcome is not None],
                "joined": joined is not None,
                "correct": joined is not None and _same(gold, joined, item["required"],
                                                        item["question"], ""),
                "rows": len(joined.rows) if joined is not None else 0, "gold_rows": len(gold.rows),
                "notes": list(out.notes)[:3], "decide_calls": dict(out.model_calls)["decide"],
                "latency_s": latency, "cost_usd": cost,
            }  # fmt: skip
            rows.append(row)
            lines.append(json.dumps(row, ensure_ascii=False, default=str))
        summary[f"cross pass {number}"] = _summary(rows) | {
            "plan_right": sum(r["plan_right"] for r in rows),
            "joined": sum(r["joined"] for r in rows),
            "wrong_and_joined": sum(r["joined"] and not r["correct"] for r in rows),
        }
    # ---- cross-store questions through `ask`: the fallback must reach the plan runner
    rows = []
    for item in cross_items:
        out, latency, cost = timed(
            lambda q=item["question"]: ask_routed(q, stores, ledger, meter, knobs)
        )
        gold = QueryRows(tuple(item["columns"]), tuple(tuple(r) for r in item["rows"]))
        planned = isinstance(out, CompoundAnswer)
        joined = out.joins[0].rows if planned and out.joins else None
        row = {
            "measure": "cross-ask", "id": item["id"], "shape": item["shape_id"],
            "question": item["question"], "planned": planned,
            "single_store_answer": isinstance(out, Answer),
            # a one-store answer to a two-store question, scored on its own rows
            "single_store_correct": isinstance(out, Answer)
            and _same(gold, out.rows, item["required"], item["question"], ""),
            "correct": joined is not None and _same(gold, joined, item["required"],
                                                    item["question"], ""),
            "latency_s": latency, "cost_usd": cost,
        }  # fmt: skip
        rows.append(row)
        lines.append(json.dumps(row, ensure_ascii=False, default=str))
    summary["cross via ask"] = _summary(rows) | {
        "planned": sum(r["planned"] for r in rows),
        "single_store_answer": sum(r["single_store_answer"] for r in rows),
        "single_store_correct": sum(r["single_store_correct"] for r in rows),
    }
    if cache is not None:
        summary["spend"] = {
            "fresh_usd": round(cache.fresh_cost_usd, 5),
            "recorded_in_cache_usd": round(cache.spent_usd, 5),
            "cache_hits": cache.hits, "cache_misses": cache.misses,
            "rate_limited": getattr(provider.decider, "rate_limited", 0),
        }  # fmt: skip
    if generations is not None:
        summary["spend_writers"] = {
            "fresh_usd": round(generations.fresh_cost_usd, 5),
            "recorded_in_cache_usd": round(generations.spent_usd, 5),
            "cache_hits": generations.hits, "cache_misses": generations.misses,
        }  # fmt: skip
    if args.out:
        Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    ledger.close()
    sql.target.close()
    print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))
    return 0


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    return round(ordered[len(ordered) // 2], 3) if ordered else 0.0


def _mean(values: list[float]) -> float:
    return round(sum(values) / len(values), 6) if values else 0.0


def _count(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return out


def _summary(rows: list[dict]) -> dict:
    return {
        "n": len(rows),
        "correct": sum(r["correct"] for r in rows),
        "median_latency_s": _median([r["latency_s"] for r in rows]),
        "mean_cost_usd": _mean([r["cost_usd"] for r in rows]),
    }


if __name__ == "__main__":
    raise SystemExit(main())
