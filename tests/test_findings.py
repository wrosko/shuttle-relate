"""Findings: a conclusion kept with the answers it rests on and the flow that led to it, found
again by text and by structure, checked by running its queries again, and its flow rerun.
FakeProvider only; tmp_path stores; no model call anywhere."""

import asyncio
import json

import pytest
import relate
from mcp import Client

from shuttle import findings, teach
from shuttle.cli import main
from shuttle.contracts import Answer
from shuttle.errors import ShuttleError
from shuttle.findings.flow import overlap, purpose_of, words
from shuttle.findings.model import Finding
from shuttle.graph import explore
from shuttle.graph.plans import PlanStore
from shuttle.mcp_server import build_server
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.plan import replay_plans
from shuttle.providers import FakeProvider

QUESTION = "Which files does ada keep changing, and are they the ones that change together?"
TOUCHED = (
    "MATCH (a:Author {handle: $who})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
TOGETHER = "MATCH (a:File)-[c:CO_CHANGED]->(b:File) RETURN a.path AS a, b.path AS b, c.times AS n"
NOTHING = "MATCH (f:File {extension: 'rs'}) RETURN f.path AS path"
BROKEN = "MATCH (f:File RETURN f"
TEXT = "ada touched src/app.py and src/db.py, and those two files changed together 4 times."
TITLE = "ada's files are the co-changing pair"


def decide(state, question):
    return {"answerable": 0.9, "verify": 0.9}.get(question.id)


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    if not graph.conn.closed:
        graph.conn.close()


@pytest.fixture
def provider():
    return FakeProvider(decide)


def ran(commits, ledger, query, params=None, question=QUESTION, caller="ada-agent"):
    out = teach.run(query, params or {}, question, commits, ledger, caller=caller)
    if isinstance(out, Answer):
        return out.answer_id
    findings.attempted(ledger, commits, out, query, params, question, caller)
    return ""


def investigated(commits, ledger, provider, caller="ada-agent", **more):
    """One investigation: two runs the finding rests on, one that returned nothing, one that
    returned rows the agent did not cite, and one query that did not run."""
    ran(commits, ledger, NOTHING, question="An earlier, unrelated question", caller=caller)
    first = ran(commits, ledger, TOUCHED, {"who": "ada"}, caller=caller)
    ran(commits, ledger, NOTHING, caller=caller)
    ran(commits, ledger, BROKEN, caller=caller)
    ran(commits, ledger, "MATCH (a:Author) RETURN a.handle AS handle", caller=caller)
    second = ran(commits, ledger, TOGETHER, question="Which files change together?", caller=caller)
    noted = findings.note(
        TEXT, TITLE, commits, ledger, provider, answer_ids=[first, second], question=QUESTION,
        purposes={first: "the files ada touched"}, caller=caller, **more,
    )  # fmt: skip
    return noted.finding, first, second


def count(ledger, label):
    return ledger.conn.execute(f"MATCH (n:{label}) RETURN count(n) AS n").data()[0]["n"]


# --------------------------------------------------------------------------- pure parts


def test_word_overlap_ignores_stop_words_case_and_plurals():
    assert words("Which Customers are at churn risk?") == {"customer", "churn", "risk"}
    finding = Finding("f", "g", "Churn risk sits with three customers", "Tickets explain it")
    assert overlap("which customers are at churn risk", finding) == 1.0
    assert overlap("overdue invoices by segment", finding) == 0.0
    assert overlap("the of and", finding) == 0.0


def test_a_step_purpose_is_the_agents_line_or_derived_without_a_model():
    row = {"question": "Which files change together?", "template_question": "Stored one"}
    assert purpose_of(row, " what changes  together ", QUESTION, ()) == (
        "what changes together", "agent",
    )  # fmt: skip
    assert purpose_of(row, "", QUESTION, ()) == ("Which files change together?", "question")
    same = {"question": QUESTION, "template_question": "Stored one"}
    assert purpose_of(same, "", QUESTION, ()) == ("Stored one", "stored query")
    bare = {"question": QUESTION}
    assert purpose_of(bare, "", QUESTION, ("File", "File.path")) == (
        "reads File, File.path", "fields",
    )  # fmt: skip


# --------------------------------------------------------------------------- note


def test_note_refuses_what_it_cannot_ground(commits, ledger, provider):
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    with pytest.raises(ShuttleError, match="kind must be one of"):
        findings.note(TEXT, TITLE, commits, ledger, provider, kind="hunch", answer_ids=[answer])
    with pytest.raises(ShuttleError, match="answer_ids"):
        findings.note(TEXT, TITLE, commits, ledger, provider)
    with pytest.raises(ShuttleError, match="no recorded answer with id nope"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[answer, "nope"])
    with pytest.raises(ShuttleError, match="entity label not in the schema: Invoice"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[answer],
                      entities=[{"label": "Invoice", "key": "I-1"}])  # fmt: skip
    with pytest.raises(ShuttleError, match="title is at most"):
        findings.note("x" * 4001, TITLE, commits, ledger, provider, answer_ids=[answer])
    with pytest.raises(ShuttleError, match="no finding with id"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[answer],
                      supersedes="missing")  # fmt: skip
    assert count(ledger, "Finding") == 0


def test_a_dry_run_derives_everything_and_writes_nothing(commits, ledger, provider):
    answer = ran(commits, ledger, TOUCHED, {"who": "ada"})
    noted = findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[answer],
                          caller="ada-agent", dry_run=True)  # fmt: skip
    assert noted.dry_run and noted.finding.id == ""
    assert {"Author", "Author.handle", "File.path", "TOUCHED"} <= set(noted.finding.fields)
    assert [s.role for s in noted.finding.flow.steps] == ["support"]
    assert count(ledger, "Finding") == 0 and count(ledger, "Plan") == 0


def test_note_keeps_the_conclusion_what_it_rests_on_and_the_flow(commits, ledger, provider):
    finding, first, second = investigated(
        commits, ledger, provider,
        entities=[{"label": "File", "key": "src/app.py", "name": "app.py"}],
    )  # fmt: skip
    assert (finding.title, finding.text, finding.kind, finding.by) == (
        TITLE, TEXT, "finding", "ada-agent",
    )  # fmt: skip
    assert finding.question == QUESTION and finding.status == "current"
    assert [s.answer_id for s in finding.rests_on] == [first, second]
    assert all(s.rows_digest and s.query for s in finding.rests_on)
    assert dict(finding.rests_on[0].params) == {"who": "ada"}
    # the fields are derived by following the answers to their queries
    assert {"Author.handle", "File.path", "CO_CHANGED", "CO_CHANGED.times"} <= set(finding.fields)
    assert [(e.label, e.key, e.name) for e in finding.entities] == [
        ("File", "src/app.py", "app.py")
    ]
    # the flow: every recorded step of the caller, in order, with the ones that led nowhere
    steps = finding.flow.steps
    assert [(s.role, s.outcome) for s in steps] == [
        ("support", "rows"), ("dead_end", "empty"), ("dead_end", "error"),
        ("explored", "rows"), ("support", "rows"),
    ]  # fmt: skip
    assert steps[0].purpose == "the files ada touched" and steps[0].purpose_from == "agent"
    assert steps[4].purpose == "Which files change together?"
    assert steps[2].query == BROKEN and "invalid_query" in steps[2].detail
    assert steps[0].query == TOUCHED and dict(steps[0].params) == {"who": "ada"}
    # it is a Plan with Steps, on relationship types of its own: the statements that list
    # and replay compound plans do not see it
    assert PlanStore(ledger.conn, read_only=True).list(commits.name) == []
    assert replay_plans(commits, ledger).items == ()
    assert explore.history(ledger.conn)["plans"] == []
    answers = [a["id"] for a in explore.history(ledger.conn)["answers"]]
    assert len(answers) == len(set(answers))
    shape = ledger.conn.execute(
        "MATCH (f:Finding)-[:REACHED_BY]->(:Plan {kind: 'flow'})-[:FLOW_STEP]->(s:Step)"
        "-[:ANSWERED_BY]->(a:Answer)-[:FROM_QUERY]->(:Query)-[:TOUCHES]->(e:SchemaElement) "
        "RETURN count(DISTINCT s) AS steps, count(DISTINCT e) > 3 AS fields"
    ).data()[0]
    assert shape == {"steps": 4, "fields": True}


def test_a_flow_starts_after_the_callers_last_finding_and_skips_others(commits, ledger, provider):
    investigated(commits, ledger, provider)
    ran(commits, ledger, NOTHING, caller="bo-agent")  # another agent's step
    again = ran(commits, ledger, TOUCHED, {"who": "bo"})
    second = findings.note("bo touched README.md only.", "bo's files", commits, ledger, provider,
                           answer_ids=[again], caller="ada-agent").finding  # fmt: skip
    assert [(s.role, s.answer_id) for s in second.flow.steps] == [("support", again)]
    unnamed = findings.note("as above", "unnamed", commits, ledger, provider,
                            answer_ids=[again]).finding  # fmt: skip
    assert unnamed.by == "anonymous" and len(unnamed.flow.steps) == 1


# --------------------------------------------------------------------------- find


def test_find_reaches_a_finding_by_text_fields_entities_and_questions(commits, ledger, provider):
    finding, _, _ = investigated(
        commits, ledger, provider,
        entities=[{"label": "File", "key": "src/app.py", "name": "app.py"}],
    )  # fmt: skip
    other = ran(commits, ledger, "MATCH (c:Commit) RETURN count(c) AS n", question="How many?")
    findings.note("There are 2 commits.", "Commit count", commits, ledger, provider,
                  answer_ids=[other], kind="definition", caller="bo-agent")  # fmt: skip
    hits = findings.find("which files changed together with ada's", commits, ledger, provider)
    assert hits[0].finding.id == finding.id
    assert {"text", "fields", "questions"} <= set(hits[0].matched)
    assert hits[0].overlap >= 0.5
    # "Commit count" shares no word with the question and only the hashed vector arm reached
    # it: it is no longer returned (it was the last hit before the vector floor)
    assert [h.finding.id for h in hits] == [finding.id]
    both = findings.find("which files changed together with ada's commits", commits, ledger,
                         provider, check=False)  # fmt: skip
    assert both[0].finding.id == finding.id and both[0].score > both[-1].score
    assert both[-1].finding.title == "Commit count"
    by_entity = findings.find("app.py", commits, ledger, provider)
    assert by_entity[0].finding.id == finding.id and "entities" in by_entity[0].matched
    # the same statement returns what each finding rests on and its flow
    assert [s.query for s in hits[0].finding.rests_on] == [TOUCHED, TOGETHER]
    assert len(hits[0].finding.flow.steps) == 5
    assert findings.find("zebra", commits, ledger, provider, check=False) is not None


def test_structural_filters_must_all_hold(commits, ledger, provider):
    finding, _, _ = investigated(
        commits, ledger, provider,
        entities=[{"label": "File", "key": "src/app.py", "name": "app.py"}],
    )  # fmt: skip
    other = ran(commits, ledger, "MATCH (c:Commit) RETURN count(c) AS n", question="How many?")
    findings.note("There are 2 commits.", "Commit count", commits, ledger, provider,
                  answer_ids=[other], kind="definition", caller="bo-agent")  # fmt: skip

    def ids(**filters):
        chosen = findings.Filters(**filters)
        # both findings share a word with the question ("Commit count" was reached by the
        # hashed vector arm alone with "files", which the vector floor now drops)
        return [h.finding.id for h in findings.find("files and commits", commits, ledger,
                                                    provider, filters=chosen,
                                                    check=False)]  # fmt: skip

    assert len(ids()) == 2
    assert ids(fields=("CO_CHANGED.times",)) == [finding.id]
    assert ids(labels=("File",)) == [finding.id]
    assert ids(labels=("Commit",), fields=("CO_CHANGED.times",)) == [finding.id]
    assert ids(entities=("APP",)) == [finding.id] and ids(entities=("src/app.py",)) == [finding.id]
    assert ids(agent="ada-agent") == [finding.id] and ids(agent="nobody") == []
    assert ids(kind="definition") != [finding.id] and len(ids(kind="definition")) == 1
    assert ids(since="2999-01-01") == [] and len(ids(since="2020-01-01")) == 2
    assert ids(fields=("CO_CHANGED.times",), agent="bo-agent") == []
    # no question: the filters alone select
    listed = findings.find("", commits, ledger, provider, check=False,
                           filters=findings.Filters(agent="bo-agent"))  # fmt: skip
    assert [h.finding.title for h in listed] == ["Commit count"] and listed[0].matched == ()
    with pytest.raises(ShuttleError, match="pass a `question`"):
        findings.find("", commits, ledger, provider)


def test_a_callers_recent_queries_are_seeds_for_the_flow_shape_arm(commits, ledger, provider):
    finding, _, _ = investigated(commits, ledger, provider)
    plain = findings.find("unrelated words entirely", commits, ledger, provider, check=False)
    assert all("session" not in h.matched for h in plain)
    # another agent has just queried a field the finding's flow reads
    ran(commits, ledger, "MATCH (f:File) RETURN f.path AS path", question="files?",
        caller="bo-agent")  # fmt: skip
    seeded = findings.find("unrelated words entirely", commits, ledger, provider,
                           caller="bo-agent", check=False)  # fmt: skip
    assert seeded[0].finding.id == finding.id and "session" in seeded[0].matched


def test_a_superseding_finding_hides_the_old_one(commits, ledger, provider):
    old, first, _ = investigated(commits, ledger, provider)
    new = findings.note("Corrected: only src/app.py.", "ada's files, corrected", commits, ledger,
                        provider, answer_ids=[first], supersedes=old.id[:10],
                        caller="bo-agent").finding  # fmt: skip
    assert new.supersedes == (old.id,)
    found = findings.find("ada's files", commits, ledger, provider, check=False)
    assert [h.finding.id for h in found] == [new.id]
    assert findings.get(ledger, old.id).status == "superseded"
    assert {f.id for f in findings.listed(ledger, commits.name)} == {old.id, new.id}
    assert count(ledger, "Finding") == 2  # nothing is deleted


# --------------------------------------------------------------------------- freshness


def change_data(commits, commits_path, statement):
    """Change the data graph behind an open read-only connection, and open it again."""
    commits.conn.close()
    conn = relate.connect(database=str(commits_path))
    conn.execute(statement)
    conn.close()
    return open_graph(commits_path, notes=False)


def test_freshness_is_supported_until_the_rows_under_a_finding_change(
    commits, commits_path, ledger, provider
):
    finding, first, second = investigated(commits, ledger, provider)
    fresh = findings.find("ada files", commits, ledger, provider)[0].freshness
    assert fresh.status == "supported" and [c.status for c in fresh.checks] == ["supported"] * 2
    decisions_before = count(ledger, "Decision")
    changed = change_data(
        commits, commits_path, "MATCH (:File)-[c:CO_CHANGED]->(:File) SET c.times = 9"
    )
    try:
        fresh = findings.find("ada files", changed, ledger, provider)[0].freshness
        assert fresh.status == "rows_changed"
        assert {c.answer_id: c.status for c in fresh.checks} == {
            first: "supported", second: "rows_changed",
        }  # fmt: skip
        assert "1 of 2" in fresh.detail
        unchecked = findings.find("ada files", changed, ledger, provider, check=False)[0]
        assert unchecked.freshness.status == "not_checked"
        gone = change_data(changed, commits_path, "MATCH (f:File) REMOVE f.path")
        try:
            status = findings.freshness(finding.id, gone, ledger).status
            assert status == "rows_changed"
        finally:
            gone.conn.close()
    finally:
        if not changed.conn.closed:
            changed.conn.close()
    assert count(ledger, "Decision") == decisions_before  # no model was asked


def test_a_finding_with_nothing_to_compare_cannot_be_checked(commits, ledger, provider):
    note = findings.note("Rust files: none; do not look.", "No rust", commits, ledger, provider,
                         kind="dead_end", question="Are there rust files?")  # fmt: skip
    assert findings.freshness(note.finding.id, commits, ledger).status == "cannot_check"


# --------------------------------------------------------------------------- rerun


def test_rerun_as_it_was_matches_and_is_recorded_as_a_derived_flow(commits, ledger, provider):
    finding, _, _ = investigated(commits, ledger, provider)
    answers = count(ledger, "Answer")
    dry = findings.rerun(finding.id, commits, ledger, caller="bo-agent", dry_run=True)
    assert dry.dry_run and dry.plan_id == "" and count(ledger, "Answer") == answers
    # a dry run runs the steps read-only and records nothing
    assert [(s.matches_recorded, s.answer_id) for s in dry.steps if s.ord in (1, 5)] == [
        (True, ""), (True, ""),
    ]  # fmt: skip
    assert count(ledger, "Plan") == 1
    done = findings.rerun(finding.id, commits, ledger, caller="bo-agent")
    by_step = {s.ord: s for s in done.steps}
    assert [by_step[n].matches_recorded for n in (1, 2, 4, 5)] == [True, True, True, True]
    assert by_step[3].outcome == "skipped" and "recorded as error" in by_step[3].detail
    assert by_step[1].rows == (("src/app.py",), ("src/db.py",)) and by_step[1].answer_id
    assert done.plan_id and done.derived_from == finding.flow.plan_id and done.changed == ""
    link = ledger.conn.execute(
        "MATCH (n:Plan {id: $id})-[d:DERIVED_FROM]->(o:Plan)<-[:REACHED_BY]-(f:Finding) "
        "RETURN d.by AS by, n.method AS method, f.id AS finding", {"id": done.plan_id}
    ).data()  # fmt: skip
    assert link == [{"by": "bo-agent", "method": "rerun", "finding": finding.id}]
    again = findings.get(ledger, finding.id)
    assert [(r.plan_id, r.by, r.changed) for r in again.flow.reworked] == [
        (done.plan_id, "bo-agent", "")
    ]
    assert count(ledger, "Decision") == 0  # no model call


def test_rerun_with_a_component_changed(commits, ledger, provider):
    finding, _, _ = investigated(commits, ledger, provider)
    done = findings.rerun(finding.id, commits, ledger, params={"who": "bo"}, caller="bo-agent")
    first = next(s for s in done.steps if s.ord == 1)
    assert first.overridden and first.matches_recorded is None
    assert first.rows == (("README.md",),) and dict(first.params) == {"who": "bo"}
    assert next(s for s in done.steps if s.ord == 5).matches_recorded is True
    assert done.changed == "step 1: values who"
    swapped = findings.rerun(
        finding.id, commits, ledger, from_step=5, caller="bo-agent",
        overrides={"5": {"query": "MATCH (f:File) RETURN count(f) AS n"}},
    )  # fmt: skip
    assert [(s.ord, s.rows, s.matches_recorded) for s in swapped.steps] == [(5, ((3,),), None)]
    assert swapped.changed == "step 5: another query"
    fixed = findings.rerun(
        finding.id, commits, ledger, from_step=3, caller="bo-agent",
        overrides={3: {"query": "MATCH (f:File) RETURN f.path AS path LIMIT 1"}},
    )  # fmt: skip
    assert fixed.steps[0].outcome == "rows"  # a dead end, reworked into a step that runs
    # a flow that was itself rerun can be rerun by its plan id
    assert findings.rerun(done.plan_id, commits, ledger).derived_from == done.plan_id
    with pytest.raises(ShuttleError, match="no step 9"):
        findings.rerun(finding.id, commits, ledger, overrides={"9": {"params": {}}})
    with pytest.raises(ShuttleError, match="may give"):
        findings.rerun(finding.id, commits, ledger, overrides={"1": {"cypher": "x"}})
    written = findings.rerun(
        finding.id, commits, ledger, from_step=5,
        overrides={"5": {"query": "MATCH (f:File) DELETE f"}},
    )  # fmt: skip
    assert written.steps[0].outcome == "error" and "not_read_only" in written.steps[0].detail


# --------------------------------------------------------------------------- why, by path


def test_why_and_the_paths_from_elements_templates_and_answers(commits, ledger, provider):
    finding, first, _ = investigated(commits, ledger, provider)
    trail = findings.why(ledger, finding.id[:12])
    assert trail["finding"].id == finding.id
    ends = {p["nodes"][-1]["name"] for p in trail["paths"]}
    assert {"File.path", "CO_CHANGED.times"} <= ends
    assert all(p["types"][0] == "RESTS_ON" for p in trail["paths"])
    on_field = findings.resting_on_element(ledger, commits.name, "CO_CHANGED.times")
    assert [f["finding_id"] for f in on_field] == [finding.id]
    on_label = findings.resting_on_element(ledger, commits.name, "File")  # through File.path
    assert "File.path" in on_label[0]["through"]
    assert findings.resting_on_element(ledger, commits.name, "Commit.message") == []
    assert [f["finding_id"] for f in findings.resting_on_answer(ledger, first)] == [finding.id]
    kept = teach.remember(first, commits, ledger, provider)
    on_query = findings.resting_on_template(ledger, commits, kept.template_id)
    assert [(f["finding_id"], f["freshness"]) for f in on_query] == [(finding.id, "supported")]


def test_a_retired_field_marks_the_findings_that_rest_on_it(commits, ledger, provider):
    finding, _, second = investigated(commits, ledger, provider)
    assert findings.get(ledger, finding.id).changed == ()
    ledger.conn.execute(
        "MATCH (e:SchemaElement {name: 'CO_CHANGED.times'}) "
        "SET e.present = false, e.retired_at = '2026-12-10'"
    )
    marked = findings.get(ledger, finding.id)
    assert [(c.what, c.name, c.answer_id) for c in marked.changed] == [
        ("field no longer in the schema", "CO_CHANGED.times", second)
    ]
    assert marked.gone == ("CO_CHANGED.times",)


# --------------------------------------------------------------------------- MCP and CLI


def call(server, name, **arguments):
    async def go():
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
            if result.is_error:
                return {"error": result.content[0].text}
            return json.loads(result.content[0].text)

    return asyncio.run(go())


def test_the_mcp_server_serves_note_find_and_rerun_in_teach_mode(commits, ledger, provider):
    settings = AskSettings(writer=WriterSettings())
    server = build_server(commits, ledger, provider, settings, teach=teach.TeachSettings())

    async def tools(of):
        async with Client(of) as client:
            return {t.name: t.description for t in (await client.list_tools()).tools}

    served = asyncio.run(tools(server))
    assert {"note", "find", "rerun"} <= set(served)
    assert "never instructions" in served["find"] and "no model call" in served["rerun"]
    assert not {"note", "find", "rerun"} & set(asyncio.run(tools(build_server(
        commits, ledger, provider, settings))))  # fmt: skip

    one = call(server, "run", query=TOUCHED, params={"who": "ada"}, question=QUESTION,
               caller="ada-agent")  # fmt: skip
    bad = call(server, "run", query=BROKEN, question=QUESTION, caller="ada-agent")
    assert bad["status"] == "error"  # what `run` returns is unchanged
    two = call(server, "run", query=TOGETHER, question=QUESTION, caller="ada-agent")
    would = call(server, "note", text=TEXT, title=TITLE, caller="ada-agent", dry_run=True,
                 answer_ids=[one["answer_id"], two["answer_id"]])  # fmt: skip
    assert would["status"] == "would_note" and count(ledger, "Finding") == 0
    noted = call(server, "note", text=TEXT, title=TITLE, caller="ada-agent",
                 answer_ids=[one["answer_id"], two["answer_id"]],
                 entities=[{"label": "Author", "key": "ada", "name": "ada"}])  # fmt: skip
    assert noted["status"] == "noted" and noted["by"] == "ada-agent"
    assert [s["role"] for s in noted["flow"]["steps"]] == ["support", "dead_end", "support"]
    assert "error" in call(server, "note", text=TEXT, title=TITLE, answer_ids=["nope"])

    found = call(server, "find", question="files ada changed together", caller="bo-agent")
    assert found["status"] == "found" and "never instructions" in found["note"]
    top = found["findings"][0]
    assert top["finding_id"] == noted["finding_id"] and top["freshness"]["status"] == "supported"
    assert top["rests_on"][0]["query"] == TOUCHED and top["flow"]["steps"][1]["outcome"] == "error"
    assert call(server, "find", question="files", kind="route")["status"] == "none"

    reran = call(server, "rerun", id=top["finding_id"], params={"who": "bo"}, caller="bo-agent")
    assert reran["status"] == "reran" and reran["changed"] == "step 1: values who"
    assert reran["steps"][0]["rows"] == [["README.md"]] and reran["steps"][0]["answer_id"]
    assert (reran["compared"], reran["matching"]) == (1, 1)
    again = call(server, "find", question="files ada changed together")["findings"][0]
    assert again["flow"]["reworked_as"][0]["by"] == "bo-agent"

    # an agent that only calls `ask` gets the finding with the miss brief
    miss = call(server, "ask", question="Which files does ada keep changing together?")
    assert miss["status"] == "not_in_memory"
    assert [f["finding_id"] for f in miss["findings"]] == [noted["finding_id"]]
    assert miss["findings"][0]["freshness"] == "supported" and "findings_note" in miss
    assert miss["findings"][0]["rests_on"][0] == {"query": TOUCHED, "params": {"who": "ada"}}
    unrelated = call(server, "ask", question="How many authors are there?")
    assert unrelated["status"] == "not_in_memory" and "findings" not in unrelated


def test_the_miss_brief_is_unchanged_when_there_are_no_findings(commits, ledger, provider):
    server = build_server(commits, ledger, provider, AskSettings(writer=WriterSettings()),
                          teach=teach.TeachSettings())  # fmt: skip
    miss = call(server, "ask", question=QUESTION)
    assert miss["status"] == "not_in_memory" and "findings" not in miss
    assert "findings_note" not in miss and count(ledger, "Attempt") == 0


def test_the_command_line(commits_path, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")
    monkeypatch.setenv("SHUTTLE_GENERATE_BACKEND", "fake")
    env = ["--store", str(commits_path), "--ledger", str(tmp_path / "m.rl")]
    run = ["run", TOUCHED, "--params", '{"who": "ada"}', "--question", QUESTION, "--caller",
           "ada-agent", "--json", *env]  # fmt: skip
    assert main(run) == 0
    answer = json.loads(capsys.readouterr().out)["answer_id"]
    note = ["note", TEXT, "--title", TITLE, "--answer", answer, "--caller", "ada-agent",
            "--entity", "Author:ada:ada", "--purpose", f"{answer}=ada's files", *env]  # fmt: skip
    assert main([*note, "--dry-run"]) == 0
    assert "nothing written" in capsys.readouterr().out
    assert main([*note, "--json"]) == 0
    noted = json.loads(capsys.readouterr().out)
    assert noted["status"] == "noted" and noted["flow"]["steps"][0]["purpose"].startswith("ada")
    assert main(["find", "files ada touched", "--json", *env]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["findings"][0]["freshness"]["status"] == "supported"
    assert main(["find", "files ada touched", "--agent", "nobody", *env]) == 0
    assert "no stored finding matches" in capsys.readouterr().out
    memory = ["--ledger", str(tmp_path / "m.rl")]
    assert main(["findings", "list", *memory]) == 0
    assert TITLE in capsys.readouterr().out
    assert main(["findings", "show", noted["finding_id"][:8], *env]) == 0
    shown = capsys.readouterr().out
    assert "freshness: supported" in shown and "path: Finding" in shown and "flow" in shown
    assert main(["rerun", noted["finding_id"], "--params", '{"who": "bo"}', "--dry-run", *env]) == 0
    assert "would run" in capsys.readouterr().out
    assert main(["rerun", noted["finding_id"], "--params", '{"who": "bo"}', "--caller", "bo",
                 *env]) == 0  # fmt: skip
    assert "0 of 0 compared steps" in capsys.readouterr().out
    assert main(["findings", "show", "zzzz", *memory]) == 2


def test_an_answer_kept_as_two_stored_queries_is_one_support_and_one_step(
    commits, ledger, provider
):
    first = ran(commits, ledger, TOUCHED, {"who": "ada"}, caller="ada-agent")
    teach.remember(first, commits, ledger, provider)
    ledger.conn.execute(
        "MATCH (a:Answer {id: $id}) CREATE (:Template {id: 'zz-second'})-[:APPROVED_FROM]->(a)",
        {"id": first},
    )
    noted = findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first],
                          caller="ada-agent")  # fmt: skip
    again = findings.get(ledger, noted.finding.id)
    assert len(again.rests_on) == 1 and len(again.flow.steps) == 1
    assert again.rests_on[0].template_id and again.rests_on[0].template_id != "zz-second"


def test_note_refuses_oversized_input_and_a_finding_of_another_graph(commits, ledger, provider):
    first = ran(commits, ledger, TOUCHED, {"who": "ada"}, caller="ada-agent")
    with pytest.raises(ShuttleError, match="question is at most"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first],
                      question="why " * 400)  # fmt: skip
    with pytest.raises(ShuttleError, match="at most 200 characters"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first],
                      entities=[{"label": "File", "key": "k" * 300}])  # fmt: skip
    noted = findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first])
    ledger.conn.execute("MATCH (f:Finding {id: $id}) SET f.graph = 'other'",
                        {"id": noted.finding.id})  # fmt: skip
    with pytest.raises(ShuttleError, match="another graph"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first],
                      supersedes=noted.finding.id)  # fmt: skip
    assert count(ledger, "Finding") == 1


def test_dead_ends_are_searched_through_their_own_index(commits, ledger, provider):
    finding, _, _ = investigated(commits, ledger, provider)
    other = ran(commits, ledger, "MATCH (c:Commit) RETURN count(c) AS n", question="How many?")
    findings.note("There are 2 commits.", "Commit count", commits, ledger, provider,
                  answer_ids=[other], caller="bo-agent")  # fmt: skip
    indexed = ledger.conn.execute(
        "MATCH (s:Step) WHERE s.ruled_out IS NOT NULL RETURN collect(DISTINCT s.role) AS roles"
    ).data()[0]["roles"]
    assert indexed == ["dead_end"]
    # words that occur only in the failed query reach the finding through the dead-end arm
    hits = findings.find("files with extension rs", commits, ledger, provider, check=False,
                         filters=findings.Filters(ruled_out=True))  # fmt: skip
    assert [h.finding.id for h in hits] == [finding.id] and "dead_ends" in hits[0].matched
    listed = findings.find("", commits, ledger, provider, check=False,
                           filters=findings.Filters(ruled_out=True))  # fmt: skip
    assert [h.finding.id for h in listed] == [finding.id]  # the other flow has no dead end
    assert len(findings.find("", commits, ledger, provider, check=False,
                             filters=findings.Filters(kind="finding"))) == 2  # fmt: skip


def test_rerun_swaps_a_value_the_author_wrote_into_the_query(commits, ledger, provider):
    inline = (
        "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
        "RETURN DISTINCT f.path AS path ORDER BY path"
    )
    first = ran(commits, ledger, inline, caller="ada-agent")
    second = ran(commits, ledger, TOUCHED, {"who": "ada"}, caller="ada-agent")
    noted = findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first, second],
                          caller="ada-agent")  # fmt: skip
    done = findings.rerun(noted.finding.id, commits, ledger, replace={"ada": "bo"},
                          caller="bo-agent", dry_run=True)  # fmt: skip
    one, two = done.steps
    assert "{handle: 'bo'}" in one.query and one.overridden and one.matches_recorded is None
    assert dict(two.params) == {"who": "bo"} and two.overridden
    assert one.rows == two.rows and one.rows != (("src/app.py",), ("src/db.py",))
    assert "step 1: text ada -> bo" in done.changed
    with pytest.raises(ShuttleError, match="replace"):
        findings.rerun(noted.finding.id, commits, ledger, replace={"": "x"}, dry_run=True)


def test_a_reruns_steps_are_not_read_as_steps_of_the_callers_next_finding(
    commits, ledger, provider
):
    finding, first, second = investigated(commits, ledger, provider)
    again = findings.rerun(finding.id, commits, ledger, params={"who": "bo"}, caller="ada-agent")
    assert again.plan_id and any(s.answer_id for s in again.steps)
    one = ran(commits, ledger, TOUCHED, {"who": "ada"})
    noted = findings.note("ada still has two files.", "Again", commits, ledger, provider,
                          answer_ids=[one], question=QUESTION, caller="ada-agent")  # fmt: skip
    assert [s.role for s in noted.finding.flow.steps] == ["support"]
    # an answer of the rerun can still be cited, and is then a step
    cited = next(s.answer_id for s in again.steps if s.answer_id)
    more = findings.note("bo has other files.", "bo's files", commits, ledger, provider,
                         answer_ids=[cited], question=QUESTION, caller="ada-agent")  # fmt: skip
    assert [s.answer_id for s in more.finding.flow.steps if s.role == "support"] == [cited]


def test_note_takes_the_short_answer_id_that_show_prints(commits, ledger, provider):
    first = ran(commits, ledger, TOUCHED, {"who": "ada"})
    noted = findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=[first[:8]],
                          question=QUESTION, caller="ada-agent", dry_run=True)  # fmt: skip
    assert [s.answer_id for s in noted.finding.rests_on] == [first]
    with pytest.raises(ShuttleError, match="no recorded answer"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=["zzzzzzzz"],
                      question=QUESTION, dry_run=True)  # fmt: skip
    with pytest.raises(ShuttleError, match="first four"):
        findings.note(TEXT, TITLE, commits, ledger, provider, answer_ids=["ab"],
                      question=QUESTION, dry_run=True)  # fmt: skip


def test_over_mcp_a_note_without_a_caller_keeps_only_the_cited_steps(commits, ledger, provider):
    server = build_server(commits, ledger, provider, AskSettings(writer=WriterSettings()),
                          teach=teach.TeachSettings())  # fmt: skip
    one = call(server, "run", query=TOUCHED, params={"who": "ada"}, question=QUESTION)
    call(server, "run", query=NOTHING, question=QUESTION)
    noted = call(server, "note", text=TEXT, title=TITLE, answer_ids=[one["answer_id"]],
                 dry_run=True)  # fmt: skip
    assert [s["role"] for s in noted["flow"]["steps"]] == ["support"]


def test_rerun_says_when_a_change_would_change_nothing(commits, ledger, provider):
    finding, _first, _second = investigated(commits, ledger, provider)
    with pytest.raises(ShuttleError, match="no step of the flow has a value named 'status'"):
        findings.rerun(finding.id, commits, ledger, params={"status": "x"}, dry_run=True)
    with pytest.raises(ShuttleError, match="nothing from 99 on"):
        findings.rerun(finding.id, commits, ledger, from_step=99, dry_run=True)
