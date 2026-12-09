"""ask / explain / correct / recompile / replay, end to end on tmp stores. FakeProvider only."""

import pytest

from shuttle.contracts import (
    Answer,
    AnswerStatus,
    CompiledQuery,
    Declined,
    Method,
    QuerySource,
    Refusal,
    RefusalReason,
)
from shuttle.errors import ConfigError, ProviderError
from shuttle.graph import TemplateStore
from shuttle.pipeline import (
    AskSettings,
    affected_by,
    ask,
    correct,
    explain,
    open_graph,
    recompile,
    replay,
)
from shuttle.providers import FakeProvider
from shuttle.providers.layered import CachedDecisions
from shuttle.registry import register_from_answer, register_template

GRAMMAR_ONLY = AskSettings(order=("grammar",))
QUESTION = "Which movies did Keanu Reeves or Carrie-Anne Moss act in?"
GRAMMAR_SCRIPT = {
    "expressible": 0.95,
    "missing": "none",
    "start": "Person",
    "step1": "ACTED_IN>Movie",
    "step2": "STOP",
    "filter1": "n0.name",
    "filter2": "NONE",
    "answer": "n1.title",
    "aggregate": "none",
    "order": "none",
    "limit": "all",
    "value1": "is: Carrie-Anne Moss",
    "faithful": 0.9,
}
BY_ACTOR = (
    "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) "
    "RETURN m.title AS title ORDER BY title"
)


@pytest.fixture
def movies(movies_path):
    return open_graph(movies_path)


def add_template(ledger, graph, **kwargs):
    kwargs.setdefault("approved_by", "reviewer")
    return register_template(
        TemplateStore(ledger.conn), graph.conn, graph.schema,
        "Which movies did Keanu Reeves act in?", BY_ACTOR, literals=True, proposed_by="tester",
        **kwargs,
    )  # fmt: skip


def test_default_order_is_registry_then_generator_and_skips_the_grammar(movies, ledger):
    assert AskSettings().order == ("registry", "generator")
    provider = FakeProvider()  # would fail on any decision: none may be asked
    outcome = ask("Who directed The Matrix?", movies, ledger, provider)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.NOT_APPROVED
    assert "registry: the registry has no approved template" in outcome.detail
    stored = ledger.get_answer(outcome.answer_id)
    assert stored.status is AnswerStatus.REFUSED and stored.refusal_reason == "not_approved"
    with pytest.raises(ConfigError):
        ask("q", movies, ledger, provider, AskSettings(order=("registry", "magic")))


def test_registry_answer_is_recorded_with_its_decisions(movies, ledger):
    record = add_template(ledger, movies)
    provider = FakeProvider({"template": record.id, "param-p1": "Carrie-Anne Moss"})
    outcome = ask("What films was Carrie-Anne Moss in?", movies, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.rows.rows == (("The Matrix",),)
    assert outcome.query.source is QuerySource.REGISTRY and len(outcome.decision_ids) == 2
    trail = explain(ledger, outcome.answer_id)
    assert trail.template.id == record.id and trail.query.template_id == record.id
    assert [d.slot for d in trail.decisions] == ["template", "param-p1"]
    assert trail.answer.row_count == 1 and trail.query.params == {"p1": "Carrie-Anne Moss"}
    # every decision the answer rests on finds it again
    for decision_id in outcome.decision_ids:
        assert [a.id for a in ledger.affected_answers(decision_id)] == [outcome.answer_id]
    store = TemplateStore(ledger.conn)
    assert store.get(record.id).usage_count == 1
    assert store.impact("movies", "Person.name")[0].answers == 1


def test_generator_seam_runs_after_a_registry_miss_and_sees_why(movies, ledger):
    record = add_template(ledger, movies)
    seen = []

    def generator(context):
        seen.append(context)
        return CompiledQuery(
            "MATCH (p:Person)-[:DIRECTED]->(m:Movie {title: $t}) RETURN p.name AS name",
            {"t": "The Matrix"},
            source=QuerySource.GENERATED,
        )

    provider = FakeProvider({"template": "none"})
    outcome = ask("Who directed The Matrix?", movies, ledger, provider, generator=generator)
    assert isinstance(outcome, Answer) and outcome.rows.rows == (("Lana Wachowski",),)
    assert outcome.query.source is QuerySource.GENERATED
    assert seen[0].declined[0].reason is RefusalReason.NOT_APPROVED
    assert seen[0].question.text == "Who directed The Matrix?" and seen[0].graph is movies
    assert ledger.get_query(ledger.get_answer(outcome.answer_id).query_id).source == "generated"

    # a generated answer becomes a proposed template with its provenance; approval serves it
    store = TemplateStore(ledger.conn)
    proposed = register_from_answer(
        ledger, store, movies.conn, movies.schema, outcome.answer_id, literals=True
    )
    assert proposed.status == "proposed" and proposed.proposed_by == "generated"
    assert proposed.source_answer_id == outcome.answer_id
    assert proposed.source_decision_ids == outcome.decision_ids
    assert proposed.template.source is QuerySource.GENERATED
    provider = FakeProvider({"template": "none"})
    ask("Who directed Speed?", movies, ledger, provider)
    assert provider.decide_calls[0][1][0].option_ids == (record.id, "none")
    store.approve(proposed.id, by="reviewer")
    provider = FakeProvider({"template": proposed.id, "param-t": "Speed"})
    again = ask("Who directed Speed?", movies, ledger, provider)
    assert isinstance(again, Answer) and again.query.template_id == proposed.id


def test_a_generator_that_declines_or_writes_ends_in_a_refusal(movies, ledger):
    def declines(context):
        return Declined(RefusalReason.NOT_APPROVED, "nobody approved it", ("an approval",))

    outcome = ask("anything", movies, ledger, FakeProvider(), generator=declines)
    assert isinstance(outcome, Refusal) and outcome.missing == ("an approval",)
    assert "generator: nobody approved it" in outcome.detail

    def writes(context):
        return CompiledQuery("MATCH (m:Movie) DETACH DELETE m", source=QuerySource.GENERATED)

    outcome = ask("delete everything", movies, ledger, FakeProvider(), generator=writes)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.NOT_READ_ONLY
    assert movies.conn.execute("MATCH (m:Movie) RETURN count(m) AS n").data()[0]["n"] == 2


def test_grammar_rung_is_optional_and_falls_through_in_order(movies, ledger):
    record = add_template(ledger, movies)
    provider = FakeProvider({**GRAMMAR_SCRIPT, "template": "none"})
    settings = AskSettings(order=("registry", "grammar"))
    outcome = ask(QUESTION, movies, ledger, provider, settings)
    assert isinstance(outcome, Answer) and outcome.query.source is QuerySource.GRAMMAR
    slots = [d.slot for d in explain(ledger, outcome.answer_id).decisions]
    assert slots[0] == "template" and slots[-1] == "faithful" and "value1" in slots
    assert TemplateStore(ledger.conn).get(record.id).usage_count == 0


def test_provider_failure_is_a_refusal_not_an_exception(movies, ledger):
    add_template(ledger, movies)

    def broken(state, question):
        raise ProviderError("backend unreachable")

    outcome = ask("Keanu Reeves films?", movies, ledger, FakeProvider(broken))
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.PROVIDER_ERROR
    assert "backend unreachable" in outcome.detail


def test_record_false_writes_nothing(movies, ledger):
    provider = FakeProvider(GRAMMAR_SCRIPT)
    outcome = ask(QUESTION, movies, ledger, provider, GRAMMAR_ONLY, record=False)
    assert isinstance(outcome, Answer) and outcome.answer_id == ""
    assert list(ledger.iter_decisions()) == [] and list(ledger.iter_answers()) == []


def test_correct_then_recompile_re_derives_only_what_changed(movies, ledger):
    first = ask(QUESTION, movies, ledger, FakeProvider(GRAMMAR_SCRIPT), GRAMMAR_ONLY)
    assert isinstance(first, Answer) and first.rows.rows == (("The Matrix",),)
    trail = explain(ledger, first.answer_id)
    wrong = next(d for d in trail.decisions if d.slot == "value1")

    correction = correct(ledger, wrong.id, "is: Keanu Reeves", by="reviewer", note="meant Keanu")
    assert correction.decision.method is Method.HUMAN
    assert [a.id for a in correction.affected] == [first.answer_id]

    # only the decision downstream of the correction (the faithfulness check) is asked again
    live = FakeProvider({"faithful": 0.8})
    (result,) = recompile(wrong.id, movies, ledger, live, GRAMMAR_ONLY)
    assert [q.id for _, qs in live.decide_calls for q in qs] == ["faithful"]
    assert isinstance(result.new, Answer)
    assert sorted(result.new.rows.rows) == [("Speed",), ("The Matrix",)]
    assert result.new.query.params == {"v1": "Keanu Reeves"}
    assert correction.decision.id in result.new.decision_ids
    assert wrong.id not in result.new.decision_ids

    old = ledger.get_answer(first.answer_id)
    new = ledger.get_answer(result.new.answer_id)
    assert old.recompiled_by == new.id and new.recompiled_from == old.id
    assert affected_by(ledger, wrong.id) == (new,)
    # nothing is stale now: a second recompile does nothing and asks nothing
    idle = FakeProvider()
    assert recompile(correction.decision.id, movies, ledger, idle, GRAMMAR_ONLY) == ()
    assert idle.decide_calls == []
    # the trail shows the model's decision, superseded, followed by the human one
    slots = [(d.slot, d.method, d.effective) for d in explain(ledger, first.answer_id).decisions]
    assert ("value1", Method.FAKE, False) in slots and ("value1", Method.HUMAN, True) in slots


def test_correcting_a_gate_decision_turns_an_answer_into_a_refusal(movies, ledger):
    first = ask(QUESTION, movies, ledger, FakeProvider(GRAMMAR_SCRIPT), GRAMMAR_ONLY)
    gate = next(d for d in explain(ledger, first.answer_id).decisions if d.slot == "missing")
    correct(ledger, gate.id, "more_conditions", by="reviewer")
    (result,) = recompile(gate.id, movies, ledger, FakeProvider(), GRAMMAR_ONLY)
    assert isinstance(result.new, Refusal) and result.new.reason is RefusalReason.OUT_OF_SCOPE
    assert ledger.get_answer(result.new.answer_id).recompiled_from == first.answer_id


def test_replay_reproduces_every_answer_with_no_model(movies, ledger):
    record = add_template(ledger, movies)
    ask(QUESTION, movies, ledger, FakeProvider({**GRAMMAR_SCRIPT, "template": "none"}),
        AskSettings(order=("registry", "grammar")))  # fmt: skip
    both = AskSettings(order=("registry", "grammar"))
    ask("Keanu Reeves films?", movies, ledger,
        FakeProvider({"template": record.id, "param-p1": "Keanu Reeves"}), both)  # fmt: skip
    nothing = {"template": "none", "expressible": 0.1, "missing": "missing_data", "start": "NONE"}
    refused = ask("What is the box office of Speed?", movies, ledger, FakeProvider(nothing), both)
    assert isinstance(refused, Refusal) and refused.reason is RefusalReason.MISSING_SCHEMA
    # a template approved later must not change how earlier questions replay
    register_template(
        TemplateStore(ledger.conn), movies.conn, movies.schema, "List all movie titles",
        "MATCH (m:Movie) RETURN m.title AS title", proposed_by="tester", approved_by="reviewer",
    )  # fmt: skip
    decisions_before = len(list(ledger.iter_decisions()))

    report = replay(movies, ledger, both)
    assert report.model_calls == 0 and len(report.items) == 3
    assert report.diverged == ()
    assert len(list(ledger.iter_decisions())) == decisions_before  # replay wrote nothing
    assert len(list(ledger.iter_answers())) == 3

    # replayed under a different order, the grammar answer is no longer reachable
    report = replay(movies, ledger, AskSettings(order=("registry",)))
    diverged = {item.question: item for item in report.diverged}
    assert set(diverged) == {QUESTION, "What is the box office of Speed?"}
    assert diverged[QUESTION].replayed == "refused: not_approved"
    assert diverged[QUESTION].recorded.startswith("1 rows (answer) from MATCH")


def test_replay_serves_the_human_correction(movies, ledger):
    first = ask(QUESTION, movies, ledger, FakeProvider(GRAMMAR_SCRIPT), GRAMMAR_ONLY)
    wrong = next(d for d in explain(ledger, first.answer_id).decisions if d.slot == "value1")
    correct(ledger, wrong.id, "is: Keanu Reeves", by="reviewer")
    recompile(wrong.id, movies, ledger, FakeProvider({"faithful": 0.8}), GRAMMAR_ONLY)
    report = replay(movies, ledger, GRAMMAR_ONLY)
    (item,) = report.items  # the replaced answer is not replayed
    assert item.same and "v1='Keanu Reeves'" in item.replayed


def test_decision_cache_makes_reruns_free_and_enforces_the_cap(movies, ledger, tmp_path):
    cache = tmp_path / "cache" / "decisions.jsonl"

    class Priced(FakeProvider):
        def decide(self, state, questions):
            import dataclasses

            return dataclasses.replace(super().decide(state, questions), cost_usd=0.01)

    inner = Priced(GRAMMAR_SCRIPT)
    cached = CachedDecisions(inner, cache, max_spend_usd=1.0)
    first = ask(QUESTION, movies, ledger, cached, GRAMMAR_ONLY)
    calls = len(inner.decide_calls)
    assert calls == 6 and cached.misses == 6 and cached.fresh_cost_usd == pytest.approx(0.06)

    inner = Priced(GRAMMAR_SCRIPT)
    again = CachedDecisions(inner, cache, max_spend_usd=1.0)
    second = ask(QUESTION, movies, ledger, again, GRAMMAR_ONLY)
    assert inner.decide_calls == [] and again.hits == 6 and again.fresh_cost_usd == 0.0
    assert second.rows.rows == first.rows.rows
    assert second.cost_usd == pytest.approx(first.cost_usd)  # reported as what it costs live

    capped = CachedDecisions(Priced(GRAMMAR_SCRIPT), cache, max_spend_usd=0.05)
    refused = ask("List all movie titles", movies, ledger, capped, GRAMMAR_ONLY)
    assert isinstance(refused, Refusal) and refused.reason is RefusalReason.PROVIDER_ERROR
    assert "spend cap reached" in refused.detail
