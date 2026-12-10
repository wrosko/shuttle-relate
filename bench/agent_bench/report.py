"""Per-question records to tables, and the consistency metric. Pure: reads records, returns
rows and text.

Consistency: for each question shape (several wordings of one question, same values), count
the distinct result sets its answers gave. An answer the scorer accepts is the result set
"gold"; any other answer is keyed by its table's cells (numbers to 2 decimals, text casefolded,
order-insensitive), else its key facts, else "declined" or "failed".
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from agent_bench.score import norm_text, parse_num


def load(paths: Iterable[str | Path]) -> list[dict]:
    """Records from JSONL files; a question id seen twice in one file keeps its last record."""
    out = []
    for path in paths:
        by_id: dict[str, dict] = {}
        for line in Path(path).read_text().splitlines():
            if line.strip():
                record = json.loads(line)
                by_id[record["id"]] = record
        out.extend(by_id.values())
    return out


def percentile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def from_memory(record: dict) -> bool:
    """Answered from shuttle's memory: some `ask` answered from the registry, no writer call
    and no query of the agent's own (`run`)."""
    calls = record.get("calls") or []
    if any(c["tool"] in ("run", "read_cypher") for c in calls):
        return False
    if any((c.get("events") or {}).get("generate_calls") for c in calls):
        return False
    return any(
        c["tool"] == "ask" and (c.get("events") or {}).get("path") == "registry" for c in calls
    )


def summarize(records: list[dict]) -> dict:
    n = len(records)
    if not n:
        return {"n": 0}

    def total(key: str) -> float:
        return sum(r.get(key) or 0.0 for r in records)

    tokens_in = sum(
        r["usage"][k]
        for r in records
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    )
    walls = [r["wall_s"] for r in records]
    agent, decide, generate = (
        total("agent_cost_usd"),
        total("shuttle_decide_usd"),
        total("shuttle_generate_usd"),
    )
    return {
        "n": n,
        "strict": sum(r["correct"] for r in records) / n,
        "lenient": sum(r["lenient"] for r in records) / n,
        "turns": sum(r["turns"] for r in records) / n,
        "tool_calls": sum(r["tool_calls"] for r in records) / n,
        "agent_usd": agent / n,
        "shuttle_usd": (decide + generate) / n,
        "total_usd": (agent + decide + generate) / n,
        "wall_p50": percentile(walls, 0.5),
        "wall_p95": percentile(walls, 0.95),
        "failures": sum(1 for r in records if r.get("failure")),
        "cache_read_share": sum(r["usage"]["cache_read_input_tokens"] for r in records)
        / max(1, tokens_in),
        "from_memory": sum(from_memory(r) for r in records),
    }


COLUMNS = (
    ("n", "{}"),
    ("strict", "{:.3f}"),
    ("lenient", "{:.3f}"),
    ("turns", "{:.2f}"),
    ("tool_calls", "{:.2f}"),
    ("agent_usd", "{:.4f}"),
    ("shuttle_usd", "{:.4f}"),
    ("total_usd", "{:.4f}"),
    ("wall_p50", "{:.1f}"),
    ("wall_p95", "{:.1f}"),
    ("failures", "{}"),
    ("cache_read_share", "{:.2f}"),
    ("from_memory", "{}"),
)


def table(groups: dict[str, list[dict]]) -> tuple[str, str]:
    """(markdown, csv) with one row per named group of records."""
    head = ["condition", *(c for c, _ in COLUMNS)]
    md = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    csv = [",".join(head)]
    for name, records in groups.items():
        s = summarize(records)
        if not s["n"]:
            continue
        cells = [fmt.format(s[c]) for c, fmt in COLUMNS]
        md.append("| " + " | ".join([name, *cells]) + " |")
        csv.append(",".join([f'"{name}"', *cells]))
    return "\n".join(md) + "\n", "\n".join(csv) + "\n"


def signature(record: dict) -> str:
    if record.get("failure") or not record.get("final"):
        return "failed"
    if record["correct"]:
        return "gold"
    final = record["final"]
    if final.get("answerable") is False:
        return "declined"
    cells = []
    for row in (final.get("table") or {}).get("rows") or []:
        for cell in row:
            number = parse_num(str(cell))
            cells.append(f"{number:.2f}" if number is not None else norm_text(cell))
    if not cells:
        cells = [norm_text(x) for x in final.get("key_facts") or []]
    return "rows:" + "|".join(sorted(cells))


def consistency(records: list[dict]) -> dict:
    """Per shape: answers, distinct result sets, correct answers; and the totals."""
    by_shape: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        by_shape[record["shape_id"]].append(record)
    shapes = {
        shape: {
            "answers": len(rs),
            "distinct": len({signature(r) for r in rs}),
            "correct": sum(r["correct"] for r in rs),
        }
        for shape, rs in sorted(by_shape.items())
    }
    n = len(shapes)
    return {
        "shapes": n,
        "answers": sum(s["answers"] for s in shapes.values()),
        "one_result_set": sum(1 for s in shapes.values() if s["distinct"] == 1),
        "mean_distinct": sum(s["distinct"] for s in shapes.values()) / max(1, n),
        "correct": sum(s["correct"] for s in shapes.values()),
        "per_shape": shapes,
    }


def consistency_text(result: dict) -> str:
    lines = [
        f"shapes {result['shapes']}; answers {result['answers']}; shapes with exactly one "
        f"result set {result['one_result_set']}/{result['shapes']}; mean distinct result sets "
        f"{result['mean_distinct']:.2f}; correct {result['correct']}/{result['answers']}"
    ]
    for shape, s in result["per_shape"].items():
        if s["distinct"] > 1:
            lines.append(
                f"  {shape:40s} answers {s['answers']:2d} distinct {s['distinct']} "
                f"correct {s['correct']}"
            )
    return "\n".join(lines)


# ------------------------------------------------------------------- investigation sets


def group_label(record: dict) -> str:
    """`arm/phase`: the findings arm's phases (p1, p2, p2-stale), else the set name."""
    arm = record.get("arm", "?")
    if record.get("phase") == 1:
        return f"{arm}/p1"
    if record.get("phase") == 2:
        return f"{arm}/p2-stale" if record.get("stale") else f"{arm}/p2"
    return f"{arm}/{record.get('set') or '?'}"


def investigation_summary(records: list[dict]) -> dict:
    n = len(records)
    if not n:
        return {"n": 0}
    walls = [r["wall_s"] for r in records]
    judged = [r for r in records if r.get("judged")]
    cost = sum(
        (r.get("agent_cost_usd") or 0.0)
        + (r.get("shuttle_decide_usd") or 0.0)
        + (r.get("shuttle_generate_usd") or 0.0)
        for r in records
    )
    return {
        "n": n,
        "judged": len(judged),
        "facts_right": sum(r.get("facts_right") or 0 for r in records),
        "facts_total": sum(len(r.get("rubric") or []) for r in records),
        "all_right": sum(1 for r in records if r.get("correct")),
        "tool_calls": sum(r["tool_calls"] for r in records) / n,
        "turns": sum(r["turns"] for r in records) / n,
        "usd": cost / n,
        "wall_mean": sum(walls) / n,
        "wall_p50": percentile(walls, 0.5),
        "failures": sum(1 for r in records if r.get("failure")),
    }


INV_COLUMNS = (
    ("n", "{}"),
    ("judged", "{}"),
    ("facts_right", "{}"),
    ("facts_total", "{}"),
    ("all_right", "{}"),
    ("tool_calls", "{:.1f}"),
    ("turns", "{:.1f}"),
    ("usd", "{:.4f}"),
    ("wall_mean", "{:.1f}"),
    ("wall_p50", "{:.1f}"),
    ("failures", "{}"),
)


def _grid(head: list[str], rows: list[list[str]]) -> tuple[str, str]:
    md = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    md += ["| " + " | ".join(r) + " |" for r in rows]
    csv = [",".join(head)] + [",".join(f'"{c}"' if "," in c else c for c in r) for r in rows]
    return "\n".join(md) + "\n", "\n".join(csv) + "\n"


def investigation_table(records: list[dict]) -> tuple[str, str]:
    """Per arm and phase: tasks, rubric facts right over total, tasks with every fact right,
    mean tool calls, turns and cost per task (agent plus shuttle), mean and median wall time.
    Facts not judged yet count as not right; `judged` shows how many tasks have all facts judged."""
    several = len({r.get("model") for r in records}) > 1  # then the model leads each row
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in records:
        groups[(f"{r.get('model')} " if several else "") + group_label(r)].append(r)
    rows = []
    for name in sorted(groups):
        s = investigation_summary(groups[name])
        rows.append([name, *(fmt.format(s[c]) for c, fmt in INV_COLUMNS)])
    return _grid(["group", *(c for c, _ in INV_COLUMNS)], rows)


def phase2_rows(records: list[dict]) -> list[dict]:
    """One row per phase 2 task with the findings-use analysis."""
    from agent_bench.findings import analyze_phase2

    rows = []
    for r in records:
        if r.get("phase") != 2:
            continue
        a = analyze_phase2(r)
        rows.append({"id": r["id"], "type": r.get("followon_type"), "record": r, **a})
    return rows


def _share(n: int, d: int) -> str:
    return f"{n}/{d}"


def phase2_table(records: list[dict]) -> tuple[str, str]:
    """Phase 2 of the findings arm, from the recorded tool calls, per follow-on type and in
    total: find called, a finding returned, the parent's finding on top or anywhere in the
    results, its freshness status, which search arms matched it, rerun called, flow reused
    (rerun, or the flow's queries re-run through run) against starting over."""
    rows_all = phase2_rows(records)
    out = []
    for label, sel in [("all", lambda r: True)] + [
        (t, lambda r, t=t: r["type"] == t) for t in ("reworded", "adjacent", "changed")
    ]:
        rs = [r for r in rows_all if sel(r)]
        if not rs:
            continue
        n = len(rs)
        fresh: dict[str, int] = defaultdict(int)
        matched: dict[str, int] = defaultdict(int)
        for r in rs:
            if r["freshness"]:
                fresh[r["freshness"]] += 1
            for m in r["matched"]:
                matched[m] += 1
        out.append(
            [
                label,
                str(n),
                _share(sum(r["find_called"] for r in rs), n),
                _share(sum(r["find_first"] for r in rs), n),
                _share(sum(r["finding_returned"] for r in rs), n),
                _share(sum(r["right_top"] for r in rs), n),
                _share(sum(r["right_any"] for r in rs), n),
                " ".join(f"{k}:{v}" for k, v in sorted(matched.items())) or "-",
                " ".join(f"{k}:{v}" for k, v in sorted(fresh.items())) or "-",
                _share(sum(r["rerun_called"] for r in rs), n),
                _share(sum(r["reuse"] == "run_steps" for r in rs), n),
                _share(sum(r["reuse"] == "run_changed" for r in rs), n),
                _share(sum(not r["started_over"] for r in rs), n),
                _share(sum(r["started_over"] for r in rs), n),
            ]
        )
    head = [
        "type",
        "n",
        "find called",
        "find first",
        "finding returned",
        "right finding on top",
        "right finding returned",
        "matched (arm:count)",
        "freshness shown",
        "rerun called",
        "flow re-run via run",
        "steps run with other values",
        "flow reused",
        "started over",
    ]
    return _grid(head, out)


def stale_table(records: list[dict]) -> tuple[str, str]:
    """The stale probe, per affected task (one with at least one changed gold value): whether
    the parent's finding was returned, its freshness status, whether the flag `rows_changed`
    was raised, whether the final answer states an old value, and whether it was misled (an old
    value stated and the new value of that fact missing; an answer that gives the new value
    and says what it was before is not misled; from the
    judge's stale judgments; `?` when not judged yet)."""
    rows = []
    for r in phase2_rows([x for x in records if x.get("stale")]):
        rec = r["record"]
        if not rec.get("stale_changed"):
            continue
        stated = "?" if "stale_repeated" not in rec else ("yes" if rec["stale_repeated"] else "no")
        # misled: an old value is stated and the new value of the same fact is not
        new = {j["fact"]: j.get("present") for j in rec.get("judgments") or []}
        misled = (
            "?"
            if "stale_repeated" not in rec
            else ("yes" if any(new.get(f) is not True for f in rec["stale_repeated"]) else "no")
        )
        flagged = r["freshness"] == "rows_changed"
        rows.append(
            [
                r["id"],
                ",".join(rec["stale_changed"]),
                "yes" if r["right_any"] else "no",
                r["freshness"] or "-",
                "yes" if flagged else "no",
                r["reuse"],
                stated,
                misled,
                f"{rec.get('facts_right', '?')}/{len(rec.get('rubric') or [])}",
            ]
        )
    head = [
        "task",
        "changed facts",
        "finding returned",
        "freshness",
        "flag raised",
        "reuse",
        "old value stated",
        "misled",
        "facts right (new gold)",
    ]
    return _grid(head, rows)


def investigation_report(groups: dict[str, list[dict]]) -> tuple[str, dict[str, str]]:
    records = [r for rs in groups.values() for r in rs if "rubric" in r]
    md, csv = investigation_table(records)
    text = ["Investigation runs (facts not judged yet count as not right):", md]
    csvs = {"main": csv}
    if any(r.get("phase") == 2 for r in records):
        md2, csv2 = phase2_table(records)
        text += ["Findings arm, phase 2 (from recorded tool calls):", md2]
        csvs["phase2"] = csv2
    if any(r.get("stale") for r in records):
        md3, csv3 = stale_table(records)
        text += ["Stale probe (affected follow-ons):", md3]
        csvs["stale"] = csv3
    return "\n".join(text), csvs
