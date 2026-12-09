"""Command line: `run` one arm over one question set, `table` and `consistency` over records.

    uv run python -m agent_bench run --arm plain --set single --dry-run
    uv run python -m agent_bench table runs/*.jsonl
    uv run python -m agent_bench consistency runs/plain-consistency-haiku.jsonl

`run` appends one record per question to `runs/<name>.jsonl` and skips ids already there, so
an interrupted run resumes. A warm run reuses the memory store of an earlier one (`--memory`).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from agent_bench import loop
from agent_bench.report import consistency, consistency_text, load, table
from agent_bench.score import score

BENCH = Path(__file__).resolve().parents[1]
ROOT = BENCH.parent
SETS = BENCH / "sets"
RUNS = BENCH / "runs"

# Measured cost per question with claude-haiku-5-5 (sonnet: the plain and writers arms only),
# for the dry-run estimate.
EXPECTED_USD = {
    ("plain", "haiku"): 0.0017,
    ("relate-mcp", "haiku"): 0.0028,
    ("shuttle-writers", "haiku"): 0.0102,
    ("shuttle-cheap", "haiku"): 0.0025,
    ("shuttle-teach", "haiku"): 0.0018,
    ("plain", "sonnet"): 0.0211,
    ("shuttle-writers", "sonnet"): 0.0148,
}


def read_set(name: str) -> list[dict]:
    path = Path(name) if name.endswith(".jsonl") else SETS / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def arm_key(args: argparse.Namespace) -> str:
    return f"shuttle-{args.mode}" if args.arm == "shuttle" else args.arm


def record_of(item: dict, run: loop.Run, args: argparse.Namespace) -> dict:
    verdict = score(item, run.final, run.failure)
    events = [c.get("events") or {} for c in run.calls]
    return {
        "id": item["id"],
        "set": item.get("set"),
        "shape_id": item.get("shape_id"),
        "kind": item["kind"],
        "question": item["question"],
        "arm": arm_key(args),
        "prompt": args.prompt if args.arm == "shuttle" else "",
        "model": loop.MODELS[args.model],
        "effort": args.effort,
        "correct": verdict["correct"],
        "lenient": verdict["lenient"],
        "credit": verdict["credit"],
        "why": verdict["why"],
        "turns": run.turns,
        "tool_calls": run.tool_calls,
        "tool_errors": run.tool_errors,
        "nudges": run.nudges,
        "usage": run.usage,
        "per_turn_cache_read": run.per_turn_cache_read,
        "agent_cost_usd": run.agent_cost_usd,
        "shuttle_decide_usd": sum(e.get("decide_usd", 0.0) for e in events),
        "shuttle_generate_usd": sum(e.get("generate_usd", 0.0) for e in events),
        "wall_s": run.api_s + run.tool_s,
        "failure": run.failure,
        "stop_reasons": run.stop_reasons,
        "final": run.final,
        "calls": run.calls,
    }


def cmd_run(args: argparse.Namespace, client: loop.Client | None = None) -> int:
    items = read_set(args.set)[: args.limit or None]
    name = args.name or f"{arm_key(args)}-{Path(args.set).stem}-{args.model}"
    out = RUNS / f"{name}.jsonl"
    memory = Path(args.memory) if args.memory else RUNS / "memory" / f"{name}.rl"
    store = Path(args.store)
    done = {r["id"] for r in load([out])} if out.exists() else set()
    todo = [it for it in items if it["id"] not in done]
    estimate = EXPECTED_USD.get((arm_key(args), args.model))
    print(
        f"arm        {arm_key(args)}"
        + (f" (prompt {args.prompt})" if args.arm == "shuttle" else "")
    )
    print(f"model      {loop.MODELS[args.model]}, effort {args.effort}, max turns {loop.MAX_TURNS}")
    print(f"set        {args.set}: {len(items)} questions, {len(todo)} still to run")
    print(f"store      {store}")
    if args.arm == "shuttle":
        print(f"memory     {memory}  (SHUTTLE_MISS={args.mode}, schema notes off)")
    print(f"records    {out}")
    if estimate is not None:
        print(f"expected   about ${estimate * len(todo):.2f} (${estimate}/question measured)")
    print(f"cap        ${args.cap:.2f} for this run")
    if args.dry_run:
        print("dry run: no model calls, nothing written")
        return 0
    if args.arm == "relate-mcp" and not os.environ.get("RELATE_BIN"):
        print("skipped: RELATE_BIN is not set (path to the `relate` binary)")
        return 0
    if not store.exists():
        print(f"store not found: {store} (run `uv run shuttle demo setup`)", file=sys.stderr)
        return 2
    from agent_bench import arms

    client = client or loop.AnthropicClient()
    if args.arm == "plain":
        graph = arms.PlainGraph(store)
        arm, close = arms.plain_arm(graph), graph.close
    elif args.arm == "shuttle":
        memory.parent.mkdir(parents=True, exist_ok=True)
        server = arms.ShuttleServer(store, memory, args.mode)
        arm, close = arms.shuttle_arm(server, args.prompt), server.close
    else:
        relate = arms.RelateMcp(os.environ["RELATE_BIN"], store)
        arm, close = arms.relate_mcp_arm(relate), relate.close
    out.parent.mkdir(parents=True, exist_ok=True)
    spent = sum(
        r["agent_cost_usd"] + r["shuttle_decide_usd"] + r["shuttle_generate_usd"]
        for r in (load([out]) if out.exists() else [])
    )
    try:
        for item in todo:
            if spent >= args.cap:
                print(f"stopped: cap ${args.cap:.2f} reached (${spent:.4f} spent)")
                return 1
            run = loop.run_question(
                client, loop.MODELS[args.model], arm, item["question"], effort=args.effort
            )
            record = record_of(item, run, args)
            spent += (
                record["agent_cost_usd"]
                + record["shuttle_decide_usd"]
                + record["shuttle_generate_usd"]
            )
            with out.open("a") as f:
                f.write(json.dumps(record, default=str) + "\n")
            print(f"{item['id']}  {'ok  ' if record['correct'] else 'miss'}  {record['why']}")
    except loop.AccountStop as stop:
        print(f"stopped: {stop}", file=sys.stderr)
        return 1
    finally:
        close()
    records = load([out])
    md, _ = table({name: records})
    print(md)
    return 0


def cmd_table(args: argparse.Namespace) -> int:
    groups = {Path(p).stem: load([p]) for p in args.files}
    md, csv = table(groups)
    print(md)
    if args.csv:
        Path(args.csv).write_text(csv)
    return 0


def cmd_consistency(args: argparse.Namespace) -> int:
    print(consistency_text(consistency(load(args.files))))
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent_bench", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="run one arm over one question set")
    r.add_argument("--arm", choices=("plain", "shuttle", "relate-mcp"), required=True)
    r.add_argument("--set", required=True, help="a set name in sets/ or a .jsonl path")
    r.add_argument("--model", choices=tuple(loop.MODELS), default="haiku")
    r.add_argument("--effort", default="medium")
    r.add_argument("--mode", choices=("writers", "cheap", "teach"), default="teach",
                   help="shuttle: what a miss does (SHUTTLE_MISS)")  # fmt: skip
    r.add_argument("--prompt", choices=("v2", "v1"), default="v2",
                   help="shuttle writers/cheap: system prompt V2 (measured) or V1")  # fmt: skip
    r.add_argument("--store", default=str(ROOT / "data" / "company.rl"))
    r.add_argument("--memory", help="shuttle memory store (.rl); reuse one for a warm run")
    r.add_argument("--name", help="run name (records go to runs/NAME.jsonl)")
    r.add_argument("--limit", type=int, default=0, help="first N questions only")
    r.add_argument("--cap", type=float, default=2.0, help="stop when this run has spent USD")
    r.add_argument("--dry-run", action="store_true")
    t = sub.add_parser("table", help="summary table over record files")
    t.add_argument("files", nargs="+")
    t.add_argument("--csv", help="also write the table as CSV")
    c = sub.add_parser("consistency", help="distinct result sets per question shape")
    c.add_argument("files", nargs="+")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return {"run": cmd_run, "table": cmd_table, "consistency": cmd_consistency}[args.command](args)
