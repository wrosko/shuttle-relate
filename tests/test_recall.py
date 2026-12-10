"""Recall and repair of one stored query (`shuttle.recall`), the commands `shuttle recall` and
`shuttle blindspots`, and the MCP tool `recall` with the `blind_spots` of `ask`. FakeProvider
only; stores in tmp_path."""

import asyncio
import json

import pytest
import relate
from mcp import Client

from shuttle import recall, teach
from shuttle.cli import main
from shuttle.contracts import LOW, ParameterSpec
from shuttle.errors import ShuttleError
from shuttle.graph import Ledger, TemplateStore, blindspots, weave
from shuttle.mcp_server import build_server
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider
from shuttle.registry import register_template
from tests.test_blindspots_store import (
    KEYED,
    KEYED_QUERY,
    build_memory,
    decisions,
)


class opened:
    """The memory ledger and the data graph of a built memory, closed on exit."""

    def __init__(self, m):
        self.ledger = Ledger.open(m.ledger)
        self.graph = open_graph(m.data, notes=False)

    def __enter__(self):
        return self.ledger, self.graph

    def __exit__(self, *exc):
        self.ledger.close()
        self.graph.conn.close()


def report_of(m, ref=None):
    conn = relate.connect(database=str(m.ledger), read_only=True)
    try:
        return recall.report(conn, ref or m.subject)
    finally:
        conn.close()


def count(m, statement):
    conn = relate.connect(database=str(m.ledger), read_only=True)
    try:
        return conn.execute(statement).data()[0]["n"]
    finally:
        conn.close()


CORRECTS = "MATCH ()-[c:CORRECTS]->() RETURN count(c) AS n"
EVIDENCE = "MATCH (e:Evidence) RETURN count(e) AS n"
TEMPLATES = "MATCH (t:Template) RETURN count(t) AS n"
RECOMPILED = "MATCH ()-[r:RECOMPILED_FROM]->() RETURN count(r) AS n"
DECISIONS = "MATCH (d:Decision) RETURN count(d) AS n"


@pytest.fixture
def mem(tmp_path):
    return build_memory(tmp_path)


# ------------------------------------------------------------------ find_template


def test_a_stored_query_is_found_by_its_id_or_a_unique_start_of_it(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        assert recall.find_template(conn, mem.subject).id == mem.subject
        assert recall.find_template(conn, mem.subject[:12]).id == mem.subject
        with pytest.raises(ShuttleError, match="no stored query"):
            recall.find_template(conn, "zzzz")
        with pytest.raises(ShuttleError, match="no stored query"):
            recall.find_template(conn, "")
    finally:
        conn.close()


def test_a_start_shared_by_several_ids_is_refused_and_asks_for_more(tmp_path):
    m = build_memory(tmp_path)
    with opened(m) as (ledger, graph):
        store = TemplateStore(ledger.conn)
        for n in range(1, 40):  # ids start with one of 16 characters: two must share one
            register_template(
                store, graph.handle, graph.schema, f"Customers, first {n}?",
                f"MATCH (c:Customer) RETURN c.name AS name LIMIT {n}", proposed_by="tester",
            )  # fmt: skip
        ids = [t.id for t in store.list()]
        shared = next(i[0] for i in ids if sum(j.startswith(i[0]) for j in ids) > 1)
        with pytest.raises(ShuttleError, match="give more"):
            recall.find_template(ledger.conn, shared)
        assert recall.find_template(ledger.conn, ids[0]).id == ids[0]


# ------------------------------------------------------------------ report and opinions


def test_the_report_says_who_got_each_answer_and_what_the_query_left_out(mem):
    report = report_of(mem, mem.subject[:10])
    assert report["id"] == mem.subject and report["written_by"] == "agent:ada-agent"
    assert report["trust"] == "medium" and report["answers"] == len(report["served"]) == 4
    assert report["agents"] == ["ada-agent", "bo-agent", "cy-agent"]
    (note,) = report["notes"]
    assert note["field"] == "Ticket.status" and note["left_out"] == ["closed"]
    assert report["unasked"] == 3  # the fourth answer went to a question that named the values
    assert report["recomputed"] == 0 and report["plans"] == []
    assert report["corrected_by"] == report["corrects"] == []
    by_answer = {row["answer"]: row for row in report["served"]}
    assert by_answer[mem.answers["served"][2]]["unasked"] is False
    assert by_answer[mem.answers["served"][2]]["notes"] == []
    for answer in (mem.answers["taught"], *mem.answers["served"][:2]):
        assert by_answer[answer]["unasked"] is True
        assert by_answer[answer]["notes"][0]["left_out"] == ["closed"]
    assert report["parameters"] == {"id": mem.subject} and "MATCH" in report["cypher"]


def test_the_report_of_a_query_that_filters_nothing_has_no_notes_and_no_opinions(mem):
    report = report_of(mem, mem.opinion)
    assert report["notes"] == [] and report["unasked"] == 0 and report["opinions"] == []
    assert report["answers"] == 1 and report["agents"] == ["cy-agent"]
    assert report["written_by"] == "agent:cy-agent"


def test_the_nearest_second_opinion_reads_every_value_of_the_field(mem):
    (other,) = report_of(mem)["opinions"]
    assert other["id"] == mem.opinion and other["field"] == "Ticket.status"
    assert other["reads"] == "every value" and other["covers"] == ["closed"]
    assert other["written_by"] == "agent:cy-agent" and other["hops"] >= 2
    assert other["path"][0]["id"] == mem.subject and other["path"][-1]["id"] == mem.opinion


def test_a_query_that_reads_the_left_out_value_is_an_opinion_but_ranks_after_every_value(mem):
    with opened(mem) as (ledger, graph):
        register_template(
            TemplateStore(ledger.conn), graph.handle, graph.schema, "Which tickets are closed?",
            "MATCH (t:Ticket) WHERE t.status IN ['closed'] RETURN t.key AS key",
            proposed_by="tester",
        )  # fmt: skip
        blindspots.record(ledger.conn, graph.conn, graph.name)
        same = register_template(  # reads what the subject reads: not a different reading
            TemplateStore(ledger.conn), graph.handle, graph.schema, "Open or pending tickets?",
            "MATCH (t:Ticket) WHERE t.status IN ['open', 'pending'] RETURN t.key AS key LIMIT 5",
            proposed_by="tester",
        )  # fmt: skip
        blindspots.record(ledger.conn, graph.conn, graph.name)
        found = recall.opinions(ledger.conn, mem.subject)
    assert found[0]["id"] == mem.opinion  # the unfiltered one that covers what was left out
    assert len(found) == 2 and found[1]["reads"] == "closed" and found[1]["covers"] == ["closed"]
    assert same.id not in {o["id"] for o in found}


# ------------------------------------------------------------------ correct


def test_a_dry_run_says_what_would_happen_and_writes_nothing(mem):
    before = (count(mem, CORRECTS), count(mem, EVIDENCE), count(mem, TEMPLATES))
    with opened(mem) as (ledger, graph):
        out = recall.correct(
            ledger, graph, mem.subject[:8], by="lead", new_id=mem.opinion, dry_run=True
        )
        assert out["old"] == mem.subject and out["new"] == mem.opinion and out["dry_run"] is True
        assert out["answers"] == 4 and out["agents"] == ["ada-agent", "bo-agent", "cy-agent"]
        again = recall.correct(
            ledger, graph, mem.subject, by="lead", dry_run=True,
            cypher="MATCH (t:Ticket) RETURN t.status AS status", question="Statuses?",
        )  # fmt: skip
        assert again["dry_run"] is True and again["new"] and again["new"] != mem.opinion
    assert (count(mem, CORRECTS), count(mem, EVIDENCE), count(mem, TEMPLATES)) == before
    assert report_of(mem)["trust"] == "medium" and report_of(mem)["corrected_by"] == []


def test_correcting_with_a_stored_query_approves_it_and_retires_the_old_one(mem):
    with opened(mem) as (ledger, graph):
        out = recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion, note="all")
        assert out["answers"] == 4 and out["dry_run"] is False
        assert out["served"] is True  # the narration says so (QA: it said "will not be served")
    old, new = report_of(mem), report_of(mem, mem.opinion)
    assert old["trust"] == LOW and old["status"] == "proposed"  # no longer served
    (link,) = old["corrected_by"]
    assert link["id"] == mem.opinion and link["by"] == "lead" and link["note"] == "all"
    assert [c["id"] for c in new["corrects"]] == [mem.subject]
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        by_kind = {
            (e.kind, e.by) for e in TemplateStore(conn, read_only=True).get(mem.opinion).evidence
        }
        retired = {e.kind for e in TemplateStore(conn, read_only=True).get(mem.subject).evidence}
    finally:
        conn.close()
    assert ("approval", "lead") in by_kind
    assert "correction" in retired


def test_correcting_again_does_not_stack_a_second_approval_or_link(mem):
    with opened(mem) as (ledger, graph):
        recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion)
        recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion)
    assert count(mem, CORRECTS) == 1


def test_correcting_with_query_text_registers_it_in_the_correctors_name(mem):
    text = "MATCH (t:Ticket) RETURN t.key AS key, t.status AS status ORDER BY key LIMIT 10"
    with opened(mem) as (ledger, graph):
        out = recall.correct(ledger, graph, mem.subject, by="lead", cypher=text, question="Tickets")
        assert out["new"] not in (mem.subject, mem.opinion)
        new = recall.find_template(ledger.conn, out["new"])
        assert new.proposed_by == "lead" and new.approved_by == "lead"
        assert new.template.text == text and new.trust != LOW
    assert report_of(mem)["corrected_by"][0]["id"] == out["new"]


def test_a_correction_must_name_who_makes_it_and_one_replacement_that_is_another_query(mem):
    with opened(mem) as (ledger, graph):
        with pytest.raises(ShuttleError, match="--by"):
            recall.correct(ledger, graph, mem.subject, by="", new_id=mem.opinion)
        with pytest.raises(ShuttleError, match="not both"):
            recall.correct(ledger, graph, mem.subject, by="lead")
        with pytest.raises(ShuttleError, match="not both"):
            recall.correct(
                ledger, graph, mem.subject, by="lead", new_id=mem.opinion, cypher="RETURN 1"
            )
        with pytest.raises(ShuttleError, match="itself"):
            recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.subject)
        with pytest.raises(ShuttleError, match="no stored query"):
            recall.correct(ledger, graph, "zzzz", by="lead", new_id=mem.opinion)
        with pytest.raises(ShuttleError, match="no stored query"):
            recall.correct(ledger, graph, mem.subject, by="lead", new_id="zzzz")
    assert count(mem, CORRECTS) == 0


# ------------------------------------------------------------------ recompute


def test_nothing_is_recomputed_for_a_query_that_was_not_corrected(mem):
    with opened(mem) as (ledger, graph), pytest.raises(ShuttleError, match="not been corrected"):
        recall.recompute(ledger, graph, mem.subject, AskSettings())


def test_recompute_runs_the_correcting_query_for_each_answer_with_no_model_call(mem):
    with opened(mem) as (ledger, graph):
        recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion)
    decided = count(mem, DECISIONS)
    with opened(mem) as (ledger, graph):
        dry = recall.recompute(ledger, graph, mem.subject, AskSettings(), dry_run=True)
        assert dry["dry_run"] is True and len(dry["recomputed"]) == 4 and dry["skipped"] == []
        assert all("new_answer" not in item for item in dry["recomputed"])
    assert count(mem, RECOMPILED) == 0  # a dry run records nothing
    with opened(mem) as (ledger, graph):
        done = recall.recompute(ledger, graph, mem.subject[:8], AskSettings())
        assert (done["old"], done["new"], done["already"]) == (mem.subject, mem.opinion, 0)
        assert len(done["recomputed"]) == 4 and done["skipped"] == []
        for item in done["recomputed"]:
            assert item["new_answer"] and item["new_rows"] == 3 and item["old_rows"] == 2
            assert isinstance(item["new_first"], list) and item["new_first"]  # the top row
            assert item["params"] == {} and item["agents"]
        assert {i["answer"] for i in done["recomputed"]} == {
            mem.answers["taught"], *mem.answers["served"],
        }  # fmt: skip
        again = recall.recompute(ledger, graph, mem.subject, AskSettings())
        assert again["recomputed"] == [] and again["already"] == 4
    assert count(mem, RECOMPILED) == 4
    assert count(mem, DECISIONS) == decided  # no model was asked
    with opened(mem) as (ledger, graph):
        rows = weave.recall(ledger.conn, mem.subject)
        assert all(len(r["recomputed_as"]) == 1 for r in rows)
        threads = weave.threads(ledger.conn)
        assert sum(1 for t in threads if t["recomputed_from"]) == 4
        (mark,) = weave.since_corrected(ledger.conn, mem.answers["taught"])
        assert len(mark["recomputed_as"]) == 1
    assert report_of(mem)["recomputed"] == 4


def test_an_answer_whose_values_cannot_be_carried_over_is_skipped_with_a_reason(tmp_path):
    m = build_memory(tmp_path, opinion=(KEYED, KEYED_QUERY))
    with opened(m) as (ledger, graph):
        recall.correct(ledger, graph, m.subject, by="lead", new_id=m.opinion)
        done = recall.recompute(ledger, graph, m.subject, AskSettings())
    assert done["recomputed"] == [] and len(done["skipped"]) == 4
    assert all("no stored value" in s["why"] and "Ticket.key" in s["why"] for s in done["skipped"])
    assert all(s["answer"] and s["question"] for s in done["skipped"])
    assert count(m, RECOMPILED) == 0


def test_carry_values_takes_each_parameter_from_the_old_one_on_the_same_field(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        base = recall.find_template(conn, mem.subject)
    finally:
        conn.close()

    def spec(name, prop="status", operator="=", **more):
        return ParameterSpec(name, "STRING", "compare", "Ticket", prop, operator, **more)

    import dataclasses

    old = dataclasses.replace(base, parameters=(spec("p1"),))
    new = dataclasses.replace(base, parameters=(spec("s"),))
    assert recall.carry_values(old, new, {"p1": "open"}) == ({"s": "open"}, "")
    assert recall.carry_values(old, new, {}) == (None, "no stored value for $s (Ticket.status)")
    other_field = dataclasses.replace(base, parameters=(spec("p1", "key"),))
    values, why = recall.carry_values(other_field, new, {"p1": "T-1"})
    assert values is None and "Ticket.status" in why
    fixed = dataclasses.replace(base, parameters=(spec("f", fixed=True, example="x"),))
    assert recall.carry_values(old, fixed, {}) == ({"f": "x"}, "")
    assert recall.carry_values(old, dataclasses.replace(base, parameters=()), {}) == ({}, "")
    wider = dataclasses.replace(base, parameters=(spec("s", operator="IN"),))
    values, why = recall.carry_values(old, wider, {"p1": "open"})
    assert values == {"s": "open"} and "Ticket.status" in why  # the operator changed: said so
    twins = dataclasses.replace(base, parameters=(spec("a"), spec("b")))
    values, why = recall.carry_values(twins, new, {"a": 1, "b": 2})  # two twins, none named $s
    assert values is None and "no stored value for $s" in why
    named = dataclasses.replace(base, parameters=(spec("a"), spec("s")))
    assert recall.carry_values(named, new, {"a": "x", "s": "y"}) == ({"s": "y"}, "")


# ------------------------------------------------------------------ annotate


def outcome(answer_id, **more):
    return {"status": "answered", "answer_id": answer_id, "rows": [["T-1"]], **more}


def test_an_answer_gets_blind_spots_only_when_there_is_something_to_say(mem):
    with opened(mem) as (ledger, graph):
        given = outcome(mem.answers["served"][0])
        out = recall.annotate(ledger, graph, given)
        assert set(out) == {*given, "blind_spots"}
        assert {k: v for k, v in out.items() if k != "blind_spots"} == given  # nothing else moved
        (spot,) = out["blind_spots"]
        assert set(spot) == {"field", "note", "reads", "left_out"}
        assert spot["field"] == "Ticket.status" and spot["left_out"] == ["closed"]
        assert spot["reads"] == ["open", "pending"] and "leaves out closed" in spot["note"]
        for answer in (mem.answers["served"][2], mem.answers["second"], mem.answers["refused"]):
            assert recall.annotate(ledger, graph, outcome(answer)) == outcome(answer)
        refused = {"status": "refused", "answer_id": mem.answers["served"][0]}
        assert recall.annotate(ledger, graph, refused) == refused
        assert recall.annotate(ledger, graph, {"status": "answered"}) == {"status": "answered"}
        assert recall.annotate(ledger, graph, outcome("no-such-answer")) == outcome(
            "no-such-answer"
        )


def test_the_first_answer_from_a_stored_query_reads_it_for_blind_spots(tmp_path):
    m = build_memory(tmp_path, noted=False)
    with opened(m) as (ledger, graph):
        assert recall.annotate(ledger, None, outcome(m.answers["served"][0])) == outcome(
            m.answers["served"][0]
        )  # no data graph to read the values from: nothing is said
        out = recall.annotate(ledger, graph, outcome(m.answers["served"][0]))
        assert out["blind_spots"][0]["left_out"] == ["closed"]
        assert recall.annotate(ledger, None, outcome(m.answers["served"][1]))["blind_spots"]
    conn = relate.connect(database=str(m.ledger), read_only=True)
    try:
        read = conn.execute("MATCH (t:Template {id: $id}) RETURN t.filters_at AS at",
                            {"id": m.subject}).data()  # fmt: skip
    finally:
        conn.close()
    assert read[0]["at"]


# ------------------------------------------------------------------ the commands


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")
    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "off")


def test_recall_prints_who_got_the_answers_and_what_the_query_left_out(mem, env, capsys):
    assert main(["recall", mem.subject[:8], "--ledger", str(mem.ledger)]) == 0
    text = capsys.readouterr().out
    assert mem.subject in text and "leaves out closed" in text
    assert "4 answers rested on it" in text
    for name in ("ada-agent", "bo-agent", "cy-agent"):
        assert name in text
    assert "3 of them answered a question that did not name the values" in text
    assert "second opinion" in text and mem.opinion[:8] in text


def test_recall_json_is_the_report(mem, env, capsys):
    assert main(["recall", mem.subject, "--ledger", str(mem.ledger), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"report"} and out["report"]["id"] == mem.subject
    assert out["report"]["answers"] == 4 and out["report"]["agents"][0] == "ada-agent"


def test_recall_says_one_line_when_the_stored_query_is_unknown(mem, env, capsys):
    assert main(["recall", "zzzz", "--ledger", str(mem.ledger)]) == 2
    assert "no stored query" in capsys.readouterr().err


def test_correcting_needs_the_graph_and_a_name(mem, env, capsys):
    ledger = ["--ledger", str(mem.ledger)]
    assert main(["recall", mem.subject, *ledger, "--correct-with", mem.opinion, "--by", "x"]) == 2
    assert "--store" in capsys.readouterr().err
    assert main(["recall", mem.subject, *ledger, "--recompute"]) == 2
    assert "--store" in capsys.readouterr().err
    store = ["--store", str(mem.data)]
    assert main(["recall", mem.subject, *ledger, *store, "--correct-with", mem.opinion]) == 2
    assert "--by" in capsys.readouterr().err
    assert count(mem, CORRECTS) == 0


def test_correct_and_recompute_from_the_command_line(mem, env, capsys):
    args = ["recall", mem.subject[:8], "--ledger", str(mem.ledger), "--store", str(mem.data)]
    assert main([*args, "--correct-with", mem.opinion[:8], "--by", "lead", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "would be corrected by lead" in text and "4 answers rested on it" in text
    assert count(mem, CORRECTS) == 0

    assert main([*args, "--correct-with", mem.opinion[:8], "--by", "lead", "--recompute"]) == 0
    text = capsys.readouterr().out
    assert "corrected by lead" in text
    assert "4 answers recomputed" in text and "no model call" in text
    assert f"corrected by lead: replaced by {mem.opinion[:8]}" in text
    assert "4 of 4 answers recomputed" in text
    assert count(mem, RECOMPILED) == 4

    assert main([*args, "--recompute", "--json"]) == 0  # a second time recomputes nothing
    out = json.loads(capsys.readouterr().out)
    assert out["recompute"]["recomputed"] == [] and out["recompute"]["already"] == 4
    assert out["report"]["recomputed"] == 4 and out["report"]["trust"] == LOW


def test_a_recompute_dry_run_writes_nothing(mem, env, capsys):
    with opened(mem) as (ledger, graph):
        recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion)
    args = ["recall", mem.subject, "--ledger", str(mem.ledger), "--store", str(mem.data)]
    assert main([*args, "--recompute", "--dry-run"]) == 0
    assert "would be recomputed" in capsys.readouterr().out
    assert count(mem, RECOMPILED) == 0


def test_blindspots_reads_the_queries_and_prints_the_notes(tmp_path, env, capsys):
    m = build_memory(tmp_path, noted=False)
    args = ["blindspots", "--store", str(m.data), "--ledger", str(m.ledger)]
    assert main([*args, "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "dry run" in text and "leaves out" not in text  # nothing was read yet
    assert count(m, "MATCH ()-[f:FILTERS]->() RETURN count(f) AS n") == 0

    assert main(args) == 0
    text = capsys.readouterr().out
    assert "1 comparisons with fixed values linked" in text
    assert "reads 2 of 3 values of Ticket.status; leaves out closed" in text
    assert m.subject[:8] in text

    assert main([*args, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["written"] == 0  # read once
    (note,) = out["notes"]
    assert note["template"] == m.subject and note["field"] == "Ticket.status"
    assert note["left_out"] == ["closed"] and note["question"]
    assert main([*args, "--json", "--force"]) == 0
    assert json.loads(capsys.readouterr().out)["written"] == 1


# ------------------------------------------------------------------ the MCP tools


def serve(m, test, provider=None):
    graph = open_graph(m.data, notes=False)
    ledger = Ledger.open(m.ledger)
    server = build_server(
        graph,
        ledger,
        provider or FakeProvider(decisions()),
        AskSettings(),
        teach=teach.TeachSettings(),
    )

    async def run():
        async with Client(server) as client:
            return await test(client)

    try:
        return asyncio.run(run())
    finally:
        ledger.close()
        graph.conn.close()


async def call(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


def test_ask_from_memory_carries_the_blind_spots_of_the_stored_query(tmp_path):
    m = build_memory(tmp_path, noted=False)  # `ask` reads the stored query the first time

    async def test(client):
        return await call(client, "ask", question="Which tickets matter right now?", caller="di")

    out = serve(m, test, FakeProvider(decisions(template=(m.subject, 0.95))))
    assert out["status"] == "answered" and out["rows"]
    (spot,) = out["blind_spots"]
    assert spot["field"] == "Ticket.status" and spot["left_out"] == ["closed"]
    assert spot["reads"] == ["open", "pending"] and set(spot) == {
        "field",
        "note",
        "reads",
        "left_out",
    }
    assert report_of(m)["agents"].count("di") == 1  # and the answer went to the caller named


def test_ask_has_no_blind_spots_when_the_question_names_the_values_or_the_query_reads_all(tmp_path):
    m = build_memory(tmp_path, noted=False)

    async def named(client):
        return await call(client, "ask", question="Which open and pending tickets are there?")

    out = serve(m, named, FakeProvider(decisions(template=(m.subject, 0.95))))
    assert out["status"] == "answered" and "blind_spots" not in out

    async def every(client):
        return await call(client, "ask", question="Every ticket and its status please")

    out = serve(m, every, FakeProvider(decisions(template=(m.opinion, 0.95))))
    assert out["status"] == "answered" and "blind_spots" not in out


def test_the_recall_tool_reports_corrects_and_recomputes(mem):
    async def test(client):
        report = await call(client, "recall", template_id=mem.subject[:10])
        dry = await call(
            client, "recall", template_id=mem.subject, correct_with=mem.opinion, caller="lead",
            recompute=True, dry_run=True,
        )  # fmt: skip
        done = await call(
            client, "recall", template_id=mem.subject, correct_with=mem.opinion, caller="lead",
            recompute=True, note="reads every status",
        )  # fmt: skip
        return report, dry, done

    report, dry, done = serve(mem, test)
    assert report["id"] == mem.subject and report["answers"] == 4
    assert report["notes"][0]["left_out"] == ["closed"]
    assert "corrected" not in report and "recompute" not in report
    assert dry["corrected"]["dry_run"] is True and dry["corrected"]["answers"] == 4
    assert "recompute" not in dry  # a dry run of a correction has nothing to recompute yet
    assert done["corrected"]["by"] == "lead" and len(done["recompute"]["recomputed"]) == 4
    assert done["trust"] in ("medium", "low") and done["corrected_by"][0]["by"] == "lead"
    assert report_of(mem)["trust"] == LOW and count(mem, RECOMPILED) == 4


def test_the_recall_tool_names_an_unknown_stored_query(mem):
    async def test(client):
        return await client.call_tool("recall", {"template_id": "zzzz"})

    assert serve(mem, test).is_error


def test_a_recompute_that_cannot_carry_the_values_lists_why(tmp_path):
    m = build_memory(tmp_path, opinion=(KEYED, KEYED_QUERY))

    async def test(client):
        return await call(
            client, "recall", template_id=m.subject, correct_with=m.opinion, caller="lead",
            recompute=True,
        )  # fmt: skip

    out = serve(m, test)
    assert out["recompute"]["recomputed"] == [] and len(out["recompute"]["skipped"]) == 4


# ------------------------------------------------------------------ the same word, another field

WORD_DATA = [
    """CREATE (a:Customer {name: 'Acme', tier: 'Gold'}),
              (z:Customer {name: 'Zenith', tier: 'Free'}),
              (t1:Ticket {key: 'T-1', priority: 'gold'}), (t2:Ticket {key: 'T-2', priority: 'low'}),
              (t3:Ticket {key: 'T-3', priority: 'low'}),
              (a)-[:RAISED]->(t2), (a)-[:RAISED]->(t3), (z)-[:RAISED]->(t1)"""
]
GOLD = "How many tickets did gold customers raise?"
GOLD_QUERY = (
    "MATCH (c:Customer)-[:RAISED]->(t:Ticket) WHERE t.priority = 'gold' RETURN count(t) AS tickets"
)
FREE = "How many tickets did free customers raise?"
FREE_QUERY = (
    "MATCH (c:Customer)-[:RAISED]->(t:Ticket) WHERE c.tier = 'Free' RETURN count(t) AS tickets"
)


def test_a_word_read_on_one_field_meets_the_query_that_reads_it_on_another(tmp_path):
    """One agent reads "gold" as the ticket's priority, another reads such a word as the
    customer's tier: the memory finds the second reading, and a correction carries the word
    over to the other field for the recompute, with no model call."""
    from tests.conftest import build
    from tests.test_blindspots_store import decisions

    data = build(tmp_path / "shop.rl", WORD_DATA)
    graph = open_graph(data, notes=False)
    ledger = Ledger.open(tmp_path / "shop-memory.rl")
    try:
        provider = FakeProvider(decisions())
        teach.prepare(graph, ledger, provider)
        ran = teach.run(GOLD_QUERY, {}, GOLD, graph, ledger, caller="ada-agent")
        first = teach.remember(ran.answer_id, graph, ledger, provider)
        ran2 = teach.run(FREE_QUERY, {}, FREE, graph, ledger, caller="bo-agent")
        second = teach.remember(ran2.answer_id, graph, ledger, provider)
        assert first.stored and second.stored
        blindspots.record(ledger.conn, graph.conn, graph.name)

        found = recall.report(ledger.conn, first.template_id)
        (other,) = found["opinions"]
        assert other["kind"] == "field" and other["id"] == second.template_id
        assert other["other_field"] == "Customer.tier" and other["field"] == "Ticket.priority"
        assert "Customer.tier" in other["says"] and other["hops"] == 2
        assert found["affected"] == found["answers"] == 1
        assert any(n.get("kind") == "field" for n in found["notes"])
        # the other way round there is nothing to say: "Free" is not a ticket priority
        assert recall.report(ledger.conn, second.template_id)["opinions"] == []
        noted = recall.annotate(ledger, graph, {"status": "answered", "answer_id": ran.answer_id})
        assert "Customer.tier" in noted["blind_spots"][0]["note"]

        recall.correct(ledger, graph, first.template_id, by="dee", new_id=second.template_id)
        done = recall.recompute(ledger, graph, first.template_id)
        (item,) = done["recomputed"]
        assert done["skipped"] == [] and list(item["params"].values()) == ["Gold"]
        assert "Customer.tier" in item["note"] and item["new_rows"] == 1
    finally:
        ledger.close()
        graph.conn.close()


SIDE_DATA = [
    """CREATE (a:Customer {name: 'Acme', tier: 'Gold'}),
              (z:Customer {name: 'Zenith', tier: 'Free'}),
              (t1:Ticket {key: 'T-1', priority: 'gold', kind: 'bug'}),
              (t2:Ticket {key: 'T-2', priority: 'low', kind: 'bug'}),
              (t3:Ticket {key: 'T-3', priority: 'low', kind: 'ask'}),
              (a)-[:RAISED]->(t2), (a)-[:RAISED]->(t3), (z)-[:RAISED]->(t1)"""
]
GOLD_BUGS = "Which gold customers raised a bug?"
GOLD_BUGS_QUERY = (
    "MATCH (c:Customer)-[:RAISED]->(t:Ticket) WHERE t.priority = 'gold' AND t.kind = 'bug' "
    "RETURN c.name AS customer, count(t) AS tickets"
)
FREE_BUGS = "Which free customers raised a bug?"
FREE_BUGS_QUERY = (
    "MATCH (c:Customer)-[:RAISED]->(t:Ticket) WHERE c.tier = 'Free' AND t.kind = 'bug' "
    "RETURN c.name AS customer, count(t) AS tickets"
)


def test_the_second_reading_is_told_with_the_values_it_is_run_with(tmp_path):
    """The second opinion on a word takes its values from each question: it is reached through
    a field beside the contested one (not the first shared field by name), it says what it
    would be run with here, and after the correction the report says what it was run with."""
    from tests.conftest import build
    from tests.test_blindspots_store import decisions

    data = build(tmp_path / "shop.rl", SIDE_DATA)
    graph = open_graph(data, notes=False)
    ledger = Ledger.open(tmp_path / "shop-memory.rl")
    try:
        provider = FakeProvider(decisions())
        teach.prepare(graph, ledger, provider)
        ran = teach.run(GOLD_BUGS_QUERY, {}, GOLD_BUGS, graph, ledger, caller="ada-agent")
        first = teach.remember(ran.answer_id, graph, ledger, provider)
        ran2 = teach.run(FREE_BUGS_QUERY, {}, FREE_BUGS, graph, ledger, caller="bo-agent")
        second = teach.remember(ran2.answer_id, graph, ledger, provider)
        assert first.stored and second.stored
        blindspots.record(ledger.conn, graph.conn, graph.name)

        (other,) = recall.report(ledger.conn, first.template_id)["opinions"]
        # both read Customer.name and Ticket.kind; the path goes through the contested
        # field's neighbour on the same record
        assert [n["name"] for n in other["path"][1:-1]] == ["Ticket.kind"]
        assert other["written_for"] == [
            {"field": "Customer.tier", "value": "Free"},
            {"field": "Ticket.kind", "value": "bug"},
        ]
        assert other["carries"] and other["fills"] == [
            {"field": "Customer.tier", "value": "Gold"},
            {"field": "Ticket.kind", "value": "bug"},
        ]

        recall.correct(ledger, graph, first.template_id, by="dee", new_id=second.template_id)
        done = recall.recompute(ledger, graph, first.template_id)
        (item,) = done["recomputed"]
        assert item["filled"] == other["fills"]
        (link,) = recall.report(ledger.conn, first.template_id)["corrected_by"]
        assert link["id"] == second.template_id and link["written_by"] == "agent:bo-agent"
        assert link["filled"] == [other["fills"]]  # read back from the recorded run
        assert link["written_for"] == other["written_for"]
        said = recall.filled_text(link["filled"][0])
        assert said == 'Customer.tier = "Gold", Ticket.kind = "bug"'
    finally:
        ledger.close()
        graph.conn.close()
