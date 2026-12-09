"""The agent benchmark under bench/ (a separate uv project): its loop, scorer, consistency
metric, table and arms run offline. A scripted fake model, FakeProvider, tmp_path stores; no
network, no key."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))

from agent_bench import cli, loop, report  # noqa: E402
from agent_bench.arms import PlainGraph, ShuttleServer, plain_arm, shuttle_arm  # noqa: E402
from agent_bench.prompts import SYSTEM_SHUTTLE, SYSTEM_SHUTTLE_TEACH  # noqa: E402
from agent_bench.score import score  # noqa: E402

from shuttle.providers import FakeProvider  # noqa: E402

USAGE = {
    "input_tokens": 1000,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 3000,
    "output_tokens": 200,
}


class ScriptedModel:
    """Returns the scripted responses in order and keeps every request."""

    def __init__(self, *turns: dict) -> None:
        self.turns = list(turns)
        self.requests: list[dict] = []

    def create(self, **request):
        self.requests.append(request)
        return self.turns.pop(0)


def tool_turn(name: str, args: dict, use_id: str = "t1") -> dict:
    block = {"type": "tool_use", "id": use_id, "name": name, "input": args}
    return {"stop_reason": "tool_use", "usage": USAGE, "content": [block]}


def submit(rows: list[list[str]], answerable: bool = True) -> dict:
    final = {
        "answer": "done",
        "answerable": answerable,
        "key_facts": [],
        "table": {"columns": ["title", "released"], "rows": rows},
    }
    return tool_turn("submit_answer", final, "t9")


ITEM = {
    "id": "Q1",
    "kind": "single",
    "shape_id": "movies_by_year",
    "question": "Which movies came out before 2000?",
    "cypher": "MATCH (m:Movie) WHERE m.released < 2000 RETURN m.title AS title",
    "gold_rows": [{"title": "The Matrix", "released": 1999}, {"title": "Speed", "released": 1994}],
    "required": ["title", "released"],
    "ordered": False,
    "superlative": False,
}


def test_loop_runs_a_query_and_scores_the_submitted_answer(movies_path):
    graph = PlainGraph(movies_path)
    try:
        model = ScriptedModel(
            tool_turn("get_schema", {}),
            tool_turn(
                "read_cypher",
                {
                    "query": "MATCH (m:Movie) WHERE m.released < $y RETURN m.title AS t, "
                    "m.released AS r",
                    "params": {"y": 2000},
                },  # fmt: skip
                "t2",
            ),
            submit([["The Matrix", "1999"], ["Speed", "1994"]]),
        )
        run = loop.run_question(model, "claude-haiku-5-5", plain_arm(graph), ITEM["question"])
    finally:
        graph.close()
    assert run.failure is None
    assert run.turns == 3 and run.tool_calls == 2 and run.tool_errors == 0
    assert "Movie" in model.requests[1]["messages"][2]["content"][0]["content"]
    rows = json.loads(model.requests[2]["messages"][-1]["content"][0]["content"])["rows"]
    assert {r["t"] for r in rows} == {"The Matrix", "Speed"}
    # every request is cached and ends with the shared submit tool; no sampling parameters
    first = model.requests[0]
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["tools"][-1]["name"] == "submit_answer"
    assert not {"temperature", "top_p", "tool_choice"} & set(first)
    assert run.agent_cost_usd == pytest.approx(3 * (1000 * 0.10 + 3000 * 0.01 + 200 * 0.50) / 1e6)
    assert score(ITEM, run.final, run.failure)["correct"]


def test_plain_arm_rejects_a_write(movies_path):
    graph = PlainGraph(movies_path)
    try:
        result = plain_arm(graph).execute("read_cypher", {"query": "CREATE (:Movie)"})
    finally:
        graph.close()
    assert result.is_error and "read-only" in result.text


def test_one_reminder_then_failure_and_stop_reasons():
    arm = loop.Arm("none", "system", [], lambda name, args: loop.ToolResult("unused"))
    text = {"stop_reason": "end_turn", "usage": USAGE, "content": [{"type": "text", "text": "hm"}]}
    model = ScriptedModel(text, text)
    run = loop.run_question(model, "claude-haiku-5-5", arm, "q")
    assert run.nudges == 1 and run.failure == "no_final"
    assert model.requests[1]["messages"][-1]["content"] == loop.NUDGE
    capped = {"stop_reason": "max_tokens", "usage": USAGE, "content": []}
    assert loop.run_question(ScriptedModel(capped), "claude-haiku-5-5", arm, "q").failure == (
        "max_tokens"
    )


def test_scorer_kinds():
    assert not score(ITEM, {"answerable": True, "table": {"columns": [], "rows": []}}, None)[
        "correct"
    ]
    unanswerable = {"kind": "unanswerable", "question": "q"}
    assert score(unanswerable, {"answerable": False}, None)["correct"]
    compound = {
        "kind": "compound",
        "question": "q",
        "facts": [
            {"label": "count", "type": "number", "value": 6},
            {"label": "team", "type": "text", "value": "Billing Systems"},
        ],
    }
    final = {"answerable": True, "answer": "Six tickets; Billing Systems owns it.", "key_facts": []}
    assert score(compound, final, None)["correct"]
    assert score(ITEM, None, "turn_cap") == {
        "correct": False,
        "lenient": False,
        "credit": 0.0,
        "why": "turn_cap",
    }


def record(qid: str, shape: str, correct: bool, rows=None, **extra) -> dict:
    final = {"answerable": True, "table": {"columns": ["n"], "rows": rows or []}, "key_facts": []}
    return {
        "id": qid,
        "shape_id": shape,
        "correct": correct,
        "lenient": correct,
        "turns": 2,
        "tool_calls": 1,
        "usage": dict(USAGE),
        "agent_cost_usd": 0.001,
        "shuttle_decide_usd": 0.0,
        "shuttle_generate_usd": 0.0,
        "wall_s": 5.0,
        "failure": None,
        "final": final,
        "calls": [],
        **extra,
    }


def test_consistency_counts_distinct_result_sets():
    records = [
        record("K011", "a", True),
        record("K012", "a", True),
        record("K021", "b", True),
        record("K022", "b", False, [["1,000"]]),
        record("K023", "b", False, [["1000.0"]]),  # the same wrong result, written differently
        record("K024", "b", False, [["7"]]),
    ]
    result = report.consistency(records)
    assert result["one_result_set"] == 1
    assert result["per_shape"]["b"] == {"answers": 4, "distinct": 3, "correct": 1}
    assert result["mean_distinct"] == pytest.approx(2.0)
    assert "b " in report.consistency_text(result)


def test_table_counts_answers_from_memory():
    served = {"tool": "ask", "events": {"path": "registry", "generate_calls": 0}}
    written = {"tool": "ask", "events": {"path": "writer", "generate_calls": 2}}
    records = [
        record("Q1", "a", True, calls=[served]),
        record("Q2", "a", False, calls=[written]),
    ]
    summary = report.summarize(records)
    assert summary["from_memory"] == 1 and summary["strict"] == pytest.approx(0.5)
    md, csv = report.table({"run": records})
    assert md.count("\n") == 3 and csv.splitlines()[1].startswith('"run",2,')


def test_shuttle_arm_lists_the_server_tools_and_calls_them(movies_path, tmp_path):
    server = ShuttleServer(movies_path, tmp_path / "memory.rl", "teach", FakeProvider())
    try:
        arm = shuttle_arm(server, "v2")
        names = [t["name"] for t in arm.tools]
        assert names == ["ask", "resolve", "ask_compound", "schema", "run", "remember"]
        assert arm.system == SYSTEM_SHUTTLE_TEACH != SYSTEM_SHUTTLE
        result = arm.execute("schema", {})
        assert not result.is_error and "Movie" in json.loads(result.text)["text"]
        assert result.events["decide_calls"] == 0
        assert arm.execute("read_cypher", {}).is_error
    finally:
        server.close()


def test_dry_run_and_relate_skip_make_no_calls(capsys, monkeypatch):
    class NoCalls:
        def create(self, **request):
            raise AssertionError("no model call expected")

    args = cli.parser().parse_args(["run", "--arm", "plain", "--set", "single", "--dry-run"])
    assert cli.cmd_run(args, NoCalls()) == 0
    out = capsys.readouterr().out
    assert "70 questions" in out and "dry run" in out
    monkeypatch.delenv("RELATE_BIN", raising=False)
    args = cli.parser().parse_args(["run", "--arm", "relate-mcp", "--set", "single"])
    assert cli.cmd_run(args, NoCalls()) == 0
    assert "skipped: RELATE_BIN" in capsys.readouterr().out


def test_question_sets_carry_gold():
    sets = ("single", "single2", "compound", "repeat", "consistency", "sonnet40", "ntsb", "ntsb2")
    for name in sets:
        items = cli.read_set(name)
        assert items and all("question" in it and "id" in it for it in items)
        for it in items:
            assert it["kind"] in ("single", "unanswerable", "compound")
            assert ("gold_rows" in it) if it["kind"] == "single" else True
            assert ("facts" in it) if it["kind"] == "compound" else True
