"""Compound questions: routing, value expansion, dependencies, the proposer, the plan graph,
provenance queries and plan replay. FakeProvider only; stores in tmp_path."""

import json
import re

import pytest

from shuttle.contracts import Answer, Refusal
from shuttle.graph import TemplateStore
from shuttle.graph import provenance as prov
from shuttle.graph.plans import PlanStore
from shuttle.pipeline import AskSettings, correct, open_graph, replay
from shuttle.plan import CompoundSettings, ask_compound, replay_plans
from shuttle.plan.decompose import instantiate, substitute
from shuttle.plan.model import StepAnswer
from shuttle.plan.run import compound_settings_from_json, compound_settings_json
from shuttle.providers import FakeProvider
from shuttle.registry import RegistrySettings, register_template

TIER = "MATCH (c:Customer {name: 'Acme'}) RETURN c.tier AS tier, c.score AS score"
RAISED = (
    "MATCH (c:Customer {name: 'Acme'})-[:RAISED]->(t:Ticket) "
    "RETURN t.key AS ticket, t.status AS status ORDER BY ticket"
)
TEAM = "MATCH (t:Ticket {key: 'T-1'})-[:ASSIGNED_TO]->(team:Team) RETURN team.name AS team"


@pytest.fixture
def support(support_path):
    return open_graph(support_path)


@pytest.fixture
def registry(support, ledger):
    store = TemplateStore(ledger.conn)

    def add(question, cypher):
        return register_template(
            store, support.conn, support.schema, question, cypher, literals=True,
            proposed_by="tester", approved_by="reviewer",
        )  # fmt: skip

    return {
        "tier": add("What tier is Acme?", TIER),
        "raised": add("Which tickets did Acme raise?", RAISED),
        "team": add("Which team is ticket T-1 assigned to?", TEAM),
    }


def script(registry, *, compound=0.9, steps=(), values=(), opens=None, by_text=None):
    """A FakeProvider decision script: `steps` are registry keys (or "unlisted") for lookup
    1..n, `values` the values the compound question gives, `opens` the value an open
    parameter takes; sub-questions match the template named in `by_text` (text fragment ->
    registry key) and take the parameter value written in them."""
    by_text = by_text or {"tier": "tier", "raise": "raised", "team": "team"}

    def decide(state, question):
        if question.id == "compound":
            return compound
        if question.id.startswith("step"):
            index = int(question.id[4:]) - 1
            if index >= len(steps):
                return "none"
            if steps[index] not in registry:
                return steps[index]
            line = next(
                x for x in state.splitlines() if registry[steps[index]].canonical_question[:12] in x
            )
            return line.split(":")[0]
        if question.id.startswith("value-"):
            value = re.search(r"with the value '([^']*)'", question.instructions).group(1)
            return 0.95 if value in values else 0.05
        if question.id.startswith("open-"):
            return (opens or {})[question.id]
        asked = re.search(r"User question: (.*)", state)
        if question.id == "template":
            text = asked.group(1).lower()
            key = next((k for fragment, k in by_text.items() if fragment in text), None)
            return registry[key].id if key else "none"
        if question.id.startswith("param-"):
            text = json.loads(state)["question"]
            return next(o.id for o in question.options if o.id in text)
        raise AssertionError(f"unexpected decision {question.id}")

    return decide


def test_a_single_lookup_is_one_step_through_the_pipeline(support, ledger, registry):
    provider = FakeProvider(script(registry, compound=0.1, steps=("tier",)))
    out = ask_compound("What tier is Zenith?", support, ledger, provider)
    assert out.kind == "single" and len(out.steps) == 1 and out.complete
    assert out.steps[0].outcome.rows.rows == (("free", 2.25),)
    assert dict(out.model_calls) == {"decide": 3, "generate": 0}  # route, match, slots
    assert PlanStore(ledger.conn).get(out.plan_id)["plan"]["kind"] == "single"


def test_two_entities_become_the_same_lookup_twice(support, ledger, registry):
    provider = FakeProvider(script(registry, steps=("tier",), values=("Acme", "Zenith")))
    out = ask_compound("Compare the tiers of Acme and Zenith.", support, ledger, provider)
    assert out.kind == "compound" and out.method == "routed" and out.complete
    assert [s.question for s in out.steps] == ["What tier is Acme?", "What tier is Zenith?"]
    assert [s.outcome.rows.rows for s in out.steps] == [(("gold", 4.5),), (("free", 2.25),)]
    assert all(s.reused and s.outcome.path == "registry" for s in out.steps)
    assert out.trust == "high" and out.synthesis == ""
    assert not provider.generate_calls  # routed entirely by decisions
    # route + expand, then match + slots for the second step; the first sub-question is the
    # template's own canonical question, served without a model call (an exact repeat)
    assert dict(out.model_calls) == {"decide": 4, "generate": 0}
    assert "no model call" in out.steps[0].outcome.trust_reasons[0]
    bundle = out.bundle
    assert bundle["complete"] and [s["rows"] for s in bundle["steps"]] == [
        [["gold", 4.5]],
        [["free", 2.25]],
    ]
    assert bundle["steps"][0]["reading"] and bundle["steps"][0]["trust"] == "high"
    stored = PlanStore(ledger.conn).get(out.plan_id)
    assert [s["answer_id"] for s in stored["steps"]] == [s.outcome.answer_id for s in out.steps]
    assert all(s["template_id"] == registry["tier"].id for s in stored["steps"])
    assert len(stored["decision_ids"]) == len(out.decision_ids) >= 2


def test_a_step_takes_its_parameter_from_an_earlier_result(support, ledger, registry):
    provider = FakeProvider(
        script(
            registry,
            steps=("raised", "team"),
            values=("Acme",),
            opens={"open-2-p1": "T-1"},
        )
    )
    out = ask_compound(
        "Which tickets did Acme raise, and which team is that ticket assigned to?",
        support, ledger, provider,
    )  # fmt: skip
    assert [s.question for s in out.steps] == [
        "Which tickets did Acme raise?",
        "Which team is ticket T-1 assigned to?",
    ]
    assert out.steps[1].outcome.rows.rows == (("Engineering",),)
    dependency = out.steps[1].depends_on[0]
    assert (dependency.step, dependency.parameter, dependency.value) == (1, "p1", "T-1")
    dag = prov.plan_dag(ledger.conn, out.plan_id)
    assert [row["ord"] for row in dag] == [1, 2]
    assert dag[1]["needs"] == [{"ord": 1, "parameter": "p1", "value": "T-1"}]
    assert dag[0]["dependents"] == 1 and dag[1]["dependents"] == 0
    assert all(row["reused"] and row["template_older_than_plan"] for row in dag)
    assert all(row["routed"] for row in dag)


def test_an_open_parameter_with_no_value_in_earlier_results_is_skipped(support, ledger, registry):
    provider = FakeProvider(script(registry, steps=("tier", "team"), values=("Acme",)))
    out = ask_compound("What tier is Acme and which team has it?", support, ledger, provider)
    assert [s.status for s in out.steps] == ["answered", "skipped"]
    assert not out.complete and "no earlier result" in out.steps[1].detail
    assert out.bundle["steps"][1]["status"] == "skipped"


def test_unlisted_parts_go_to_the_proposer_once(support, ledger, registry):
    generations = [
        {
            "steps": [
                {"id": "s1", "question": "Which tickets did Zenith raise?", "depends_on": []},
                {
                    "id": "s2",
                    "question": "Which team is ticket {{s1.ticket}} assigned to?",
                    "depends_on": ["s1"],
                },
                {"id": "s3", "question": "How many regions are there?", "depends_on": []},
            ]
        }
    ]
    provider = FakeProvider(
        script(registry, steps=("raised", "unlisted"), values=("Zenith",)), generations
    )
    out = ask_compound(
        "Which tickets did Zenith raise, who handles them, and how many regions exist?",
        support, ledger, provider,
    )  # fmt: skip
    assert out.method == "proposed" and len(provider.generate_calls) == 1
    prompt, _schema = provider.generate_calls[0]
    assert prompt.stable.endswith(support.schema.describe())  # stable part first, cacheable
    assert "who handles" in prompt.content and "who handles" not in prompt.stable
    assert [s.question for s in out.steps] == [
        "Which tickets did Zenith raise?",
        "Which team is ticket T-2 assigned to?",
        "How many regions are there?",
    ]
    assert [s.status for s in out.steps] == ["answered", "answered", "refused"]
    assert out.steps[1].depends_on[0].value == "T-2"
    assert out.steps[1].outcome.rows.rows == ()  # T-2 has no team
    assert isinstance(out.steps[2].outcome, Refusal) and not out.complete
    assert dict(out.model_calls)["generate"] == 1
    assert any("no registered template" in note for note in out.notes)


def test_without_a_proposer_the_routed_steps_still_run(support, ledger, registry):
    provider = FakeProvider(script(registry, steps=("tier", "unlisted"), values=("Acme",)))
    settings = CompoundSettings(proposer=False)
    out = ask_compound("Acme's tier and its NPS?", support, ledger, provider, settings)
    assert [s.status for s in out.steps] == ["answered"] and out.method == "routed"
    assert any("no proposer" in note for note in out.notes) and not provider.generate_calls


def test_asking_again_reuses_recorded_judgments_and_replay_makes_no_calls(
    support, ledger, registry
):
    question = "Compare the tiers of Acme and Zenith."
    decide = script(registry, steps=("tier",), values=("Acme", "Zenith"))
    first = ask_compound(question, support, ledger, FakeProvider(decide))
    again_provider = FakeProvider(decide)
    again = ask_compound(question, support, ledger, again_provider)
    assert [s.outcome.rows.rows for s in again.steps] == [s.outcome.rows.rows for s in first.steps]
    # the decomposition is served from the ledger; only the slot-filling state of the
    # sub-questions is unchanged too, so nothing reaches the provider
    assert dict(again.model_calls) == {"decide": 0, "generate": 0}
    assert not again_provider.decide_calls and again.plan_id != first.plan_id

    report = replay_plans(support, ledger)
    assert len(report.items) == 2 and not report.diverged and report.model_calls == 0
    assert report.items[0].recorded == report.items[0].replayed
    assert not replay(support, ledger).diverged  # the sub-answers are ordinary answers


def test_replay_reports_a_plan_whose_judgments_are_missing(support, ledger, registry):
    provider = FakeProvider(script(registry, steps=("tier",), values=("Acme", "Zenith")))
    ask_compound("Compare the tiers of Acme and Zenith.", support, ledger, provider)
    changed = CompoundSettings(ask=AskSettings(order=("grammar",)))
    report = replay_plans(support, ledger, changed)
    assert len(report.diverged) == 1 and report.model_calls == 0


def test_dry_recording_writes_nothing(support, ledger, registry):
    provider = FakeProvider(script(registry, steps=("tier",), values=("Acme", "Zenith")))
    out = ask_compound(
        "Compare the tiers of Acme and Zenith.", support, ledger, provider, record=False
    )
    assert out.complete and out.plan_id == ""
    assert PlanStore(ledger.conn).list() == [] and list(ledger.iter_answers()) == []


def test_synthesis_is_an_option(support, ledger, registry):
    provider = FakeProvider(
        script(registry, steps=("tier",), values=("Acme", "Zenith")),
        [{"answer": "Acme is gold, Zenith is free."}],
    )
    out = ask_compound(
        "Compare the tiers of Acme and Zenith.", support, ledger, provider,
        CompoundSettings(synthesize=True),
    )  # fmt: skip
    assert out.synthesis == "Acme is gold, Zenith is free." and out.bundle["synthesis"]
    assert '"gold"' in provider.generate_calls[0][0].content


def test_settings_round_trip():
    settings = CompoundSettings(ask=AskSettings(row_cap=7), proposer=False, bundle_rows=3)
    assert compound_settings_from_json(compound_settings_json(settings)) == settings


def test_instantiate_and_substitute(support, ledger, registry):
    assert instantiate(registry["tier"], {"p1": "Zenith"}) == "What tier is Zenith?"
    record = registry["raised"]
    odd = type(record)(**{**record.__dict__, "canonical_question": "Tickets by customer"})
    assert instantiate(odd, {"p1": "Zenith"}) == "Tickets by customer (name: Zenith)"
    provider = FakeProvider(script(registry, compound=0.1, steps=("raised",)))
    one = ask_compound("Which tickets did Acme raise?", support, ledger, provider).steps[0]
    assert isinstance(one.outcome, Answer)
    text, dependencies = substitute("team of {{s1.ticket}} ({{ s1.status }})", {1: one})
    assert text == "team of T-1 (open)" and [d.parameter for d in dependencies] == [
        "ticket",
        "status",
    ]
    assert "no column" in substitute("{{s1.owner}}", {1: one})
    assert "returned nothing" in substitute("{{s2.ticket}}", {1: one})
    empty = StepAnswer(2, "q", None)
    assert "returned nothing" in substitute("{{s2.ticket}}", {2: empty})


# --------------------------------------------------------------------------- provenance


def test_why_impact_and_recompute_are_single_read_statements(support, ledger, registry):
    provider = FakeProvider(
        script(registry, steps=("raised", "team"), values=("Acme",), opens={"open-2-p1": "T-1"})
    )
    # exact repeats off: the first sub-question is a canonical question, and this test reads
    # the decisions behind it
    no_repeats = CompoundSettings(ask=AskSettings(registry=RegistrySettings(exact_repeats=False)))
    out = ask_compound(
        "Which tickets did Acme raise, and which team is that ticket assigned to?",
        support, ledger, provider, no_repeats,
    )  # fmt: skip
    first, second = (s.outcome for s in out.steps)
    for statement in (prov._WHY, prov._WHY_GRAPH, prov._IMPACT, prov._RECOMPUTE, prov._PLAN_DAG):
        params = {"answer_id": "", "graph": "", "name": "", "correction_id": "", "plan_id": ""}
        assert ledger.conn.classify(statement, params).query_type == "r"

    trail = prov.why(ledger.conn, first.answer_id)
    assert trail["question"] == "Which tickets did Acme raise?" and trail["status"] == "answered"
    assert trail["template"] == registry["raised"].id and trail["trust"] == "high"
    assert [d["slot"] for d in trail["decisions"]] == ["template", "param-p1"]
    assert trail["evidence"][0]["kind"] == "approval" and trail["evidence"][0]["by"] == "reviewer"
    names = {e["name"]: e for e in trail["schema_elements"]}
    assert names["Customer.name"]["owner"] == "Customer" and names["RAISED"]["present"]
    assert trail["plans"] == [{"plan": out.plan_id, "step": 1, "question": out.question}]
    assert prov.why_graph(ledger.conn, first.answer_id)
    path = prov.why_path(ledger.conn, first.answer_id, "support", "Customer")
    assert path["path"][0] == "answered" and path["path"][-1] == "Customer"
    assert path["types"] == ["FROM_QUERY", "INSTANCE_OF", "USES"]  # the shortest chain
    assert prov.why_path(ledger.conn, first.answer_id, "support", "Team") is None

    reach = prov.impact(ledger.conn, "support", "Ticket.key")
    assert set(reach["templates"]) == {registry["raised"].id, registry["team"].id}
    assert {first.answer_id, second.answer_id} <= set(reach["answers"])
    assert reach["plans"] == [out.plan_id] and "template" in reach["via"]
    label = prov.impact(ledger.conn, "support", "Customer")  # a label includes its properties
    assert set(label["templates"]) == {registry["tier"].id, registry["raised"].id}
    assert prov.impact(ledger.conn, "support", "Nothing")["templates"] == []

    slot = next(d for d in trail["decisions"] if d["slot"] == "param-p1")
    correction = correct(ledger, slot["id"], "Zenith", by="reviewer")
    assert correction.dependants["templates"] == [registry["raised"].id]
    assert first.answer_id in correction.dependants["answers"]
    assert correction.dependants["plans"] == [out.plan_id]
    todo = prov.recompute(ledger.conn, correction.decision.id)
    assert todo["direct"] == [first.answer_id] and todo["why"] == ["used"]
    assert todo["downstream"] == [second.answer_id] and todo["plans"] == [out.plan_id]
    after = prov.why(ledger.conn, first.answer_id)
    fixed = next(d for d in after["decisions"] if d["slot"] == "param-p1")
    assert fixed["corrected_to"] == "Zenith" and fixed["corrected_by"] == "reviewer"
