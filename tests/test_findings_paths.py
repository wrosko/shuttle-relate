"""Findings in `why`, `impact` and `recall`: a finding's trail, the findings that rest on a
schema element, and what a corrected stored query means for the findings resting on its
answers. FakeProvider only; stores in tmp_path."""

import asyncio
import json

import pytest
from mcp import Client

from shuttle import findings, recall, teach
from shuttle.cli import main
from shuttle.mcp_server import build_server
from shuttle.pipeline import AskSettings
from shuttle.providers import FakeProvider
from shuttle.teach import TeachSettings
from tests.test_blindspots_store import build_memory, decisions
from tests.test_recall import DECISIONS, count, opened

TITLE = "Two tickets need attention"
TEXT = "Two tickets are open or pending; both belong to one customer."


@pytest.fixture
def mem(tmp_path):
    return build_memory(tmp_path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")
    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "off")


def noted(mem, answer=None):
    """bo-agent's finding, resting on an answer it was served from the stored query."""
    with opened(mem) as (ledger, graph):
        served = answer or mem.answers["served"][0]
        return findings.note(TEXT, TITLE, graph, ledger, FakeProvider(decisions()),
                             answer_ids=[served], caller="bo-agent").finding  # fmt: skip


def test_a_finding_reaches_fields_through_the_stored_query_its_answer_came_from(mem):
    finding = noted(mem)
    assert "Ticket.status" in finding.fields  # through INSTANCE_OF and USES, not passed in
    assert finding.rests_on[0].template_id == mem.subject
    with opened(mem) as (ledger, _graph):
        on_field = findings.resting_on_element(ledger, mem.graph, "Ticket.status")
        assert [f["finding_id"] for f in on_field] == [finding.id]
        assert on_field[0]["through"] == ["Ticket.status"]
        assert findings.resting_on_element(ledger, mem.graph, "Customer.tier") == []
        trail = findings.why_dict(findings.why(ledger, finding.id))
        assert trail["finding"]["finding_id"] == finding.id
        assert any(
            p["types"] == ["RESTS_ON", "FROM_QUERY", "INSTANCE_OF", "USES"]
            and p["path"][-1] == "SchemaElement: Ticket.status"
            for p in trail["paths"]
        )


def test_a_corrected_stored_query_marks_the_findings_resting_on_its_answers(mem):
    finding = noted(mem)
    with opened(mem) as (ledger, graph):
        before = findings.resting_on_template(ledger, None, mem.subject)
        assert [(f["finding_id"], f["changed"]) for f in before] == [(finding.id, [])]
        assert "freshness" not in before[0]
        assert findings.freshness(finding.id, graph, ledger).status == "supported"
        recall.correct(ledger, graph, mem.subject, by="lead", new_id=mem.opinion)
        # the mark is a path from the finding to the CORRECTS edge, not a property on it
        marked = findings.get(ledger, finding.id)
        assert [(c.what, c.by) for c in marked.changed] == [("stored query corrected", "lead")]
        assert marked.text == TEXT
        # not recomputed yet: the old query still returns what it returned
        assert findings.freshness(finding.id, graph, ledger).status == "supported"
        recall.recompute(ledger, graph, mem.subject, AskSettings())
        after = findings.resting_on_template(ledger, graph, mem.subject)
        assert after[0]["freshness"] == "rows_changed" and "1 of 1" in after[0]["detail"]
        assert after[0]["changed"] and after[0]["changed"][0].startswith("stored query corrected")
        fresh = findings.freshness(finding.id, graph, ledger)
        assert [(c.ran, c.rows_then, c.rows_now) for c in fresh.checks] == [
            ("the correcting query", 2, 3)
        ]
        assert findings.get(ledger, finding.id).text == TEXT  # never rewritten
    assert count(mem, "MATCH (f:Finding) RETURN count(f) AS n") == 1


def call(server, name, **arguments):
    async def go():
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
            assert not result.is_error, result.content
            return json.loads(result.content[0].text)

    return asyncio.run(go())


def test_the_mcp_tools_why_impact_and_recall_include_findings(mem):
    finding = noted(mem)
    served = mem.answers["served"][0]
    decided = count(mem, DECISIONS)
    with opened(mem) as (ledger, graph):
        server = build_server(graph, ledger, FakeProvider(decisions()), AskSettings(),
                              teach=TeachSettings())  # fmt: skip
        own = call(server, "why", answer_id=finding.id)
        assert own["finding"]["title"] == TITLE and own["paths"]
        of_answer = call(server, "why", answer_id=served)
        assert of_answer["question"] and of_answer["findings"][0]["finding_id"] == finding.id
        other = call(server, "why", answer_id=mem.answers["second"])
        assert "findings" not in other  # an answer nothing rests on is as it was
        reach = call(server, "impact", element="Ticket.status")
        assert [f["finding_id"] for f in reach["findings"]] == [finding.id]
        assert reach["templates"] and call(server, "impact", element="Team")["findings"] == []
        looked = call(server, "recall", template_id=mem.subject)
        assert looked["findings"][0]["finding_id"] == finding.id
        assert looked["findings"][0]["changed"] == [] and "freshness" not in looked["findings"][0]
        assert "findings" not in call(server, "recall", template_id=mem.opinion)
        dry = call(server, "recall", template_id=mem.subject, correct_with=mem.opinion,
                   recompute=True, caller="lead", dry_run=True)  # fmt: skip
        assert "freshness" not in dry["findings"][0]
        done = call(server, "recall", template_id=mem.subject, correct_with=mem.opinion,
                    recompute=True, caller="lead")  # fmt: skip
        assert len(done["recompute"]["recomputed"]) == 4
        (resting,) = done["findings"]
        assert resting["freshness"] == "rows_changed" and resting["changed"]
    assert count(mem, DECISIONS) == decided  # no model was asked


def test_the_commands_why_impact_and_recall_include_findings(mem, env, capsys):
    finding = noted(mem)
    memory = ["--ledger", str(mem.ledger)]
    assert main(["why", finding.id[:10], *memory]) == 0
    text = capsys.readouterr().out
    assert TITLE in text and "path: Finding" in text and "SchemaElement: Ticket.status" in text
    assert main(["why", finding.id, *memory, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["finding"]["finding_id"] == finding.id
    assert main(["why", mem.answers["served"][0], *memory]) == 0
    assert f"finding {finding.id[:8]} rests on this answer" in capsys.readouterr().out
    assert main(["impact", "Ticket.status", "--graph", mem.graph, *memory]) == 0
    text = capsys.readouterr().out
    assert f"finding {finding.id[:8]}  through Ticket.status" in text
    assert "1 findings rest on it" in text
    assert main(["impact", "Ticket.status", "--graph", mem.graph, *memory, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["findings"][0]["finding_id"] == finding.id
    assert main(["recall", mem.subject, *memory]) == 0
    assert f'finding {finding.id[:8]} "{TITLE}" (by bo-agent) rests on it' in (
        capsys.readouterr().out
    )
    fix = ["recall", mem.subject, *memory, "--store", str(mem.data), "--correct-with",
           mem.opinion, "--by", "lead", "--recompute"]  # fmt: skip
    assert main(fix) == 0
    text = capsys.readouterr().out
    assert "rests on something that changed (stored query corrected" in text
    assert "supporting rows now: rows_changed" in text
    assert main(["recall", mem.subject, *memory, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"report", "findings"} and out["findings"][0]["changed"]


def test_a_findings_layer_exported_from_one_memory_replays_onto_another(mem, tmp_path):
    from shuttle.demo import findings_layer
    from tests.test_findings import BROKEN

    query = "MATCH (t:Ticket) WHERE t.status = $s RETURN t.key AS key ORDER BY key"
    with opened(mem) as (ledger, graph):
        ran = [
            teach.run(query, {"s": "open"}, "Which tickets are open?", graph, ledger,
                      caller="ada-agent"),
            teach.run(BROKEN, {}, "Which tickets are open?", graph, ledger, caller="ada-agent"),
        ]  # fmt: skip
        findings.attempted(
            ledger, graph, ran[1], BROKEN, {}, "Which tickets are open?", "ada-agent"
        )
        noted_ = findings.note("One ticket is open: T-1.", "Open tickets", graph, ledger,
                               FakeProvider(decisions()), answer_ids=[ran[0].answer_id],
                               purposes={ran[0].answer_id: "tickets by status"},
                               entities=[{"label": "Ticket", "key": "T-1", "name": "T-1"}],
                               caller="ada-agent")  # fmt: skip
        findings.rerun(noted_.finding.id, graph, ledger, params={"s": "closed"}, caller="bo-agent")
    layer = findings_layer.export(mem.ledger, about={"model": "test"})
    assert layer["version"] == 1 and len(layer["investigations"]) == 1
    (item,) = layer["investigations"]
    assert [(s["cited"], s["purpose"]) for s in item["steps"]] == [
        (True, "tickets by status"), (False, ""),
    ]  # fmt: skip
    assert layer["reruns"] == [
        {"investigation": 0, "caller": "bo-agent", "from_step": 1,
         "overrides": {"1": {"params": {"s": "closed"}}}}
    ]  # fmt: skip
    path = tmp_path / "findings.json"
    path.write_text(json.dumps(layer))
    other = build_memory(tmp_path / "other")
    done = findings_layer.apply(path, other.ledger, other.data, other.graph)
    assert len(done["findings"]) == 1 and len(done["reruns"]) == 1
    with opened(other) as (ledger, graph):
        again = findings.get(ledger, done["findings"][0])
        assert (again.title, again.by, again.entities[0].key) == (
            "Open tickets",
            "ada-agent",
            "T-1",
        )
        assert [(s.role, s.outcome) for s in again.flow.steps] == [
            ("support", "rows"), ("dead_end", "error"),
        ]  # fmt: skip
        assert again.flow.reworked[0].by == "bo-agent"
        assert findings.freshness(again.id, graph, ledger).status == "supported"
    with pytest.raises(Exception, match="not a findings layer"):
        path.write_text("{}")
        findings_layer.apply(path, other.ledger, other.data, other.graph)
