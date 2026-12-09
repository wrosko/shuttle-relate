"""Grammar engine and compiler on three structurally different graphs. FakeProvider only."""

import json

import pytest

from shuttle.contracts import CompiledQuery, Declined, RefusalReason
from shuttle.errors import GrammarError
from shuttle.grammar import (
    Compiled,
    Filter,
    GrammarSettings,
    Plan,
    Step,
    compile_plan,
    compile_question,
    steps_from,
)
from shuttle.graph import check_read_only, connect, read_schema, run_query, stored_values
from shuttle.providers import FakeProvider
from shuttle.text import content_tokens

BASE = {
    "expressible": 0.95,
    "missing": "none",
    "filter1": "NONE",
    "filter2": "NONE",
    "aggregate": "none",
    "order": "none",
    "limit": "all",
    "faithful": 0.95,
}


def setup(path, name):
    conn = connect(path)
    schema = read_schema(conn, name)

    def ground(kind, owner, prop, question):
        return stored_values(conn, kind, owner, prop, question, content_tokens(question))

    return conn, schema, ground


def compiled(question, path, name, script, settings=None):
    conn, schema, ground = setup(path, name)
    provider = FakeProvider({**BASE, **script})
    result = compile_question(question, schema, provider.decide, ground, settings)
    return conn, provider, result


def rows(conn, query: CompiledQuery):
    assert check_read_only(conn, query.text, dict(query.params)).ok
    return run_query(conn, query).rows


# --------------------------------------------------------------------------- compiler


def test_steps_come_from_the_schema_in_both_directions(commits_path):
    _, schema, _ = setup(commits_path, "commits")
    assert {s.key for s in steps_from(schema, "File")} == {
        "TOUCHED<Commit",
        "CO_CHANGED>File",
        "CO_CHANGED<File",
        "CO_CHANGED~File",
    }
    assert steps_from(schema, "Nope") == ()


def test_compile_one_hop_with_a_string_filter(movies_path):
    conn, schema, _ = setup(movies_path, "movies")
    plan = Plan(
        "Person",
        (Step("ACTED_IN", "out", "Movie"),),
        (Filter("n0.name", "eq", "Keanu Reeves"),),
        answer="n1.title",
        order="asc",
    )
    query = compile_plan(plan, schema)
    assert query.text == (
        "MATCH (n0:Person)-[r1:ACTED_IN]->(n1:Movie) WHERE n0.name = $v1 "
        "RETURN DISTINCT n1.title AS answer ORDER BY answer ASC"
    )
    assert query.params == {"v1": "Keanu Reeves"}
    assert rows(conn, query) == (("Speed",), ("The Matrix",))


def test_values_are_never_spliced_into_the_query(movies_path):
    conn, schema, _ = setup(movies_path, "movies")
    hostile = "x' OR 1=1 DETACH DELETE n0 //"
    plan = Plan("Person", filters=(Filter("n0.name", "contains", hostile),), answer="n0.name")
    query = compile_plan(plan, schema)
    assert hostile not in query.text and query.params["v1"] == hostile
    assert rows(conn, query) == ()


def test_temporal_filters_use_the_cast_that_matches_the_property_type(commits_path, support_path):
    conn, schema, _ = setup(commits_path, "commits")
    plan = Plan(
        "Commit", filters=(Filter("n0.day", "gte", "2024-02-01"),), aggregate="count",
        aggregate_target="n0",
    )  # fmt: skip
    query = compile_plan(plan, schema)
    assert "n0.day >= date($v1)" in query.text
    assert rows(conn, query) == ((1,),)

    conn, schema, _ = setup(support_path, "support")
    plan = Plan(
        "Ticket",
        filters=(
            Filter("n0.opened_at", "gte", "2025-02-01"),
            Filter("n0.opened_at", "lt", "2025-02-02"),
        ),
        answer="n0.key",
    )
    query = compile_plan(plan, schema)
    assert "n0.opened_at >= localdatetime($v1) AND n0.opened_at < localdatetime($v2)" in query.text
    assert rows(conn, query) == (("T-1",),)


def test_grouped_aggregate_order_and_limit(support_path):
    conn, schema, _ = setup(support_path, "support")
    plan = Plan(
        "Customer", answer="n0.tier", aggregate="avg", aggregate_target="n0.score",
        order="desc", order_by="aggregate", limit=1,
    )  # fmt: skip
    query = compile_plan(plan, schema)
    assert query.params == {"limit": 1} and query.text.endswith("LIMIT $limit")
    assert rows(conn, query) == (("gold", 4.5),)


def test_order_by_another_property_and_relationship_filter(movies_path):
    conn, schema, _ = setup(movies_path, "movies")
    plan = Plan(
        "Movie",
        (Step("ACTED_IN", "in", "Person"),),
        (Filter("r1.billing", "eq", 1),),
        answer="n0.title",
        order="desc",
        order_by="n0.released",
    )
    assert rows(conn, compile_plan(plan, schema)) == (("The Matrix",), ("Speed",))


def test_undirected_step_on_a_self_relationship(commits_path):
    conn, schema, _ = setup(commits_path, "commits")
    plan = Plan(
        "File",
        (Step("CO_CHANGED", "any", "File"),),
        (Filter("n0.path", "eq", "src/db.py"),),
        answer="n1.path",
    )
    assert rows(conn, compile_plan(plan, schema)) == (("src/app.py",),)


@pytest.mark.parametrize(
    "plan",
    [
        Plan("Nope", answer="n0.x"),
        Plan("Person", (Step("DIRECTED", "out", "Person"),), answer="n0.name"),
        Plan("Person", filters=(Filter("n0.salary", "eq", 1),), answer="n0.name"),
        Plan("Person", filters=(Filter("n0.born", "contains", "19"),), answer="n0.name"),
        Plan("Person", aggregate="avg", aggregate_target="n0.name"),
        Plan("Person", aggregate="count", aggregate_target="n9"),
        Plan("Person"),
        Plan("Person", answer="n0.name", limit=0),
    ],
)
def test_a_plan_that_does_not_fit_the_schema_is_an_error(movies_path, plan):
    _, schema, _ = setup(movies_path, "movies")
    with pytest.raises(GrammarError):
        compile_plan(plan, schema)


# --------------------------------------------------------------------------- engine


def test_engine_compiles_a_one_hop_question_on_movies(movies_path):
    conn, provider, result = compiled(
        "Which movies did Keanu Reeves act in?",
        movies_path,
        "movies",
        {
            "start": "Person",
            "step1": "ACTED_IN>Movie",
            "step2": "STOP",
            "filter1": "n0.name",
            "answer": "n1.title",
            "value1": "is: Keanu Reeves",
        },
    )
    assert isinstance(result, Compiled)
    assert sorted(rows(conn, result.query)) == [("Speed",), ("The Matrix",)]
    assert result.plan.filters == (Filter("n0.name", "eq", "Keanu Reeves"),)
    # scope, two steps, shape, values, verify: six calls, each a deterministic JSON state
    assert len(provider.decide_calls) == 6
    first_state = json.loads(provider.decide_calls[0][0])
    assert list(first_state) == ["task", "question", "schema"]
    assert "Movie" in first_state["schema"]
    value_question = provider.decide_calls[4][1][0]
    assert "is: Keanu Reeves" in value_question.option_ids
    assert value_question.option_ids[-1] == "NONE_OF_THESE"


def test_engine_state_is_identical_across_runs(movies_path):
    script = {"start": "Movie", "step1": "STOP", "answer": "n0.title"}
    _, first, _ = compiled("List all movie titles", movies_path, "movies", script)
    _, second, _ = compiled("List all movie titles", movies_path, "movies", script)
    assert [c[0] for c in first.decide_calls] == [c[0] for c in second.decide_calls]
    assert first.decide_calls[0][1] == second.decide_calls[0][1]


def test_engine_counts_with_a_date_filter_on_commits(commits_path):
    conn, _, result = compiled(
        "How many commits were made since 2024-02-01?",
        commits_path,
        "commits",
        {
            "start": "Commit",
            "step1": "STOP",
            "filter1": "n0.day",
            "answer": "NONE",
            "aggregate": "count",
            "op1": "gte",
            "aggregate_target": "n0",
            "value1": "2024-02-01",
        },
    )
    assert isinstance(result, Compiled)
    assert result.query.params == {"v1": "2024-02-01"}
    assert "date($v1)" in result.query.text
    assert rows(conn, result.query) == ((1,),)


def test_engine_two_filters_enum_and_datetime_on_support(support_path):
    conn, provider, result = compiled(
        "Which open tickets were opened before 2025-02-03?",
        support_path,
        "support",
        {
            "start": "Ticket",
            "step1": "STOP",
            "filter1": "n0.status",
            "filter2": "n0.opened_at",
            "answer": "n0.key",
            "op2": "lt",
            "value1": "is: open",
            "value2": "2025-02-03",
        },
    )
    assert isinstance(result, Compiled)
    assert "localdatetime($v2)" in result.query.text
    assert rows(conn, result.query) == (("T-1",),)
    # an enumerated property offers every stored value without touching the graph
    value1 = next(q for q in provider.decide_calls[4][1] if q.id == "value1")
    assert value1.option_ids == ("is: closed", "is: open", "NONE_OF_THESE")


def test_engine_grouped_average_on_support(support_path):
    conn, _, result = compiled(
        "What is the average score per tier, highest first?",
        support_path,
        "support",
        {
            "start": "Customer",
            "step1": "STOP",
            "answer": "n0.tier",
            "aggregate": "avg",
            "order": "desc",
            "aggregate_target": "n0.score",
            "order_by": "aggregate",
        },
    )
    assert isinstance(result, Compiled)
    assert rows(conn, result.query) == (("gold", 4.5), ("free", 2.25))


def refusal(question, path, name, script, settings=None) -> Declined:
    _, _, result = compiled(question, path, name, script, settings)
    assert isinstance(result, Declined)
    return result


def test_engine_refuses_what_the_grammar_cannot_express(movies_path):
    declined = refusal(
        "Which people acted in no movie?", movies_path, "movies",
        {"missing": "absence", "start": "Person"},
    )  # fmt: skip
    assert declined.reason is RefusalReason.OUT_OF_SCOPE and declined.missing == ("absence",)

    declined = refusal(
        "Who acted in and directed the same movie?", movies_path, "movies",
        {"expressible": 0.55, "start": "Person"},
    )  # fmt: skip
    assert declined.reason is RefusalReason.OUT_OF_SCOPE
    assert "p(expressible)=0.55" in declined.detail


def test_engine_refuses_missing_data(support_path):
    for script in ({"missing": "missing_data", "start": "Customer"}, {"start": "NONE"}):
        declined = refusal("What is Acme's revenue?", support_path, "support", script)
        assert declined.reason is RefusalReason.MISSING_SCHEMA


def test_engine_refuses_an_ungrounded_value(movies_path):
    script = {"start": "Person", "step1": "STOP", "filter1": "n0.name", "answer": "n0.born"}
    declined = refusal(
        "When was Keanu Reeves born?", movies_path, "movies",
        {**script, "value1": "NONE_OF_THESE"},
    )  # fmt: skip
    assert declined.reason is RefusalReason.UNGROUNDED_VALUE
    assert declined.missing == ("a value of Person.name",)

    # a numeric filter with no number in the question has nothing to offer: no model call
    script = {"start": "Person", "step1": "STOP", "filter1": "n0.born", "answer": "n0.name"}
    declined = refusal(
        "Who was born in the sixties?", movies_path, "movies", {**script, "op1": "gte"}
    )
    assert declined.reason is RefusalReason.UNGROUNDED_VALUE


def test_engine_refuses_low_confidence_and_declined_decisions(commits_path):
    declined = refusal("List file paths", commits_path, "commits", {"start": ("File", 0.2)})
    assert declined.reason is RefusalReason.LOW_CONFIDENCE and "start" in declined.detail
    declined = refusal("List file paths", commits_path, "commits", {"start": None})
    assert declined.reason is RefusalReason.LOW_CONFIDENCE


def test_engine_refuses_a_query_not_judged_faithful(commits_path):
    script = {"start": "File", "step1": "STOP", "answer": "n0.path", "faithful": 0.3}
    declined = refusal("List python file paths", commits_path, "commits", script)
    assert declined.reason is RefusalReason.LOW_CONFIDENCE and "p=0.30" in declined.detail
    # with verification off the same decisions compile
    _, provider, result = compiled(
        "List python file paths", commits_path, "commits", script, GrammarSettings(verify=False)
    )
    assert isinstance(result, Compiled)
    assert all(q.id != "faithful" for _, qs in provider.decide_calls for q in qs)


def test_engine_respects_max_hops_and_max_filters(movies_path):
    _, provider, result = compiled(
        "List people",
        movies_path,
        "movies",
        {"start": "Person", "answer": "n0.name"},
        GrammarSettings(max_hops=0, max_filters=1),
    )
    assert isinstance(result, Compiled)
    asked = [q.id for _, qs in provider.decide_calls for q in qs]
    assert "step1" not in asked and "filter2" not in asked
