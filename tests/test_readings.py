"""Scoped readings (`shuttle.readings`, `shuttle.graph.readings`): a correction for one asker or
one team keeps the stored query everyone else gets, and `ask` serves the asker's own reading,
then their team's, then everyone's. FakeProvider only; stores in tmp_path."""

import dataclasses

import pytest
import relate

from shuttle import readings, recall, teach
from shuttle.contracts import EVIDENCE_CORRECTION, Answer, ParameterSpec
from shuttle.graph import Ledger, TemplateStore, weave
from shuttle.graph import readings as held
from shuttle.graph.teach import link_asker
from shuttle.pipeline import ask, open_graph
from shuttle.present import outcome_dict
from shuttle.providers import FakeProvider
from shuttle.registry.register import build_template
from shuttle.session import narrate
from shuttle.session.model import Step
from shuttle.session.shell import Shell
from shuttle.session.toolbox import Toolbox
from tests.test_session import Agent, result_of, say, use

# Enterprise segment: Acme and Bolt; enterprise plan tier: Acme and Crab.
CUSTOMERS = [
    ("Acme", "Enterprise", "enterprise", [(100.0, "overdue"), (1000.0, "paid")]),
    ("Bolt", "Enterprise", "business", [(20.0, "overdue")]),
    ("Crab", "SMB", "enterprise", [(3.0, "overdue")]),
    ("Dune", "SMB", "starter", [(4000.0, "overdue")]),
]
SEGMENT_OVERDUE, TIER_OVERDUE, SEGMENT_ALL = 120.0, 103.0, 1120.0

Q = "What is the overdue balance of the enterprise accounts?"
TIER = (
    "MATCH (c:Customer)-[:HAS_INVOICE]->(i:Invoice) WHERE c.plan_tier = 'enterprise' "
    "AND i.status = 'overdue' RETURN sum(i.amount) AS overdue"
)
SEGMENT = TIER.replace("c.plan_tier = 'enterprise'", "c.segment = 'Enterprise'")
SEGMENT_ANY = (
    "MATCH (c:Customer)-[:HAS_INVOICE]->(i:Invoice) WHERE c.segment = 'Enterprise' "
    "RETURN sum(i.amount) AS overdue"
)


def build_company(path):
    conn = relate.connect(database=str(path))
    for name, segment, tier, invoices in CUSTOMERS:
        conn.execute(
            "CREATE (:Customer {name: $name, segment: $segment, plan_tier: $tier})",
            {"name": name, "segment": segment, "tier": tier},
        )
        for amount, status in invoices:
            conn.execute(
                "MATCH (c:Customer {name: $name}) "
                "CREATE (c)-[:HAS_INVOICE]->(:Invoice {amount: $amount, status: $status})",
                {"name": name, "amount": amount, "status": status},
            )
    conn.close()
    return path


@pytest.fixture
def company(tmp_path):
    graph = open_graph(build_company(tmp_path / "company.rl"), notes=False)
    yield graph
    graph.conn.close()


def decisions(**scripted):
    def decide(state, question):
        default = {"answerable": 0.9, "verify": 0.9}.get(question.id)
        value = scripted.get(question.id.replace("-", "_"), default)
        return value(question) if callable(value) else value

    return decide


def taught(graph, ledger, query, who, question=Q):
    ran = teach.run(query, {}, question, graph, ledger, caller=who)
    assert isinstance(ran, Answer)
    kept = teach.remember(ran.answer_id, graph, ledger, FakeProvider(decisions()))
    assert kept.served
    return TemplateStore(ledger.conn).get(kept.template_id)


def asked(graph, ledger, who, question=Q, **scripted):
    """`ask` as `who` (no model call for the wording a stored query was taught for), with the
    answer recorded as given to `who`."""
    outcome = ask(question, graph, ledger, FakeProvider(decisions(**scripted)), asker=who)
    assert isinstance(outcome, Answer), outcome
    link_asker(ledger.conn, outcome.answer_id, who)
    return outcome


def total(outcome):
    return outcome.rows.rows[0][0]


@pytest.fixture
def two(company, ledger):
    """Everyone reads "enterprise" as the plan tier; ops-agent, for itself, as the segment."""
    tier = taught(company, ledger, TIER, "finance-agent")
    segment = taught(company, ledger, SEGMENT, "ops-agent")
    done = recall.correct(
        ledger, company, tier.id, by="ops-agent", new_id=segment.id, scope="me",
        note="enterprise means the customer segment",
    )  # fmt: skip
    assert done["scope"] == "me" and done["readers"] == ["ops-agent"]
    return tier, segment


# ------------------------------------------------------------------ scope me


def test_a_reading_for_me_leaves_the_stored_query_served_to_everyone_else(company, ledger, two):
    tier, segment = two
    old = TemplateStore(ledger.conn).get(tier.id)
    assert not [e for e in old.evidence if e.kind == EVIDENCE_CORRECTION]  # nothing retired
    assert weave.corrections(ledger.conn, tier.id)["corrected_by"] == []
    assert held.alternatives(ledger.conn) == {segment.id}

    finance = asked(company, ledger, "finance-agent")
    assert finance.template_id == tier.id and total(finance) == TIER_OVERDUE
    said = outcome_dict(finance)
    assert said["reading_for"] == "everyone" and said["reading_label"] == "plan tier"
    assert said["other_readings"] == [
        {"template_id": segment.id, "reading": "segment", "held_by": ["ops-agent"]}
    ]
    assert readings.said(said) == (
        "everyone's reading: plan tier; 1 other (ops-agent) reads it as segment"
    )

    ops = asked(company, ledger, "ops-agent")
    assert ops.template_id == segment.id and total(ops) == SEGMENT_OVERDUE
    mine = outcome_dict(ops)
    assert mine["reading_for"] == "you" and mine["reading_label"] == "segment"
    assert mine["other_readings"] == []  # nobody else holds another reading
    assert readings.said(mine) == "your reading: segment; everyone else gets plan tier"
    # the same words, the values the question named carried to the other field
    assert ops.query.params == {
        p.name: v
        for p in segment.parameters
        for v in [{"segment": "Enterprise", "status": "overdue"}[p.property]]
    }

    nobody = asked(company, ledger, "")  # an asker with no name gets everyone's reading
    assert nobody.template_id == tier.id and outcome_dict(nobody)["reading_for"] == "everyone"


def test_an_alternative_is_never_matched_on_its_own_for_another_asker(company, ledger, two):
    tier, segment = two
    # a wording only the alternative was ever taught for still reaches everyone's reading
    provider = FakeProvider(decisions(template=(tier.id, 0.95)), default_first=True)
    outcome = ask("How much do enterprise customers owe overdue?", company, ledger, provider,
                  asker="finance-agent")  # fmt: skip
    offered = [q.option_ids for _, qs in provider.decide_calls for q in qs if q.id == "template"]
    assert offered and all(segment.id not in ids for ids in offered)
    assert outcome.question.text and tier.id in {i for ids in offered for i in ids}


# ------------------------------------------------------------------ lookup order


def test_the_lookup_serves_the_asker_then_the_team_then_everyone(company, ledger, two):
    tier, segment = two
    anything = taught(company, ledger, SEGMENT_ANY, "lead")
    held.join_team(ledger.conn, "ops-agent", "ops")
    held.join_team(ledger.conn, "ops-b", "ops")
    recall.correct(ledger, company, tier.id, by="lead", new_id=anything.id, scope="team",
                   team="ops", note="ops counts every invoice")  # fmt: skip

    own = asked(company, ledger, "ops-agent")  # its own reading beats its team's
    assert own.template_id == segment.id and outcome_dict(own)["reading_for"] == "you"
    team = asked(company, ledger, "ops-b")
    assert team.template_id == anything.id and total(team) == SEGMENT_ALL
    said = outcome_dict(team)
    assert said["reading_for"] == "team:ops"
    assert {o["template_id"]: o["held_by"] for o in said["other_readings"]} == {
        segment.id: ["ops-agent"]
    }
    rest = asked(company, ledger, "finance-agent")
    assert rest.template_id == tier.id and outcome_dict(rest)["reading_for"] == "everyone"
    holders = {r["template_id"]: r["held_by"] for r in outcome_dict(rest)["readings"]}
    assert holders == {tier.id: [], segment.id: ["ops-agent"], anything.id: ["team:ops"]}

    # the traversal, read straight
    found = held.lookup(ledger.conn, tier.id, "ops-b")
    assert found["yours"] == [] and found["teams"] == [{"team": "ops", "id": anything.id}]
    assert found["everyone"] == [tier.id]


def test_a_newer_reading_of_the_same_asker_replaces_its_older_one(company, ledger, two):
    tier, segment = two
    anything = taught(company, ledger, SEGMENT_ANY, "ops-agent")
    recall.correct(ledger, company, segment.id, by="ops-agent", new_id=anything.id, scope="me")
    ops = asked(company, ledger, "ops-agent")
    assert ops.template_id == anything.id and total(ops) == SEGMENT_ALL
    assert asked(company, ledger, "finance-agent").template_id == tier.id


def test_a_preference_never_binds_to_a_stored_query_outside_the_family(company, ledger, two):
    tier, segment = two
    other = taught(company, ledger, "MATCH (c:Customer) RETURN count(c) AS customers",
                   "x", question="How many customers are there?")  # fmt: skip
    held.prefer(ledger.conn, other.id, agent="finance-agent", by="x", note="")
    assert held.lookup(ledger.conn, tier.id, "finance-agent")["yours"] == []
    finance = asked(company, ledger, "finance-agent")
    assert finance.template_id == tier.id and total(finance) == TIER_OVERDUE
    # nor the other way: the family's readings are not served for that question
    count = asked(company, ledger, "ops-agent", question="How many customers are there?")
    assert count.template_id == other.id and count.served_reading is None


# ------------------------------------------------------------------ earlier answers


def test_recompute_for_one_asker_reruns_only_that_askers_answers(company, ledger):
    tier = taught(company, ledger, TIER, "finance-agent")
    first = {who: asked(company, ledger, who).answer_id for who in ("finance-agent", "ops-agent")}
    segment = taught(company, ledger, SEGMENT, "ops-agent")
    done = recall.correct(ledger, company, tier.id, by="ops-agent", new_id=segment.id,
                          scope="me")  # fmt: skip
    assert done["answers"] == 1 and done["agents"] == ["ops-agent"]
    redone = recall.recompute(ledger, company, tier.id, new_id=segment.id,
                              agents=done["readers"])  # fmt: skip
    assert [item["answer"] for item in redone["recomputed"]] == [first["ops-agent"]]
    assert redone["recomputed"][0]["new_rows"] == 1 and redone["skipped"] == []
    by_answer = {row["answer"]: row for row in weave.recall(ledger.conn, tier.id)}
    assert by_answer[first["finance-agent"]]["recomputed_as"] == []
    assert len(by_answer[first["ops-agent"]]["recomputed_as"]) == 1
    # the finance agent's answer carries no correction mark: nothing corrected the query
    assert weave.since_corrected(ledger.conn, first["finance-agent"]) == []


def test_a_correction_for_a_team_reruns_its_members_answers(company, ledger):
    tier = taught(company, ledger, TIER, "finance-agent")
    held.join_team(ledger.conn, "ops-agent", "ops")
    first = {who: asked(company, ledger, who).answer_id for who in ("finance-agent", "ops-agent")}
    segment = taught(company, ledger, SEGMENT, "ops-agent")
    done = recall.correct(ledger, company, tier.id, by="ops-agent", new_id=segment.id,
                          scope="team")  # fmt: skip
    assert done["team"] == "ops" and done["readers"] == ["ops-agent"]
    redone = recall.recompute(ledger, company, tier.id, new_id=segment.id, agents=["ops-agent"])
    assert [item["answer"] for item in redone["recomputed"]] == [first["ops-agent"]]
    with pytest.raises(Exception, match="belongs to no team"):
        recall.correct(ledger, company, tier.id, by="nobody", new_id=segment.id, scope="team")


# ------------------------------------------------------------------ later corrections


def test_correcting_everyones_reading_later_keeps_the_askers_reading(company, ledger, two):
    tier, segment = two
    fixed = taught(company, ledger, TIER.replace("sum(i.amount)", "round(sum(i.amount))"), "x")
    # "everyone" on an answer served from ops-agent's reading corrects everyone's reading
    done = recall.correct(ledger, company, segment.id, by="lead", new_id=fixed.id)
    assert done["old"] == tier.id and done["scope"] == "everyone"
    assert asked(company, ledger, "finance-agent").template_id == fixed.id
    ops = asked(company, ledger, "ops-agent")
    assert ops.template_id == segment.id and outcome_dict(ops)["reading_for"] == "you"


def test_a_preference_follows_a_correction_of_its_own_stored_query(company, ledger, two):
    tier, segment = two
    newer = taught(company, ledger, SEGMENT.replace("sum(i.amount)", "round(sum(i.amount))"), "x")
    weave.link_correction(ledger.conn, newer.id, segment.id, by="x", note="")
    TemplateStore(ledger.conn).add_evidence(segment.id, EVIDENCE_CORRECTION, by="x")
    assert held.lookup(ledger.conn, tier.id, "ops-agent")["yours"] == [newer.id]
    ops = asked(company, ledger, "ops-agent")
    assert ops.template_id == newer.id and outcome_dict(ops)["reading_for"] == "you"


def test_a_preference_whose_query_is_no_longer_served_falls_back_and_says_so(company, ledger, two):
    tier, segment = two
    TemplateStore(ledger.conn).add_evidence(segment.id, EVIDENCE_CORRECTION, by="drift")
    ops = asked(company, ledger, "ops-agent")
    said = outcome_dict(ops)
    assert ops.template_id == tier.id and said["reading_for"] == "everyone"
    assert said["reading_note"] == "the reading for you is not served now"


# ------------------------------------------------------------------ as before


def test_a_memory_without_readings_answers_exactly_as_before(company, ledger):
    tier = taught(company, ledger, TIER, "finance-agent")
    outcome = asked(company, ledger, "ops-agent")
    assert outcome.template_id == tier.id and outcome.served_reading is None
    assert set(outcome_dict(outcome)) == {
        "status", "answer_id", "path", "reused", "trust", "trust_reasons", "reading",
        "template_id", "query", "params", "columns", "rows", "row_count", "truncated",
        "cost_usd",
    }  # fmt: skip
    assert held.alternatives(ledger.conn) == set()
    # a correction for everyone works as it always did: no readings are involved
    segment = taught(company, ledger, SEGMENT, "ops-agent")
    recall.correct(ledger, company, tier.id, by="lead", new_id=segment.id)
    after = asked(company, ledger, "finance-agent")
    assert after.template_id == segment.id and after.served_reading is None


# ------------------------------------------------------------------ value binding


def test_a_reading_takes_only_values_the_question_names(company, ledger, two):
    tier, segment = two
    assert [p.name for p in tier.parameters] == [p.name for p in segment.parameters]

    def value(question):  # "business" where the data holds it, else none of these
        return "business" if "business" in question.option_ids else "NONE_OF_THESE"

    # "business" is a plan tier and no segment: ops-agent's reading has no value for it, so
    # it is asked for one; the question names none, and everyone's reading is served instead
    business = asked(
        company, ledger, "ops-agent", "What is the overdue balance of the business accounts?",
        template=(tier.id, 0.99), param_p1=value, param_p2="overdue",
    )  # fmt: skip
    said = outcome_dict(business)
    assert business.template_id == tier.id and total(business) == 20.0
    assert said["reading_for"] == "everyone"
    assert said["reading_note"] == "the reading for you does not fit this question"


def test_a_reading_that_holds_its_value_as_text_is_not_served_for_another(company, ledger):
    tier = taught(company, ledger, TIER, "finance-agent")
    query = (
        "MATCH (c:Customer)-[:HAS_INVOICE]->(i:Invoice) WHERE trim(c.segment) = 'Enterprise' "
        "AND i.status = 'overdue' RETURN sum(i.amount) AS overdue"
    )
    record, _ = build_template(Q, query, {}, company.schema, literals=True)
    assert [p.property for p in record.parameters] == ["status"]  # the segment stays text
    literal = taught(company, ledger, query, "ops-agent")
    recall.correct(ledger, company, tier.id, by="ops-agent", new_id=literal.id, scope="me")
    outcome = asked(
        company, ledger, "ops-agent", "What is the overdue balance of the business accounts?",
        template=(tier.id, 0.99), param_p1="business", param_p2="overdue",
    )  # fmt: skip
    assert outcome.template_id == tier.id  # not the literal 'Enterprise' for "business"
    assert asked(company, ledger, "ops-agent").template_id == literal.id  # its own words: yes


def test_a_reading_binds_a_value_from_the_question_as_the_data_spells_it(company, ledger):
    # ops-agent's reading compares through a function, so its value comes from the question's
    # words and is bound as the data holds it ("ENTERPRISE" -> toLower("Enterprise"))
    tier = taught(company, ledger, TIER, "finance-agent")
    query = (
        "MATCH (c:Customer)-[:HAS_INVOICE]->(i:Invoice) WHERE toLower(c.segment) = $seg "
        "AND i.status = 'overdue' RETURN sum(i.amount) AS overdue"
    )
    ran = teach.run(query, {"seg": "enterprise"}, Q, company, ledger, caller="ops-agent")
    kept = teach.remember(ran.answer_id, company, ledger, FakeProvider(decisions()))
    lowered = TemplateStore(ledger.conn).get(kept.template_id)
    recall.correct(ledger, company, tier.id, by="ops-agent", new_id=lowered.id, scope="me")

    def value(question):
        return "enterprise" if "enterprise" in question.option_ids else "overdue"

    outcome = asked(
        company, ledger, "ops-agent", "Overdue balance of ENTERPRISE customers?",
        template=(tier.id, 0.99), param_p1=value, param_p2="overdue", param_seg="ENTERPRISE",
    )  # fmt: skip
    assert outcome.template_id == lowered.id and outcome.query.params["seg"] == "enterprise"
    assert total(outcome) == SEGMENT_OVERDUE
    assert outcome_dict(outcome)["reading_for"] == "you"


# ------------------------------------------------------------------ pure parts


def named(record, template_id):
    return dataclasses.replace(
        record, template=dataclasses.replace(record.template, id=template_id)
    )


def test_labels_name_what_sets_each_reading_apart(company):
    def record(text, name=""):
        built, _ = build_template(Q, text, {}, company.schema, literals=False)
        return named(built, name or text)

    a = record("MATCH (c:Customer) WHERE c.plan_tier = 'enterprise' RETURN c")
    b = record("MATCH (c:Customer) WHERE c.segment = 'Enterprise' RETURN c")
    c = record("MATCH (c:Customer) WHERE c.segment = 'SMB' RETURN c")
    d = record("MATCH (c:Customer) RETURN c")
    assert readings.labels([a, b], {}) == {a.id: "plan tier", b.id: "segment"}
    assert readings.labels([b, c], {})[c.id] == "segment = SMB"
    e = record("MATCH (c:Customer) RETURN c", "x")
    assert readings.labels([d, e], {"x": "mine"}) == {d.id: "no filter", "x": "mine"}


def test_labels_say_the_true_operator_and_never_a_wrong_equality(company):
    def record(text, name):
        built, _ = build_template(Q, text, {}, company.schema, literals=False)
        return named(built, name)

    active = record("MATCH (c:Customer) WHERE c.segment = 'SMB' RETURN c", "a")
    other = "MATCH (c:Customer) WHERE c.segment IS NULL OR c.segment <> 'Enterprise' RETURN c"
    unchurned = record(other, "b")
    got = readings.labels([active, unchurned], {"b": "For finance-agent, small means ..."})
    assert got == {"a": "segment = SMB", "b": "segment empty or segment ≠ Enterprise"}
    coalesced = "MATCH (c:Customer) WHERE coalesce(c.segment, '') <> 'Enterprise' RETURN c"
    got = readings.labels([active, record(coalesced, "c")], {})
    assert got == {"a": "segment = SMB", "c": "segment empty or segment ≠ Enterprise"}
    # three conditions mixing AND and OR cannot be said simply: the note, without "For X,"
    mixed = (
        "MATCH (c:Customer) WHERE c.segment IS NULL OR c.segment <> 'x' AND c.segment <> 'y' "
        "RETURN c"
    )
    note = {"m": "For finance-agent, active means not churned"}
    assert readings.labels([active, record(mixed, "m")], note)["m"] == "active means not churned"


def test_said_names_no_stored_query_when_a_reading_has_no_label():
    served = {"reading_for": "everyone", "reading_label": "",
              "other_readings": [{"reading": "", "held_by": ["finance-agent"]}]}  # fmt: skip
    line = readings.said(served)
    assert "the stored query" not in line
    assert line == "everyone's reading; 1 other (finance-agent) has another reading"


def test_the_page_reads_a_query_with_its_true_operators():
    from shuttle.graph.records import filters, readings_of

    text = "MATCH (c:Customer) WHERE c.status IS NULL OR c.status <> $p RETURN c"
    assert readings_of(text, {"p": "churned"}) == {
        "Customer.status": "status empty or status ≠ churned"
    }
    text = (
        "MATCH (i:Invoice) WHERE NOT i.status = 'paid' AND i.amount >= 100 AND i.amount < 500 "
        "RETURN i"
    )
    assert readings_of(text, {}) == {
        "Invoice.status": "status ≠ paid",
        "Invoice.amount": "amount ≥ 100 and amount < 500",
    }
    assert filters(text, {}) == []  # a negated comparison is no equality filter
    text = "MATCH (c:Customer) WHERE coalesce(c.status, '') <> $p RETURN c"
    assert readings_of(text, {"p": "churned"}) == {
        "Customer.status": "status empty or status ≠ churned"
    }
    assert readings_of(
        "MATCH (c:Customer) WHERE c.region IN $r RETURN c", {"r": ["EMEA", "APAC"]}
    ) == {"Customer.region": "region in EMEA, APAC"}
    assert readings_of("MATCH (c:Customer) WHERE c.status = $x RETURN c", {}) == {
        "Customer.status": None
    }


def test_a_scope_is_read_off_the_start_of_a_correction():
    assert readings.scope_of("enterprise means x") == ("everyone", "", "enterprise means x")
    assert readings.scope_of("--for me enterprise means x") == ("me", "", "enterprise means x")
    assert readings.scope_of("--for team --team ops x") == ("team", "ops", "x")
    assert readings.scope_of("--for=everyone x") == ("everyone", "", "x")
    with pytest.raises(ValueError, match="--for takes one of"):
        readings.scope_of("--for them x")


def test_carry_values_is_still_reachable_from_recall(company):
    spec = ParameterSpec("s", "STRING", "compare", "Customer", "segment", "=", "SMB")
    assert recall.carry_values is readings.carry_values
    built, _ = build_template("q", "MATCH (c:Customer) RETURN c", {}, company.schema)
    old = dataclasses.replace(built, parameters=(spec,))
    assert readings.carry_values(old, old, {"s": "closed"}) == ({"s": "closed"}, "")


# ------------------------------------------------------------------ the live session


@pytest.fixture
def box(tmp_path):
    box = Toolbox(build_company(tmp_path / "data.rl"), tmp_path / "memory.rl",
                  lambda ledger: FakeProvider(decisions(), default_first=True))  # fmt: skip
    yield box
    box.close()


def test_the_session_keeps_a_reading_for_one_asker_and_says_whose_each_answer_is(box):
    agent = Agent(
        # finance-agent works the question out and teaches the plan-tier reading
        [use("ask", question=Q)],
        [use("run", query=TIER, question=Q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("103 overdue.")],
        # ops-agent gets it from memory
        [use("ask", question=Q)],
        [say("103.")],
        # ops-agent: for me, enterprise is the segment (the agent passes no scope itself)
        [use("run", query=SEGMENT, question=Q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        lambda m: [
            use(
                "recall",
                template_id=shell.exchanges[0].template_id,
                correct_with=result_of(m)["template_id"],
                recompute=True,
                note="segment",
            )
        ],  # fmt: skip
        [say("Kept your reading.")],
        [use("ask", question=Q)],
        [say("120.")],
        [use("ask", question=Q)],
        [say("103.")],
    )
    printed = []
    shell = Shell(box, agent, out=printed.append, who="finance-agent")
    shell.handle(Q)
    shell.handle("/as ops-agent")
    shell.handle(Q)
    shell.handle("/correct --for me enterprise means the customer segment")
    sent = agent.seen[6][0]["content"]
    assert 'scope "me"' in sent and "enterprise means the customer segment" in sent
    correction = shell.exchanges[-1]
    assert correction.who == "ops-agent"
    recalled = correction.last("recall")
    assert recalled.args["scope"] == "me" and recalled.args["caller"] == "ops-agent"
    assert recalled.data["corrected"]["scope"] == "me"
    assert len(recalled.data["recompute"]["recomputed"]) == 1  # ops-agent's one answer
    text = "\n".join(printed)
    assert "kept a reading of these words for ops-agent only" in text
    assert "the stored query stays everyone else's" in text

    del printed[:]
    shell.handle(Q)
    ops = shell.exchanges[-1].last("ask", "answered").data
    assert ops["reading_for"] == "you" and ops["rows"] == [[SEGMENT_OVERDUE]]
    text = "\n".join(printed)
    assert "your reading: segment; everyone else gets plan tier" in text
    assert "answered from memory" in text and "· your reading: segment" in text

    del printed[:]
    shell.handle("/as finance-agent")
    shell.handle(Q)
    finance = shell.exchanges[-1].last("ask", "answered").data
    assert finance["reading_for"] == "everyone" and finance["rows"] == [[TIER_OVERDUE]]
    assert "1 other (ops-agent) reads it as segment" in "\n".join(printed)
    # a correction is not an answer to correct
    assert shell._last_answered(stored=True) is shell.exchanges[-1]


def test_narration_of_a_scoped_recall_says_whose_reading_changed():
    data = {"served": [], "corrected": {"answers": 1, "scope": "me", "by": "ops-agent"},
            "recompute": {"recomputed": [], "skipped": []}}  # fmt: skip
    did, outcome, _ = narrate.step_lines(Step("recall", {"correct_with": "t2"}, data))
    assert did == "kept a reading of these words for ops-agent only"
    assert outcome == "1 answer of ops-agent marked, 0 recomputed; the stored query stays " + (
        "everyone else's"
    )


@pytest.fixture
def ledger(tmp_path):
    ledger = Ledger.open(tmp_path / "ledger.rl")
    yield ledger
    ledger.close()


def test_the_page_gets_whose_reading_an_answer_was():
    from shuttle.session import web

    data = {"status": "answered", "reading_for": "you", "reading_label": "segment",
            "readings": [{"template_id": "a", "reading": "segment", "held_by": ["ops-agent"],
                          "everyone": False, "served": True},
                         {"template_id": "b", "reading": "plan tier", "held_by": [],
                          "everyone": True, "served": False}],
            "other_readings": [], "rows": [[1]], "columns": ["n"], "query": "RETURN 1"}  # fmt: skip
    event = web.step_event(1, Step("ask", {}, data))
    assert event["readings"] == {
        "reading_for": "you", "reading_label": "segment", "readings": data["readings"],
        "other_readings": [], "said": "your reading: segment; everyone else gets plan tier",
    }  # fmt: skip
    plain = web.step_event(1, Step("ask", {}, {k: data[k] for k in ("status", "rows", "columns")}))
    assert "readings" not in plain
