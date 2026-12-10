"""Template registry: parsing, storage, approval, impact and matching. FakeProvider only."""

import dataclasses

import pytest

from shuttle.contracts import APPROVED, PROPOSED, Declined, RefusalReason
from shuttle.errors import RegistryError
from shuttle.graph import TemplateStore, connect, read_schema, run_query, stored_values
from shuttle.providers import FakeProvider
from shuttle.registry import (
    Matched,
    RegistrySettings,
    build_template,
    candidates,
    match_template,
    register_template,
)
from shuttle.registry.parse import parameterise_literals, parse
from shuttle.registry.shortlist import shortlist
from shuttle.text import content_tokens

MOVIES_BY_ACTOR = (
    "MATCH (p:Person {name: 'Keanu Reeves'})-[:ACTED_IN]->(m:Movie) "
    "RETURN m.title AS title ORDER BY title LIMIT 10"
)
TICKETS_IN_WINDOW = (
    "MATCH (c:Customer {name: $name})-[:RAISED]->(t:Ticket) "
    "WHERE t.opened_at >= localdatetime($start) AND t.opened_at < localdatetime($end) "
    "AND t.status IN $statuses RETURN t.key AS ticket ORDER BY ticket"
)
COMMITS_SINCE = (
    "MATCH (a:Author)-[:AUTHORED]->(c:Commit)-[:TOUCHED]->(f:File) "
    "WHERE c.day >= date($since) AND f.extension = $ext AND c.files_changed >= $min "
    "RETURN a.handle AS author, count(DISTINCT c) AS commits ORDER BY commits DESC, author"
)


def setup(path, name):
    conn = connect(path)
    schema = read_schema(conn, name)

    def ground(kind, owner, prop, question):
        return stored_values(conn, kind, owner, prop, question, content_tokens(question))

    return conn, schema, ground


def add(ledger, conn, schema, question, text, params=None, **kwargs):
    kwargs.setdefault("proposed_by", "tester")
    kwargs.setdefault("approved_by", "reviewer")
    return register_template(
        TemplateStore(ledger.conn), conn, schema, question, text, params, **kwargs
    )


# --------------------------------------------------------------------------- parsing


def test_literals_in_comparisons_maps_and_limit_become_parameters():
    text, params = parameterise_literals(
        "MATCH (m:Movie {title: 'The Matrix'})<-[r:ACTED_IN*1..2]-(p) WHERE p.born > 1960 "
        "AND m.day >= date('2024-01-01') AND p.ok = true RETURN round(p.born, 2) LIMIT 5",
        {},
    )
    assert text == (
        "MATCH (m:Movie {title: $p4})<-[r:ACTED_IN*1..2]-(p) WHERE p.born > $p1 "
        "AND m.day >= date($p2) AND p.ok = $p3 RETURN round(p.born, 2) LIMIT $p5"
    )
    assert params == {"p1": 1960, "p2": "2024-01-01", "p3": True, "p4": "The Matrix", "p5": 5}


def test_parse_reads_parameters_and_schema_elements(support_path):
    _, schema, _ = setup(support_path, "support")
    params = {"name": "Acme", "start": "2025-02-01", "end": "2025-03-01", "statuses": ["open"]}
    parsed = parse(TICKETS_IN_WINDOW, params, schema)
    specs = {p.name: p for p in parsed.parameters}
    assert (specs["name"].type, specs["name"].owner, specs["name"].property) == (
        "STRING",
        "Customer",
        "name",
    )
    assert (specs["start"].type, specs["start"].operator) == ("LOCAL DATETIME", ">=")
    assert (specs["end"].type, specs["end"].operator) == ("LOCAL DATETIME", "<")
    assert (specs["statuses"].type, specs["statuses"].property) == ("LIST", "status")
    assert parsed.labels == ("Customer", "Ticket") and parsed.relationship_types == ("RAISED",)
    assert set(parsed.properties) == {
        "Ticket.opened_at", "Ticket.status", "Ticket.key", "Customer.name",
    }  # fmt: skip
    assert parsed.returns == ("ticket",) and parsed.unknown == ()


def test_parse_keeps_the_case_of_labels_that_look_like_keywords(tmp_path):
    from tests.conftest import build

    path = build(tmp_path / "shop.rl", ["CREATE (:Order {count: 2})-[:CONTAINS]->(:Item)"])
    _, schema, _ = setup(path, "shop")
    parsed = parse("MATCH (o:Order)-[:CONTAINS]->(:Item) WHERE o.count > 1 RETURN o", {}, schema)
    assert parsed.labels == ("Order", "Item") and parsed.relationship_types == ("CONTAINS",)
    assert parsed.properties == ("Order.count",) and parsed.unknown == ()


def test_a_negated_comparison_is_described_as_negated(tmp_path):
    from shuttle.registry.parse import describe
    from tests.conftest import build

    path = build(
        tmp_path / "shop.rl",
        [
            "CREATE (:Invoice {Invoice: 'C1'})-[:CONTAINS {Quantity: 2}]->"
            "(:Product {StockCode: 'X'})"
        ],
    )
    _, schema, _ = setup(path, "shop")
    text = (
        "MATCH (i:Invoice)-[r:CONTAINS]->(p:Product) WHERE NOT i.Invoice STARTS WITH $p2 "
        "AND r.Quantity > $p3 RETURN p.StockCode AS code LIMIT $p1"
    )
    parsed = parse(text, {"p1": 5, "p2": "C", "p3": 0}, schema)
    assert describe(parsed) == (
        "Returns code; where not Invoice.Invoice STARTS WITH $p2 and CONTAINS.Quantity > $p3; "
        "limited to $p1 rows; over Invoice, Product, CONTAINS"
    )
    kept = parse(text.replace("NOT ", ""), {"p1": 5, "p2": "C", "p3": 0}, schema)
    assert "where Invoice.Invoice STARTS WITH $p2 and" in describe(kept)
    # a fixed parameter (its value is not in the question) is part of what the template
    # means, so the description gives its value
    fixed = tuple(dataclasses.replace(q, fixed=q.name == "p2") for q in parsed.parameters)
    assert 'where not Invoice.Invoice STARTS WITH "C" and CONTAINS.Quantity > $p3;' in describe(
        dataclasses.replace(parsed, parameters=fixed)
    )


def test_build_template_rejects_unknown_schema_elements(movies_path):
    _, schema, _ = setup(movies_path, "movies")
    with pytest.raises(RegistryError, match="property Movie.votes"):
        build_template("q", "MATCH (m:Movie) WHERE m.votes > 5 RETURN m.title", {}, schema)
    with pytest.raises(RegistryError, match="label Studio"):
        build_template("q", "MATCH (s:Studio) RETURN s", {}, schema)
    with pytest.raises(RegistryError, match=r"no example value given for \$year"):
        build_template("q", "MATCH (m:Movie) WHERE m.released > $year RETURN m.title", {}, schema)


# --------------------------------------------------------------------------- storage


def test_register_checks_stores_and_links_schema_elements(movies_path, ledger):
    conn, schema, _ = setup(movies_path, "movies")
    record = add(
        ledger, conn, schema, "Which movies did Keanu Reeves act in?", MOVIES_BY_ACTOR,
        literals=True,
    )  # fmt: skip
    assert record.status == APPROVED and record.approved_by == "reviewer"
    assert record.proposed_by == "tester" and record.usage_count == 0
    assert record.template.text.count("$") == 2 and "Keanu" not in record.template.text
    assert [(p.name, p.role, p.example) for p in record.parameters] == [
        ("p1", "compare", "Keanu Reeves"),
        ("p2", "limit", 10),
    ]
    assert record.template.schema_fingerprint == schema.fingerprint
    store = TemplateStore(ledger.conn)
    assert store.get(record.id) == record
    # the same query registered again is the same template
    again = add(ledger, conn, schema, "Keanu's films?", MOVIES_BY_ACTOR, literals=True)
    assert again.id == record.id and len(store.list("movies")) == 1


def test_register_refuses_writes_and_queries_that_do_not_run(movies_path, ledger):
    conn, schema, _ = setup(movies_path, "movies")
    with pytest.raises(RegistryError, match="not a read-only query"):
        add(ledger, conn, schema, "q", "MATCH (m:Movie) SET m.title = 'x' RETURN m.title")
    with pytest.raises(RegistryError, match="does not run"):
        add(ledger, conn, schema, "q", "MATCH (m:Movie) RETURN m.title + date($d)", {"d": "x"})
    assert TemplateStore(ledger.conn).list() == ()


def test_dry_run_checks_but_writes_nothing(movies_path, ledger):
    conn, schema, _ = setup(movies_path, "movies")
    record = add(ledger, conn, schema, "q", MOVIES_BY_ACTOR, literals=True, dry_run=True)
    assert record.template.text and TemplateStore(ledger.conn).list() == ()


def test_proposed_templates_are_stored_but_not_served_until_approved(movies_path, ledger):
    conn, schema, ground = setup(movies_path, "movies")
    record = add(
        ledger, conn, schema, "Which movies did Keanu Reeves act in?", MOVIES_BY_ACTOR,
        literals=True, approved_by="", proposed_by="generator:some-model",
    )  # fmt: skip
    store = TemplateStore(ledger.conn)
    assert record.status == PROPOSED and record.approved_by == ""
    assert store.list("movies", include_proposed=False) == ()
    provider = FakeProvider()
    result = match_template(
        "Keanu's movies?", store.list("movies"), schema, provider.decide, ground
    )
    assert isinstance(result, Declined) and result.reason is RefusalReason.NOT_APPROVED
    assert provider.decide_calls == []  # nothing servable: the model is not asked
    allowed = RegistrySettings(serve_proposed=True)
    assert len(candidates("Keanu's movies?", store.list("movies"), allowed)) == 1

    with pytest.raises(RegistryError, match="who or what"):
        store.approve(record.id, by="")
    approved = store.approve(record.id, by="auto:row-check-v1", note="matched gold rows")
    assert approved.status == APPROVED and approved.approved_by == "auto:row-check-v1"
    assert store.list("movies", include_proposed=False) == (approved,)
    # as of a time before the approval, the template was only proposed
    earlier = store.list("movies", as_of=record.at)
    assert [t.status for t in earlier] == [PROPOSED]
    assert store.list("movies", as_of="2000-01-01") == ()


def test_impact_is_a_path_query_from_the_schema_element(support_path, commits_path, ledger):
    conn, schema, _ = setup(support_path, "support")
    params = {"name": "Acme", "start": "2025-02-01", "end": "2025-03-01", "statuses": ["open"]}
    window = add(ledger, conn, schema, "Acme tickets in February 2025", TICKETS_IN_WINDOW, params)
    tiers = add(
        ledger, conn, schema, "How many customers per tier?",
        "MATCH (c:Customer) RETURN c.tier AS tier, count(c) AS customers",
    )  # fmt: skip
    conn2, schema2, _ = setup(commits_path, "commits")
    add(
        ledger, conn2, schema2, "Commits per author", COMMITS_SINCE,
        {"since": "2024-01-01", "ext": "py", "min": 1},
    )  # fmt: skip
    store = TemplateStore(ledger.conn)

    by_property = store.impact("support", "Ticket.opened_at")
    assert [(i.template_id, i.via) for i in by_property] == [(window.id, ("Ticket.opened_at",))]
    # renaming a label also breaks every template that uses one of its properties
    by_label = {i.template_id: i.via for i in store.impact("support", "Customer")}
    assert by_label == {
        window.id: ("Customer", "Customer.name"),
        tiers.id: ("Customer", "Customer.tier"),
    }
    assert [i.template_id for i in store.impact("support", "RAISED")] == [window.id]
    assert store.impact("support", "Ticket.nope") == ()
    assert store.impact("commits", "Customer") == ()  # another graph's elements are separate
    assert len(store.impact("commits", "Commit.day")) == 1


# --------------------------------------------------------------------------- matching


def test_shortlist_ranks_by_keyword_overlap_and_is_deterministic():
    documents = ["count tickets per status", "movies an actor played in", "list all customers"]
    assert shortlist("which movies did the actor play in", documents, 2) == (1, 0)
    assert shortlist("customers", documents, 5) == (2, 0, 1)
    assert shortlist("anything", documents, 0) == () and shortlist("x", [], 3) == ()


def test_match_fills_a_string_and_limit_parameter_on_movies(movies_path, ledger):
    conn, schema, ground = setup(movies_path, "movies")
    record = add(
        ledger, conn, schema, "Which movies did Keanu Reeves act in?", MOVIES_BY_ACTOR,
        literals=True,
    )  # fmt: skip
    templates = TemplateStore(ledger.conn).list("movies")
    provider = FakeProvider(
        {"template": record.id, "param-p1": "Carrie-Anne Moss", "param-p2": "10"}
    )
    question = "What films was Carrie-Anne Moss in?"
    result = match_template(question, templates, schema, provider.decide, ground)
    assert isinstance(result, Matched)
    assert result.query.params == {"p1": "Carrie-Anne Moss", "p2": 10}
    assert result.query.template_id == record.id and str(result.query.source) == "registry"
    assert run_query(conn, result.query).rows == (("The Matrix",),)
    # default layout: the state lists every template (values as <holes>) after the compact
    # schema; the options are bare ids with a "none" choice
    (state, (asked,)), (_, slots) = provider.decide_calls
    assert "Carrie-Anne Moss" in state and state.startswith("Graph schema. Nodes (properties):")
    assert f"{record.id}: Which movies did <name> act in? (Returns" in state
    assert asked.option_ids == (record.id, "none")
    assert asked.options[0].description == record.id
    assert [q.id for q in slots] == ["param-p1", "param-p2"]
    # the earlier layout is still a setting: question-only state, candidates as options
    legacy = FakeProvider({"template": record.id, "param-p1": "Carrie-Anne Moss", "param-p2": "10"})
    match_template(question, templates, schema, legacy.decide, ground,
                   RegistrySettings(representation="canonical+description"))  # fmt: skip
    (state, (asked,)), _ = legacy.decide_calls
    assert "Carrie-Anne Moss" in state and "schema" not in state
    assert asked.option_ids == (record.id, "none")
    assert "Which movies did Keanu Reeves act in?" in asked.options[0].description
    # three people in all: a low-cardinality property is offered as the whole enumeration
    assert slots[0].option_ids == (
        "Carrie-Anne Moss", "Keanu Reeves", "Lana Wachowski", "NONE_OF_THESE",
    )  # fmt: skip
    assert slots[1].option_ids == ("10", "NONE_OF_THESE")  # the template's usual limit


def test_match_fills_dates_a_list_and_an_entity_on_support(support_path, ledger):
    conn, schema, ground = setup(support_path, "support")
    params = {"name": "Acme", "start": "2025-02-01", "end": "2025-03-01", "statuses": ["open"]}
    record = add(ledger, conn, schema, "Acme open tickets in February 2025", TICKETS_IN_WINDOW,
                 params)  # fmt: skip
    templates = TemplateStore(ledger.conn).list("support")
    provider = FakeProvider(
        {
            "template": (record.id, 0.9),
            "param-name": "Zenith",
            "param-start": "2025-02-01",
            "param-end": "2025-03-01",
            "param-statuses-0": 0.9,  # closed
            "param-statuses-1": 0.2,  # open
        }
    )
    question = "Show Zenith's closed tickets from February 2025"
    result = match_template(question, templates, schema, provider.decide, ground)
    assert isinstance(result, Matched)
    assert result.query.params == {
        "name": "Zenith", "start": "2025-02-01", "end": "2025-03-01", "statuses": ["closed"],
    }  # fmt: skip
    assert run_query(conn, result.query).rows == (("T-2",),)
    slots = {q.id: q for q in provider.decide_calls[1][1]}
    assert slots["param-end"].option_ids == ("2025-02-01", "2025-03-01", "NONE_OF_THESE")
    assert "exclusive end" in slots["param-end"].options[1].description
    assert "Ticket.opened_at < $end" in slots["param-end"].instructions


def test_match_fills_numbers_dates_and_an_enum_on_commits(commits_path, ledger):
    conn, schema, ground = setup(commits_path, "commits")
    record = add(ledger, conn, schema, "Commits per author since 2024-01-01 on py files",
                 COMMITS_SINCE, {"since": "2024-01-01", "ext": "py", "min": 1})  # fmt: skip
    templates = TemplateStore(ledger.conn).list("commits")
    provider = FakeProvider(
        {"template": record.id, "param-since": "2024-01-01", "param-ext": "md", "param-min": "1"}
    )
    question = "Who committed md files since 2024-01-01, counting commits of at least 1 file?"
    result = match_template(question, templates, schema, provider.decide, ground)
    assert isinstance(result, Matched)
    assert result.query.params == {"since": "2024-01-01", "ext": "md", "min": 1}
    assert run_query(conn, result.query).rows == (("bo", 1),)


def test_match_declines_none_low_confidence_and_missing_values(movies_path, ledger):
    conn, schema, ground = setup(movies_path, "movies")
    record = add(
        ledger, conn, schema, "Which movies did Keanu Reeves act in?", MOVIES_BY_ACTOR,
        literals=True,
    )  # fmt: skip
    templates = TemplateStore(ledger.conn).list("movies")

    def run(question, script, settings=None):
        provider = FakeProvider(script)
        result = match_template(question, templates, schema, provider.decide, ground, settings)
        assert isinstance(result, Declined)
        return result, provider

    result, provider = run("Who directed The Matrix?", {"template": "none"})
    assert result.reason is RefusalReason.NOT_APPROVED and len(provider.decide_calls) == 1
    result, _ = run("Keanu Reeves films?", {"template": (record.id, 0.3)})
    assert result.reason is RefusalReason.LOW_CONFIDENCE
    result, _ = run("Keanu Reeves films?", {"template": None})
    assert result.reason is RefusalReason.NOT_APPROVED
    # the question states no year: nothing to offer, so no slot call is made
    text = "MATCH (m:Movie) WHERE m.released > $year RETURN m.title AS title"
    after = add(ledger, conn, schema, "Which movies came out after 1995?", text, {"year": 1995})
    both = TemplateStore(ledger.conn).list("movies")
    provider = FakeProvider({"template": after.id})
    result = match_template("Which movies are recent?", both, schema, provider.decide, ground)
    assert isinstance(result, Declined) and result.reason is RefusalReason.UNGROUNDED_VALUE
    assert len(provider.decide_calls) == 1
    assert result.missing == ("a value for $year (Movie.released)",)
    result, _ = run(
        "Keanu Reeves films?",
        {"template": record.id, "param-p1": "NONE_OF_THESE", "param-p2": "10"},
    )
    assert result.reason is RefusalReason.UNGROUNDED_VALUE
    result, _ = run(
        "Keanu Reeves films?",
        {"template": record.id, "param-p1": ("Keanu Reeves", 0.2), "param-p2": "10"},
    )
    assert result.reason is RefusalReason.LOW_CONFIDENCE
    result, _ = run(
        "Keanu Reeves films?",
        {"template": (record.id, 0.6)},
        RegistrySettings(min_match_probability=0.7),
    )
    assert result.reason is RefusalReason.LOW_CONFIDENCE


def test_shortlist_k_and_representation_are_settings(support_path, ledger):
    conn, schema, ground = setup(support_path, "support")
    for index, status in enumerate(("open", "closed")):
        text = f"MATCH (t:Ticket) WHERE t.status = '{status}' RETURN count(t) AS n{index}"
        add(ledger, conn, schema, f"How many {status} tickets are there? (v{index})", text)
    add(ledger, conn, schema, "List customer names", "MATCH (c:Customer) RETURN c.name AS name")
    templates = TemplateStore(ledger.conn).list("support")
    settings = RegistrySettings(shortlist_k=2, representation="all")
    provider = FakeProvider({"template": "none"})
    match_template("how many tickets are open", templates, schema, provider.decide, ground,
                   settings)  # fmt: skip
    asked = provider.decide_calls[0][1][0]
    assert len(asked.options) == 3  # two candidates and "none"
    assert all("tickets" in o.description for o in asked.options[:2])
    assert "Cypher: MATCH (t:Ticket)" in asked.options[0].description


def test_each_template_line_in_the_match_state_says_what_its_columns_hold(movies_path, ledger):
    conn, schema, ground = setup(movies_path, "movies")
    record = add(ledger, conn, schema, "Which movies did Keanu Reeves act in?", MOVIES_BY_ACTOR,
                 literals=True)  # fmt: skip
    templates = TemplateStore(ledger.conn).list("movies")
    for returns, expected in ((True, True), (False, False)):
        provider = FakeProvider({"template": "none"})
        settings = RegistrySettings(state_returns=returns)
        match_template("Who directed Speed?", templates, schema, provider.decide, ground, settings)
        state = provider.decide_calls[0][0]
        line = next(x for x in state.splitlines() if x.startswith(record.id))
        assert ("[returns: " in line) is expected
        if expected:
            assert line.endswith("[returns: title = Movie.title]")
