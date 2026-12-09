"""Hybrid template retrieval: indexes, servable filter, fused order, pipeline hook. No network."""

import pytest

from shuttle.contracts import (
    EVIDENCE_CONTRADICTION,
    NEGATIVE_EVIDENCE,
    POSITIVE_EVIDENCE,
    QueryTemplate,
    TemplateRecord,
)
from shuttle.errors import RegistryError
from shuttle.graph import TemplateStore, retrieval
from shuttle.pipeline import AskSettings, ask, open_graph, settings_from_json, settings_json
from shuttle.providers import FakeProvider
from shuttle.providers.embedding import HashEmbedder
from shuttle.registry import register_template
from shuttle.retrieve import RetrievalSettings, shortlist_templates

EMBED = HashEmbedder()
MODEL = EMBED.name

SHAPES = {
    "by-actor": (
        "Which movies did an actor appear in?",
        "movies for a person",
        ["Person.name", "Movie.title"],
    ),
    "directors": ("Who directed a given movie?", "director of a movie", ["Movie.title"]),
    "tickets": (
        "How many support tickets did a customer raise?",
        "ticket count per customer",
        ["Customer.name", "Ticket.status"],
    ),
    "commits": ("Which commits did an author make?", "commits by author", ["Author.handle"]),
    "files": ("Which files change together?", "co-changed files", ["File.path"]),
    "invoices": ("Which invoices are overdue?", "overdue invoices", ["Invoice.status"]),
    "revenue": ("What is the revenue by region?", "revenue per sales region", ["Region.code"]),
    "staff": ("How many employees are in each department?", "headcount", ["Department.name"]),
}


def add(store, key, *, approve=True):
    question, description, uses = SHAPES[key]
    record = TemplateRecord(
        template=QueryTemplate(
            id=key,
            text="MATCH (n) RETURN n",
            graph="g",
            description=description,
            uses=tuple(uses),
        ),
        canonical_question=question,
        proposed_by="tester",
        status="approved" if approve else "proposed",
        approved_by="reviewer" if approve else "",
    )
    return store.add(record, {name: "property" for name in uses})


@pytest.fixture
def registry(ledger):
    store = TemplateStore(ledger.conn)
    for key in SHAPES:
        add(store, key)
    return store


def build(conn, *, embedder=EMBED):
    retrieval.ensure_indexes(conn)
    retrieval.index_templates(conn, embedder.embed, embedder.name)
    return retrieval.refresh_servable(conn, POSITIVE_EVIDENCE, NEGATIVE_EVIDENCE)


def ids(conn, question, *, vector=True, **kwargs):
    qvec = EMBED.embed([question])[0] if vector else None
    return [i for i, _ in retrieval.hybrid_shortlist(conn, "g", question, qvec, **kwargs)]


def test_indexes_are_created_once_and_idempotently(ledger, registry):
    conn = ledger.conn
    assert retrieval.index_state(conn)["fulltext"] is False
    retrieval.ensure_indexes(conn)
    retrieval.ensure_indexes(conn)
    state = retrieval.index_state(conn)
    assert state["fulltext"] and state["vector"] and state["indexed"] == 0
    assert retrieval.index_templates(conn, EMBED.embed, MODEL) == len(SHAPES)
    assert retrieval.index_templates(conn, EMBED.embed, MODEL) == 0
    state = retrieval.index_state(conn)
    assert state["indexed"] == len(SHAPES) and state["embedding_model"] == MODEL
    # a different embedding model re-embeds everything
    assert retrieval.index_templates(conn, EMBED.embed, "other@256") == len(SHAPES)
    assert retrieval.index_state(conn)["embedding_model"] == "other@256"


def test_element_text_splits_names_and_adds_values_and_description(ledger, registry):
    conn = ledger.conn
    conn.execute(
        "MATCH (e:SchemaElement {name: 'Region.code'}) "
        "SET e.values = ['EMEA', 'APAC'], e.description = 'sales territory'"
    )
    build(conn)
    row = conn.execute("MATCH (e:SchemaElement {name: 'Region.code'}) RETURN e.text AS t").data()[0]
    assert row["t"] == "region code sales territory EMEA APAC"
    assert retrieval.humanize("signupDate") == "signup date"
    assert retrieval.humanize("HAS_INVOICE") == "has invoice"
    assert retrieval.element_text("N.p", [str(i) for i in range(20)]).endswith(" 11")
    # a value in the question finds the template that uses the element
    assert ids(conn, "anything in EMEA", vector=False)[0] == "revenue"


def test_unservable_templates_are_not_returned(ledger, registry):
    conn = ledger.conn
    proposed = TemplateRecord(
        template=QueryTemplate(
            id="proposed-actor",
            text="MATCH (n) RETURN n",
            graph="g",
            description="movies for a person",
            uses=("Person.name",),
        ),
        canonical_question="Which movies did an actor appear in? (proposed)",
        proposed_by="tester",
    )
    registry.add(proposed, {"Person.name": "property"})
    registry.add_evidence("directors", EVIDENCE_CONTRADICTION, by="caller", note="wrong rows")
    conn.execute("MATCH (e:SchemaElement {name: 'Ticket.status'}) SET e.present = false")
    assert build(conn) == len(SHAPES) - 2  # minus the contradicted and the stale one
    for question in (
        "Which movies did an actor appear in?",
        "Who directed a given movie?",
        "How many support tickets did a customer raise?",
    ):
        found = ids(conn, question, top=50)
        assert "proposed-actor" not in found
        assert "directors" not in found and "tickets" not in found
    # newer approval answers an older contradiction
    registry.approve("directors", by="reviewer")
    assert build(conn) == len(SHAPES) - 1
    assert ids(conn, "Who directed a given movie?")[0] == "directors"
    # the label tracks the registry: clearing present brings the stale one back
    conn.execute("MATCH (e:SchemaElement {name: 'Ticket.status'}) SET e.present = true")
    assert build(conn) == len(SHAPES)


def test_fused_order_puts_the_matching_template_first(ledger, registry):
    build(ledger.conn)
    for key, (question, _, _) in SHAPES.items():
        assert ids(ledger.conn, question)[0] == key
    assert ids(ledger.conn, "Which films did an actor appear in?")[0] == "by-actor"
    scores = [
        s
        for _, s in retrieval.hybrid_shortlist(
            ledger.conn, "g", "overdue invoices", EMBED.embed(["overdue invoices"])[0]
        )
    ]
    assert scores == sorted(scores, reverse=True) and len(scores) <= 30


def test_bm25_and_graph_work_without_an_embedder(ledger, registry):
    build(ledger.conn)
    found = ids(ledger.conn, "overdue invoices please", vector=False)
    assert found and found[0] == "invoices"
    assert ids(ledger.conn, "", vector=False) is not None  # empty question is safe
    assert ids(ledger.conn, 'NOT "x" OR (y~ AND z^2) *:*', vector=False) is not None


def test_graph_is_respected_and_question_text_is_never_interpolated(ledger, registry):
    build(ledger.conn)
    assert retrieval.hybrid_shortlist(ledger.conn, "other", "overdue invoices", None) == ()
    assert retrieval.lucene_text("What is the Revenue by region?! DROP") == "revenue region drop"
    assert retrieval.lucene_text("the of") == "nothing"


def test_statements_classify_as_read_only(ledger, registry):
    build(ledger.conn)
    params = {
        "graph": "g", "qtext": "x", "qvec": list(EMBED.embed(["x"])[0]), "k": 3, "ke": 3,
        "c": 60, "top": 3, "w_bm25": 1.0, "w_vec": 1.0, "w_graph": 0.5,
    }  # fmt: skip
    for statement in (retrieval.HYBRID, retrieval.HYBRID_NO_VECTOR):
        assert ledger.conn.classify(statement, params).query_type == "r"


def test_a_statement_failure_is_a_registry_error(ledger):
    with pytest.raises(RegistryError):
        retrieval.hybrid_shortlist(ledger.conn, "g", "q", None)  # no indexes yet


DIRECTED = "MATCH (p:Person)-[:DIRECTED]->(m:Movie {title: 'The Matrix'}) RETURN p.name AS name"


def records(store):
    return store.list("g")


def test_shortlist_is_the_input_at_or_below_the_threshold(ledger, registry):
    templates = records(registry)
    provider = FakeProvider()
    one_stage = RetrievalSettings(above=len(templates), fallback="")
    for settings in (None, RetrievalSettings(above=0), one_stage):
        out = shortlist_templates("q", templates, ledger.conn, provider, settings, writable=True)
        assert out == tuple(templates)
    assert retrieval.index_state(ledger.conn)["fulltext"] is False  # nothing was indexed


def test_shortlist_above_the_threshold_is_a_filtered_ordered_subset(ledger, registry):
    templates = records(registry)
    settings = RetrievalSettings(above=3, top=4, registry_order=False, fallback="")
    out = shortlist_templates(
        "Which invoices are overdue?", templates, ledger.conn, FakeProvider(), settings,
        writable=True,
    )  # fmt: skip
    assert 0 < len(out) <= 4 and out[0].id == "invoices"
    assert {t.id for t in out} < {t.id for t in templates}


def test_by_default_the_shortlist_keeps_registry_order(ledger, registry):
    templates = records(registry)
    fused = shortlist_templates(
        "Which invoices are overdue?", templates, ledger.conn, FakeProvider(),
        RetrievalSettings(above=3, top=4, registry_order=False, fallback=""), writable=True,
    )  # fmt: skip
    kept = shortlist_templates(
        "Which invoices are overdue?", templates, ledger.conn, FakeProvider(),
        RetrievalSettings(above=3, top=4, fallback=""), writable=True,
    )  # fmt: skip
    assert {t.id for t in kept} == {t.id for t in fused}
    position = {t.id: i for i, t in enumerate(templates)}
    assert [position[t.id] for t in kept] == sorted(position[t.id] for t in kept)
    assert RetrievalSettings().top == 15


def test_read_only_store_never_indexed_returns_the_input(ledger, registry):
    templates = records(registry)
    out = shortlist_templates(
        "overdue invoices", templates, ledger.conn, FakeProvider(),
        RetrievalSettings(above=3, fallback=""),
        writable=False,
    )  # fmt: skip
    assert out == tuple(templates)


def test_vector_branch_is_skipped_for_a_different_embedding_model(ledger, registry):
    build(ledger.conn)
    templates = records(registry)

    class Other(FakeProvider):
        embedding_model = "other@256"

        def embed(self, texts):
            raise AssertionError("must not embed with a model the index was not built with")

    out = shortlist_templates(
        "overdue invoices", templates, ledger.conn, Other(),
        RetrievalSettings(above=3, registry_order=False, fallback=""), writable=False,
    )  # fmt: skip
    assert out and out[0].id == "invoices"


def test_settings_round_trip_and_old_answers_replay_without_retrieval():
    settings = AskSettings(retrieval=RetrievalSettings(above=2, top=5))
    assert settings_from_json(settings_json(settings)).retrieval == RetrievalSettings(
        above=2, top=5
    )
    assert settings_from_json(settings_json(AskSettings(retrieval=None))).retrieval is None
    legacy = '{"order": ["registry"], "registry": {}, "grammar": {}}'
    assert settings_from_json(legacy).retrieval is None


def test_ask_still_answers_from_the_registry_with_a_low_threshold(movies_path, ledger):
    graph = open_graph(movies_path)
    store = TemplateStore(ledger.conn)
    first = register_template(
        store, graph.conn, graph.schema, "Which movies did Keanu Reeves act in?",
        "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) "
        "RETURN m.title AS title ORDER BY title",
        literals=True, proposed_by="tester", approved_by="reviewer",
    )  # fmt: skip
    for question, text in (
        ("Who directed The Matrix?", DIRECTED),
        ("How many movies are there?", "MATCH (m:Movie) RETURN count(m) AS n"),
    ):  # fmt: skip
        register_template(
            store, graph.conn, graph.schema, question, text,
            literals=True, proposed_by="tester", approved_by="reviewer",
        )  # fmt: skip
    provider = FakeProvider({"template": first.id, "param-p1": "Carrie-Anne Moss"})
    settings = AskSettings(retrieval=RetrievalSettings(above=1, top=2, fallback=""))
    outcome = ask("What films was Carrie-Anne Moss in?", graph, ledger, provider, settings)
    assert outcome.rows.rows == (("The Matrix",),)
    offered = provider.decide_calls[0][1][0].option_ids
    assert first.id in offered and len(offered) <= 3  # shortlist of at most 2 plus "none"
    assert retrieval.index_state(ledger.conn)["indexed"] == 3
