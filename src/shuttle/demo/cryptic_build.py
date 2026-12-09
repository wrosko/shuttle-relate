"""Build the cryptic twin of the demo data into a folder: the graph store, the SQL store, the
question sets with gold rewritten and verified against the original, and the answer key.

    <out>/erp.rl                    the company graph under cryptic names
    <out>/erp_fin.sqlite            the finance slice under cryptic names
    <out>/questions.jsonl           the 483 questions, wording unchanged, gold for the twin
    <out>/questions.required.json   the same required columns (aliases are kept)
    <out>/questions-sql.jsonl, questions-cross.jsonl
    <out>/key/answer-key.json       cryptic name -> original name and codes (evaluation only)

Deterministic for (seed, scale). The original graph is loaded into a temporary store so that
every rewritten gold query can be compared with the original's result; any difference fails
the build. No model call.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from shuttle.demo import builder, cryptic, finance
from shuttle.demo.storequestions import CROSS_QUESTIONS, SQL_QUESTIONS
from shuttle.errors import ShuttleError
from shuttle.graph.demo_cryptic import rewrite, twin_records
from shuttle.graph.demo_load import load_graph
from shuttle.graph.store import connect
from shuttle.targets.demo_cryptic_sql import rewrite_sql, same_rows, twin_rows, twin_tables
from shuttle.targets.sqlite import SqliteTarget, create_database

STORE, SQL_STORE, QUESTIONS, KEY = "erp.rl", "erp_fin.sqlite", "questions.jsonl", "key"
GOLD_ROWS = 5000


@dataclass(frozen=True)
class TwinResult:
    out: Path | None
    nodes: int
    relationships: int
    questions: int = 0
    sql_questions: int = 0
    cross_questions: int = 0
    differing: tuple[str, ...] = field(default=())


def _read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _write(path: Path, records: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def build_twin(
    out: Path, data: Path, *, seed: int = 7, scale: str = "small", force: bool = False,
    dry_run: bool = False,
) -> TwinResult:  # fmt: skip
    """See the module docstring. `data` holds the original question files; a set that is not
    there is skipped. Dry run builds in memory and writes nothing."""
    graph = builder.build(seed, scale)
    twin = cryptic.transform(graph)
    nodes = sum(len(rows) for rows in twin.nodes.values())
    relationships = sum(len(rows[2]) for rows in twin.rels.values())
    if dry_run:
        return TwinResult(None, nodes, relationships)
    if out.exists() and any(out.iterdir()):
        if not force:
            raise ShuttleError(f"{out} is not empty; pass --force to replace it")
        shutil.rmtree(out)
    (out / KEY).mkdir(parents=True)
    load_graph(twin, out / STORE, ids=cryptic.ids(), unique=cryptic.unique_names(),
               indexes=cryptic.indexes())  # fmt: skip
    rows = finance.build_rows(seed, scale)
    create_database(out / SQL_STORE, twin_tables(finance.TABLES),
                    twin_rows(finance.TABLES, rows))  # fmt: skip
    (out / KEY / "answer-key.json").write_text(
        json.dumps(cryptic.answer_key(), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    differing: list[str] = []
    counts = {"graph": 0, "sql": 0, "cross": 0}
    with tempfile.TemporaryDirectory(prefix="shuttle-twin-") as scratch:
        load_graph(graph, Path(scratch) / "original.rl")
        create_database(Path(scratch) / "original.sqlite", finance.TABLES, rows)
        before, after = connect(Path(scratch) / "original.rl"), connect(out / STORE)
        sql_before = SqliteTarget(Path(scratch) / "original.sqlite")
        sql_after = SqliteTarget(out / SQL_STORE)
        try:
            records = _read(data / QUESTIONS)
            if records:
                twinned, differing = twin_records(before, after, records)
                _write(out / QUESTIONS, twinned)
                counts["graph"] = len(twinned)
                sidecar = data / "questions.required.json"
                if sidecar.is_file():
                    shutil.copyfile(sidecar, out / sidecar.name)

            sql_records = []
            for record in _read(data / SQL_QUESTIONS):
                sql, params = rewrite_sql(record["sql"], record.get("params") or {})
                gold = sql_before.run(record["sql"], record.get("params") or {}, row_cap=GOLD_ROWS)
                got = sql_after.run(sql, params, row_cap=GOLD_ROWS)
                if got.columns != gold.columns or not same_rows(gold.columns, gold.rows, got.rows):
                    differing.append(str(record["id"]))
                sql_records.append(
                    {**record, "target": Path(SQL_STORE).stem, "sql": sql, "params": params,
                     "result_sample": [list(row) for row in got.rows[:5]]}
                )  # fmt: skip
            if sql_records:
                _write(out / SQL_QUESTIONS, sql_records)
                counts["sql"] = len(sql_records)

            cross_records = []
            for record in _read(data / CROSS_QUESTIONS):
                first, second = record["steps"]
                cypher, params = rewrite(first["cypher"], first.get("params") or {})
                left = after.execute(cypher, params).data()
                gold_left = before.execute(first["cypher"], first.get("params") or {}).data()
                ids = [row[second["feed"]["column"]] for row in left]
                sql, _ = rewrite_sql(second["sql"], {})
                feed = {second["feed"]["parameter"]: ids}
                gold = sql_before.run(second["sql"], feed, row_cap=GOLD_ROWS)
                got = sql_after.run(sql, feed, row_cap=GOLD_ROWS)
                if (
                    left != gold_left
                    or got.columns != gold.columns
                    or not same_rows(gold.columns, gold.rows, got.rows)
                ):
                    differing.append(str(record["id"]))
                stores = [Path(STORE).stem, Path(SQL_STORE).stem]
                cross_records.append(
                    {**record, "stores": stores,
                     "steps": [{**first, "target": stores[0], "cypher": cypher, "params": params},
                               {**second, "target": stores[1], "sql": sql}]}
                )  # fmt: skip
            if cross_records:
                _write(out / CROSS_QUESTIONS, cross_records)
                counts["cross"] = len(cross_records)
        finally:
            before.close()
            after.close()
            sql_before.close()
            sql_after.close()
    if differing:
        raise ShuttleError(
            f"{len(differing)} rewritten gold queries return something else on the twin: "
            + ", ".join(differing[:20])
        )
    return TwinResult(out, nodes, relationships, counts["graph"], counts["sql"], counts["cross"])
