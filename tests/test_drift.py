"""Schema snapshot and drift on a copy of a small store, and the commands for compound
questions, provenance and drift. FakeProvider / fake backend only; stores in tmp_path."""

import json

import pytest
import relate

from shuttle.cli import main
from shuttle.contracts import Refusal
from shuttle.graph import TemplateStore, drift
from shuttle.graph import provenance as prov
from shuttle.pipeline import ask, open_graph
from shuttle.providers import FakeProvider
from shuttle.registry import RegistrySettings, candidates, register_template

GOLD = "MATCH (c:Customer {tier: 'gold'}) RETURN c.name AS name"
REGIONS = "MATCH (r:Region) RETURN r.code AS code"
OPEN = "MATCH (t:Ticket {status: 'open'}) RETURN t.key AS ticket"


def change_schema(path):
    """Rename Customer.tier to Customer.level, drop every Region, add Team.size."""
    conn = relate.connect(database=str(path))
    conn.execute("MATCH (c:Customer) SET c.level = c.tier REMOVE c.tier")
    conn.execute("MATCH (r:Region) DETACH DELETE r")
    conn.execute("MATCH (t:Team) SET t.size = 3")
    conn.close()


def add_templates(ledger, graph):
    store = TemplateStore(ledger.conn)
    return [
        register_template(
            store,
            graph.conn,
            graph.schema,
            question,
            cypher,
            literals=True,
            proposed_by="tester",
            approved_by="reviewer",
        )  # fmt: skip
        for question, cypher in (
            ("Which customers are gold tier?", GOLD),
            ("Which regions exist?", REGIONS),
            ("Which tickets are open?", OPEN),
        )
    ]


def test_first_run_takes_a_snapshot_with_descriptions_and_values(support_path, ledger):
    graph = open_graph(support_path)
    gold, _, _ = add_templates(ledger, graph)
    dry = drift.check_drift(graph.conn, ledger.conn, "support", dry_run=True)
    assert dry.baseline and dry.snapshot_id == ""
    assert drift.latest_snapshot(ledger.conn, "support") is None  # the dry run wrote nothing
    report = drift.check_drift(graph.conn, ledger.conn, "support")
    assert report.baseline and report.snapshot_id and report.elements == 16
    elements = {e["name"]: e for e in drift.schema_elements(ledger.conn, "support")}
    tier = elements["Customer.tier"]
    assert tier["kind"] == "property" and tier["type"] == "STRING" and tier["present"]
    assert sorted(tier["values"]) == ["free", "gold"] and tier["templates"] == 1
    assert tier["description"].startswith("property tier (STRING) of Customer, e.g. ")
    assert elements["Marker"]["kind"] == "label" and elements["RAISED"]["kind"] == "relationship"
    # the registry's own element nodes were reused, not duplicated
    assert len(elements) == 16
    again = drift.check_drift(graph.conn, ledger.conn, "support")
    assert not again.baseline and not again.changed and again.snapshot_id == ""
    assert TemplateStore(ledger.conn).get(gold.id).trust == "high"


def test_rename_and_dropped_label_demote_the_templates_that_use_them(support_path, ledger):
    graph = open_graph(support_path)
    gold, regions, tickets = add_templates(ledger, graph)
    provider = FakeProvider({"template": gold.id, "param-p1": "gold"})
    before = ask("Which customers are gold tier?", graph, ledger, provider)
    assert before.rows.rows == (("Acme",),)
    first = drift.check_drift(graph.conn, ledger.conn, "support")
    graph.conn.close()
    change_schema(support_path)
    graph = open_graph(support_path)

    dry = drift.check_drift(graph.conn, ledger.conn, "support", dry_run=True)
    assert dry.added == ("Customer.level", "Team.size")
    assert dry.removed == ("Customer.tier", "Region", "Region.code")
    assert [(old, new) for old, new, _ in dry.renames] == [("Customer.tier", "Customer.level")]
    assert dry.renames[0][2] > 0.9
    assert [(d.template_id, d.gone, d.answers) for d in dry.demoted] == sorted(
        [(gold.id, ("Customer.tier",), 1), (regions.id, ("Region", "Region.code"), 0)]
    )
    store = TemplateStore(ledger.conn)
    assert store.get(gold.id).trust == "high"  # the dry run wrote nothing
    assert drift.latest_snapshot(ledger.conn, "support")["id"] == first.snapshot_id

    report = drift.check_drift(graph.conn, ledger.conn, "support")
    assert report.demoted == dry.demoted and report.snapshot_id not in ("", first.snapshot_id)
    demoted = store.get(gold.id)
    assert demoted.trust == "low" and demoted.status == "proposed"
    assert (
        demoted.evidence[-1].kind == "contradiction" and demoted.evidence[-1].by == "schema-drift"
    )
    assert "Customer.tier" in demoted.evidence[-1].note
    assert store.get(tickets.id).trust == "high"
    # served no longer, even judged on evidence alone (no live schema given)
    served = candidates("q", store.list("support"), RegistrySettings())
    assert [t.id for t in served] == [tickets.id]
    outcome = ask(
        "Which customers are gold tier?", graph, ledger, FakeProvider({"template": "none"})
    )
    assert isinstance(outcome, Refusal)

    elements = {e["name"]: e for e in drift.schema_elements(ledger.conn, "support")}
    assert not elements["Customer.tier"]["present"] and not elements["Region"]["present"]
    assert elements["Customer.tier"]["renamed_to"] == ["Customer.level"]
    assert elements["Customer.level"]["present"] and elements["Ticket.status"]["present"]
    trail = prov.why(ledger.conn, before.answer_id)
    gone = [e["name"] for e in trail["schema_elements"] if not e["present"]]
    assert gone == ["Customer.tier"] and trail["evidence"][-1]["by"] == "schema-drift"
    # a second run finds nothing new and adds no evidence
    again = drift.check_drift(graph.conn, ledger.conn, "support")
    assert not again.changed and len(store.get(gold.id).evidence) == len(demoted.evidence)


@pytest.fixture
def env(tmp_path, monkeypatch, support_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")  # first option / yes to everything
    monkeypatch.setenv("SHUTTLE_GENERATE_BACKEND", "fake")
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.delenv("SHUTTLE_ORDER", raising=False)
    monkeypatch.setenv("SHUTTLE_WRITER_MODE", "off")
    return ["--store", str(support_path), "--ledger", str(tmp_path / "ledger.rl")]


def test_commands_compound_why_impact_plan_and_drift(env, capsys, support_path):
    ledger = ["--ledger", env[3]]
    add = ["templates", "add", "--literals", "--by", "tester", "--approved-by", "reviewer", *env]
    assert main([*add, "--question", "Which customers are gold tier?", "--cypher", GOLD]) == 0
    template_id = capsys.readouterr().out.split()[0]

    assert main(["drift", *env, "--dry-run"]) == 0
    assert "no snapshot yet; one would be taken" in capsys.readouterr().out
    assert main(["drift", *env]) == 0
    assert "took " in capsys.readouterr().out

    question = "Which customers are gold tier and which are free tier?"
    assert main(["compound", question, *env, "--dry-run"]) == 0
    assert "1 servable templates" in capsys.readouterr().out
    assert main(["compound", question, *env, "--json", "--no-proposer"]) == 0
    bundle = json.loads(capsys.readouterr().out)
    assert bundle["kind"] == "compound" and bundle["complete"] and bundle["plan_id"]
    assert sorted(s["question"] for s in bundle["steps"]) == [
        "Which customers are free tier?",
        "Which customers are gold tier?",
    ]
    # (the fake backend takes the first value offered for every sub-question's parameter)
    assert all(s["path"] == "registry" and s["row_count"] == 1 for s in bundle["steps"])
    assert main(["compound", question, *env, "--no-proposer"]) == 0
    out = capsys.readouterr().out
    assert "compound question, 2 step(s) (routed); complete: yes; trust: high" in out
    assert "model calls: 0 decide, 0 generate" in out  # served from recorded judgments

    answer_id = bundle["steps"][0]["answer_id"]
    assert main(["why", answer_id, *ledger]) == 0
    out = capsys.readouterr().out
    assert f"template: {template_id}" in out and "approval by reviewer" in out
    assert "property Customer.tier" in out and f"used by plan {bundle['plan_id']} step 1" in out
    assert main(["why", answer_id, *ledger, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["template"] == template_id

    assert main(["impact", "Customer.tier", "--graph", "support", *ledger]) == 0
    out = capsys.readouterr().out
    assert "1 templates, 4 past answers and 2 plans depend on Customer.tier" in out
    assert main(["impact", "Customer.tier", *ledger]) == 2
    assert "--graph NAME or --store PATH" in capsys.readouterr().err

    assert main(["plan", "show", bundle["plan_id"], *ledger]) == 0
    out = capsys.readouterr().out
    assert "2 of 2 steps reused a stored template" in out and "[2] Which customers" in out
    assert main(["plan", "list", *ledger]) == 0
    assert capsys.readouterr().out.count("compound/routed") == 2
    assert main(["plan", "replay", *env]) == 0
    assert "2 plans replayed, 0 diverged, 0 model calls" in capsys.readouterr().out
    assert main(["plan", "show", "nope", *ledger]) == 2

    change_schema(support_path)
    assert main(["drift", *env, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "renamed? Customer.tier -> Customer.level" in out and "would be demoted" in out
    assert main(["drift", *env]) == 0
    out = capsys.readouterr().out
    assert f"demoted (no longer served): {template_id}  uses Customer.tier" in out
    assert main(["ask", "Which customers are gold tier?", *env]) == 0
    assert "refused" in capsys.readouterr().out
    assert main(["drift", *env]) == 0
    assert "no schema change since snapshot" in capsys.readouterr().out
