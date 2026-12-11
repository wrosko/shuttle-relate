"""The demo's SQL store and its question sets: deterministic, verified, and what is committed
is what the generator builds. No network; stores in tmp_path."""

import json
from pathlib import Path

import pytest

from shuttle.cli import main
from shuttle.demo.finance import MANIFEST_NAME, build_rows, generate_sql
from shuttle.demo.generate import generate
from shuttle.demo.storequestions import CROSS_QUESTIONS, SQL_QUESTIONS, build_store_questions
from shuttle.demo.storeseed import seed_templates
from shuttle.errors import ShuttleError
from shuttle.graph import provenance as prov
from shuttle.graph import targets as target_map
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import open_graph, open_sql
from shuttle.targets.mapping import map_stores
from shuttle.targets.sqlite import table_digest

DATA = Path(__file__).resolve().parents[1] / "data"


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("stores")
    generate(7, "small", folder / "company.rl")
    result = generate_sql(folder / "finance.sqlite", manifest=DATA / MANIFEST_NAME)
    return folder, result


def test_the_sql_store_is_deterministic_and_matches_the_manifest(demo, tmp_path):
    folder, result = demo
    assert result.verified is True and result.size_bytes < 1_000_000
    assert set(result.tables) == {"billing_accounts", "payments", "usage_daily", "nps_responses"}
    assert build_rows(7, "small") == build_rows(7, "small")
    assert build_rows(8, "small")["payments"] != build_rows(7, "small")["payments"]
    other = generate_sql(tmp_path / "other.sqlite", seed=8)
    assert table_digest(other.path) != table_digest(folder / "finance.sqlite")
    with pytest.raises(ShuttleError, match="does not match"):
        generate_sql(tmp_path / "bad.sqlite", seed=8, manifest=DATA / MANIFEST_NAME)
    with pytest.raises(ShuttleError, match="exists"):
        generate_sql(tmp_path / "other.sqlite", seed=8)
    dry = generate_sql(tmp_path / "dry.sqlite", dry_run=True)
    assert dry.path is None and not (tmp_path / "dry.sqlite").exists()


def test_the_committed_question_sets_are_what_the_builder_makes(demo, tmp_path):
    folder, _ = demo
    counts = build_store_questions(folder / "company.rl", folder / "finance.sqlite", tmp_path)
    assert counts == {"sql": 45, "cross": 20}
    for name in (SQL_QUESTIONS, CROSS_QUESTIONS):
        assert (tmp_path / name).read_text("utf-8") == (DATA / name).read_text("utf-8")
    cross = load(DATA / CROSS_QUESTIONS)
    assert len({r["shape_id"] for r in cross}) == 5
    assert all(r["n_rows"] == len(r["rows"]) > 0 and r["join"]["how"] == "inner" for r in cross)
    sql = load(DATA / SQL_QUESTIONS)
    assert len({r["shape_id"] for r in sql}) == 12 and all(r["n_rows"] > 0 for r in sql)
    dry = build_store_questions(
        folder / "company.rl", folder / "finance.sqlite", tmp_path / "none", dry_run=True
    )
    assert dry == counts and not (tmp_path / "none").exists()


def test_gold_templates_seed_and_the_map_joins_the_stores(demo, tmp_path):
    folder, _ = demo
    graph, sql = open_graph(folder / "company.rl"), open_sql(folder / "finance.sqlite")
    ledger = Ledger.open(tmp_path / "memory.rl")
    try:
        map_stores([graph, sql], ledger.conn)
        sets = load(DATA / SQL_QUESTIONS), load(DATA / CROSS_QUESTIONS)
        assert seed_templates(graph, sql, ledger, *sets, dry_run=True) == {}
        seeded = seed_templates(graph, sql, ledger, *sets)
        assert len(seeded) == 21 and all(t.trust == "high" for t in seeded.values())
        found = {t["name"]: t for t in target_map.targets(ledger.conn)}
        assert found["finance"]["templates"] == 16 and found["company"]["templates"] == 5
        joins = {(j["from_element"], j["to_element"]) for j in target_map.joins(ledger.conn)}
        assert ("payments.customer_id", "Customer.id") in joins
        assert ("payments.invoice_id", "Invoice.id") in joins
        assert all(a.endswith("_id") for a, _ in joins)
        assert len(prov.impact(ledger.conn, "finance", "payments.amount")["templates"]) == 6
    finally:
        ledger.close()
        sql.target.close()


def test_demo_setup_builds_the_sql_store_beside_the_graph(tmp_path, capsys):
    store = tmp_path / "company.rl"
    assert main(["demo", "setup", "--store", str(store), "--dry-run"]) == 0
    assert "SQL store: 4 tables" in capsys.readouterr().out and not list(tmp_path.iterdir())
    data = tmp_path / "data"
    (data / "demo").mkdir(parents=True)
    for name in ("company-small.jsonl.gz", "questions.jsonl", "demo/memory.jsonl.gz",
                 "demo/findings.json", MANIFEST_NAME):  # fmt: skip
        (data / name).write_bytes((DATA / name).read_bytes())
    assert main(["demo", "setup", "--data", str(data), "--store", str(store)]) == 0
    out = capsys.readouterr().out
    assert "SQL store: 4 tables" in out and "verified" in out
    assert (tmp_path / "finance.sqlite").exists()
    assert main(["demo", "generate-sql", "--out", str(tmp_path / "x.sqlite"), "--dry-run"]) == 0
    assert "nothing written" in capsys.readouterr().out and not (tmp_path / "x.sqlite").exists()
