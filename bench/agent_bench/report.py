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
