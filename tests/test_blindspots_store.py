"""Blind-spot notes kept in the memory graph (`shuttle.graph.blindspots`): which fields a stored
query compares with fixed values, the values the data holds, and the notes computed from them.
Also holds `build_memory`, the memory the other weave tests share. FakeProvider only; stores in
tmp_path."""

import pytest
import relate

from shuttle import teach
from shuttle.graph import Ledger, blindspots
from shuttle.graph import teach as memory
from shuttle.pipeline import open_graph
from shuttle.providers import FakeProvider
from tests.conftest import SUPPORT, build

EXTRA = [
    "CREATE (:Ticket {key: 'T-3', status: 'pending', "
    "opened_at: localdatetime('2025-02-05T08:00:00')})"
]
ATTENTION = "Which tickets need attention?"
ATTENTION_QUERY = (
    "MATCH (t:Ticket) WHERE t.status IN ['open', 'pending'] RETURN t.key AS key ORDER BY key"
)
EVERY = "List every ticket with its status"
EVERY_QUERY = "MATCH (t:Ticket) RETURN t.key AS key, t.status AS status ORDER BY key"
KEYED = "Show ticket T-1 with its status"
KEYED_QUERY = "MATCH (t:Ticket) WHERE t.key = 'T-1' RETURN t.key AS key, t.status AS status"
OSLO = "What is the weather in Oslo?"


def decisions(**scripted):
    def decide(state, question):
        default = {"answerable": 0.9, "verify": 0.9}.get(question.id)
        value = scripted.get(question.id.replace("-", "_"), default)
        return value(state) if callable(value) else value

    return decide


class Memory:
    """A built memory store: paths and the ids worth asserting on."""

    def __init__(self, data, ledger, graph, subject, opinion, answers):
        self.data, self.ledger, self.graph = data, ledger, graph
        self.subject, self.opinion, self.answers = subject, opinion, answers


WORDINGS = (
    ("bo-agent", "What tickets are still active?"),
    ("cy-agent", "Which tickets are in play?"),
    ("ada-agent", "Which open or pending tickets exist?"),  # this one names the values
)


def build_memory(
    tmp_path,
    subject=(ATTENTION, ATTENTION_QUERY),
    opinion=(EVERY, EVERY_QUERY),
    name="support",
    noted=True,
):
    """A data graph with three ticket statuses, and a memory in which ada-agent taught a query
    that reads two of them, bo-agent and cy-agent (and ada-agent again, with a question that
    names the values) were served it, cy-agent taught a second query that reads the field
    unfiltered (`opinion`, None for none), and one question was refused. Both stores are
    closed. `noted` reads the stored queries for blind spots, as `ask` does on first use."""
    data = build(tmp_path / f"{name}.rl", [*SUPPORT, *EXTRA])
    path = tmp_path / f"{name}-memory.rl"
    graph = open_graph(data, notes=False)
    ledger = Ledger.open(path)
    try:
        provider = FakeProvider(decisions())
        teach.prepare(graph, ledger, provider)
        ran = teach.run(subject[1], {}, subject[0], graph, ledger, caller="ada-agent")
        kept = teach.remember(ran.answer_id, graph, ledger, provider)
        assert kept.stored and kept.served
        served = []
        for who, wording in WORDINGS:
            fake = FakeProvider(decisions(template=(kept.template_id, 0.95)))
            got = teach.ask(wording, graph, ledger, fake)
            assert got.template_id == kept.template_id
            memory.link_asker(ledger.conn, got.answer_id, who)
            served.append(got.answer_id)
        second_id, second_answer = "", ""
        if opinion:
            ran2 = teach.run(opinion[1], {}, opinion[0], graph, ledger, caller="cy-agent")
            second = teach.remember(ran2.answer_id, graph, ledger, provider)
            assert second.stored
            second_id, second_answer = second.template_id, ran2.answer_id
        refused = teach.ask(OSLO, graph, ledger, FakeProvider(decisions(answerable=0.05)))
        memory.link_asker(ledger.conn, refused.answer_id, "bo-agent")
        if noted:
            blindspots.record(ledger.conn, graph.conn, graph.name)
        answers = {"taught": ran.answer_id, "served": served, "second": second_answer,
                   "refused": refused.answer_id}  # fmt: skip
        return Memory(data, path, graph.name, kept.template_id, second_id, answers)
    finally:
        ledger.close()
        graph.conn.close()


@pytest.fixture
def mem(tmp_path):
    return build_memory(tmp_path)


@pytest.fixture
def unnoted(tmp_path):
    return build_memory(tmp_path, noted=False)


def read(path, statement, **params):
    conn = relate.connect(database=str(path), read_only=True)
    try:
        return conn.execute(statement, params).data()
    finally:
        conn.close()


def filters_of(m, template_id):
    conn = relate.connect(database=str(m.ledger), read_only=True)
    try:
        return blindspots._run(conn, blindspots.FILTERS, id=template_id)
    finally:
        conn.close()


def write(m):
    """The memory and data connections, for the functions that need both."""
    return Ledger.open(m.ledger), relate.connect(database=str(m.data), read_only=True)


# ------------------------------------------------------------------ record


def test_record_links_each_query_to_the_fields_it_compares_with_fixed_values(unnoted):
    ledger, data = write(unnoted)
    try:
        assert blindspots.record(ledger.conn, data, "support") == 1
    finally:
        ledger.close()
        data.close()
    (row,) = filters_of(unnoted, unnoted.subject)
    assert row["name"] == "Ticket.status" and row["key"] == "support|property|Ticket.status"
    assert sorted(row["constants"]) == ["open", "pending"] and not row["params"]
    assert row["negated"] is False
    assert sorted(row["present"]) == ["closed", "open", "pending"]
    assert filters_of(unnoted, unnoted.opinion) == []  # it filters nothing


def test_the_fields_values_and_the_reading_time_are_stored(unnoted):
    ledger, data = write(unnoted)
    try:
        blindspots.record(ledger.conn, data, "support")
        elements = {
            r["name"]: r
            for r in ledger.conn.execute(
                "MATCH (e:SchemaElement) RETURN e.name AS name, e.value_set AS values, "
                "e.value_set_at AS at"
            ).data()
        }
        templates = {
            r["id"]: r["at"]
            for r in ledger.conn.execute(
                "MATCH (t:Template) RETURN t.id AS id, t.filters_at AS at"
            ).data()
        }
    finally:
        ledger.close()
        data.close()
    assert sorted(elements["Ticket.status"]["values"]) == ["closed", "open", "pending"]
    assert elements["Ticket.status"]["at"]
    assert elements["Customer.name"]["values"] is None  # no stored query compares it
    assert all(templates.values()) and set(templates) == {unnoted.subject, unnoted.opinion}


def test_record_is_idempotent_reads_a_query_once_and_again_with_force(unnoted):
    ledger, data = write(unnoted)
    try:
        assert blindspots.record(ledger.conn, data, "support") == 1
        assert blindspots.record(ledger.conn, data, "support") == 0
        assert blindspots.record(ledger.conn, data, "support", force=True) == 1
        count = ledger.conn.execute(
            "MATCH (:Template)-[f:FILTERS]->(:SchemaElement) RETURN count(f) AS n"
        ).data()
    finally:
        ledger.close()
        data.close()
    assert count == [{"n": 1}]  # one link, however often it was read


def test_a_template_id_reads_only_that_stored_query(unnoted):
    ledger, data = write(unnoted)
    try:
        assert blindspots.record(ledger.conn, data, "support", template_id=unnoted.opinion) == 0
        marked = {
            r["id"]: r["at"]
            for r in ledger.conn.execute(
                "MATCH (t:Template) RETURN t.id AS id, t.filters_at AS at"
            ).data()
        }
        assert marked[unnoted.opinion] and marked[unnoted.subject] is None
        assert blindspots.record(ledger.conn, data, "support", template_id=unnoted.subject) == 1
    finally:
        ledger.close()
        data.close()
    assert len(filters_of(unnoted, unnoted.subject)) == 1


def test_a_graph_name_with_no_stored_queries_reads_nothing(unnoted):
    ledger, data = write(unnoted)
    try:
        assert blindspots.record(ledger.conn, data, "elsewhere") == 0
    finally:
        ledger.close()
        data.close()
    assert filters_of(unnoted, unnoted.subject) == []


# ------------------------------------------------------------------ distinct_values


def test_only_a_small_set_of_text_values_is_a_field_of_categories(mem):
    data = relate.connect(database=str(mem.data), read_only=True)
    try:
        values = blindspots.distinct_values
        assert values(data, "label", "Ticket", "status") == ("closed", "open", "pending")
        assert values(data, "label", "Ticket", "status", cap=3) == ("closed", "open", "pending")
        assert values(data, "label", "Ticket", "status", cap=2) is None  # more than the cap
        assert values(data, "label", "Customer", "active") is None  # not text
        assert values(data, "label", "Customer", "score") is None
        assert values(data, "label", "Ticket", "nothing") is None  # no values at all
        assert values(data, "label", "Nothing", "status") is None
        assert values(data, "property", "Ticket", "status") is None  # not an owner kind
        assert blindspots.CAP >= 3
    finally:
        data.close()


def test_a_relationship_property_is_read_too(tmp_path):
    path = build(tmp_path / "rel.rl", [*SUPPORT, "MATCH ()-[r:RAISED]->() SET r.channel = 'web'"])
    data = relate.connect(database=str(path), read_only=True)
    try:
        values = blindspots.distinct_values(data, "relationship", "RAISED", "channel")
    finally:
        data.close()
    assert values == ("web",)


# ------------------------------------------------------------------ notes (pure)


def row(constants=(), params=(), negated=False, present=("closed", "open", "pending")):
    return {"key": "k", "name": "Ticket.status", "constants": list(constants),
            "params": list(params), "negated": negated,
            "present": None if present is None else list(present)}  # fmt: skip


def test_a_note_says_which_values_of_the_field_the_query_leaves_out():
    (found,) = blindspots.notes([row(["open", "pending"])], {}, "Which tickets need attention?")
    assert found["field"] == "Ticket.status"
    assert found["reads"] == ["open", "pending"] and found["left_out"] == ["closed"]
    assert found["total"] == 3 and found["key"] == "k"
    assert "reads 2 of 3 values of Ticket.status" in found["note"]
    assert "leaves out closed" in found["note"]


def test_nothing_is_said_when_the_question_names_the_values_the_query_compares_with():
    filters = [row(["open", "pending"])]
    assert blindspots.notes(filters, {}, "Which open and pending tickets are there?") == []
    assert blindspots.notes(filters, {}, "OPEN or PENDING tickets?") == []
    assert len(blindspots.notes(filters, {}, "Which open tickets are there?")) == 1  # one only
    assert len(blindspots.notes(filters, {}, "")) == 1  # no question: described anyway


def test_values_given_as_parameters_are_those_of_this_use():
    filters = [row(params=["s"])]
    (found,) = blindspots.notes(filters, {"s": ["open", "pending"]}, "tickets?")
    assert found["left_out"] == ["closed"]
    (found,) = blindspots.notes(filters, {"s": "open"}, "tickets?")
    assert found["left_out"] == ["closed", "pending"]
    assert blindspots.notes(filters, {}, "tickets?") == []  # value unknown: silent
    assert blindspots.notes(filters, {"s": 3}, "tickets?") == []
    assert blindspots.notes(filters, {"s": ["open", "closed", "pending"]}, "tickets?") == []


def test_a_negated_comparison_leaves_out_the_values_it_excludes():
    (found,) = blindspots.notes([row(["closed"], negated=True)], {}, "tickets?")
    assert found["reads"] == ["open", "pending"] and found["left_out"] == ["closed"]


def test_silence_beats_a_wrong_note():
    assert blindspots.notes([row(["open"], present=[])], {}, "tickets?") == []
    assert blindspots.notes([row(["open"], present=None)], {}, "tickets?") == []
    assert blindspots.notes([row(["gone"])], {}, "tickets?") == []  # a value the data lacks
    assert blindspots.notes([row(["closed", "open", "pending"])], {}, "tickets?") == []
    assert blindspots.notes([], {}, "tickets?") == []


# ------------------------------------------------------------------ per template and answer


def test_a_stored_query_has_its_note_as_it_was_written(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        (found,) = blindspots.template_notes(conn, mem.subject)
        assert found["field"] == "Ticket.status" and found["left_out"] == ["closed"]
        assert blindspots.template_notes(conn, mem.opinion) == []
        assert blindspots.template_notes(conn, "no-such-id") == []
    finally:
        conn.close()


def test_an_answer_has_the_note_of_the_stored_query_it_came_from_or_was_kept_from(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        taught, served = mem.answers["taught"], mem.answers["served"]
        for answer in (taught, served[0], served[1]):
            (found,) = blindspots.answer_notes(conn, answer)
            assert found["left_out"] == ["closed"] and found["field"] == "Ticket.status"
            assert blindspots.answer_template(conn, answer) == mem.subject
        assert blindspots.answer_template(conn, mem.answers["second"]) == mem.opinion
    finally:
        conn.close()


def test_an_answer_to_a_question_that_names_the_values_has_no_note(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        assert blindspots.answer_notes(conn, mem.answers["served"][2]) == []
        assert blindspots.answer_template(conn, mem.answers["served"][2]) == mem.subject
    finally:
        conn.close()


def test_answers_with_nothing_to_say_or_nothing_behind_them_have_no_notes(mem):
    conn = relate.connect(database=str(mem.ledger), read_only=True)
    try:
        for answer in (mem.answers["second"], mem.answers["refused"], "no-such-answer"):
            assert blindspots.answer_notes(conn, answer) == []
        assert blindspots.answer_template(conn, mem.answers["refused"]) == ""
        assert blindspots.answer_template(conn, "no-such-answer") == ""
    finally:
        conn.close()


def test_the_example_values_of_a_query_are_those_it_was_written_with():
    specs = (
        '[{"name": "p1", "type": "STRING", "example": "open"},'
        ' {"name": "p2", "type": "INTEGER", "example": 3}]'
    )
    assert blindspots.example_params(specs) == {"p1": "open", "p2": 3}
    assert blindspots.example_params(None) == {} and blindspots.example_params("[]") == {}
