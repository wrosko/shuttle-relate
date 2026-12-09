"""Record the demo's memory: run the benchmark agent in teach mode over a question set against
the demo company graph, with named callers taking the questions in turn.

    cd bench && uv sync
    uv run python ../scripts/record_demo_memory.py --set repeat \
        --memory runs/memory/demo.rl --records runs/demo-memory.jsonl --dry-run

This is the bench's own agent loop, prompt, tools and server (`agent_bench`), unchanged. The
one thing added is who asks: the questions are dealt to the named agents in order (question 1
to the first, 2 to the second, ...), and that name is passed as the `caller` argument of
`ask`, `ask_compound`, `resolve`, `run` and `remember` (whatever the model put there), the
way an MCP client that names itself is recorded. Nothing else about a call is changed, and no
answer is edited afterwards: mistakes stay in the memory as they happened.

The result is a memory store (`--memory`). Export it with
`uv run shuttle store dump MEMORY.rl data/demo/memory.jsonl.gz` at the repository root.
Per-question records (`--records`) hold raw model output and are not committed.

Needs ANTHROPIC_API_KEY (the agent, claude-haiku-5-5) and OPENROUTER_API_KEY (shuttle's
decisions, google/gemini-decision-1), from the environment or the file SHUTTLE_ENV_FILE names.
`--dry-run` prints the plan and makes no model call and no write.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))

from agent_bench import cli, loop  # noqa: E402

AGENTS = ("support-bot", "finance-bot", "ops-bot")
CALLER_TOOLS = ("ask", "ask_compound", "resolve", "run", "remember")
EXPECTED_USD = 0.0021  # per question, teach mode with claude-haiku-5-5, decisions included


def named(arm: loop.Arm, who: list[str]) -> loop.Arm:
    """The same arm, with the current agent's name as `caller` on every memory call: who asks
    is the harness's to say, not the model's."""

    def execute(name: str, args: dict) -> loop.ToolResult:
        if name in CALLER_TOOLS:
            args = {**args, "caller": who[0]}
        return arm.execute(name, args)

    return loop.Arm(arm.name, arm.system, arm.tools, execute)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--set", default="repeat", help="a set name in bench/sets or a .jsonl path")
    p.add_argument("--memory", required=True, help="the memory store to fill (.rl)")
    p.add_argument("--records", required=True, help="per-question records (.jsonl, not committed)")
    p.add_argument("--store", default=str(ROOT / "data" / "company.rl"))
    p.add_argument("--agents", default=",".join(AGENTS), help="comma-separated caller names")
    p.add_argument("--offset", type=int, default=0, help="shift the dealing order (a second set)")
    p.add_argument("--limit", type=int, default=0, help="first N questions only")
    p.add_argument("--cap", type=float, default=1.0, help="stop when this run has spent USD")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    agents = [a.strip() for a in args.agents.split(",") if a.strip()]
    items = cli.read_set(args.set)[: args.limit or None]
    out, memory, store = Path(args.records), Path(args.memory), Path(args.store)
    done = {r["id"] for r in cli.load([out])} if out.exists() else set()
    todo = [(i, it) for i, it in enumerate(items) if it["id"] not in done]
    print(f"agent      {loop.MODELS['haiku']}, effort medium, max turns {loop.MAX_TURNS}")
    print("arm        shuttle-teach (SHUTTLE_MISS=teach, schema notes off)")
    print(f"callers    {', '.join(agents)} (dealt in order, offset {args.offset})")
    print(f"set        {args.set}: {len(items)} questions, {len(todo)} still to run")
    print(f"store      {store}")
    print(f"memory     {memory}")
    print(f"records    {out}")
    print(f"expected   about ${EXPECTED_USD * len(todo):.2f}; cap ${args.cap:.2f}")
    if args.dry_run:
        print("dry run: no model calls, nothing written")
        return 0
    if not store.exists():
        print(f"store not found: {store} (run `uv run shuttle demo setup`)", file=sys.stderr)
        return 2
    from agent_bench import arms

    from shuttle.config import load_settings

    memory.parent.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    server = arms.ShuttleServer(store, memory, "teach")
    print(load_settings().describe(ledger=memory), flush=True)
    who = [agents[0]]
    arm = named(arms.shuttle_arm(server, "teach"), who)
    client = loop.AnthropicClient()
    run_args = argparse.Namespace(arm="shuttle", mode="teach", prompt="teach", model="haiku",
                                  effort="medium")  # fmt: skip
    spent = sum(
        r["agent_cost_usd"] + r["shuttle_decide_usd"] + r["shuttle_generate_usd"]
        for r in (cli.load([out]) if out.exists() else [])
    )
    try:
        for index, item in todo:
            if spent >= args.cap:
                print(f"stopped: cap ${args.cap:.2f} reached (${spent:.4f} spent)")
                return 1
            who[0] = agents[(index + args.offset) % len(agents)]
            run = loop.run_question(client, loop.MODELS["haiku"], arm, item["question"])
            record = {**cli.record_of(item, run, run_args), "caller": who[0]}
            spent += (
                record["agent_cost_usd"]
                + record["shuttle_decide_usd"]
                + record["shuttle_generate_usd"]
            )
            with out.open("a") as f:
                f.write(json.dumps(record, default=str) + "\n")
            mark = "ok  " if record["correct"] else "miss"
            print(f"{item['id']}  {who[0]:<12} {mark}  {record['why']}", flush=True)
    except loop.AccountStop as stop:
        print(f"stopped: {stop}", file=sys.stderr)
        return 1
    finally:
        server.close()
    records = cli.load([out])
    agent = sum(r["agent_cost_usd"] for r in records)
    decide = sum(r["shuttle_decide_usd"] for r in records)
    right = sum(1 for r in records if r["correct"])
    print(f"done: {len(records)} questions, {right} scored right by the bench scorer")
    print(f"spent: agent ${agent:.4f} (Anthropic), decisions ${decide:.4f} (OpenRouter)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
