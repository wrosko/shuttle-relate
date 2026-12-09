"""Two-stage template match: shortlist first, fall back on an uncertain choice. No network."""

import pytest

from shuttle.contracts import DecisionType
from shuttle.errors import ConfigError
from shuttle.graph import TemplateStore
from shuttle.pipeline import AskSettings, Refusal, ask, open_graph
from shuttle.providers import FakeProvider
from shuttle.registry import register_template
from shuttle.retrieve import RetrievalSettings, shortlist_above, two_stage
from shuttle.teach.flow import ask_settings as teach_settings
from shuttle.teach.model import TeachSettings

QUESTION = "What films was Carrie-Anne Moss in?"
TEMPLATES = (
    ("Which movies did Keanu Reeves act in?",
     "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) "
     "RETURN m.title AS title ORDER BY title"),
    ("Who directed The Matrix?",
     "MATCH (p:Person)-[:DIRECTED]->(m:Movie {title: 'The Matrix'}) RETURN p.name AS name"),
    ("How many movies are there?", "MATCH (m:Movie) RETURN count(m) AS n"),
)  # fmt: skip


class ModelEmbedder(FakeProvider):
    """A fake provider whose embedder reads as a model (the hash vectors, another name)."""

    @property
    def embedding_model(self):
        return "fake-model@256"


@pytest.fixture
def movies(movies_path, ledger):
    graph = open_graph(movies_path)
    store = TemplateStore(ledger.conn)
    records = [
        register_template(
            store,
            graph.conn,
            graph.schema,
            question,
            text,
            literals=True,
            proposed_by="tester",
            approved_by="reviewer",
        )
        for question, text in TEMPLATES
    ]
    return graph, records[0]


def script(first, second, *, verify=0.99):
    """Template choice `first` while the state lists fewer than every template (stage 1),
    `second` once it lists all of them; the actor's name for the parameter."""

    def decide(state, question):
        if question.id == "template":
            listed = len(question.options) - 1
            choice, p = first if listed < len(TEMPLATES) else second
            if choice != "none" and choice not in question.option_ids:
                choice = "none"
            return (choice, p)
        if question.id == "verify":
            return verify
        if question.type is DecisionType.CHOICE:
            return "Carrie-Anne Moss"
        raise AssertionError(f"unexpected question {question.id}")

    return decide


def settings(fallback, **retrieval):
    return AskSettings(
        retrieval=RetrievalSettings(fallback=fallback, fallback_above=1, top=1, **retrieval)
    )


def template_calls(provider):
    return [qs[0] for _, qs in provider.decide_calls if qs[0].id == "template"]


def test_two_stage_needs_a_fallback_a_shortlist_and_a_model_embedder():
    model, hashed = ModelEmbedder(), FakeProvider()
    assert two_stage(RetrievalSettings(), model)  # the default: "all", from 20 templates
    assert not two_stage(RetrievalSettings(fallback=""), model)  # one stage, as before
    assert two_stage(RetrievalSettings(), FakeProvider())  # the hash embedder too
    assert not two_stage(RetrievalSettings(fallback_hash=False), hashed)  # one stage
    assert two_stage(RetrievalSettings(fallback="all", fallback_hash=True), hashed)
    assert not two_stage(RetrievalSettings(fallback="all", above=0), model)  # 0: shortlist off
    assert shortlist_above(RetrievalSettings(fallback="all"), model) == 20
    assert shortlist_above(RetrievalSettings(fallback_hash=False), hashed) == 150
    assert shortlist_above(None, model) == 0
    with pytest.raises(ConfigError, match="fallback"):
        two_stage(RetrievalSettings(fallback="sometimes"), model)


def test_a_confident_shortlist_choice_is_the_only_template_call(movies, ledger):
    graph, actor = movies
    provider = ModelEmbedder(script((actor.id, 0.95), (actor.id, 0.99)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("all"))
    assert outcome.rows.rows == (("The Matrix",),)
    calls = template_calls(provider)
    assert len(calls) == 1 and len(calls[0].options) == 2  # top 1 plus "none"


@pytest.mark.parametrize("first", [("actor", 0.7), ("none", 0.6)])
def test_an_uncertain_choice_is_asked_again_over_every_template(movies, ledger, first):
    graph, actor = movies
    first = (actor.id if first[0] == "actor" else "none", first[1])
    provider = ModelEmbedder(script(first, (actor.id, 0.95)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("all"))
    assert outcome.rows.rows == (("The Matrix",),)
    calls = template_calls(provider)
    assert [len(c.options) - 1 for c in calls] == [1, len(TEMPLATES)]


def test_a_confident_none_is_not_asked_again(movies, ledger):
    graph, actor = movies
    provider = ModelEmbedder(script(("none", 0.95), (actor.id, 0.95)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("all", fallback_on_none=False))
    assert isinstance(outcome, Refusal)
    assert len(template_calls(provider)) == 1


def test_widen_asks_again_over_a_larger_shortlist(movies, ledger):
    graph, actor = movies
    provider = ModelEmbedder(script((actor.id, 0.7), (actor.id, 0.95)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("widen", fallback_top=3))
    assert outcome.rows.rows == (("The Matrix",),)
    assert [len(c.options) - 1 for c in template_calls(provider)] == [1, len(TEMPLATES)]


@pytest.mark.parametrize(("verify", "served"), [(0.85, True), (0.4, False)])
def test_check_serves_an_uncertain_choice_only_if_its_result_passes(movies, ledger, verify, served):
    graph, actor = movies
    provider = ModelEmbedder(script((actor.id, 0.7), (actor.id, 0.95), verify=verify))
    outcome = ask(QUESTION, graph, ledger, provider, settings("check"))
    assert (not isinstance(outcome, Refusal)) is served
    assert len(template_calls(provider)) == 1  # no second template choice
    assert any(qs[0].id == "verify" for _, qs in provider.decide_calls)


def test_check_still_refuses_under_its_own_floor(movies, ledger):
    graph, actor = movies
    provider = ModelEmbedder(script((actor.id, 0.5), (actor.id, 0.95), verify=0.99))
    outcome = ask(QUESTION, graph, ledger, provider, settings("check"))
    assert isinstance(outcome, Refusal)
    assert RetrievalSettings().check_min == TeachSettings().match_min


def test_without_fallback_hash_the_hashed_embedder_keeps_one_stage(movies, ledger):
    graph, actor = movies
    provider = FakeProvider(script((actor.id, 0.7), (actor.id, 0.95)))
    one = settings("all", fallback_hash=False)  # 3 templates <= 150: every template at once
    outcome = ask(QUESTION, graph, ledger, provider, one)
    assert outcome.rows.rows == (("The Matrix",),)
    assert [len(c.options) - 1 for c in template_calls(provider)] == [len(TEMPLATES)]


def test_teach_mode_keeps_its_one_stage_match():
    base = AskSettings(retrieval=RetrievalSettings(fallback="all"))
    assert teach_settings(base, TeachSettings()).retrieval.fallback == ""


def test_on_none_a_confident_none_falls_back_too(movies, ledger):
    graph, actor = movies
    provider = ModelEmbedder(script(("none", 0.95), (actor.id, 0.95)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("all"))  # the default
    assert outcome.rows.rows == (("The Matrix",),)
    assert [len(c.options) - 1 for c in template_calls(provider)] == [1, len(TEMPLATES)]


@pytest.mark.parametrize(("first", "calls"), [(0.95, 2), (0.98, 1)])
def test_below_a_shortlist_match_under_it_falls_back_too(movies, ledger, first, calls):
    graph, actor = movies
    provider = ModelEmbedder(script((actor.id, first), (actor.id, 0.99)))
    outcome = ask(QUESTION, graph, ledger, provider, settings("all", fallback_below=0.97))
    assert outcome.rows.rows == (("The Matrix",),)
    assert len(template_calls(provider)) == calls
