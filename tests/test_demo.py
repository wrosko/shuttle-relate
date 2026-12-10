"""Demo data: generator determinism, dump/load round trip, gold queries, setup. No network."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import relate

from shuttle import cli
from shuttle.demo import builder
from shuttle.demo.generate import generate
from shuttle.errors import ShuttleError
from shuttle.graph import dumpio
from shuttle.graph.demo_questions import build_questions, jsonable

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def fingerprint_of(path: Path) -> dict:
    conn = relate.connect(database=str(path), read_only=True)
    try:
        return dumpio.fingerprint(dumpio.iter_records(conn))
    finally:
        conn.close()


@pytest.fixture(scope="module")
def small_store(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("small") / "company.rl"
    generate(7, "small", path)
    return path


def test_same_seed_same_graph_and_other_seed_differs(tmp_path):
    a, b, c = (tmp_path / f"{n}.rl" for n in "abc")
    generate(7, "tiny", a)
    generate(7, "tiny", b)
    generate(8, "tiny", c)
    assert fingerprint_of(a) == fingerprint_of(b)
    assert fingerprint_of(a)["node_hash"] != fingerprint_of(c)["node_hash"]


def test_hash_randomisation_does_not_change_the_graph(tmp_path):
    prints = []
    for hash_seed in ("1", "2"):
        out = tmp_path / f"h{hash_seed}.rl"
        env = {**os.environ, "PYTHONHASHSEED": hash_seed}
        code = (
            "from pathlib import Path; from shuttle.demo.generate import generate; "
            f"generate(7, 'tiny', Path({str(out)!r}))"
        )
        subprocess.run([sys.executable, "-c", code], check=True, env=env)
        prints.append(fingerprint_of(out))
    assert prints[0] == prints[1]


def test_generate_dry_run_and_force(tmp_path):
    out = tmp_path / "x.rl"
    result = generate(7, "tiny", out, dry_run=True)
    assert sum(result.nodes.values()) > 100 and list(tmp_path.iterdir()) == []
    generate(7, "tiny", out)
    with pytest.raises(ShuttleError, match="--force"):
        generate(7, "tiny", out)
    generate(7, "tiny", out, force=True)
    with pytest.raises(ShuttleError, match=r"\.rl"):
        generate(7, "tiny", tmp_path / "x.db")
    with pytest.raises(ShuttleError, match="scale"):
        generate(7, "huge", out)


def test_every_scale_builds_the_same_labels():
    labels = {s: set(builder.build(7, s).counts()[0]) for s in ("tiny", "small")}
    assert labels["tiny"] == labels["small"]


def test_dump_load_round_trip_keeps_typed_values(tmp_path):
    source = tmp_path / "typed.rl"
    conn = relate.connect(database=str(source))
    conn.execute(
        "CREATE (a:Thing {id: 1, name: 'a', born: date('2025-01-02'), "
        "seen: localdatetime('2025-01-02T03:04:05'), tags: ['x', 'y'], score: 1.5, ok: true, "
        "at: point({x: 1.0, y: 2.0}), emb: vector([1.0, 2.0, 3.0], 3, FLOAT32)}), "
        "(b:Thing:Other {id: 2, name: 'b'}), (a)-[:LINKS {since: date('2024-05-06'), w: 2}]->(b)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS FOR (n:Thing) ON (n.`seen`)")
    conn.execute("CREATE CONSTRAINT IF NOT EXISTS FOR (n:Thing) REQUIRE (n.`id`) IS UNIQUE")
    conn.commit()
    conn.close()

    dump = tmp_path / "typed.jsonl.gz"
    header = dumpio.dump_store(source, dump, "typed")
    assert header["nodes"] == 2 and header["rels"] == 1 and len(header["ddl"]) == 2
    target = tmp_path / "copy.rl"
    result = dumpio.load_dump(dump, target)
    assert result["ok"]
    assert fingerprint_of(target) == fingerprint_of(source)

    conn = relate.connect(database=str(target), read_only=True)
    try:
        props = conn.execute("MATCH (n:Thing {id: 1}) RETURN properties(n) AS p").data()[0]["p"]
        rel = conn.execute("MATCH ()-[r:LINKS]->() RETURN properties(r) AS p").data()[0]["p"]
    finally:
        conn.close()
    assert props["born"].isoformat() == "2025-01-02"
    assert props["seen"].isoformat() == "2025-01-02T03:04:05"
    assert props["tags"] == ["x", "y"] and props["ok"] is True
    assert (props["at"].x, props["at"].y) == (1, 2)
    assert list(props["emb"].values) == [1.0, 2.0, 3.0]
    assert rel["since"].isoformat() == "2024-05-06"


def test_load_needs_force_checks_and_dry_run(tmp_path):
    source = tmp_path / "s.rl"
    generate(7, "tiny", source)
    dump = tmp_path / "s.jsonl.gz"
    dumpio.dump_store(source, dump, dry_run=True)
    assert not dump.exists()
    dumpio.dump_store(source, dump)
    target = tmp_path / "t.rl"
    assert dumpio.load_dump(dump, None)["ok"]  # --check: in memory
    assert dumpio.load_dump(dump, target, dry_run=True)["ok"] and not target.exists()
    dumpio.load_dump(dump, target)
    with pytest.raises(dumpio.DumpError, match="--force"):
        dumpio.load_dump(dump, target)
    dumpio.load_dump(dump, target, force=True)
    assert fingerprint_of(target) == fingerprint_of(source)


def test_a_tampered_dump_fails_verification_and_leaves_the_store(tmp_path):
    source = tmp_path / "s.rl"
    generate(7, "tiny", source)
    dump = tmp_path / "s.jsonl.gz"
    dumpio.dump_store(source, dump)
    header, records = dumpio.read_dump(dump)
    nodes = [r for r in records if "n" in r]
    nodes[0]["p"]["name"] = "tampered"
    bad = tmp_path / "bad.jsonl.gz"
    import gzip

    with gzip.open(bad, "wt", encoding="utf-8") as f:
        f.write(json.dumps(header) + "\n")
        for record in records:
            f.write(json.dumps(record) + "\n")
    assert not dumpio.load_dump(bad, None)["ok"]
    target = tmp_path / "t.rl"
    with pytest.raises(dumpio.DumpError, match="does not match"):
        dumpio.load_dump(bad, target)
    assert not target.exists()


def test_a_dump_cannot_smuggle_a_non_schema_statement(tmp_path):
    conn = relate.connect(database=":memory:")
    with pytest.raises(dumpio.DumpError, match="refusing"):
        dumpio.load_records(conn, [{"ddl": "MATCH (n) DETACH DELETE n"}])
    conn.close()


def test_committed_dump_matches_its_header_and_the_generator(small_store):
    result = dumpio.load_dump(DATA / "company-small.jsonl.gz", None)
    assert result["ok"]
    header = result["header"]
    fresh = fingerprint_of(small_store)
    assert (header["nodes"], header["rels"]) == (fresh["nodes"], fresh["rels"])
    assert header["node_hash"] == fresh["node_hash"]
    assert header["rel_hash"] == fresh["rel_hash"]
    assert (DATA / "company-small.jsonl.gz").stat().st_size < 1_000_000


@pytest.fixture(scope="module")
def questions(small_store, tmp_path_factory):
    out = tmp_path_factory.mktemp("q") / "questions.jsonl"
    records, report = build_questions(small_store, out)
    return records, report, out


def test_question_set_is_complete_and_matches_the_committed_file(questions):
    records, report, out = questions
    assert report == {"empty_shapes": [], "short_shapes": [], "not_readonly": []}
    answerable = [r for r in records if r["answerable"]]
    assert len(answerable) >= 300 and len({r["shape_id"] for r in answerable}) >= 40
    assert 25 <= len(records) - len(answerable) <= 40
    assert len({r["question"] for r in records}) == len(records)
    assert out.read_text() == (DATA / "questions.jsonl").read_text()


def test_every_gold_query_is_read_only_and_runnable(small_store, questions):
    records = questions[0]
    conn = relate.connect(database=str(small_store), read_only=True)
    try:
        for r in records:
            if not r["answerable"]:
                assert r["cypher"] is None and r["missing"]
                continue
            assert conn.classify(r["cypher"]).query_type == "r", r["id"]
            got = conn.execute(r["cypher"], r["params"]).data()
            assert len(got) == r["n_rows"] >= 1, r["id"]
            assert jsonable(got[:5]) == r["result_sample"], r["id"]
    finally:
        conn.close()


def test_demo_setup_end_to_end(tmp_path, capsys):
    data = tmp_path / "data"
    data.mkdir()
    for name in ("company-small.jsonl.gz", "questions.jsonl"):
        (data / name).write_bytes((DATA / name).read_bytes())
    assert cli.main(["demo", "setup", "--data", str(data), "--dry-run"]) == 0
    assert not (data / "company.rl").exists()
    assert cli.main(["demo", "setup", "--data", str(data)]) == 0
    out = capsys.readouterr().out
    assert "5098 nodes, 9250 relationships, verified" in out
    assert f"shuttle ask --store {data / 'company.rl'}" in out
    assert cli.main(["demo", "setup", "--data", str(data)]) == 2  # exists, needs --force
    assert cli.main(["demo", "setup", "--data", str(data), "--force"]) == 0
    conn = relate.connect(database=str(data / "company.rl"), read_only=True)
    try:
        assert conn.execute("MATCH (c:Customer) RETURN count(c) AS n").data()[0]["n"] == 74
    finally:
        conn.close()


def test_cli_generate_dump_load_and_questions(tmp_path, capsys):
    store, dump = tmp_path / "c.rl", tmp_path / "c.jsonl.gz"
    assert cli.main(["demo", "generate", "--scale", "tiny", "--out", str(store), "--dry-run"]) == 0
    assert not store.exists()
    assert cli.main(["demo", "generate", "--scale", "tiny", "--out", str(store)]) == 0
    assert cli.main(["demo", "generate", "--scale", "tiny", "--out", str(store)]) == 2
    assert cli.main(["store", "dump", str(store), "--out", str(dump), "--dry-run"]) == 0
    assert not dump.exists()
    assert cli.main(["store", "dump", str(store), "--out", str(dump)]) == 0
    assert cli.main(["store", "dump", str(store), "--out", str(dump)]) == 2
    assert cli.main(["store", "load", str(dump), "--check"]) == 0
    assert cli.main(["store", "load", str(dump)]) == 2  # nowhere to write
    copy = tmp_path / "copy.rl"
    assert cli.main(["store", "load", str(dump), "--out", str(copy)]) == 0
    assert fingerprint_of(copy) == fingerprint_of(store)
    assert cli.main(["demo", "questions", "--store", str(store), "--dry-run"]) == 0
    capsys.readouterr()


def test_demo_setup_adds_a_second_memory_with_the_findings_layer(tmp_path, capsys, monkeypatch):
    """The recorded memory is loaded as before; the shipped layer goes onto a copy beside it,
    and `find` and `rerun --dry-run` read that copy with no key set."""
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "none.env").write_text("")
    monkeypatch.setenv("SHUTTLE_ENV_FILE", str(tmp_path / "none.env"))
    data = tmp_path / "data"
    (data / "demo").mkdir(parents=True)
    for name in ("company-small.jsonl.gz", "questions.jsonl", "demo/memory.jsonl.gz",
                 "demo/findings.json"):  # fmt: skip
        (data / name).write_bytes((DATA / name).read_bytes())
    assert cli.main(["demo", "setup", "--data", str(data), "--no-sql"]) == 0
    out = capsys.readouterr().out
    assert "the same memory with 3 findings of a recorded run" in out
    both = [relate.connect(database=str(data / n), read_only=True)
            for n in ("memory.rl", "memory-findings.rl")]  # fmt: skip
    try:
        count = "MATCH (f:Finding) RETURN count(f) AS n"
        assert [c.execute(count).data()[0]["n"] for c in both] == [0, 3]
    finally:
        for conn in both:
            conn.close()
    env = ["--store", str(data / "company.rl"), "--ledger", str(data / "memory-findings.rl")]
    assert cli.main(["find", "customers with overdue invoices and open tickets", "--json",
                     *env]) == 0  # fmt: skip
    found = json.loads(capsys.readouterr().out)
    top = found["findings"][0]
    assert "churn risk" in top["title"] and top["freshness"]["status"] == "supported"
    assert any(s["role"] == "dead_end" for s in top["flow"]["steps"])
    assert cli.main(["rerun", top["finding_id"], "--dry-run", "--replace", "overdue=paid",
                     *env]) == 0  # fmt: skip
    assert "would run flow" in capsys.readouterr().out
