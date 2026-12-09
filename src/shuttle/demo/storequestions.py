"""Build the demo's SQL-only and cross-store question sets, with exact gold.

SQL-only gold is the SQL and its rows. Cross-store gold is the graph query, the SQL query fed
with the customer ids the graph query found, and the inner join of the two results on the
customer id, computed here (independently of the plan runner). Deterministic for a seed; no
model call.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from shuttle.graph import connect
from shuttle.graph.demo_cross import CROSS_SHAPES, GRAPH_STEPS, read
from shuttle.targets.demo_sql import LIST_TEMPLATES, SQL_SHAPES
from shuttle.targets.sqlite import SqliteTarget, parameter_names

SQL_QUESTIONS = "questions-sql.jsonl"
CROSS_QUESTIONS = "questions-cross.jsonl"
GOLD_ROWS = 5000


def build_sql_questions(target: SqliteTarget, seed: int = 7, per_shape: int = 4) -> list[dict]:
    """One record per question: a shape with parameters gives `per_shape` questions (one per
    phrasing, each with other values); a shape without gives one per phrasing."""
    records: list[dict] = []
    for sh in SQL_SHAPES:
        rng = random.Random(f"{seed}/sql/{sh['id']}")
        names = parameter_names(sh["sql"])
        cand = sh["cand"]
        if cand is None:
            cands: list[dict[str, Any]] = [{} for _ in sh["templates"]]
        elif isinstance(cand, str):
            found = target.run(cand, row_cap=GOLD_ROWS)
            cands = [dict(zip(found.columns, row, strict=True)) for row in found.rows]
            rng.shuffle(cands)
        else:
            cands = list(cand)
        kept = 0
        for values in cands:
            if kept >= (per_shape if names else len(sh["templates"])):
                break
            params = {name: values[name] for name in names}
            rows = target.run(sh["sql"], params, row_cap=GOLD_ROWS)
            if not rows.rows or all(v is None for v in rows.rows[0]):
                continue
            question = sh["templates"][kept % len(sh["templates"])].format(**values)
            kept += 1
            records.append(
                {
                    "shape_id": sh["id"], "question": question, "target": target.name,
                    "sql": sh["sql"], "params": params, "n_rows": len(rows.rows),
                    "columns": list(rows.columns),
                    "result_sample": [list(r) for r in rows.rows[:5]],
                    "required": sh["required"], "answerable": True,
                }
            )  # fmt: skip
    return [{"id": f"S{n:04d}", **r} for n, r in enumerate(records, 1)]


def build_cross_questions(
    conn: Any, graph: str, target: SqliteTarget, seed: int = 7, per_shape: int = 4
) -> list[dict]:
    """One record per cross-store question, with both gold queries, the feed, the join and the
    joined gold rows."""
    records: list[dict] = []
    for shape_id, step_id, list_id, templates, required in CROSS_SHAPES:
        step, listed = GRAPH_STEPS[step_id], LIST_TEMPLATES[list_id]
        rng = random.Random(f"{seed}/cross/{shape_id}")
        cands = read(conn, step["cand"]) if step["cand"] else [{} for _ in templates]
        if step["cand"]:
            rng.shuffle(cands)
        kept = 0
        for values in cands:
            if kept >= per_shape:
                break
            left = read(conn, step["cypher"], values)
            ids = [row["customer_id"] for row in left]
            if not ids:
                continue
            right = target.run(listed["sql"], {"customer_ids": ids}, row_cap=GOLD_ROWS)
            index = right.columns.index("customer_id")
            by_id = {row[index]: row for row in right.rows}
            extra = [c for c in right.columns if c != "customer_id"]
            rows = [
                [row["customer_id"], row["customer"],
                 *(v for i, v in enumerate(by_id[row["customer_id"]]) if i != index)]
                for row in left
                if row["customer_id"] in by_id
            ]  # fmt: skip
            if not rows:
                continue
            question = templates[kept % len(templates)].format(**values)
            kept += 1
            records.append(
                {
                    "shape_id": shape_id, "question": question, "stores": [graph, target.name],
                    "steps": [
                        {"target": graph, "template": step_id,
                         "question": step["question"].format(**values),
                         "cypher": step["cypher"], "params": values},
                        {"target": target.name, "template": list_id, "sql": listed["sql"],
                         "feed": {"parameter": "customer_ids", "from_step": 1,
                                  "column": "customer_id"}},
                    ],
                    "join": {"how": "inner", "left_key": "customer_id",
                             "right_key": "customer_id"},
                    "columns": ["customer_id", "customer", *extra], "rows": rows,
                    "n_rows": len(rows), "required": required, "answerable": True,
                }
            )  # fmt: skip
    return [{"id": f"X{n:04d}", **r} for n, r in enumerate(records, 1)]


def build_store_questions(
    store: Path, sqlite_file: Path, out_dir: Path, *, seed: int = 7, dry_run: bool = False
) -> dict[str, int]:
    """Build both sets from the graph store and the SQLite file (both opened read-only); write
    `questions-sql.jsonl` and `questions-cross.jsonl` to `out_dir` unless dry-run."""
    target = SqliteTarget(sqlite_file)
    conn = connect(store)
    try:
        sql = build_sql_questions(target, seed)
        cross = build_cross_questions(conn, store.stem, target, seed)
    finally:
        conn.close()
        target.close()
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, records in ((SQL_QUESTIONS, sql), (CROSS_QUESTIONS, cross)):
            with open(out_dir / name, "w", encoding="utf-8") as f:
                for record in records:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"sql": len(sql), "cross": len(cross)}
