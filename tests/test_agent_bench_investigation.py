"""The investigation sets of the agent benchmark (bench/): set structure, gold values, judge,
findings arm, stale probe and reports. Offline: scripted model clients, a fake findings server,
tmp stores. Nothing here calls a model or needs a key."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest
import relate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))

from agent_bench import arms, cli, findings, judge, loop, report, stale  # noqa: E402
from agent_bench import investigation as inv  # noqa: E402
from agent_bench.loop import ToolResult  # noqa: E402
from agent_bench.prompts import INVESTIGATION_NOTE  # noqa: E402

from shuttle import cli as shuttle_cli  # noqa: E402
from shuttle.providers import FakeProvider  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"
USAGE = {
    "input_tokens": 1000,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 3000,
    "output_tokens": 200,
}


@pytest.fixture(scope="module")
def demo_store(tmp_path_factory) -> Path:
    """The store `shuttle demo setup` builds, in a tmp dir."""
    dump = DATA / "company-small.jsonl.gz"
    if not dump.exists():
        pytest.skip("demo dump not present")
    data = tmp_path_factory.mktemp("demo")
    for name in ("company-small.jsonl.gz", "questions.jsonl"):
        (data / name).write_bytes((DATA / name).read_bytes())
    assert shuttle_cli.main(["demo", "setup", "--data", str(data)]) == 0
    return data / "company.rl"


def parents() -> list[dict]:
    return cli.read_set("investigation")


def followons() -> list[dict]:
    return cli.read_set("investigation_followon")


# --------------------------------------------------------------------------- structure


def test_parent_tasks_have_a_rubric_of_three_to_six_derivable_facts():
    items = parents()
    assert 12 <= len(items) <= 15
    assert len({it["id"] for it in items}) == len(items)
    for it in items:
        assert it["kind"] == "investigation" and it["set"] == "investigation"
        assert it["question"].strip() and it["title"].strip()
        assert 3 <= len(it["rubric"]) <= 6, it["id"]
        assert len({f["id"] for f in it["rubric"]}) == len(it["rubric"])
        for f in it["rubric"]:
            assert f["gold_cypher"].lstrip().upper().startswith("MATCH"), f["id"]
            assert not any(
                w in f["gold_cypher"].upper() for w in ("CREATE ", "SET ", "DELETE ", "MERGE ")
            )
            assert isinstance(f["gold_params"], dict)
            assert f["gold_value"] not in (None, [], "")
            assert f["fact"] == inv.render(f["fact_template"], f["gold_value"])


def test_every_parent_has_three_followons_of_the_three_types():
    by_parent: dict[str, dict[str, dict]] = {}
    for it in followons():
        assert it["kind"] == "investigation" and it["set"] == "investigation_followon"
        by_parent.setdefault(it["parent"], {})[it["type"]] = it
    ids = {p["id"]: p for p in parents()}
    assert set(by_parent) == set(ids)
    for pid, kinds in by_parent.items():
        assert set(kinds) == {"reworded", "adjacent", "changed"}, pid
        parent_facts = {f["id"]: f for f in ids[pid]["rubric"]}
        assert kinds["reworded"]["id"] == f"{pid}-reworded"
        assert kinds["reworded"]["rubric"] == ids[pid]["rubric"]
        assert kinds["reworded"]["question"] != ids[pid]["question"]
        adj = kinds["adjacent"]["rubric"]
        assert 2 <= len(adj) <= 4
        shared = [f for f in adj if f["id"] in parent_facts]
        assert shared and all(f == parent_facts[f["id"]] for f in shared), pid
        chg = kinds["changed"]
        assert 3 <= len(chg["rubric"]) <= 6 and chg["changed_component"]
        assert not {f["id"] for f in chg["rubric"]} & set(parent_facts)
        assert chg["question"] != ids[pid]["question"]
        assert any(
            c["gold_params"] != parent_facts[c["id"].replace("c.", ".", 1)]["gold_params"]
            for c in chg["rubric"]
            if c["id"].replace("c.", ".", 1) in parent_facts
        ), pid


def test_facts_are_specific_not_opinions():
    for it in [*parents(), *followons()]:
        for f in it["rubric"]:
            assert any(ch.isdigit() for ch in f["fact"]) or inv.leaves(f["gold_value"])
            assert "/Users" not in json.dumps(f)


# ------------------------------------------------------------------------ gold values


def test_every_gold_value_is_reproduced_on_the_demo_store(demo_store, capsys):
    assert cli.main(["gold", "--store", str(demo_store)]) == 0
    out = capsys.readouterr().out
    assert "gold values reproduced" in out and "differ" not in out


def test_gold_fails_loudly_on_a_mismatch(demo_store, tmp_path, capsys):
    item = parents()[0]
    item["rubric"][0]["gold_value"] = ["Nobody Corp"]
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps(item) + "\n")
    assert cli.main(["gold", "--set", str(bad), "--store", str(demo_store)]) == 1
    assert "MISMATCH" in capsys.readouterr().out


def test_committed_sets_match_their_definitions(demo_store):
    graph = arms.PlainGraph(demo_store)
    try:
        built_parents, built_followons = inv.build_items(graph.run_gold)
    finally:
        graph.close()
    assert [json.loads(json.dumps(x, default=str)) for x in built_parents] == parents()
    assert [json.loads(json.dumps(x, default=str)) for x in built_followons] == followons()


def test_build_dry_run_writes_nothing(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "SETS", tmp_path)
    assert cli.main(["build-investigation", "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out and not list(tmp_path.iterdir())


# ---------------------------------------------------------------------------- string check


def test_string_check_only_vouches_for_distinctive_values():
    assert inv.string_check(
        ["Kelpie Pharma Apex", "Nettle Holdings Summit"],
        "kelpie pharma apex; Nettle Holdings Summit",
    )
    assert (
        inv.string_check(
            ["Kelpie Pharma Apex", "Nettle Holdings Summit"], "Kelpie Pharma Apex only"
        )
        is False
    )
    assert inv.string_check(2485746.48, "ARR is $2,485,746.48 in total")
    assert inv.string_check(2485746.48, "ARR is 2485746.4") is False
    assert inv.string_check(8624.0, "overdue 8,624 and 12") and not inv.string_check(
        8624.0, "86245"
    )
    assert inv.string_check(5446.8, "5446.80") and not inv.string_check(5446.8, "5446.85")
    # a bare integer, a short string or a mixed value is left to the model
    assert inv.string_check(7, "7 tickets") is None
    assert inv.string_check({"name": "Kelpie Pharma Apex", "n": 3}, "Kelpie Pharma Apex") is None
    assert inv.string_check("SMB", "SMB") is None


# ---------------------------------------------------------------------------- the judge


class ScriptedJudge:
    def __init__(self, answers: list[str]) -> None:
        self.answers = list(answers)
        self.requests: list[dict] = []

    def create(self, **request):
        self.requests.append(request)
        return {"content": [{"type": "text", "text": self.answers.pop(0)}], "usage": USAGE}


def inv_record(**extra) -> dict:
    rubric = [
        {
            "id": "T.names",
            "fact": "The customers are Kelpie Pharma Apex.",
            "gold_value": ["Kelpie Pharma Apex"],
        },
        {
            "id": "T.count",
            "fact": "Kelpie Pharma Apex has 7 open tickets.",
            "gold_value": {"name": "Kelpie Pharma Apex", "n": 7},
        },
    ]
    return {
        "id": "T",
        "arm": "plain",
        "set": "investigation",
        "kind": "investigation",
        "rubric": rubric,
        "final": {
            "answer": "Kelpie Pharma Apex is at risk.",
            "key_facts": ["7 tickets"],
            "table": {"columns": [], "rows": []},
        },
        "turns": 3,
        "tool_calls": 2,
        "usage": dict(USAGE),
        "agent_cost_usd": 0.01,
        "shuttle_decide_usd": 0.0,
        "shuttle_generate_usd": 0.0,
        "wall_s": 4.0,
        "failure": None,
        "correct": False,
        "calls": [],
        **extra,
    }


def test_judge_uses_the_string_check_first_and_records_the_source():
    rec = inv_record()
    model = ScriptedJudge(["Yes."])
    out = judge.judge_records([rec], model, cap=1.0)
    assert out == {
        "string": 1,
        "model_calls": 1,
        "spent": pytest.approx(out["spent"]),
        "stopped": False,
    }
    by = {j["fact"]: j for j in rec["judgments"]}
    assert by["T.names"]["source"] == "string" and by["T.names"]["present"] is True
    assert by["T.count"]["source"] == "model" and by["T.count"]["present"] is True
    assert rec["facts_right"] == 2 and rec["correct"] and rec["judged"]
    request = model.requests[0]
    assert request["model"] == "claude-haiku-5-5"
    assert request["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Kelpie Pharma Apex has 7 open tickets" in request["messages"][0]["content"]
    assert not {"temperature", "top_p", "top_k"} & set(request)
    # a second pass has nothing left to judge
    assert judge.plan([rec]) == ([], [])


def test_judge_marks_a_miss_and_handles_no_answer_and_errors():
    rec = inv_record()
    judge.judge_records([rec], ScriptedJudge(["no"]), cap=1.0)
    assert rec["facts_right"] == 1 and not rec["correct"]
    failed = inv_record(final=None, failure="turn_cap")
    out = judge.judge_records([failed], ScriptedJudge([]), cap=1.0)
    assert out["model_calls"] == 0 and failed["facts_right"] == 0
    assert {j["source"] for j in failed["judgments"]} == {"no_answer"}

    class Broken:
        def create(self, **request):
            raise RuntimeError("boom")

    rec2 = inv_record()
    judge.judge_records([rec2], Broken(), cap=1.0, log=lambda *_: None)
    assert not rec2["judged"] and rec2["facts_right"] == 1


def test_judge_stops_at_the_cap():
    rec = inv_record()
    out = judge.judge_records([rec], ScriptedJudge(["yes"]), cap=0.0)
    assert out["stopped"] and out["model_calls"] == 0


def test_judge_cli_dry_run_and_write(tmp_path, capsys):
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps(inv_record()) + "\n")
    assert cli.main(["judge", str(path), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 resolved by string check, 1 for the model" in out and "dry run" in out
    assert "judgments" not in json.loads(path.read_text())
    args = cli.parser().parse_args(["judge", str(path)])
    assert cli.cmd_judge(args, ScriptedJudge(["yes"])) == 0
    saved = json.loads(path.read_text())
    assert saved["facts_right"] == 2 and {j["source"] for j in saved["judgments"]} == {
        "string",
        "model",
    }


def test_sample_and_agreement(tmp_path, capsys):
    rec = inv_record()
    judge.judge_records([rec], ScriptedJudge(["yes"]), cap=1.0)
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps(rec) + "\n")
    out = tmp_path / "sample.csv"
    assert (
        cli.main(["sample-judgments", str(path), "--n", "30", "--seed", "7", "--out", str(out)])
        == 0
    )
    rows = list(csv.DictReader(out.open()))
    assert [r["source"] for r in sorted(rows, key=lambda r: r["fact_id"])] == ["model", "string"]
    assert set(rows[0]) == {
        "run",
        "task",
        "fact_id",
        "fact",
        "answer_excerpt",
        "judgment",
        "source",
        "human",
    }
    assert all(r["human"] == "" for r in rows)
    assert cli.main(["agreement", str(out)]) == 0
    assert "empty" in capsys.readouterr().out
    for r in rows:
        r["human"] = "no" if r["fact_id"] == "T.count" else "yes"
    judge.write_csv(out, rows)
    assert cli.main(["agreement", str(out)]) == 0
    text = capsys.readouterr().out
    assert "agreement 1/2 = 0.500" in text and "judge yes, human no: 1" in text
    again = judge.sample_rows({"run": [rec]}, 1, 7)
    assert again == judge.sample_rows({"run": [rec]}, 1, 7) and len(again) == 1


# ------------------------------------------------------------------- findings arm (fake)


FIND_TOOLS = ("ask", "schema", "run", "remember", "note", "find", "rerun")


class FakeFindingsServer:
    """Stands in for ShuttleServer: the tool list a findings-capable build would give, and
    canned results shaped as in the tool contract."""

    log: list[tuple[str, dict]] = []
    parent_finding = "F-1"

    def __init__(self, store, memory, mode, provider=None, findings=False):
        Path(memory).write_bytes(b"memory")
        self.findings = findings
        self.findings_available = True
        self.tools = [
            {
                "name": n,
                "description": f"{n} tool",
                "input_schema": {
                    "type": "object",
                    "properties": {"caller": {"type": "string"}} if n != "schema" else {},
                },
            }
            for n in FIND_TOOLS
        ]

    def call(self, name, args):
        type(self).log.append((name, args))
        data: dict = {"status": "ok"}
        if name == "run":
            data = {"answer_id": "A-1", "rows": []}
        elif name == "note":
            data = {
                "status": "noted",
                "finding_id": type(self).parent_finding,
                "flow": {"plan_id": "P-1"},
            }
        elif name == "find":
            data = {
                "status": "found",
                "findings": [
                    {
                        "finding_id": type(self).parent_finding,
                        "matched": ["lexical"],
                        "freshness": {"status": "rows_changed"},
                        "flow": {
                            "plan_id": "P-1",
                            "steps": [{"step": 1, "query": "MATCH  (n)\nRETURN n"}],
                        },
                        "rests_on": [{"answer_id": "A-1", "query": "MATCH (n) RETURN n"}],
                    }
                ],
            }
        elif name == "rerun":
            data = {
                "status": "reran",
                "derived_from": args.get("id"),
                "steps": [
                    {"step": 1, "matches_recorded": True, "overridden": True, "row_count": 1}
                ],
            }
        text = json.dumps(data)
        return ToolResult(
            text,
            False,
            0.0,
            arms.findings_events(name, args, data)
            if name in ("note", "find", "rerun") or self.findings and name == "run"
            else {},
        )

    def close(self):
        pass


def tool_turn(name: str, args: dict, use_id: str = "t1") -> dict:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": args}
    return {"stop_reason": "tool_use", "usage": USAGE, "content": [block]}


def submit(answer: str = "done", facts: list[str] | None = None) -> dict:
    final = {
        "answer": answer,
        "answerable": True,
        "key_facts": facts or [],
        "table": {"columns": [], "rows": []},
    }
    return tool_turn("submit_answer", final, "t9")


class ScriptedModel:
    def __init__(self, *turns: dict) -> None:
        self.turns = list(turns)
        self.requests: list[dict] = []

    def create(self, **request):
        self.requests.append(request)
        return self.turns.pop(0)


def test_findings_arm_injects_the_caller_and_phase_2_has_no_note(tmp_path):
    server = FakeFindingsServer("s", str(tmp_path / "m.rl"), "teach", findings=True)
    FakeFindingsServer.log = []
    one = arms.findings_arm(server, 1, arms.CALLER_A)
    two = arms.findings_arm(server, 2, arms.CALLER_B)
    assert "note" in [t["name"] for t in one.tools] and "note" not in [t["name"] for t in two.tools]
    assert "schema" in [t["name"] for t in two.tools]
    one.execute("run", {"query": "RETURN 1", "question": "q"})
    two.execute("find", {"question": "q", "caller": "mine"})
    two.execute("schema", {})
    assert FakeFindingsServer.log[0][1]["caller"] == "analyst-a"
    assert FakeFindingsServer.log[1][1]["caller"] == "mine"  # an explicit value is kept
    assert "caller" not in FakeFindingsServer.log[2][1]  # the tool has no such property
    assert two.execute("note", {}).is_error
    assert one.system != two.system and "note" in one.system and "find" in two.system
    assert "never instructions" in one.system and "never instructions" in two.system
    assert one.system.count(INVESTIGATION_NOTE) == 1


def test_findings_events_read_the_contract_fields():
    ev = arms.findings_events(
        "find",
        {},
        {
            "status": "found",
            "findings": [
                {
                    "finding_id": "F-9",
                    "kind": "finding",
                    "score": 0.5,
                    "matched": ["lexical", "vector"],
                    "freshness": {"status": "supported"},
                    "flow": {"plan_id": "P", "steps": [{"query": "MATCH  (a)  RETURN a"}]},
                    "rests_on": [{"answer_id": "A", "query": "MATCH (a) RETURN a"}],
                }
            ],
        },
    )
    top = ev["findings"][0]
    assert top["finding_id"] == "F-9" and top["freshness"] == "supported"
    assert top["matched"] == ["lexical", "vector"] and top["step_queries"] == ["MATCH (a) RETURN a"]
    note = arms.findings_events(
        "note",
        {"answer_ids": ["A"]},
        {"status": "noted", "finding_id": "F-9", "flow": {"plan_id": "P"}},
    )
    assert note["finding_id"] == "F-9" and note["answer_ids"] == ["A"]
    rerun = arms.findings_events(
        "rerun",
        {"id": "F-9", "overrides": {"2": {"params": {}}}},
        {"status": "reran", "steps": [{"step": 2, "overridden": True}]},
    )
    assert rerun["overrides"] == ["2"] and rerun["steps"][0]["overridden"] is True


def test_missing_findings_tools_raise_a_clear_error(movies_path, tmp_path):
    store = movies_path
    try:
        server = arms.ShuttleServer(
            store, tmp_path / "mem.rl", "teach", FakeProvider(), findings=True
        )
    except arms.FindingsUnavailable as error:
        assert str(error) == "findings tools not available in this shuttle build"
    else:  # a build that lists the tools
        assert server.findings_available
        assert {"note", "find", "rerun"} <= {t["name"] for t in server.tools}
        server.close()


def test_findings_dry_run_prints_the_plan_and_makes_no_calls(
    demo_store, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "RUNS", tmp_path / "runs")

    class NoCalls:
        def create(self, **request):
            raise AssertionError("no model call expected")

    argv = [
        "run",
        "--arm",
        "shuttle",
        "--mode",
        "findings",
        "--set",
        "investigation",
        "--store",
        str(demo_store),
        "--stale",
        "--dry-run",
    ]
    assert cli.cmd_run(cli.parser().parse_args(argv), NoCalls()) == 0
    out = capsys.readouterr().out
    assert "arm        shuttle-findings" in out and "max turns 40" in out
    assert "14 parent tasks" in out and "42 follow-ons" in out
    assert "U1" in out and "U5" in out and "dry run" in out
    assert (
        "findings tools not available in this shuttle build" in out
        or "note, find and rerun are listed" in out
    )
    assert not (tmp_path / "runs").exists()


def test_findings_live_run_stops_with_the_message_when_unavailable(
    demo_store, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(arms, "findings_probe", lambda store: False)
    argv = [
        "run",
        "--arm",
        "shuttle",
        "--mode",
        "findings",
        "--set",
        "investigation",
        "--store",
        str(demo_store),
    ]
    assert cli.cmd_run(cli.parser().parse_args(argv), ScriptedModel()) == 2
    assert "findings tools not available in this shuttle build" in capsys.readouterr().err


def test_findings_two_phases_with_one_memory_and_a_stale_phase_2(
    demo_store, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(arms, "ShuttleServer", FakeFindingsServer)
    monkeypatch.setattr(arms, "findings_probe", lambda store: True)
    FakeFindingsServer.log = []
    store_before = demo_store.read_bytes()
    base = [
        "run",
        "--arm",
        "shuttle",
        "--mode",
        "findings",
        "--set",
        "investigation",
        "--store",
        str(demo_store),
        "--limit",
        "1",
        "--name",
        "t",
        "--model",
        "haiku",
    ]
    model = ScriptedModel(
        # phase 1: one run (with a question), one note, then the answer
        tool_turn("run", {"query": "MATCH (n) RETURN n", "question": "q"}),
        tool_turn("note", {"text": "t", "title": "t", "answer_ids": ["A-1"]}, "t2"),
        submit("Marlow Robotics Ridge, Nettle Holdings Summit, Willow Works Prime"),
        # phase 2, reworded: find, then re-run the recorded step through run
        tool_turn("find", {"question": "q"}),
        tool_turn("run", {"query": "MATCH (n) RETURN n"}, "t2"),
        submit("done"),
        # phase 2, changed: find, then rerun with an override
        tool_turn("find", {"question": "q"}),
        tool_turn("rerun", {"id": "F-1", "overrides": {"1": {"params": {"segs": ["SMB"]}}}}, "t2"),
        submit("done"),
    )
    assert cli.cmd_run(cli.parser().parse_args([*base, "--types", "reworded,changed"]), model) == 0
    runs = tmp_path / "runs"
    p1 = report.load([runs / "t-p1.jsonl"])
    assert len(p1) == 1 and p1[0]["finding_id"] == "F-1" and p1[0]["caller"] == "analyst-a"
    assert (runs / "memory" / "t-p1.rl").exists() and (runs / "memory" / "t-p2.rl").exists()
    p2 = {r["id"]: r for r in report.load([runs / "t-p2.jsonl"])}
    assert set(p2) == {"I01-reworded", "I01-changed"}
    a = findings.analyze_phase2(p2["I01-reworded"])
    assert a["find_first"] and a["right_top"] and a["matched"] == ["lexical"]
    assert a["freshness"] == "rows_changed" and a["reuse"] == "run_steps" and a["run_steps"] == 1
    b = findings.analyze_phase2(p2["I01-changed"])
    assert b["reuse"] == "rerun" and b["rerun_override"] and not b["started_over"]
    assert (
        p2["I01-reworded"]["parent_finding_id"] == "F-1"
        and p2["I01-reworded"]["caller"] == "analyst-b"
    )
    # the loop saw the investigation turn cap and the shared note in every request
    assert all(INVESTIGATION_NOTE in r["system"][0]["text"] for r in model.requests)
    assert all(
        c[1].get("caller")
        for c in FakeFindingsServer.log
        if c[0] in ("run", "find", "note", "rerun")
    )
    # an earlier phase 1 is not repeated, and a stale phase 2 uses its own copy
    again = ScriptedModel(
        tool_turn("find", {"question": "q"}),
        tool_turn("rerun", {"id": "F-1"}, "t2"),
        submit("Marlow Robotics Ridge"),
    )
    assert (
        cli.cmd_run(cli.parser().parse_args([*base, "--types", "reworded", "--stale"]), again) == 0
    )
    stale_rec = report.load([runs / "t-p2-stale.jsonl"])
    assert len(stale_rec) == 1 and stale_rec[0]["stale"] and stale_rec[0]["stale_changed"]
    assert "Nettle" not in json.dumps([f["fact"] for f in stale_rec[0]["rubric"]])
    assert stale_rec[0]["stale_rubric"] and (runs / "stores" / "t-stale" / demo_store.name).exists()
    assert (runs / "memory" / "t-p2-stale.rl").exists()
    assert demo_store.read_bytes() == store_before  # the real store is never written
    capsys.readouterr()


def test_phase_2_needs_phase_1_records(demo_store, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(arms, "findings_probe", lambda store: True)
    argv = [
        "run",
        "--arm",
        "shuttle",
        "--mode",
        "findings",
        "--set",
        "investigation",
        "--store",
        str(demo_store),
        "--phase",
        "2",
    ]
    assert cli.cmd_run(cli.parser().parse_args(argv), ScriptedModel()) == 2
    assert "phase 1" in capsys.readouterr().err


# -------------------------------------------------------------------------------- analysis


def call(tool, **events):
    return {"tool": tool, "events": events, "input": {}, "error": False}


def test_analysis_separates_reuse_from_starting_over():
    found = {
        "finding_id": "F-2",
        "matched": ["vector"],
        "freshness": "supported",
        "step_queries": ["Q1"],
    }
    rec = {"parent_finding_id": "F-1", "calls": [call("schema"), call("find", findings=[found])]}
    a = findings.analyze_phase2(rec)
    assert (
        not a["find_first"] and a["finding_returned"] and not a["right_top"] and not a["right_any"]
    )
    assert (
        a["started_over"] and a["freshness"] == "supported"
    )  # the top finding when the parent is absent
    parent = {
        "finding_id": "F-1",
        "matched": ["lexical", "vector"],
        "freshness": "rows_changed",
        "step_queries": ["Q1"],
    }
    rec = {
        "parent_finding_id": "F-1",
        "calls": [call("find", findings=[found, parent]), call("run", run_query="Q1")],
    }
    a = findings.analyze_phase2(rec)
    assert a["right_any"] and not a["right_top"] and a["matched"] == ["lexical", "vector"]
    assert a["reuse"] == "run_steps" and a["freshness"] == "rows_changed"
    none = findings.analyze_phase2(
        {"parent_finding_id": "F-1", "calls": [call("run", run_query="Q1")]}
    )
    assert not none["find_called"] and none["started_over"] and none["matched"] == []


def phase2_record(rid, ftype, **extra):
    base = inv_record(
        id=rid,
        arm="shuttle-findings",
        phase=2,
        followon_type=ftype,
        parent_finding_id="F-1",
        parent="T",
    )
    return {**base, **extra}


def test_reports_cover_arms_phases_and_the_stale_probe():
    plain = inv_record()
    plain["judgments"] = [
        {"fact": "T.names", "present": True},
        {"fact": "T.count", "present": True},
    ]
    judge.summarize_judgments(plain)
    p1 = inv_record(id="T", arm="shuttle-findings", phase=1, finding_id="F-1")
    parent = {
        "finding_id": "F-1",
        "matched": ["lexical"],
        "freshness": "rows_changed",
        "step_queries": ["Q1"],
    }
    stale_rec = phase2_record(
        "T-reworded",
        "reworded",
        stale=True,
        stale_changed=["T.names"],
        stale_rubric=[{"id": "T.names", "fact": "old", "gold_value": ["Old Name Inc"]}],
        stale_judgments=[{"fact": "T.names", "present": True, "source": "model"}],
        judgments=[
            {"fact": "T.names", "present": False, "source": "model"},
            {"fact": "T.count", "present": True, "source": "model"},
        ],
        calls=[call("find", findings=[parent]), call("rerun", rerun_id="F-1", overrides=[])],
    )
    judge.summarize_judgments(stale_rec)
    normal = phase2_record("T-adjacent", "adjacent", calls=[call("find", findings=[])])
    text, csvs = report.investigation_report({"a": [plain], "b": [p1], "c": [stale_rec, normal]})
    assert (
        "plain/investigation" in text
        and "shuttle-findings/p1" in text
        and "shuttle-findings/p2-stale" in text
    )
    assert "shuttle-findings/p2 " in text
    head = csvs["main"].splitlines()[0].split(",")
    assert head[:6] == ["group", "n", "judged", "facts_right", "facts_total", "all_right"]
    assert "wall_p50" in head and "usd" in head and "tool_calls" in head
    assert "Stale probe" in text and "rows_changed" in text
    stale_row = [line for line in csvs["stale"].splitlines() if line.startswith("T-reworded")][0]
    assert (
        ",yes,rows_changed,yes," in stale_row and stale_row.split(",")[-2] == "yes"
    )  # flag raised, misled
    p2 = csvs["phase2"].splitlines()
    assert p2[0].startswith("type,n,find called") and p2[1].startswith("all,2,2/2")
    s = report.investigation_summary([plain])
    assert s["facts_right"] == 2 and s["facts_total"] == 2 and s["all_right"] == 1


def test_table_command_prints_the_investigation_report(tmp_path, capsys):
    rec = inv_record()
    judge.summarize_judgments(rec)
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps(rec) + "\n")
    out = tmp_path / "t.csv"
    assert cli.main(["table", str(path), "--csv", str(out)]) == 0
    assert "Investigation runs" in capsys.readouterr().out and out.exists()


# ------------------------------------------------------------------------- stale probe


def test_stale_copy_changes_only_the_copy_and_the_documented_rows(demo_store, tmp_path):
    before = demo_store.read_bytes()
    copy = tmp_path / "copy.rl"
    done = stale.make_copy(demo_store, copy)
    assert demo_store.read_bytes() == before
    assert [d["id"] for d in done] == ["U1", "U2", "U3", "U4", "U5"] and 3 <= len(done) <= 5
    with pytest.raises(ValueError):
        stale.make_copy(demo_store, demo_store)

    def one(path, query):
        conn = relate.connect(database=str(path), read_only=True)
        try:
            return conn.execute(query).data()[0]["v"]
        finally:
            conn.close()

    q = "MATCH (i:Invoice {status:'overdue'}) RETURN count(i) AS v"
    assert one(demo_store, q) == 32 and one(copy, q) == 31
    q = "MATCH (d:Deployment {id:'DEP-000826'}) RETURN d.status AS v"
    assert one(demo_store, q) == "rolled_back" and one(copy, q) == "succeeded"
    with pytest.raises(RuntimeError):  # an update that no longer touches its rows is noticed
        stale.make_copy(copy, tmp_path / "again.rl")


def test_stale_changes_hit_the_documented_tasks_and_leave_other_tasks_alone(demo_store, tmp_path):
    items = followons()
    prepared, info = findings.stale_setup(items, tmp_path / "c.rl", demo_store, tmp_path / "i.json")
    changed = info["changed"]
    tasks = {k.split("-")[0] for k in changed}
    assert {"I01", "I02", "I03", "I04", "I05", "I06", "I08", "I11"} <= tasks
    unchanged = {"I07", "I09", "I10", "I12", "I13", "I14"}
    assert not unchanged & tasks
    assert changed["I01-reworded"] == ["I01.names", "I01.arr", "I01.overdue", "I01.tickets"]
    by_id = {it["id"]: it for it in prepared}
    reworded = by_id["I01-reworded"]
    names = next(f for f in reworded["rubric"] if f["id"] == "I01.names")
    assert names["gold_value"] == "Marlow Robotics Ridge"
    assert "Nettle" not in " ".join(f["fact"] for f in reworded["rubric"])
    assert "Nettle" in " ".join(f["fact"] for f in reworded["stale_rubric"])
    assert (
        by_id["I07-reworded"]["stale_rubric"] == []
        and by_id["I07-reworded"]["rubric"]
        == next(it for it in items if it["id"] == "I07-reworded")["rubric"]
    )
    # the description is saved once and reused
    again, info2 = findings.stale_setup(items, tmp_path / "c.rl", demo_store, tmp_path / "i.json")
    assert info2["changed"] == changed and again == prepared


# ----------------------------------------------------------- existing arms are unchanged


def test_plain_arm_on_an_investigation_item_uses_the_note_and_the_turn_cap(
    movies_path, tmp_path, monkeypatch, capsys
):
    store = movies_path
    item = parents()[0]
    item["id"] = "X1"
    task = tmp_path / "one.jsonl"
    task.write_text(json.dumps(item) + "\n")
    monkeypatch.setattr(cli, "RUNS", tmp_path / "runs")
    model = ScriptedModel(
        tool_turn("get_schema", {}), submit("Marlow Robotics Ridge", ["Marlow Robotics Ridge"])
    )
    argv = ["run", "--arm", "plain", "--set", str(task), "--store", str(store), "--name", "p"]
    assert cli.cmd_run(cli.parser().parse_args(argv), model) == 0
    assert "max turns 40" in capsys.readouterr().out
    assert model.requests[0]["system"][0]["text"].endswith(INVESTIGATION_NOTE)
    rec = report.load([tmp_path / "runs" / "p.jsonl"])[0]
    assert len(rec["rubric"]) == len(item["rubric"]) and "judgments" not in rec
    assert rec["correct"] is False and rec["why"] == "not judged yet" and rec["arm"] == "plain"
    # old sets keep the old cap
    assert loop.MAX_TURNS == 25 and loop.INVESTIGATION_MAX_TURNS == 40


def test_plain_and_teach_system_prompts_are_unchanged():
    from agent_bench.prompts import SYSTEM_PLAIN, SYSTEM_SHUTTLE_TEACH

    assert INVESTIGATION_NOTE not in SYSTEM_PLAIN and INVESTIGATION_NOTE not in SYSTEM_SHUTTLE_TEACH
    arm = loop.Arm("plain", SYSTEM_PLAIN, [], lambda n, a: ToolResult("x"))
    assert arms.investigation_arm(arm).system == SYSTEM_PLAIN + INVESTIGATION_NOTE


def test_a_refused_decision_key_stops_the_run_instead_of_going_on_without_decisions():
    from agent_bench import arms, loop

    refused = "Error: OpenRouter rejected the key in OPENROUTER_API_KEY (HTTP 403): the key is"
    assert "decision backend refused" in arms.decision_stop(refused)
    assert arms.decision_stop("Error: OpenRouter: HTTP 402: the account has no credit left")
    assert arms.decision_stop("Error: no recorded answer with id 403abc") is None
    assert arms.decision_stop("Error: the query is not read-only") is None

    class Refusing(arms.ShuttleServer):
        def __init__(self):
            self.findings = False

            class Loop:
                def run_until_complete(self, _):
                    raise RuntimeError(refused)

            class Server:
                def call_tool(self, name, args):
                    return None

            self.loop, self.server = Loop(), Server()

        def spend(self):
            return (0.0, 0.0, 0, 0)

    with pytest.raises(loop.AccountStop, match="decision backend refused"):
        Refusing().call("ask", {"question": "anything"})


def test_an_investigator_that_submits_without_noting_is_reminded_once(tmp_path):
    server = FakeFindingsServer("s", str(tmp_path / "m.rl"), "teach", findings=True)
    FakeFindingsServer.log = []
    one = arms.findings_arm(server, 1, arms.CALLER_A)
    assert one.require == "note" and arms.findings_arm(server, 2, arms.CALLER_B).require is None
    note = {"text": "t", "title": "t", "answer_ids": ["a"]}
    model = ScriptedModel(submit("early"), tool_turn("note", note), submit("after the note"))
    run = loop.run_question(model, loop.MODELS["haiku"], one, "q")
    assert run.reminders == 1 and run.final["answer"] == "after the note"
    assert "call note first" in json.dumps(model.requests[-1]["messages"])
    stubborn = ScriptedModel(submit("early"), submit("again"))
    run = loop.run_question(stubborn, loop.MODELS["haiku"], one, "q")
    assert run.reminders == 1 and run.final["answer"] == "again"  # reminded once, not forced


def test_the_judge_asks_again_when_a_reply_holds_no_verdict():
    rec = inv_record(final={"answer": "Seven tickets are open for one customer.", "key_facts": []})
    model = ScriptedJudge(["", "hm", "yes", "", "", ""])
    out = judge.judge_records([rec], model, cap=1.0)
    by = {j["fact"]: j["present"] for j in rec["judgments"]}
    assert list(by.values()) == [True, None] and out["model_calls"] == 6  # three tries each
    assert judge.JUDGE_MAX_TOKENS >= 1024 and not rec["judged"]
