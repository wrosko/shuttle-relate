import pytest

from shuttle.contracts import (
    Answer,
    AnswerStatus,
    CompiledQuery,
    DecisionQuestion,
    DecisionResult,
    DecisionType,
    GenerationResult,
    Method,
    Option,
    Prompt,
    QueryRows,
    QuerySource,
    QueryTarget,
    Question,
    Refusal,
    RefusalReason,
    Usage,
)
from shuttle.errors import LedgerError
from shuttle.graph.ledger import Ledger
from shuttle.providers import FakeProvider
from shuttle.providers.base import local_answer

QUESTION = Question("Which movies did Keanu Reeves act in?", "movies")
START = DecisionQuestion(
    "start", DecisionType.CHOICE, "Which label?", (Option("Person", "people"), Option("Movie"))
)
IN_SCOPE = DecisionQuestion("in_scope", DecisionType.NOUL, "Can the schema answer this?")
ONLY = DecisionQuestion("step2", DecisionType.CHOICE, "Next hop", (Option("STOP"),))
QUERY = CompiledQuery(
    "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) RETURN m.title AS title",
    {"name": "Keanu Reeves", "limit": 5},
    template_id="tpl-1",
)
ROWS = QueryRows(("title",), (("The Matrix",), ("Speed",)))


def _decide(ledger, question=QUESTION, state="state", choice="Person"):
    fake = FakeProvider({"start": (choice, 0.75), "in_scope": 0.9})
    asked = (START, IN_SCOPE)
    return ledger.record_decisions(question, state, asked, fake.decide(state, asked))


def _answered(ledger, question=QUESTION, state="state"):
    records = _decide(ledger, question, state)
    ids = tuple(r.id for r in records)
    query = ledger.record_query(question, QUERY, ids)
    answer = ledger.record_answer(Answer(question, QUERY, ROWS, ids), query_id=query.id)
    return records, query, answer


def test_decision_records_keep_options_choice_probability_model_and_cost(ledger):
    result = DecisionResult(
        answers=(
            FakeProvider({"start": ("Movie", 0.7)}).decide("s", (START,)).answers[0],
            FakeProvider({"in_scope": 0.25}).decide("s", (IN_SCOPE,)).answers[0],
            local_answer(ONLY),
        ),
        model="google/gemini-decision-1",
        backend="openrouter",
        cost_usd=0.0004,
        latency_s=1.5,
        usage=Usage(input_tokens=300, output_tokens=4),
    )
    records = ledger.record_decisions(QUESTION, "s", (START, IN_SCOPE, ONLY), result)
    stored = list(ledger.iter_decisions())
    assert [r.id for r in stored] == [r.id for r in records]
    assert stored == [ledger.get_decision(r.id) for r in records]
    start, scope, only = stored
    assert (start.slot, start.kind, start.choice) == ("start", "choice", "Movie")
    assert start.options == ("Person", "Movie") and start.probability == 0.7
    assert (start.model, start.backend) == ("google/gemini-decision-1", "openrouter")
    assert start.key == START.key("s") and start.question_id == QUESTION.id
    assert start.usage == Usage(input_tokens=300, output_tokens=4)
    assert (scope.choice, scope.value) == ("false", 0.25)
    assert dict(scope.probabilities) == {"true": 0.25, "false": 0.75}
    # the call's cost is split over the answers a model produced; local answers are free
    assert start.cost_usd == pytest.approx(0.0002) and scope.cost_usd == pytest.approx(0.0002)
    assert (only.method, only.cost_usd, only.model, only.latency_s) == (Method.LOCAL, 0.0, "", 0.0)
    assert sum(r.cost_usd for r in stored) == pytest.approx(result.cost_usd)
    assert [r.seq for r in stored] == [1, 2, 3] and all(r.at.endswith("+00:00") for r in stored)
    assert all(r.effective and r.supersedes is None for r in stored)


def test_generation_is_recorded_as_a_decision_with_usage(ledger):
    prompt = Prompt("instructions + schema", "Question: ...")
    schema = {"type": "object"}
    result = GenerationResult(
        data={"cypher": "RETURN 1", "params": []},
        text="{}",
        model="claude-haiku-5-5",
        backend="anthropic",
        cost_usd=0.00007,
        latency_s=2.0,
        usage=Usage(30, 80, 1500, 0),
    )
    record = ledger.record_generation(QUESTION, prompt, schema, result)
    stored = ledger.get_decision(record.id)
    assert stored == record
    assert (stored.kind, stored.slot, stored.key) == ("generate", "generate", prompt.key(schema))
    assert stored.choice == '{"cypher": "RETURN 1", "params": []}'
    assert stored.usage.cache_read_input_tokens == 1500 and stored.value == "end_turn"
    refused = GenerationResult(None, "", "claude-haiku-5-5", "anthropic", stop_reason="refusal")
    assert ledger.record_generation(QUESTION, prompt, schema, refused).choice is None


def test_question_is_stored_once(ledger):
    _decide(ledger)
    _decide(ledger, state="second run")
    rows = ledger.conn.execute("MATCH (q:Question) RETURN q.text AS text, q.graph AS g").data()
    assert rows == [{"text": QUESTION.text, "g": "movies"}]
    assert len(list(ledger.iter_decisions(question_id=QUESTION.id))) == 4
    assert list(ledger.iter_decisions(question_id="other")) == []


def test_query_and_answer_are_linked_to_question_and_decisions(ledger):
    records, query, answer = _answered(ledger)
    ids = tuple(sorted(r.id for r in records))
    stored = ledger.get_query(query.id)
    assert stored == query.__class__(**{**query.__dict__, "decision_ids": ids})
    assert stored.params == {"name": "Keanu Reeves", "limit": 5}
    assert stored.target == QueryTarget("relate", "cypher") and stored.template_id == "tpl-1"
    assert stored.source is QuerySource.GRAMMAR and stored.question_id == QUESTION.id
    assert answer.status is AnswerStatus.ANSWERED and answer.query_id == query.id
    assert (answer.row_count, answer.columns) == (2, ("title",))
    assert answer.decision_ids == ids and answer.question_text == QUESTION.text
    assert answer.stale and answer.recompiled_from is None
    links = ledger.conn.execute(
        "MATCH (q:Question)-[:COMPILED_TO]->(x:Query)<-[:PRODUCED]-(d:Decision) "
        "WHERE (q)-[:HAS_DECISION]->(d) RETURN count(d) AS n"
    ).data()
    assert links == [{"n": 2}]


def test_refusal_is_recorded_with_its_reason(ledger):
    records = _decide(ledger)
    refusal = Refusal(
        QUESTION,
        RefusalReason.MISSING_SCHEMA,
        "the graph has no ratings",
        missing=("Movie.rating",),
        decision_ids=(records[1].id,),
    )
    stored = ledger.record_answer(refusal)
    assert stored.status is AnswerStatus.REFUSED and stored.query_id is None
    assert (stored.refusal_reason, stored.detail) == ("missing_schema", "the graph has no ratings")
    assert stored.decision_ids == (records[1].id,) and stored.row_count == 0
    assert [a.id for a in ledger.iter_answers()] == [stored.id]


def test_correction_supersedes_and_never_deletes(ledger):
    records = _decide(ledger)
    before = ledger.conn.execute("MATCH (d:Decision) RETURN count(d) AS n").data()[0]["n"]
    correction = ledger.record_correction(records[0].id, "Movie", by="reviewer", note="wrong end")
    after = ledger.conn.execute("MATCH (d:Decision) RETURN count(d) AS n").data()[0]["n"]
    assert (before, after) == (2, 3)
    assert (correction.method, correction.choice, correction.probability) == (
        Method.HUMAN,
        "Movie",
        1.0,
    )
    assert (correction.by, correction.note) == ("reviewer", "wrong end")
    assert correction.supersedes == records[0].id and correction.effective
    assert (correction.slot, correction.key, correction.options) == (
        records[0].slot,
        records[0].key,
        records[0].options,
    )
    assert (correction.cost_usd, correction.model) == (0.0, "")
    original = ledger.get_decision(records[0].id)
    assert original.choice == "Person" and original.probability == 0.75
    assert original.superseded_by == correction.id and not original.effective
    everything = list(ledger.iter_decisions())
    effective = list(ledger.iter_decisions(effective_only=True))
    assert [r.id for r in everything] == [records[0].id, records[1].id, correction.id]
    assert [r.id for r in effective] == [records[1].id, correction.id]


def test_a_second_correction_supersedes_the_first_correction(ledger):
    records = _decide(ledger)
    first = ledger.record_correction(records[0].id, "Movie", by="a")
    second = ledger.record_correction(records[0].id, "Person", by="b")
    assert second.supersedes == first.id
    assert ledger.get_decision(first.id).superseded_by == second.id
    assert ledger.get_decision(records[0].id).superseded_by == first.id
    effective = [r.id for r in ledger.iter_decisions(effective_only=True)]
    assert effective == [records[1].id, second.id]


def test_correction_must_name_a_real_decision_and_a_real_option(ledger):
    records = _decide(ledger)
    with pytest.raises(LedgerError, match="no decision with id 'missing'"):
        ledger.record_correction("missing", "Movie", by="a")
    with pytest.raises(LedgerError, match="'Robot' is not an option"):
        ledger.record_correction(records[0].id, "Robot", by="a")
    assert len(list(ledger.iter_decisions())) == 2


def test_affected_answers_follow_used_and_produced_links(ledger):
    records, _, answer = _answered(ledger)
    other_question = Question("How many movies are there?", "movies")
    other_records, _, other_answer = _answered(ledger, other_question, "other state")
    # a third answer reuses the first question's query without listing its decisions
    reuse = Question("What has Keanu Reeves been in?", "movies")
    reused = ledger.record_answer(
        Answer(reuse, QUERY, ROWS), query_id=ledger.get_answer(answer.id).query_id
    )
    affected = ledger.affected_answers(records[0].id)
    assert {a.id for a in affected} == {answer.id, reused.id}
    assert {a.question_text for a in affected} == {QUESTION.text, reuse.text}
    assert [a.id for a in ledger.affected_answers(other_records[1].id)] == [other_answer.id]
    with pytest.raises(LedgerError, match="no decision"):
        ledger.affected_answers("missing")


def test_affected_answers_work_from_either_end_of_a_correction_and_track_recompiles(ledger):
    records, _, answer = _answered(ledger)
    correction = ledger.record_correction(records[0].id, "Movie", by="reviewer")
    assert [a.id for a in ledger.affected_answers(correction.id)] == [answer.id]
    assert [a.id for a in ledger.affected_answers(records[0].id)] == [answer.id]
    assert ledger.affected_answers(correction.id)[0].stale

    new_ids = (correction.id, records[1].id)
    new_query = ledger.record_query(QUESTION, QUERY, new_ids)
    recompiled = ledger.record_answer(
        Answer(QUESTION, QUERY, ROWS, new_ids), query_id=new_query.id, recompiled_from=answer.id
    )
    assert recompiled.recompiled_from == answer.id and recompiled.stale
    by_id = {a.id: a for a in ledger.affected_answers(records[0].id)}
    assert set(by_id) == {answer.id, recompiled.id}
    assert by_id[answer.id].recompiled_by == recompiled.id and not by_id[answer.id].stale
    assert len(list(ledger.iter_answers())) == 2  # the old answer is kept


def test_links_to_unknown_records_are_rejected(ledger):
    with pytest.raises(LedgerError, match="no decision with id 'nope'"):
        ledger.record_query(QUESTION, QUERY, ("nope",))
    with pytest.raises(LedgerError, match="no query with id 'nope'"):
        ledger.record_answer(Answer(QUESTION, QUERY, ROWS), query_id="nope")
    with pytest.raises(LedgerError, match="no answer with id 'nope'"):
        ledger.record_answer(Answer(QUESTION, QUERY, ROWS), recompiled_from="nope")
    assert list(ledger.iter_answers()) == []


def test_hostile_text_is_stored_as_data(ledger):
    text = "x'}) MATCH (n) DETACH DELETE n //"
    question = Question(text, "g")
    records = _decide(ledger, question, state=text)
    ledger.record_correction(records[0].id, "Movie", by=text, note=text)
    stored = list(ledger.iter_decisions())
    assert len(stored) == 3 and stored[-1].by == text and stored[-1].note == text
    rows = ledger.conn.execute("MATCH (q:Question) RETURN q.text AS text").data()
    assert rows == [{"text": text}]


def test_ledger_persists_and_reopens_read_only_for_replay(tmp_path):
    path = tmp_path / "shipped.rl"
    ledger = Ledger.open(path)
    records, _, answer = _answered(ledger)
    ledger.record_correction(records[0].id, "Movie", by="reviewer")
    ledger.close()

    shipped = Ledger.open(path, read_only=True)
    assert [r.seq for r in shipped.iter_decisions()] == [1, 2, 3]
    assert [a.id for a in shipped.iter_answers()] == [answer.id]
    with pytest.raises(LedgerError):
        shipped.record_question(Question("new", "g"))
    shipped.close()

    reopened = Ledger.open(path)
    more = _decide(reopened, state="later")
    assert [r.seq for r in more] == [4, 5]
    reopened.close()


def test_replay_reproduces_a_recorded_run_end_to_end(ledger):
    """Record decisions with one provider, then replay them with no provider behind it."""
    from shuttle.providers import ReplayProvider

    _decide(ledger, state="run 1", choice="Movie")
    replay = ReplayProvider(ledger.iter_decisions())
    result = replay.decide("run 1", (START, IN_SCOPE))
    assert [(a.choice, a.method) for a in result.answers] == [
        ("Movie", Method.REPLAY),
        ("true", Method.REPLAY),
    ]
    assert result.answers[0].probability == 0.75
