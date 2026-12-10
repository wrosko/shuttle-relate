"""Findings arm: two phases over one memory store, and the analysis of phase 2.

Phase 1 (caller `analyst-a`) investigates the parent tasks with `run` (questions passed, so runs
are recorded) and calls `note` once with its conclusion and the answer_ids it relied on. The
runner records the finding id of each note. Phase 2 (caller `analyst-b`) gets the follow-on
tasks, calls `find` first and reuses a finding or starts over.

One memory store carries over: after phase 1 the runner copies it to `NAME-p1.rl`, and every
phase 2 (normal or stale probe) starts from its own copy of that snapshot, so one phase 2
cannot change what another one sees. With `--stale` phase 2 runs against a copy of the data
store in which a few documented rows changed (`stale.py`) and the follow-on gold is recomputed
on that copy.

`analyze_phase2` reads only the recorded tool calls, so it can be rerun on old records.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

from agent_bench import arms, loop, stale
from agent_bench.arms import CALLER_A, CALLER_B, FindingsUnavailable
from agent_bench.investigation import render, same_value

FINDINGS_TOOL_NAMES = ("note", "find", "rerun")


def investigation_fields(item: dict) -> dict:
    """What a record of an investigation task carries besides the loop's numbers: the rubric
    (fact text and gold value, no Cypher) and the task's place in the set."""
    return {
        "rubric": [
            {"id": f["id"], "fact": f["fact"], "gold_value": f["gold_value"]}
            for f in item["rubric"]
        ],
        "parent": item.get("parent"),
        "followon_type": item.get("type"),
    }


def phase1_notes(records: list[dict]) -> dict[str, str | None]:
    """Parent task id to the finding id its investigator noted (None when it did not)."""
    return {r["id"]: r.get("finding_id") for r in records}


def noted_finding(calls: list[dict]) -> str | None:
    for c in reversed(calls):
        ev = c.get("events") or {}
        if c["tool"] == "note" and ev.get("note_status") == "noted" and ev.get("finding_id"):
            return ev["finding_id"]
    return None


# ------------------------------------------------------------------------- stale rubric


def stale_setup(
    followons: list[dict], store: Path, original: Path, out_json: Path
) -> tuple[list[dict], dict]:
    """Make the changed copy (once), recompute follow-on gold on it, and return the follow-on
    items with the rubric rebuilt for the copy (`stale_rubric` keeps the old facts of changed
    values) plus the saved description of the probe."""
    if out_json.exists() and store.exists():
        info = json.loads(out_json.read_text())
    else:
        done = stale.make_copy(original, store)
        graph = arms.PlainGraph(store)
        try:
            new_values: dict[str, Any] = {}
            changed: dict[str, list[str]] = {}
            for it in followons:
                for f in it["rubric"]:
                    key = f["gold_cypher"] + json.dumps(f["gold_params"], sort_keys=True)
                    if key not in new_values:
                        from agent_bench.investigation import normalize_rows

                        new_values[key] = normalize_rows(
                            graph.run_gold(f["gold_cypher"], f["gold_params"])
                        )
                    if not same_value(new_values[key], f["gold_value"]):
                        changed.setdefault(it["id"], []).append(f["id"])
        finally:
            graph.close()
        info = {"updates": done, "changed": changed, "new_values": new_values}
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(info, indent=1, default=str))
    return apply_stale(followons, info), info


def apply_stale(followons: list[dict], info: dict) -> list[dict]:
    out = []
    for it in followons:
        changed = set(info["changed"].get(it["id"], []))
        rubric, old = [], []
        for f in it["rubric"]:
            if f["id"] in changed:
                key = f["gold_cypher"] + json.dumps(f["gold_params"], sort_keys=True)
                value = info["new_values"][key]
                old.append({"id": f["id"], "fact": f["fact"], "gold_value": f["gold_value"]})
                rubric.append({**f, "gold_value": value, "fact": render(f["fact_template"], value)})
            else:
                rubric.append(f)
        out.append({**it, "rubric": rubric, "stale_rubric": old, "stale_changed": sorted(changed)})
    return out


# --------------------------------------------------------------------------- analysis


def analyze_phase2(rec: dict) -> dict:
    """Facts about how a phase 2 agent used findings, from its recorded tool calls."""
    parent_id = rec.get("parent_finding_id")
    calls = rec.get("calls") or []
    finds = [c for c in calls if c["tool"] == "find"]
    first = (finds[0].get("events") or {}) if finds else {}
    top = (first.get("findings") or [None])[0]
    seen: list[dict] = [f for c in finds for f in (c.get("events") or {}).get("findings") or []]
    parent = next((f for f in seen if parent_id and f["finding_id"] == parent_id), None)
    used = parent or top
    reruns = [c for c in calls if c["tool"] == "rerun"]
    step_queries = set(used["step_queries"]) if used else set()
    after_find = calls[calls.index(finds[0]) + 1 :] if finds else []
    via_run = [
        c
        for c in after_find
        if c["tool"] == "run"
        and (c.get("events") or {}).get("run_query")
        and (c["events"]["run_query"] in step_queries)
    ]
    shapes = {arms.query_shape(q) for q in step_queries}
    via_shape = [
        c
        for c in after_find
        if c["tool"] == "run"
        and (c.get("events") or {}).get("run_query")
        and c not in via_run
        and arms.query_shape(c["events"]["run_query"]) in shapes
    ]
    returned_ids = {f[k] for f in seen for k in ("finding_id", "plan_id") if f.get(k)}
    rerun_ok = [
        c
        for c in reruns
        if any(str(i).startswith(str((c.get("events") or {}).get("rerun_id") or "\x00"))
               for i in returned_ids)
    ]  # fmt: skip
    reuse = (
        "rerun" if rerun_ok else "run_steps" if via_run else "run_changed" if via_shape else "none"
    )
    own = [c for c in after_find if c["tool"] == "run" and c not in via_run and c not in via_shape]
    return {
        "find_called": bool(finds),
        "find_first": bool(calls) and calls[0]["tool"] == "find",
        "finding_returned": bool(seen),
        "top_id": top["finding_id"] if top else None,
        "right_top": bool(top and parent_id and top["finding_id"] == parent_id),
        "right_any": parent is not None,
        "matched": list(used["matched"]) if used else [],
        "freshness": used["freshness"] if used else None,
        "rerun_called": bool(reruns),
        "rerun_override": any(
            (c.get("events") or {}).get(k)
            for c in reruns
            for k in ("overrides", "replace", "params")
        ),
        "run_steps": len(via_run),
        "run_changed": len(via_shape),
        "run_own": len(own),
        "reuse": reuse,
        "started_over": reuse == "none",
    }


# ----------------------------------------------------------------------------- runner


def _spent(records: list[dict]) -> float:
    return sum(
        r["agent_cost_usd"] + r["shuttle_decide_usd"] + r["shuttle_generate_usd"] for r in records
    )


def run_findings(args, client: loop.Client | None, cli) -> int:
    """`run --arm shuttle --mode findings`. `cli` supplies read_set, record_of, the paths and
    the record loader (passed in to avoid an import cycle)."""
    parents = cli.read_set(args.set)[: args.limit or None]
    followons_all = cli.read_set(args.followon_set)
    types = set(args.types.split(",")) if args.types else None
    name = args.name or f"shuttle-findings-{Path(args.set).stem}-{args.model}"
    suffix = "-stale" if args.stale else ""
    out1, out2 = cli.RUNS / f"{name}-p1.jsonl", cli.RUNS / f"{name}-p2{suffix}.jsonl"
    memory = Path(args.memory) if args.memory else cli.RUNS / "memory" / f"{name}.rl"
    snapshot = memory.with_name(f"{name}-p1.rl")
    memory2 = memory.with_name(f"{name}-p2{suffix}.rl")
    store = Path(args.store)
    stale_store = (
        Path(args.stale_store)
        if args.stale_store
        # the copy keeps the store's file name: the graph is named after it, and findings are
        # looked up by graph
        else cli.RUNS / "stores" / f"{name}-stale" / store.name
    )
    stale_json = cli.RUNS / f"{name}-stale-changes.json"
    phases = {"1", "2"} if args.phase == "both" else {args.phase}
    done1 = {r["id"] for r in cli.load([out1])} if out1.exists() else set()
    done2 = {r["id"] for r in cli.load([out2])} if out2.exists() else set()
    todo1 = [p for p in parents if p["id"] not in done1] if "1" in phases else []
    wanted = {p["id"] for p in parents}
    fo = [f for f in followons_all if f["parent"] in wanted and (not types or f["type"] in types)]
    todo2 = [f for f in fo if f["id"] not in done2] if "2" in phases else []
    model = loop.MODELS[args.model]
    estimate = cli.EXPECTED_INVESTIGATION_USD.get(("shuttle-findings", args.model))

    print("arm        shuttle-findings (teach-mode server plus note, find, rerun)")
    print(f"model      {model}, effort {args.effort}, max turns {loop.INVESTIGATION_MAX_TURNS}")
    print(
        f"set        {args.set}: {len(parents)} parent tasks, {len(todo1)} still to run in phase 1;"
        f" {args.followon_set}: {len(fo)} follow-ons, {len(todo2)} still to run in phase 2"
    )
    print(
        f"store      {store}"
        + (f"  (phase 2 on the changed copy {stale_store})" if args.stale else "")
    )
    print(f"memory     {memory}  (phase 2 starts from a copy of {snapshot.name})")
    print(f"records    {out1}, {out2}")
    if estimate is not None:
        n = len(todo1) + len(todo2)
        print(
            f"expected   about ${estimate * n:.2f} (rough guess of ${estimate}/task, not measured)"
        )
    print(f"cap        ${args.cap:.2f} for this run")
    if args.stale:
        print("stale probe: updates applied to the copy (data/company.rl is not touched):")
        for u in stale.UPDATES:
            print(f"  {u.id}  {u.what}  [affects {u.affects}]")
    available = None
    if store.exists():
        try:
            available = arms.findings_probe(store)
        except Exception as error:  # a build that cannot start the server at all
            print(f"findings tools: could not check ({type(error).__name__})")
    if available is False:
        print(arms.NO_FINDINGS)
    elif available:
        print("findings tools: note, find and rerun are listed by the server")
    if args.dry_run:
        print("dry run: no model calls, nothing written")
        return 0
    if available is False:
        print(arms.NO_FINDINGS, file=sys.stderr)
        return 2
    if not store.exists():
        print(f"store not found: {store} (run `uv run shuttle demo setup`)", file=sys.stderr)
        return 2
    client = client or loop.AnthropicClient()
    all_records = [
        *(cli.load([out1]) if out1.exists() else []),
        *(cli.load([out2]) if out2.exists() else []),
    ]
    spent = _spent(all_records)
    memory.parent.mkdir(parents=True, exist_ok=True)

    def drive(items, arm, out, extra_of) -> int:
        nonlocal spent
        out.parent.mkdir(parents=True, exist_ok=True)
        for item in items:
            if spent >= args.cap:
                print(f"stopped: cap ${args.cap:.2f} reached (${spent:.4f} spent)")
                return 1
            run = loop.run_question(
                client,
                model,
                arm,
                item["question"],
                effort=args.effort,
                max_turns=loop.INVESTIGATION_MAX_TURNS,
            )
            record = cli.record_of(item, run, args, extra_of(item, run))
            spent += _spent([record])
            with out.open("a") as f:
                f.write(json.dumps(record, default=str) + "\n")
            tools = ",".join(sorted({c["tool"] for c in run.calls})) or "-"
            print(
                f"{item['id']}  {run.turns} turns  {run.tool_calls} calls  "
                f"{run.failure or 'ok'}  [{tools}]"
            )
        return 0

    try:
        if todo1:
            server = arms.ShuttleServer(store, memory, "teach", findings=True)
            try:
                status = drive(
                    todo1,
                    arms.findings_arm(server, 1, CALLER_A),
                    out1,
                    lambda item, run: {
                        "phase": 1,
                        "caller": CALLER_A,
                        "finding_id": noted_finding(run.calls),
                    },
                )
            finally:
                server.close()
            if status:
                return status
        if "2" in phases:
            records1 = cli.load([out1]) if out1.exists() else []
            if not records1:
                print("phase 2 needs the phase 1 records: run phase 1 first", file=sys.stderr)
                return 2
            if not snapshot.exists():
                shutil.copyfile(memory, snapshot)
            notes = phase1_notes(records1)
            items = [f for f in todo2 if f["parent"] in notes]
            store2 = store
            if args.stale:
                prepared, info = stale_setup(items, stale_store, store, stale_json)
                items, store2 = prepared, stale_store
                print(f"stale probe: {len(info['changed'])} follow-ons have changed gold")
            if items:
                if not memory2.exists():
                    shutil.copyfile(snapshot, memory2)
                server = arms.ShuttleServer(store2, memory2, "teach", findings=True)
                try:
                    status = drive(
                        items,
                        arms.findings_arm(server, 2, CALLER_B),
                        out2,
                        lambda item, run: {
                            "phase": 2,
                            "caller": CALLER_B,
                            "parent_finding_id": notes.get(item["parent"]),
                            "stale": bool(args.stale),
                            "stale_changed": item.get("stale_changed", []),
                            "stale_rubric": item.get("stale_rubric", []),
                        },
                    )
                finally:
                    server.close()
                if status:
                    return status
    except FindingsUnavailable:
        print(arms.NO_FINDINGS, file=sys.stderr)
        return 2
    except loop.AccountStop as stop:
        print(f"stopped: {stop}", file=sys.stderr)
        return 1
    print(
        "records written; judge them with: python -m agent_bench judge "
        + " ".join(str(p) for p in (out1, out2) if p.exists())
    )
    return 0
