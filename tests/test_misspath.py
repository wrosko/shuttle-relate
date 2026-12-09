"""The miss path end to end on tmp stores: writers, checks, repair, agreement, ambiguity and
`resolve`, trust as evidence, contradiction, replay. FakeProvider only."""

import pytest
import relate

from shuttle.contracts import (
    EVIDENCE_AGREEMENT,
    EVIDENCE_CONTRADICTION,
    EVIDENCE_CORRECTION,
    HIGH,
    LOW,
    MEDIUM,
    Ambiguous,
    Answer,
    AnswerStatus,
    Evidence,
    Method,
    Refusal,
    RefusalReason,
)
from shuttle.errors import ConfigError, ShuttleError
from shuttle.graph import TemplateStore
from shuttle.misspath import WriterSettings, writer
from shuttle.misspath.prompt import describe_schema, parse_output, typed
from shuttle.pipeline import (
    AskSettings,
    correct,
    explain,
    open_graph,
    replay,
    resolve,
    settings_from_json,
    settings_json,
)
from shuttle.pipeline import ask as pipeline_ask
from shuttle.providers import FakeProvider
from shuttle.registry import RegistrySettings
from shuttle.trust import assess, drift

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
SETTINGS = AskSettings(writer=WriterSettings())
DIRECTOR = "Who directed The Matrix?"
DIRECTED_1 = "MATCH (p:Person)-[:DIRECTED]->(m:Movie {title: $title}) RETURN p.name AS director"
DIRECTED_2 = "MATCH (m:Movie)<-[:DIRECTED]-(d:Person) WHERE m.title = $t RETURN d.name AS name"
FILMS = "Which movies is Keanu Reeves in?"
FILMS_1 = "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) RETURN m.title AS title"
FILMS_2 = (
    "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) "
    "RETURN m.title AS title, m.released AS released ORDER BY released LIMIT 1"
)
FILMS_WIDE = (
    "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) "
    "RETURN m.released AS released, m.title AS title"
)


def out(cypher, reading="I read this as a test.", answerable=True, missing="", **params):
    kinds = {str: "string", int: "integer", float: "float", bool: "boolean"}
    return {
        "answerable": answerable,
        "reading": reading,
        "missing": missing,
        "cypher": cypher,
        "params": [{"name": k, "value": str(v), "type": kinds[type(v)]} for k, v in params.items()],
    }


def writers(primary, second=None):
    """A generation script: the output for each model, a list meaning first turn then repair."""

    def generate(prompt):
        scripted = primary if prompt.model == OPUS else second
        if isinstance(scripted, list):
            return scripted[1 if "Your earlier answer" in prompt.content else 0]
        return scripted

    return generate


def decisions(**choices):
    """Answerable by default; other decisions as scripted (callables get the state)."""

    def decide(state, question):
        scripted = choices.get(
            question.id.replace("-", "_"), 0.9 if question.id == "answerable" else None
        )
        return scripted(state) if callable(scripted) else scripted

    return decide


@pytest.fixture
def movies(movies_path):
    return open_graph(movies_path)


def ask(question, graph, ledger, provider, settings=SETTINGS, **kwargs):
    return pipeline_ask(question, graph, ledger, provider, settings, **kwargs)


def agreeing():
    return FakeProvider(
        decisions(),
        writers(
            out(
                DIRECTED_1, "I read this as the people who directed the movie.", title="The Matrix"
            ),
            out(DIRECTED_2, t="The Matrix"),
        ),
    )


def test_agreement_serves_registers_and_is_reused(movies, ledger):
    provider = agreeing()
    first = ask(DIRECTOR, movies, ledger, provider)
    assert isinstance(first, Answer) and first.rows.rows == (("Lana Wachowski",),)
    assert (first.path, first.reused, first.trust) == ("writer", False, MEDIUM)
    assert first.reading == "I read this as the people who directed the movie."
    assert [p.model for p, _ in provider.generate_calls] == [OPUS, HAIKU]
    # the stable part is identical for both writers and every question, so it caches
    assert len({p.stable for p, _ in provider.generate_calls}) == 1
    assert "(:Person)-[:DIRECTED]->(:Movie): a Person directed a Movie" in (
        provider.generate_calls[0][0].stable
    )
    assert provider.generate_calls[0][0].content == f"Question: {DIRECTOR}\n"

    record = TemplateStore(ledger.conn).get(first.template_id)
    assert record.approved_by == f"agreement:{OPUS}+{HAIKU}" and record.status == "approved"
    assert record.trust == MEDIUM and record.evidence[0].kind == EVIDENCE_AGREEMENT
    assert record.proposed_by == f"writer:{OPUS}" and record.source_answer_id == first.answer_id
    assert record.reading == first.reading and [p.name for p in record.parameters] == ["title"]
    stored = ledger.get_answer(first.answer_id)
    assert (stored.path, stored.trust, stored.reading) == ("writer", MEDIUM, first.reading)

    # a paraphrase about another film is answered from the registry: no writer call
    reuse = FakeProvider(decisions(template=record.id, param_title="Speed"))
    script = decisions(template=record.id, param_title="The Matrix")
    again = ask("Who was the director of The Matrix?", movies, ledger, FakeProvider(script))
    assert isinstance(again, Answer) and again.rows.rows == first.rows.rows
    assert (again.path, again.reused, again.trust) == ("registry", True, MEDIUM)
    assert again.reading == first.reading and again.template_id == record.id
    assert ask("Who directed Speed?", movies, ledger, reuse).rows.rows == ()
    assert reuse.generate_calls == []
    # agreement plus three reuses without a contradiction is high trust
    third = ask("Who was the director of The Matrix?", movies, ledger, FakeProvider(script))
    assert third.trust == MEDIUM  # two reuses stood behind it when it was served
    fourth = ask("Who was the director of The Matrix?", movies, ledger, FakeProvider(script))
    assert fourth.trust == HIGH and "reused 3 times" in fourth.trust_reasons[-1]


def test_disagreement_is_ambiguous_and_the_caller_resolves_it(movies, ledger):
    provider = FakeProvider(
        decisions(),
        writers(
            out(FILMS_1, "I read this as the titles.", name="Keanu Reeves"),
            out(FILMS_2, "I read this as titles with years.", name="Keanu Reeves"),
        ),
    )
    outcome = ask(FILMS, movies, ledger, provider)
    assert isinstance(outcome, Ambiguous) and len(outcome.candidates) == 2
    one, two = outcome.candidates
    assert (one.choice, one.reading, one.model) == ("1", "I read this as the titles.", OPUS)
    assert two.columns == ("title", "released") and two.row_count == 1 and two.model == HAIKU
    assert two.preview == (("Speed", 1994),) and one.row_count == 2
    stored = ledger.get_answer(outcome.answer_id)
    assert stored.status is AnswerStatus.AMBIGUOUS and stored.stale
    assert TemplateStore(ledger.conn).list("movies") == ()  # nothing is approved yet

    with pytest.raises(ShuttleError, match="not one of the choices"):
        resolve(outcome.answer_id, "7", movies, ledger)
    chosen = resolve(outcome.answer_id, "2", movies, ledger, note="years wanted")
    assert isinstance(chosen, Answer) and chosen.rows.columns == ("title", "released")
    assert (chosen.path, chosen.trust, chosen.reading) == (
        "writer",
        HIGH,
        "I read this as titles with years.",
    )
    record = TemplateStore(ledger.conn).get(chosen.template_id)
    assert record.approved_by == "caller" and record.trust == HIGH
    trail = explain(ledger, chosen.answer_id)
    decision = trail.decisions[-1]
    assert (decision.slot, decision.choice, decision.method) == ("resolve", "2", Method.CALLER)
    assert decision.options == ("1", "2", "none") and decision.note == "years wanted"
    assert ledger.get_answer(outcome.answer_id).recompiled_by == chosen.answer_id
    with pytest.raises(ShuttleError, match="already resolved"):
        resolve(outcome.answer_id, "1", movies, ledger)
    with pytest.raises(ShuttleError, match="not ambiguous"):
        resolve(chosen.answer_id, "1", movies, ledger)


def test_resolving_to_none_is_a_recorded_refusal(movies, ledger):
    provider = FakeProvider(
        decisions(), writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_2, name="Keanu Reeves"))
    )
    outcome = ask(FILMS, movies, ledger, provider)
    refused = resolve(outcome.answer_id, "none", movies, ledger)
    assert isinstance(refused, Refusal) and refused.reason is RefusalReason.NOT_APPROVED
    assert ledger.get_answer(refused.answer_id).recompiled_from == outcome.answer_id
    assert TemplateStore(ledger.conn).list("movies") == ()


def test_serve_primary_and_single_writer_answers_are_low_trust_and_not_reused(movies, ledger):
    low = AskSettings(writer=WriterSettings(on_disagree="serve_primary"))
    provider = FakeProvider(
        decisions(), writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_2, name="Keanu Reeves"))
    )
    outcome = ask(FILMS, movies, ledger, provider, low)
    assert isinstance(outcome, Answer) and outcome.trust == LOW
    assert "different result" in outcome.trust_reasons[0]
    record = TemplateStore(ledger.conn).get(outcome.template_id)
    assert record.status == "proposed" and record.trust == LOW and record.evidence == ()

    single = AskSettings(writer=WriterSettings(mode="single"))
    provider = FakeProvider(decisions(), writers(out(DIRECTED_1, title="The Matrix")))
    outcome = ask(DIRECTOR, movies, ledger, provider, single)
    assert isinstance(outcome, Answer) and outcome.trust == LOW
    assert len(provider.generate_calls) == 1
    # low-trust templates are not candidates: the next question goes to the writer again
    again = FakeProvider(decisions(), writers(out(DIRECTED_1, title="The Matrix")))
    ask(DIRECTOR, movies, ledger, again, single)
    assert [q.id for _, qs in again.decide_calls for q in qs] == ["answerable"]
    # ... unless the registry is told to serve at low trust
    permissive = AskSettings(registry=RegistrySettings(min_trust="low"), writer=single.writer)
    served = FakeProvider(decisions(template=outcome.template_id, param_title="The Matrix"))
    reused = ask(DIRECTOR, movies, ledger, served, permissive)
    assert (reused.path, reused.trust) == ("registry", LOW)

    with pytest.raises(ConfigError, match="two different writer models"):
        writer(WriterSettings(primary_model=HAIKU))
    with pytest.raises(ConfigError, match="writer mode"):
        writer(WriterSettings(mode="triple"))


def test_one_repair_turn_after_a_failed_check_or_an_empty_result(movies, ledger):
    broken = out("MATCH (p:Human)-[:DIRECTED]->(m:Movie {title: $title}) RETURN p.name",
                 title="The Matrix")  # fmt: skip
    empty = out(DIRECTED_2, t="the matrix")
    provider = FakeProvider(
        decisions(),
        writers(
            [broken, out(DIRECTED_1, title="The Matrix")], [empty, out(DIRECTED_2, t="The Matrix")]
        ),
    )
    outcome = ask(DIRECTOR, movies, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.trust == MEDIUM
    contents = [p.content for p, _ in provider.generate_calls]
    assert len(contents) == 4 and "label Human" in contents[1] and "Human" in contents[1]
    assert "returned no rows" in contents[3] and contents[3].startswith(f"Question: {DIRECTOR}")
    assert len(outcome.decision_ids) == 5  # the gate and four generations, all recorded

    # with repair off the failed primary is dropped and the second writer alone is low trust
    provider = FakeProvider(decisions(), writers(broken, out(DIRECTED_2, t="The Matrix")))
    no_repair = AskSettings(writer=WriterSettings(repair=False))
    outcome = ask("Who directed The Matrix??", movies, ledger, provider, no_repair)
    assert isinstance(outcome, Answer) and outcome.trust == LOW
    assert outcome.query.text == DIRECTED_2 and len(provider.generate_calls) == 2


def test_unanswerable_and_unsafe_queries_are_refused(movies, ledger):
    declined = out("", "I read this as box office takings.", False, "a box office property")
    provider = FakeProvider(decisions(), writers(declined))
    outcome = ask("What did Speed earn?", movies, ledger, provider)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.MISSING_SCHEMA
    assert outcome.missing == ("a box office property",)
    assert len(provider.generate_calls) == 1  # the second writer is not asked

    deletes = out("MATCH (m:Movie) DETACH DELETE m")
    provider = FakeProvider(decisions(), writers(deletes, deletes))
    outcome = ask("Remove every movie", movies, ledger, provider)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.INVALID_QUERY
    assert "not read-only" in outcome.detail
    assert movies.conn.execute("MATCH (m:Movie) RETURN count(m) AS n").data()[0]["n"] == 2

    # the answerability gate stops a question the schema cannot answer before any writer call
    provider = FakeProvider(decisions(answerable=0.2), writers(declined))
    outcome = ask("What is the weather in Paris?", movies, ledger, provider)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.OUT_OF_SCOPE
    assert provider.generate_calls == [] and "no writer was called" in outcome.detail


def test_an_uncertain_registry_match_is_verified_and_falls_through_on_doubt(movies, ledger):
    first = ask(DIRECTOR, movies, ledger, agreeing())
    unsure = decisions(template=(first.template_id, 0.93), param_title="The Matrix", verify=0.2)
    provider = FakeProvider(
        unsure, writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_1, name="Keanu Reeves"))
    )
    outcome = ask(FILMS, movies, ledger, provider)
    asked = [q.id for _, qs in provider.decide_calls for q in qs]
    assert asked == ["template", "param-title", "verify"]
    state = provider.decide_calls[-1][0]
    assert "Row count: 1" in state and 'director="Lana Wachowski"' in state
    assert "Graph schema" not in state  # minimal context
    assert isinstance(outcome, Answer) and outcome.path == "writer"
    # a confident match is not verified, and a passing verification serves the template
    sure = FakeProvider(decisions(template=first.template_id, param_title="The Matrix"))
    assert ask(DIRECTOR, movies, ledger, sure).path == "registry"
    assert "verify" not in [q.id for _, qs in sure.decide_calls for q in qs]
    passing = decisions(template=(first.template_id, 0.93), param_title="The Matrix", verify=0.85)
    assert ask(DIRECTOR, movies, ledger, FakeProvider(passing)).path == "registry"
    # below the match threshold the template is not used at all
    low = FakeProvider(
        decisions(template=(first.template_id, 0.8)),
        writers(out(DIRECTED_1, title="The Matrix"), out(DIRECTED_2, t="The Matrix")),
    )
    assert ask("Who made The Matrix?", movies, ledger, low).path == "writer"


def test_a_changed_answer_for_the_same_parameters_demotes_the_template(movies, ledger, tmp_path):
    first = ask(DIRECTOR, movies, ledger, agreeing())
    script = decisions(template=first.template_id, param_title="The Matrix")
    served = ask(DIRECTOR, movies, ledger, FakeProvider(script))
    assert served.path == "registry" and served.trust == MEDIUM

    other = tmp_path / "changed"
    other.mkdir()
    conn = relate.connect(database=str(other / "movies.rl"))
    conn.execute(
        "CREATE (:Person {name: 'Lilly Wachowski', born: 1967})-[:DIRECTED]->"
        "(:Movie {title: 'The Matrix', released: 1999})"
    )
    conn.close()
    changed = open_graph(other / "movies.rl")
    again = ask(DIRECTOR, changed, ledger, FakeProvider(script), AskSettings())
    assert isinstance(again, Answer) and again.rows.rows == (("Lilly Wachowski",),)
    assert again.trust == LOW and served.answer_id in again.trust_reasons[0]
    record = TemplateStore(ledger.conn).get(first.template_id)
    assert record.trust == LOW and record.status == "proposed" and record.approved_by == ""
    assert record.evidence[-1].kind == EVIDENCE_CONTRADICTION
    assert again.answer_id in record.evidence[-1].note
    # demoted: no longer a candidate
    refused = ask(DIRECTOR, changed, ledger, FakeProvider(), AskSettings())
    assert isinstance(refused, Refusal) and refused.reason is RefusalReason.NOT_APPROVED
    # new positive evidence restores it
    restored = TemplateStore(ledger.conn).approve(first.template_id, by="reviewer")
    assert restored.trust == HIGH and restored.approved_by == "reviewer"


def test_correcting_the_generation_demotes_the_template_it_produced(movies, ledger):
    first = ask(DIRECTOR, movies, ledger, agreeing())
    generation = next(d for d in explain(ledger, first.answer_id).decisions if d.kind == "generate")
    correct(ledger, generation.id, None, by="reviewer", note="wrong relationship")
    record = TemplateStore(ledger.conn).get(first.template_id)
    assert record.trust == LOW and record.evidence[-1].kind == EVIDENCE_CORRECTION
    assert record.evidence[-1].by == "reviewer"


def test_replay_reproduces_writers_agreement_resolve_and_reuse_from_stored_settings(movies, ledger):
    custom = AskSettings(writer=WriterSettings(preview_rows=2), row_cap=50)
    first = ask(DIRECTOR, movies, ledger, agreeing(), custom)
    script = decisions(template=first.template_id, param_title="The Matrix")
    ask("Who was the director of The Matrix?", movies, ledger, FakeProvider(script), custom)
    films = FakeProvider(
        decisions(template="none"),
        writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_2, name="Keanu Reeves")),
    )
    ambiguous = ask(FILMS, movies, ledger, films, custom)
    resolve(ambiguous.answer_id, "1", movies, ledger)
    unresolved = FakeProvider(
        decisions(template="none"),
        writers(out(FILMS_1, name="Lana Wachowski"), out(FILMS_2, name="Carrie-Anne Moss")),
    )
    assert isinstance(ask("Films of Lana?", movies, ledger, unresolved, custom), Ambiguous)
    registry_only = AskSettings(order=("registry",))
    ask("Anything about Speed?", movies, ledger, FakeProvider({"template": "none"}), registry_only)
    stored = ledger.get_answer(first.answer_id)
    assert settings_from_json(ledger.get_settings(stored.settings_id)) == custom
    before = (len(list(ledger.iter_decisions())), len(list(ledger.iter_answers())))

    report = replay(movies, ledger)  # no settings given: each answer's own are used
    assert report.model_calls == 0 and report.diverged == ()
    assert len(report.items) == 5  # the resolved ambiguous outcome is replayed as its answer
    summaries = {item.question: item.replayed for item in report.items}
    assert summaries[FILMS].startswith("2 rows (title) from MATCH")
    assert summaries["Films of Lana?"].startswith("ambiguous: MATCH")
    assert summaries["Anything about Speed?"] == "refused: not_approved"
    assert before == (len(list(ledger.iter_decisions())), len(list(ledger.iter_answers())))
    # overriding the settings shows what another configuration would have done
    report = replay(movies, ledger, registry_only)
    assert {item.question for item in report.diverged} == {DIRECTOR, FILMS, "Films of Lana?"}


def test_settings_round_trip_and_tolerate_unknown_knobs():
    custom = AskSettings(
        order=("registry", "grammar", "generator"),
        registry=RegistrySettings(min_trust="high", shortlist_k=7),
        writer=WriterSettings(mode="single", examples=2),
    )
    assert settings_from_json(settings_json(custom)) == custom
    assert settings_from_json(settings_json(AskSettings())) == AskSettings()
    text = settings_json(custom).replace('"examples": 2', '"examples": 2, "retired_knob": 1')
    assert settings_from_json(text) == custom


def test_trust_rule():
    def e(kind, at, by=""):
        return Evidence(kind, by, at=at)

    assert assess(()).level == LOW
    agreed = (e("agreement", "2026-01-01", "agreement:a+b"),)
    assert assess(agreed).level == MEDIUM and assess(agreed).approved_by == "agreement:a+b"
    assert assess(agreed, 2).level == MEDIUM and assess(agreed, 3).level == HIGH
    assert assess(agreed, 2, reuse_for_high=2).level == HIGH
    assert assess((e("caller", "2026-01-01", "caller"),)).level == HIGH
    assert assess((e("approval", "2026-01-01", "reviewer"),)).level == HIGH
    contradicted = (*agreed, e("contradiction", "2026-01-02"))
    assert assess(contradicted, 9).level == LOW and assess(contradicted).approved_by == ""
    renewed = (*contradicted, e("agreement", "2026-01-03", "agreement:a+b"))
    assert assess(renewed).level == MEDIUM
    assert assess(agreed, 9, schema_drift="changed").level == MEDIUM
    assert assess((e("approval", "2026-01-01"),), schema_drift="broken").level == LOW


def test_schema_drift_caps_or_removes_trust(movies, ledger, support_path):
    first = ask(DIRECTOR, movies, ledger, agreeing())
    store = TemplateStore(ledger.conn)
    store.approve(first.template_id, by="reviewer")
    record = store.get(first.template_id)
    assert record.trust == HIGH and drift(record.template, movies.schema) == ""
    other = open_graph(support_path)
    assert drift(record.template, other.schema) == "broken"
    import dataclasses

    grown = dataclasses.replace(movies.schema, nodes=(*movies.schema.nodes, other.schema.nodes[0]))
    assert drift(record.template, grown) == "changed"
    script = decisions(template=first.template_id, param_title="The Matrix")
    served = pipeline_ask(
        DIRECTOR, dataclasses.replace(movies, schema=grown), ledger, FakeProvider(script)
    )
    assert isinstance(served, Answer) and served.trust == MEDIUM
    assert "schema changed" in served.trust_reasons[-1]


def test_writer_output_parsing_and_schema_text(movies):
    assert typed("3.0", "integer") == 3 and typed("x", "integer") == "x"
    assert typed('["a", "b"]', "string_list") == ["a", "b"] and typed("a, b", "string_list") == [
        "a",
        "b",
    ]
    assert typed("TRUE", "boolean") is True and typed("1.5", "float") == 1.5
    assert parse_output(None) is None and parse_output({"cypher": "RETURN 1"}) is None
    parsed = parse_output(out("RETURN $n", n=3, flag=True))
    assert parsed["params"] == {"n": 3, "flag": True}
    text = describe_schema(movies.schema)
    assert text == describe_schema(movies.schema) and "Node labels:" in text
    assert "relationships in all" in text


def test_review_fixes_agreement_keeps_columns_and_reuse_counts_since_approval(movies, ledger):
    from shuttle.compare import agreeing_rows, same_rows
    from shuttle.contracts import QueryRows
    from shuttle.trust import reuses_since_approval

    forward = QueryRows(("manager", "report"), (("Alice", "Bob"), ("Cy", "Di")))
    reverse = QueryRows(("a", "b"), (("Bob", "Alice"), ("Cy", "Di")))  # one pair reversed
    swapped = QueryRows(("report", "manager"), (("Di", "Cy"), ("Bob", "Alice")))
    assert same_rows(forward, reverse, ordered=False)  # the evaluation's value comparison
    assert not agreeing_rows(forward, reverse)  # ... is not enough to approve a query
    assert agreeing_rows(forward, swapped)  # one column order for every row, any row order
    assert not agreeing_rows(forward, QueryRows(("a",), (("Alice",), ("Cy",))))

    def e(kind, at, by="agreement:a+b"):
        return Evidence(kind, by, at=at)

    history = (e("agreement", "01"), e("contradiction", "05"), e("agreement", "07"))
    assert reuses_since_approval(history, ["02", "03", "04", "05", "08"]) == 1
    assert reuses_since_approval(history[:2], ["02", "03"]) == 0
    assert typed("1e999", "integer") == "1e999"

    # a template contradicted and then agreed on again gets new evidence (it stood at low)
    first = ask(DIRECTOR, movies, ledger, agreeing())
    store = TemplateStore(ledger.conn)
    store.add_evidence(first.template_id, EVIDENCE_CONTRADICTION, by="pipeline", note="test")
    assert store.get(first.template_id).trust == LOW
    again = ask(DIRECTOR, movies, ledger, FakeProvider(decisions()))  # writers: from the ledger
    assert again.path == "writer" and again.template_id == first.template_id
    record = store.get(first.template_id)
    assert record.trust == MEDIUM and [x.kind for x in record.evidence] == [
        "agreement",
        "contradiction",
        "agreement",
    ]


def test_a_writer_is_paid_once_per_prompt_and_replay_sees_the_registry_as_asked(movies, ledger):
    single = AskSettings(writer=WriterSettings(mode="single"))
    provider = FakeProvider(decisions(), writers(out(DIRECTED_1, title="The Matrix")))
    first = ask(DIRECTOR, movies, ledger, provider, single)
    again = ask(DIRECTOR, movies, ledger, provider, single)  # low trust: not served from registry
    assert len(provider.generate_calls) == 1 and again.cost_usd == 0.0
    assert again.query.text == first.query.text and again.decision_ids[-1] in first.decision_ids

    # trust that depends on reuse replays as it was: the fourth ask is the first high one
    strict = AskSettings(registry=RegistrySettings(min_trust="high"), writer=WriterSettings())
    films = FakeProvider(
        decisions(), writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_1, name="Keanu Reeves"))
    )
    written = ask(FILMS, movies, ledger, films, strict)
    assert written.trust == MEDIUM
    lenient = AskSettings(writer=WriterSettings())
    script = decisions(template=written.template_id, param_name="Keanu Reeves")
    for _ in range(3):
        assert ask(FILMS, movies, ledger, FakeProvider(script), lenient).trust == MEDIUM
    assert ask(FILMS, movies, ledger, FakeProvider(script), strict).trust == HIGH
    report = replay(movies, ledger)
    assert report.diverged == () and report.model_calls == 0
    assert report.items[-1].replayed.endswith("(registry, trust high)")
    assert replay(movies, ledger, order=("registry",)).diverged != ()


def test_a_valid_empty_answer_survives_a_repair_turn_that_gives_up(movies, ledger):
    empty = out(DIRECTED_1, title="Speed")  # nobody directed Speed in the fixture
    gives_up = out("", "I cannot tell.", False, "a director")
    provider = FakeProvider(decisions(), writers([empty, gives_up], [empty, gives_up]))
    outcome = ask("Who directed Speed?", movies, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.rows.rows == () and outcome.trust == LOW


def test_a_provider_out_of_budget_raises_and_is_not_recorded_as_a_refusal(
    movies, movies_path, ledger
):
    from shuttle.errors import QuotaError
    from shuttle.evaluation import Item, evaluate

    class OutOfBudget(FakeProvider):
        def generate(self, prompt, schema):
            raise QuotaError("Anthropic", "You have reached your specified API usage limits")

    with pytest.raises(QuotaError, match="Anthropic is not accepting calls"):
        ask(DIRECTOR, movies, ledger, OutOfBudget(decisions()))
    assert list(ledger.iter_answers()) == []  # no refusal was stored for it

    # the evaluation stops at that question and says so; what ran before it is kept
    first = ask(FILMS, movies, ledger, FakeProvider(
        decisions(), writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_1, name="Keanu Reeves"))
    ))  # fmt: skip
    script = decisions(template=lambda state: first.template_id if "Keanu" in state else "none",
                       param_name="Keanu Reeves")  # fmt: skip
    gold = "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) RETURN m.title"
    items = [
        Item("a", FILMS, gold, {}, True, "films"),
        Item("b", DIRECTOR, "MATCH (p:Person)-[:DIRECTED]->(:Movie) RETURN p.name", {}, True, "d"),
        Item("c", FILMS, gold, {}, True, "films"),
    ]
    run = evaluate(movies, ledger, OutOfBudget(script), items, SETTINGS)
    assert [r.item.id for r in run.results] == ["a"] and run.results[0].correct
    assert run.stopped.startswith("stopped before question 2 (b): Anthropic is not accepting")


def test_writers_that_differ_only_in_the_columns_shown_agree(movies, ledger):
    def pair():
        return FakeProvider(
            decisions(),
            writers(out(FILMS_1, name="Keanu Reeves"), out(FILMS_WIDE, name="Keanu Reeves")),
        )

    outcome = ask(FILMS, movies, ledger, pair())
    assert isinstance(outcome, Answer) and outcome.trust == MEDIUM
    assert outcome.rows.columns == ("title",)  # the primary writer's result is served
    assert "differ only in which columns they show" in outcome.trust_reasons[0]
    exact = AskSettings(writer=WriterSettings(agree_on_projection=False))
    assert isinstance(ask("Keanu Reeves films?", movies, ledger, pair(), exact), Ambiguous)
