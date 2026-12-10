"""A stored query is served for another question only with values the data holds for it.

Off-script QA (NTSB): a query taught for "How many accidents happened in Alaska?" stores the
state as the code AK, which that question does not state, so the value was kept as a constant
and served for Texas, Florida and Washington; the same happened to IMC for "visual" weather
and to a row limit of 10 for "top 3". FakeProvider only; tmp_path stores.
"""

import dataclasses

import pytest

from shuttle import teach
from shuttle.contracts import EVIDENCE_REUSE_FAILED, LOW, MEDIUM, Answer, Declined, RefusalReason
from shuttle.graph import TemplateStore
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider
from shuttle.registry import match
from shuttle.registry.match import hard_coded
from shuttle.registry.parse import applied, compared_field
from shuttle.registry.register import build_template

STATES = [  # more states than the schema lists in full, so their codes are not enumerated
    ("AK", "ALASKA"), ("TX", "TEXAS"), ("FL", "FLORIDA"), ("CA", "CALIFORNIA"),
    ("WA", "WASHINGTON"), ("AL", "ALABAMA"), ("AZ", "ARIZONA"), ("CO", "COLORADO"),
    ("GA", "GEORGIA"), ("ID", "IDAHO"), ("MT", "MONTANA"), ("NV", "NEVADA"), ("OR", "OREGON"),
    ("UT", "UTAH"),
]  # fmt: skip
ACCIDENTS = {"AK": 4, "TX": 6, "FL": 3}


@pytest.fixture
def aviation(tmp_path):
    import relate

    path = tmp_path / "aviation.rl"
    conn = relate.connect(database=str(path))
    for code, name in STATES:  # names padded, as the NTSB table holds them
        conn.execute("CREATE (:states {state: $code, name: $name})", {"code": code,
                     "name": name.ljust(30)})  # fmt: skip
    number = 0
    for code, count in ACCIDENTS.items():
        for kind, weather in [("ACC", "VMC")] * count + [("INC", "IMC"), ("ACC", "IMC")]:
            number += 1
            conn.execute(
                "MATCH (s:states {state: $code}) CREATE (:events {ev_id: $id, ev_type: $kind, "
                "wx_cond_basic: $weather})-[:EV_STATE]->(s)",
                {"code": code, "id": f"E{number}", "kind": kind, "weather": weather},
            )
    conn.close()
    graph = open_graph(path, notes=False)
    yield graph
    graph.conn.close()


ALASKA = "How many accidents happened in Alaska?"
TEXAS = "How many accidents happened in Texas?"
BY_STATE = (
    "MATCH (e:events)-[:EV_STATE]->(s:states) WHERE s.state = 'AK' AND e.ev_type = 'ACC' "
    "RETURN count(e) AS accidents"
)


def decisions(**scripted):
    """Scripted decisions by question id ("-" as "_"); answerable and verify pass unless
    scripted otherwise; a callable gets the decision question."""

    def decide(state, question):
        default = {"answerable": 0.9, "verify": 0.9}.get(question.id)
        value = scripted.get(question.id.replace("-", "_"), default)
        return value(question) if callable(value) else value

    return decide


def teach_query(graph, ledger, question, query, caller):
    ran = teach.run(query, {}, question, graph, ledger, caller=caller)
    assert isinstance(ran, Answer)
    kept = teach.remember(ran.answer_id, graph, ledger, FakeProvider(decisions()))
    assert kept.served
    return ran, kept


def offered(provider, slot):
    return next(q.option_ids for _, qs in provider.decide_calls for q in qs if q.id == slot)


def test_a_value_the_template_never_stated_is_still_bound_from_the_question(aviation, ledger):
    _ran, kept = teach_query(aviation, ledger, ALASKA, BY_STATE, "n-3")
    record = TemplateStore(ledger.conn).get(kept.template_id)
    assert {p.name: (p.example, p.fixed) for p in record.parameters} == {
        "p1": ("AK", True), "p2": ("ACC", True),
    }  # fmt: skip
    provider = FakeProvider(decisions(template=kept.template_id, param_p1="TX", param_p2="ACC"))
    outcome = teach.ask(TEXAS, aviation, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.query.params == {"p1": "TX", "p2": "ACC"}
    assert outcome.rows.rows == ((ACCIDENTS["TX"] + 1,),)
    # the reading quotes the stored question as asked and names the value used now
    assert outcome.reading == f'The stored query for "{ALASKA}", run with $p1 = TX'

    # TX is offered because the states node whose name is TEXAS holds it; AK is the stored one
    assert {"AK", "TX"} <= set(offered(provider, "param-p1"))
    assert {"ACC", "INC"} <= set(offered(provider, "param-p2"))  # the whole enumeration


def test_a_question_for_a_value_not_offered_is_a_miss_not_the_stored_value(aviation, ledger):
    _ran, kept = teach_query(aviation, ledger, ALASKA, BY_STATE, "n-3")
    provider = FakeProvider(
        decisions(template=kept.template_id, param_p1="NONE_OF_THESE", param_p2="ACC")
    )
    outcome = teach.ask("How many accidents happened in Florida?", aviation, ledger, provider)
    assert isinstance(outcome, teach.Miss) and "another $p1" in outcome.detail
    # a state the data does not hold: only the stored value could be offered, so the
    # question is whether it wants that same value; no
    nowhere = FakeProvider(decisions(template=kept.template_id, param_p1=False, param_p2="ACC"))
    outcome = teach.ask("How many accidents happened in Nebraska?", aviation, ledger, nowhere)
    assert isinstance(outcome, teach.Miss) and "another $p1" in outcome.detail


def test_a_stored_question_that_cannot_change_a_value_asks_whether_it_is_the_same(aviation, ledger):
    query = "MATCH (s:states) WHERE s.name CONTAINS 'ALAS' RETURN s.state AS code"
    _ran, kept = teach_query(aviation, ledger, "What is the code of Alaska?", query, "n-1")
    no = FakeProvider(decisions(template=kept.template_id, param_p1=False))
    assert isinstance(teach.ask("What is the code of Texas?", aviation, ledger, no), teach.Miss)
    yes = FakeProvider(decisions(template=kept.template_id, param_p1=True))
    served = teach.ask("Which code does Alaska have?", aviation, ledger, yes)
    assert isinstance(served, Answer) and served.query.params == {"p1": "ALAS"}


def test_a_row_limit_follows_the_number_the_question_states(aviation, ledger):
    query = (
        "MATCH (e:events)-[:EV_STATE]->(s:states) RETURN s.state AS state, count(e) AS n "
        "ORDER BY n DESC LIMIT 10"
    )
    _ran, kept = teach_query(aviation, ledger, "Which states had the most events?", query, "a")
    unchanged = FakeProvider(decisions(template=kept.template_id))
    served = teach.ask("Which states saw the most events?", aviation, ledger, unchanged)
    assert served.query.params == {"p1": 10}  # no number in the question: nothing asked
    assert unchanged.decide_calls[-1][1][0].id == "template"
    three = FakeProvider(decisions(template=kept.template_id, param_p1="3"))
    served = teach.ask("Show me the top 3 states by events", aviation, ledger, three)
    assert served.query.params == {"p1": 3} and len(served.rows.rows) == 3
    assert set(offered(three, "param-p1")) == {"3", "10", "NONE_OF_THESE"}


def test_a_wording_the_agent_reworked_is_not_repeated_with_the_rejected_values(aviation, ledger):
    _ran, kept = teach_query(aviation, ledger, ALASKA, BY_STATE, "n-3")
    wrong = FakeProvider(decisions(template=kept.template_id, param_p1="AK", param_p2="ACC"))
    served = teach.ask(TEXAS, aviation, ledger, wrong)
    assert served.query.params["p1"] == "AK"  # a wrong binding the model chose
    # the agent does not take it: it runs and teaches its own query for the same question
    teach_query(aviation, ledger, TEXAS, BY_STATE.replace("'AK'", "'TX'"), "m-2")
    again = FakeProvider(decisions(template=kept.template_id, param_p1="TX", param_p2="ACC"))
    outcome = teach.ask(TEXAS, aviation, ledger, again)
    assert isinstance(outcome, Answer) and outcome.query.params["p1"] == "TX"
    assert again.decide_calls  # not an exact repeat of the rejected answer


def test_a_query_that_holds_its_value_as_text_is_not_served_for_another_value(aviation, ledger):
    query = (
        "MATCH (e:events)-[:EV_STATE]->(s:states) WHERE trim(s.name) = 'ALASKA' "
        "RETURN count(DISTINCT e) AS accidents"
    )
    record, _ = build_template(ALASKA, query, {}, aviation.schema, literals=True)
    assert record.parameters == ()  # the reader leaves a function-wrapped literal as text
    assert hard_coded(record, TEXAS) == "ALASKA" and hard_coded(record, ALASKA) == ""
    _ran, kept = teach_query(aviation, ledger, ALASKA, query, "a")
    provider = FakeProvider(decisions(template=kept.template_id))
    assert isinstance(teach.ask(TEXAS, aviation, ledger, provider), teach.Miss)


def test_a_failed_check_of_another_wording_blames_the_reuse_not_the_template(aviation, ledger):
    _ran, kept = teach_query(aviation, ledger, ALASKA, BY_STATE, "n-3")
    doubtful = FakeProvider(
        decisions(template=(kept.template_id, 0.92), param_p1="AK", param_p2="ACC", verify=0.1)
    )
    outcome = teach.ask(TEXAS, aviation, ledger, doubtful)
    assert isinstance(outcome, teach.Miss) and "cross-check" in outcome.detail
    record = TemplateStore(ledger.conn).get(kept.template_id)
    assert record.trust == MEDIUM  # still served: it answers Alaska, as checked
    failed = [e for e in record.evidence if e.kind == EVIDENCE_REUSE_FAILED]
    assert len(failed) == 1 and TEXAS in failed[0].note and '$p1 = "AK"' in failed[0].note
    # a failed check on the question it was taught for does demote it
    own = FakeProvider(  # Alaska: AK is the only state value offered, so a yes/no on it
        decisions(template=(kept.template_id, 0.92), param_p1=True, param_p2="ACC", verify=0.1)
    )
    settings = AskSettings()
    settings = dataclasses.replace(
        settings, registry=dataclasses.replace(settings.registry, exact_repeats=False)
    )
    assert isinstance(teach.ask(ALASKA, aviation, ledger, own, settings), teach.Miss)
    assert TemplateStore(ledger.conn).get(kept.template_id).trust == LOW


# ------------------------------------------------- values from the question's words, as stored

# Live NTSB run: a query taught as `trim(s.name) = $name` with "ALASKA" was served for Texas
# with "Texas" (the question's spelling); the exact comparison matched nothing and memory
# served 0 accidents. The reader cannot place a function-wrapped field, so the value came from
# the question's words; it is now bound as the data holds it.
BY_NAME = (
    "MATCH (e:events)-[:EV_STATE]->(s:states) WHERE trim(s.name) = $name "
    "RETURN count(DISTINCT e) AS accidents"
)
TEXAS_EVENTS = ACCIDENTS["TX"] + 2  # every event, both weathers


def teach_with(graph, ledger, question, query, params, caller):
    ran = teach.run(query, params, question, graph, ledger, caller=caller)
    assert isinstance(ran, Answer) and ran.rows.rows[0][0] > 0
    kept = teach.remember(ran.answer_id, graph, ledger, FakeProvider(decisions()))
    assert kept.served
    return TemplateStore(ledger.conn).get(kept.template_id)


def test_a_value_from_the_question_is_bound_as_the_data_spells_it(aviation, ledger):
    record = teach_with(aviation, ledger, ALASKA, BY_NAME, {"name": "ALASKA"}, "analyst-d")
    [spec] = record.parameters
    assert (spec.role, spec.fixed, spec.type) == ("other", False, "STRING")
    provider = FakeProvider(decisions(template=record.id, param_name="Texas"))
    outcome = teach.ask(TEXAS, aviation, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.query.params == {"name": "TEXAS"}
    assert outcome.rows.rows == ((TEXAS_EVENTS,),)
    # lower case and extra spaces in the question resolve the same way
    spaced = FakeProvider(decisions(template=record.id, param_name="texas"))
    outcome = teach.ask("how many accidents happened in texas ?", aviation, ledger, spaced)
    assert isinstance(outcome, Answer) and outcome.query.params == {"name": "TEXAS"}


def test_the_comparison_functions_are_applied_to_the_stored_value(aviation, ledger):
    query = BY_NAME.replace("trim(s.name) = $name", "$name = toLower(trim(s.name))")
    record = teach_with(aviation, ledger, ALASKA, query, {"name": "alaska"}, "analyst-d")
    provider = FakeProvider(decisions(template=record.id, param_name="Texas"))
    outcome = teach.ask(TEXAS, aviation, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.query.params == {"name": "texas"}
    assert outcome.rows.rows == ((TEXAS_EVENTS,),)


def test_a_value_the_data_does_not_hold_is_not_served_as_an_empty_answer(aviation, ledger):
    record = teach_with(aviation, ledger, ALASKA, BY_NAME, {"name": "ALASKA"}, "analyst-d")
    provider = FakeProvider(decisions(template=record.id, param_name="Atlantis"))
    outcome = teach.ask("How many accidents happened in Atlantis?", aviation, ledger, provider)
    assert isinstance(outcome, teach.Miss)
    assert "holds no states.name" in outcome.detail and '"Atlantis"' in outcome.detail


def fill(graph, query, params, question, ground, **scripted):
    record, _ = build_template(ALASKA, query, params, graph.schema)
    return match.fill_parameters(
        question,
        record,
        graph.schema,
        FakeProvider(decisions(**scripted)).decide,
        ground,
        match.RegistrySettings(),
    )


def test_several_stored_spellings_of_one_value_bind_none_of_them(aviation):
    asked = []

    def ground(kind, owner, prop, text):
        asked.append((kind, owner, prop, text))
        return ("TEXAS", "Texas ", "WEST TEXAS", "TX")

    filled = fill(aviation, BY_NAME, {"name": "ALASKA"}, TEXAS, ground, param_name="Texas")
    assert isinstance(filled, Declined) and filled.reason == RefusalReason.UNGROUNDED_VALUE
    assert "several states.name" in filled.detail
    assert asked == [("node", "states", "name", "Texas")]
    # without trim the two spellings are two different values too; with it, one: bound
    one = fill(aviation, BY_NAME, {"name": "ALASKA"}, TEXAS, lambda *a: ("TEXAS", "TEXAS  "),
               param_name="Texas")  # fmt: skip
    assert one == {"name": "TEXAS"}


def test_numbers_dates_and_short_search_terms_are_not_looked_up(aviation):
    def ground(*args):
        raise AssertionError(f"no lookup expected: {args}")

    sized = "MATCH (s:states) WHERE size(trim(s.name)) = $n RETURN count(s) AS states"
    assert fill(aviation, sized, {"n": 6}, "How many states have 5 letters?", ground,
                param_n="5") == {"n": 5}  # fmt: skip
    prefix = "MATCH (s:states) WHERE trim(s.name) STARTS WITH $p RETURN count(s) AS states"
    assert fill(aviation, prefix, {"p": "AL"}, "How many states start with Ne?", ground,
                param_p="Ne") == {"p": "Ne"}  # fmt: skip


# Live NTSB run 2 (this change): taught as `s.name STARTS WITH $name` with "ALASKA" (the names
# are padded), memory served 0 rows for "Texas", "california" and "Atlantis".
BY_PREFIX = (
    "MATCH (e:events)-[:EV_STATE]->(s:states) WHERE s.name STARTS WITH $name "
    "RETURN count(DISTINCT e) AS accidents"
)


def test_a_text_search_binds_a_whole_stored_value_and_declines_one_the_data_lacks(aviation, ledger):
    record = teach_with(aviation, ledger, ALASKA, BY_PREFIX, {"name": "ALASKA"}, "analyst-d")
    [spec] = record.parameters
    assert (spec.role, spec.operator) == ("compare", "STARTS WITH")
    provider = FakeProvider(decisions(template=record.id, param_name="Texas"))
    outcome = teach.ask(TEXAS, aviation, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.query.params == {"name": "TEXAS"}
    assert outcome.rows.rows == ((TEXAS_EVENTS,),)
    nowhere = FakeProvider(decisions(template=record.id, param_name="Atlantis"))
    outcome = teach.ask("How many accidents happened in Atlantis?", aviation, ledger, nowhere)
    assert isinstance(outcome, teach.Miss) and "holds no states.name" in outcome.detail


def test_a_search_term_that_is_part_of_a_stored_value_is_kept_as_written(aviation):
    contains = "MATCH (s:states) WHERE s.name CONTAINS $p RETURN count(s) AS states"
    question = "How many states have ALAS in their name?"
    stored = ("ALASKA" + " " * 24,)
    assert fill(aviation, contains, {"p": "ARIZ"}, question, lambda *a: stored,
                param_p="ALAS") == {"p": "ALAS"}  # fmt: skip
    whole = fill(aviation, contains, {"p": "ARIZ"}, "States named alaska?", lambda *a: stored,
                 param_p="alaska")  # fmt: skip
    assert whole == {"p": "ALASKA"}  # a whole stored value, without its padding


def test_the_field_a_parameter_is_compared_with_is_read_through_string_functions():
    assert compared_field(BY_NAME, "name") == ("states", "name", ("trim",), "=")
    reversed_ = "MATCH (s:states) WHERE $n = toUpper(ltrim(s.name)) RETURN s"
    assert compared_field(reversed_, "n") == ("states", "name", ("toUpper", "ltrim"), "=")
    assert compared_field("MATCH (s:states) WHERE s.state <> $c RETURN s", "c") == (
        "states", "state", (), "<>"
    )  # fmt: skip
    assert compared_field(BY_PREFIX, "name") == ("states", "name", (), "STARTS WITH")
    assert compared_field("MATCH (s:states) WHERE trim(s.name) CONTAINS $n RETURN s", "n") == (
        "states", "name", ("trim",), "CONTAINS"
    )  # fmt: skip
    for text in (
        "MATCH (s:states) WHERE s.name = toUpper($n) RETURN s",  # the parameter is wrapped
        "MATCH (s:states) WHERE trim(s.name) IN $n RETURN s",
        "MATCH (s:states) WHERE $n STARTS WITH s.name RETURN s",
        "MATCH (s:states) WHERE size(trim(s.name)) = $n RETURN s",
        "MATCH (s) WHERE trim(s.name) = $n RETURN s",  # no label for s
    ):
        assert compared_field(text, "n") is None, text
    assert applied("  Texas ", ("toLower", "trim")) == "texas"
