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
# Rough guesses for the investigation sets (no run yet; about 12 to 25 turns a task, mostly
# cached). Replace with measured values after the first run.
EXPECTED_INVESTIGATION_USD = {
    ("plain", "haiku"): 0.02,
    ("shuttle-teach", "haiku"): 0.03,
    ("shuttle-findings", "haiku"): 0.03,
    ("plain", "sonnet"): 0.25,
    ("shuttle-teach", "sonnet"): 0.35,
    ("shuttle-findings", "sonnet"): 0.35,
}


def read_set(name: str) -> list[dict]:
    path = Path(name) if name.endswith(".jsonl") else SETS / f"{name}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def arm_key(args: argparse.Namespace) -> str:
    return f"shuttle-{args.mode}" if args.arm == "shuttle" else args.arm


def is_investigation(items: list[dict]) -> bool:
    return bool(items) and all(it["kind"] == "investigation" for it in items)


def record_of(
    item: dict, run: loop.Run, args: argparse.Namespace, extra: dict | None = None
) -> dict:
    investigation = item["kind"] == "investigation"
    if investigation:  # judged afterwards: `python -m agent_bench judge RUNFILE`
        verdict = {"correct": False, "lenient": False, "credit": 0.0, "why": "not judged yet"}
    else:
        verdict = score(item, run.final, run.failure)
    events = [c.get("events") or {} for c in run.calls]
    record = {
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
        "reminders": run.reminders,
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
    if investigation:
        from agent_bench import findings

        record.update(findings.investigation_fields(item))
    record.update(extra or {})
    return record


def cmd_run(args: argparse.Namespace, client: loop.Client | None = None) -> int:
    if args.arm == "shuttle" and args.mode == "findings":
        from agent_bench import findings

        return findings.run_findings(args, client, sys.modules[__name__])
    items = read_set(args.set)[: args.limit or None]
    investigation = is_investigation(items)
    max_turns = loop.INVESTIGATION_MAX_TURNS if investigation else loop.MAX_TURNS
    name = args.name or f"{arm_key(args)}-{Path(args.set).stem}-{args.model}"
    out = RUNS / f"{name}.jsonl"
    memory = Path(args.memory) if args.memory else RUNS / "memory" / f"{name}.rl"
    store = Path(args.store)
    done = {r["id"] for r in load([out])} if out.exists() else set()
    todo = [it for it in items if it["id"] not in done]
    estimate = (EXPECTED_INVESTIGATION_USD if investigation else EXPECTED_USD).get(
        (arm_key(args), args.model)
    )
    print(
        f"arm        {arm_key(args)}"
        + (f" (prompt {args.prompt})" if args.arm == "shuttle" else "")
    )
    print(f"model      {loop.MODELS[args.model]}, effort {args.effort}, max turns {max_turns}")
    print(f"set        {args.set}: {len(items)} questions, {len(todo)} still to run")
    print(f"store      {store}")
    if args.arm == "shuttle":
        print(f"memory     {memory}  (SHUTTLE_MISS={args.mode}, schema notes off)")
    print(f"records    {out}")
    if estimate is not None:
        how = "rough guess, not measured" if investigation else "measured"
        print(f"expected   about ${estimate * len(todo):.2f} (${estimate}/question, {how})")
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
    if investigation:
        arm = arms.investigation_arm(arm)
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
                client,
                loop.MODELS[args.model],
                arm,
                item["question"],
                effort=args.effort,
                max_turns=max_turns,
            )
            record = record_of(item, run, args)
            spent += (
                record["agent_cost_usd"]
                + record["shuttle_decide_usd"]
                + record["shuttle_generate_usd"]
            )
            with out.open("a") as f:
                f.write(json.dumps(record, default=str) + "\n")
            if investigation:
                print(
                    f"{item['id']}  {run.turns} turns  {run.tool_calls} calls  "
                    f"{run.failure or 'ok'}"
                )
            else:
                print(f"{item['id']}  {'ok  ' if record['correct'] else 'miss'}  {record['why']}")
    except loop.AccountStop as stop:
        print(f"stopped: {stop}", file=sys.stderr)
        return 1
    finally:
        close()
    records = load([out])
    if investigation:
        print(f"records written; judge them with: python -m agent_bench judge {out}")
        return 0
    md, _ = table({name: records})
    print(md)
    return 0


def cmd_table(args: argparse.Namespace) -> int:
    from agent_bench import report

    groups = {Path(p).stem: load([p]) for p in args.files}
    if any("rubric" in r for rs in groups.values() for r in rs):
        text, csvs = report.investigation_report(groups)
        print(text)
        if args.csv:
            base = Path(args.csv)
            for key, body in csvs.items():
                path = base if key == "main" else base.with_name(f"{base.stem}-{key}{base.suffix}")
                if body:
                    path.write_text(body)
        return 0
    md, csv = table(groups)
    print(md)
    if args.csv:
        Path(args.csv).write_text(csv)
    return 0


def _read_both(names: list[str]) -> list[dict]:
    items: list[dict] = []
    for name in names:
        items += read_set(name)
    return items


def cmd_build_investigation(args: argparse.Namespace) -> int:
    from agent_bench import investigation as inv
    from agent_bench.arms import PlainGraph

    store = Path(args.store)
    print(f"store      {store}")
    print(f"writes     {SETS / 'investigation.jsonl'}, {SETS / 'investigation_followon.jsonl'}")
    print("model      none (gold values come from the store)")
    defs = inv.definitions()
    n_facts = sum(len(d["facts"]) for d in defs)
    print(f"definitions {len(defs)} tasks, {n_facts} parent facts, 3 follow-ons each")
    if args.dry_run:
        print("dry run: no model calls, nothing written")
        return 0
    if not store.exists():
        print(f"store not found: {store} (run `uv run shuttle demo setup`)", file=sys.stderr)
        return 2
    graph = PlainGraph(store)
    try:
        parents, followons = inv.build_items(graph.run_gold)
    finally:
        graph.close()
    inv.write_jsonl(SETS / "investigation.jsonl", parents)
    inv.write_jsonl(SETS / "investigation_followon.jsonl", followons)
    print(f"wrote {len(parents)} tasks and {len(followons)} follow-ons")
    return 0


def cmd_gold(args: argparse.Namespace) -> int:
    """Re-run every gold statement and compare with the recorded value."""
    from agent_bench import investigation as inv
    from agent_bench.arms import PlainGraph

    names = [n for part in args.set for n in part.split(",") if n]
    names = names or ["investigation", "investigation_followon"]
    items = _read_both(names)
    store = Path(args.store)
    n_facts = sum(len(it["rubric"]) for it in items)
    print(f"sets       {', '.join(names)}: {len(items)} tasks, {n_facts} facts")
    print(f"store      {store}")
    print("model      none")
    if not store.exists():
        print(f"store not found: {store} (run `uv run shuttle demo setup`)", file=sys.stderr)
        return 2
    graph = PlainGraph(store)
    bad = 0
    try:
        for it in items:
            for f in it["rubric"]:
                try:
                    value = inv.normalize_rows(graph.run_gold(f["gold_cypher"], f["gold_params"]))
                    ok = inv.same_value(value, f["gold_value"])
                except Exception as error:
                    value, ok = f"error: {type(error).__name__}: {error}", False
                if not ok:
                    bad += 1
                    print(
                        f"MISMATCH {it['id']} {f['id']}: stored {f['gold_value']!r}, got {value!r}"
                    )
                elif args.verbose:
                    print(f"ok       {it['id']} {f['id']}")
    finally:
        graph.close()
    print(f"{n_facts - bad}/{n_facts} gold values reproduced" + (f", {bad} differ" if bad else ""))
    return 1 if bad else 0


def cmd_judge(args: argparse.Namespace, client: loop.Client | None = None) -> int:
    from agent_bench import judge

    files = [Path(p) for p in args.files]
    by_file = {p: load([p]) for p in files}
    records = [r for rs in by_file.values() for r in rs if "rubric" in r]
    cheap, model = judge.plan(records)
    arms_seen = sorted({r.get("arm", "?") for r in records})
    sets_seen = sorted({r.get("set") or "?" for r in records})
    print(f"judge      {judge.JUDGE_MODEL} (strict yes/no per fact; string check first)")
    print(
        f"records    {', '.join(map(str, files))}: {len(records)} answers, "
        f"arms {arms_seen}, sets {sets_seen}"
    )
    print(f"facts      {len(cheap)} resolved by string check, {len(model)} for the model")
    print(f"expected   {len(model)} calls, about ${judge.estimate_usd(model):.4f}")
    print(f"cap        ${args.cap:.2f}")
    if args.dry_run:
        print("dry run: no model calls, nothing written")
        return 0
    client = client or loop.AnthropicClient()
    try:
        out = judge.judge_records(records, client, args.cap)
    except loop.AccountStop as stop:
        print(f"stopped: {stop}", file=sys.stderr)
        return 1
    for path, rs in by_file.items():
        judge.write_records(path, rs)
    print(
        f"judged: {out['string']} by string check, {out['model_calls']} model calls, "
        f"${out['spent']:.4f}" + ("; stopped at the cap" if out["stopped"] else "")
    )
    return 1 if out["stopped"] else 0


def cmd_sample_judgments(args: argparse.Namespace) -> int:
    from agent_bench import judge

    files = [Path(p) for p in args.files]
    rows = judge.sample_rows({p.stem: load([p]) for p in files}, args.n, args.seed)
    out = Path(args.out)
    print(f"records    {', '.join(map(str, files))}")
    print(f"sample     {len(rows)} judgments (n={args.n}, seed={args.seed}) to {out}")
    if args.dry_run:
        print("dry run: nothing written")
        return 0
    out.parent.mkdir(parents=True, exist_ok=True)
    judge.write_csv(out, rows)
    print(
        "fill in the `human` column with yes or no, then: python -m agent_bench agreement "
        + str(out)
    )
    return 0


def cmd_agreement(args: argparse.Namespace) -> int:
    from agent_bench import judge

    result = judge.agreement(Path(args.csv))
    print(f"rows {result['rows']}, with a human answer {result['human_filled']}")
    if not result["human_filled"]:
        print("the human column is empty: nothing to compare")
        return 0
    print(f"agreement {result['agree']}/{result['human_filled']} = {result['agreement']:.3f}")
    for source, s in result["by_source"].items():
        print(f"  {source}: {s['agree']}/{s['n']}")
    print(
        f"judge yes, human no: {result['judge_yes_human_no']}; "
        f"judge no, human yes: {result['judge_no_human_yes']}"
    )
    for d in result["disagreements"]:
        print(f"  differs: {d['task']} {d['fact_id']} (judge {d['judgment']}, {d['source']})")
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
    r.add_argument("--mode", choices=("writers", "cheap", "teach", "findings"), default="teach",
                   help="shuttle: what a miss does (SHUTTLE_MISS); findings = teach plus "
                   "note, find, rerun (two phases, see README)")  # fmt: skip
    r.add_argument("--prompt", choices=("v2", "v1"), default="v2",
                   help="shuttle writers/cheap: system prompt V2 (measured) or V1")  # fmt: skip
    r.add_argument("--store", default=str(ROOT / "data" / "company.rl"))
    r.add_argument("--memory", help="shuttle memory store (.rl); reuse one for a warm run")
    r.add_argument("--name", help="run name (records go to runs/NAME.jsonl)")
    r.add_argument("--limit", type=int, default=0, help="first N questions only")
    r.add_argument("--cap", type=float, default=2.0, help="stop when this run has spent USD")
    r.add_argument("--followon-set", default="investigation_followon",
                   help="findings mode: the phase 2 set")  # fmt: skip
    r.add_argument("--phase", choices=("1", "2", "both"), default="both",
                   help="findings mode: which phase to run")  # fmt: skip
    r.add_argument("--types", help="findings mode: follow-on types to run, e.g. reworded,changed")
    r.add_argument("--stale", action="store_true",
                   help="findings mode: run phase 2 on a copy of the store with rows changed "
                   "(stale-finding probe)")  # fmt: skip
    r.add_argument("--stale-store", help="path for the changed copy (default runs/stores/)")
    r.add_argument("--dry-run", action="store_true")
    t = sub.add_parser("table", help="summary table over record files")
    t.add_argument("files", nargs="+")
    t.add_argument("--csv", help="also write the table as CSV")
    c = sub.add_parser("consistency", help="distinct result sets per question shape")
    c.add_argument("files", nargs="+")
    b = sub.add_parser(
        "build-investigation", help="write the investigation sets from their definitions"
    )
    b.add_argument("--store", default=str(ROOT / "data" / "company.rl"))
    b.add_argument("--dry-run", action="store_true")
    g = sub.add_parser("gold", help="re-derive every gold value of a set; fail on a mismatch")
    g.add_argument("--set", action="append", default=[], help="set name (repeat or comma-separate)")
    g.add_argument("--store", default=str(ROOT / "data" / "company.rl"))
    g.add_argument("--verbose", action="store_true")
    j = sub.add_parser("judge", help="judge the rubric facts of investigation run files")
    j.add_argument("files", nargs="+")
    j.add_argument("--cap", type=float, default=1.0, help="stop when the judge has spent USD")
    j.add_argument("--dry-run", action="store_true")
    sj = sub.add_parser(
        "sample-judgments", help="a seeded CSV sample of judgments for a hand check"
    )
    sj.add_argument("files", nargs="+")
    sj.add_argument("--n", type=int, default=30)
    sj.add_argument("--seed", type=int, default=7)
    sj.add_argument("--out", default=str(RUNS / "judge-sample.csv"))
    sj.add_argument("--dry-run", action="store_true")
    ag = sub.add_parser("agreement", help="judge-human agreement from a filled-in sample CSV")
    ag.add_argument("csv")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    commands = {
        "run": cmd_run,
        "table": cmd_table,
        "consistency": cmd_consistency,
        "build-investigation": cmd_build_investigation,
        "gold": cmd_gold,
        "judge": cmd_judge,
        "sample-judgments": cmd_sample_judgments,
        "agreement": cmd_agreement,
    }
    return commands[args.command](args)
