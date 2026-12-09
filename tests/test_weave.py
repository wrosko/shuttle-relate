"""The weave: Cypher over the memory graph (`shuttle.graph.weave`) and the pure shaping of it
(`views.weave`, `views.frontier`, `views.reading_notes`). Stores in tmp_path, no model."""

import pytest
import relate

from shuttle.explorer import views
from shuttle.explorer.server import weave_of
from shuttle.graph import Ledger, weave
from tests.test_blindspots_store import ATTENTION, OSLO, build_memory


@pytest.fixture(scope="module")
def mem(tmp_path_factory):
    return build_memory(tmp_path_factory.mktemp("weave"))


@pytest.fixture
def conn(mem):
    connection = relate.connect(database=str(mem.ledger), read_only=True)
    yield connection
    connection.close()


# ------------------------------------------------------------------ statements


def test_every_answer_is_a_thread_with_its_asker_and_stored_query(mem, conn):
    rows = {r["answer"]: r for r in weave.threads(conn)}
    assert len(rows) == 6  # taught, three served, the second query's run, one refusal
    taught = rows[mem.answers["taught"]]
    assert taught["query"] == mem.subject and taught["kept_here"] is True
    assert taught["agents"] == ["ada-agent"] and taught["question"] == ATTENTION
    for answer, who in zip(
        mem.answers["served"], ("bo-agent", "cy-agent", "ada-agent"), strict=True
    ):
        assert rows[answer]["query"] == mem.subject and rows[answer]["kept_here"] is False
        assert rows[answer]["agents"] == [who] and rows[answer]["status"] == "answered"
    assert rows[mem.answers["second"]]["query"] == mem.opinion
    refused = rows[mem.answers["refused"]]
    assert refused["status"] == "refused" and refused["query"] is None
    assert refused["agents"] == ["bo-agent"] and refused["question"] == OSLO
    assert all(r["recomputed_from"] is None for r in rows.values())


def test_every_stored_query_with_what_it_reads_and_filters(mem, conn):
    rows = {q["id"]: q for q in weave.queries(conn)}
    assert set(rows) == {mem.subject, mem.opinion}
    subject, other = rows[mem.subject], rows[mem.opinion]
    assert "support|property|Ticket.status" in subject["reads"]
    assert "support|property|Ticket.status" in other["reads"]
    assert [f["name"] for f in subject["filters"]] == ["Ticket.status"]
    assert sorted(subject["filters"][0]["constants"]) == ["open", "pending"]
    assert other["filters"] == []
    assert subject["written_by"] == "agent:ada-agent" and other["written_by"] == "agent:cy-agent"
    assert subject["served"] == 3 and other["served"] == 0
    assert subject["corrects"] == subject["corrected_by"] == []
    assert subject["graph"] == "support"


def test_fields_are_the_parts_of_the_data_model_at_least_one_query_reads(conn):
    by_name = {f["name"]: f for f in weave.fields(conn)}
    assert (
        by_name["Ticket.status"]["queries"] == 2 and by_name["Ticket.status"]["owner"] == "Ticket"
    )
    assert by_name["Ticket.status"]["kind"] == "property"
    assert by_name["Ticket.key"]["queries"] == 2
    assert "Customer.tier" not in by_name and "Region" not in by_name


def test_recall_is_every_answer_that_rested_on_one_stored_query(mem, conn):
    rows = weave.recall(conn, mem.subject)
    assert len(rows) == 4
    assert {r["answer"] for r in rows} == {mem.answers["taught"], *mem.answers["served"]}
    assert {r["how"] for r in rows} == {"served", "kept from"}
    assert sorted(n for r in rows for n in r["agents"]) == ["ada-agent"] * 2 + [
        "bo-agent", "cy-agent",
    ]  # fmt: skip
    assert all(r["recomputed_as"] == [] and r["status"] == "answered" for r in rows)
    assert [r["at"] for r in rows] == sorted(r["at"] for r in rows)  # oldest first
    assert [r["how"] for r in weave.recall(conn, mem.opinion)] == ["kept from"]
    assert weave.recall(conn, "no-such-id") == []


def test_second_opinions_are_the_other_queries_on_a_filtered_field(mem, conn):
    (other,) = weave.second_opinions(conn, mem.subject)
    assert other["id"] == mem.opinion and other["field"] == "Ticket.status"
    assert other["filtered"] is False and other["corrected"] is False
    assert other["hops"] >= 2 and other["shared"] >= 2
    assert other["path"][0]["id"] == mem.subject and other["path"][-1]["id"] == mem.opinion
    assert len(other["types"]) == other["hops"]
    assert weave.second_opinions(conn, mem.opinion) == []  # it filters nothing


def test_what_no_query_reads_and_what_was_refused(conn):
    unread = {u["name"] for u in weave.unread(conn, "support")}
    assert {"Customer.tier", "Region.code", "RAISED", "Marker"} <= unread
    assert not unread & {"Ticket.status", "Ticket.key"}
    assert weave.unread(conn, "elsewhere") == []
    (refused,) = weave.refused(conn)
    assert refused["question"] == OSLO and refused["times"] == 1
    assert refused["agents"] == ["bo-agent"] and refused["reasons"] == ["out_of_scope"]
    assert weave.graphs(conn) == ["support"]


def test_nothing_corrected_nothing_since_corrected(mem, conn):
    assert weave.corrections(conn, mem.subject) == {"corrected_by": [], "corrects": []}
    assert weave.corrections(conn, "no-such-id") == {"corrected_by": [], "corrects": []}
    assert weave.since_corrected(conn, mem.answers["taught"]) == []


# ------------------------------------------------------------------ correcting


def test_a_correction_marks_every_answer_of_the_old_query_and_is_idempotent(tmp_path):
    m = build_memory(tmp_path)
    ledger = Ledger.open(m.ledger)
    try:
        before = [r for r in weave.threads(ledger.conn) if r["query"] == m.subject]
        weave.link_correction(ledger.conn, m.opinion, m.subject, by="lead", note="reads all")
        weave.link_correction(ledger.conn, m.opinion, m.subject, by="other", note="again")
        edges = ledger.conn.execute(
            "MATCH (:Template)-[c:CORRECTS]->(:Template) RETURN c.by AS by"
        ).data()
        assert edges == [{"by": "lead"}]  # the first one stands
        (link,) = weave.corrections(ledger.conn, m.subject)["corrected_by"]
        assert link["id"] == m.opinion and link["by"] == "lead" and link["note"] == "reads all"
        (back,) = weave.corrections(ledger.conn, m.opinion)["corrects"]
        assert back["id"] == m.subject
        for answer in (m.answers["taught"], *m.answers["served"]):
            (mark,) = weave.since_corrected(ledger.conn, answer)
            assert (mark["old"], mark["new"], mark["by"]) == (m.subject, m.opinion, "lead")
            assert mark["recomputed_as"] == []
        assert weave.since_corrected(ledger.conn, m.answers["second"]) == []
        assert weave.since_corrected(ledger.conn, "no-such-answer") == []
        after = [r for r in weave.threads(ledger.conn) if r["query"] == m.subject]
        assert after == before  # nothing about an answer changes: the mark is a path
        rows = {q["id"]: q for q in weave.queries(ledger.conn)}
        assert rows[m.subject]["corrected_by"] == [m.opinion]
        assert rows[m.opinion]["corrects"] == [m.subject]
    finally:
        ledger.close()


def test_the_wordings_of_the_old_query_lead_to_the_new_one(tmp_path):
    m = build_memory(tmp_path)
    ledger = Ledger.open(m.ledger)
    try:
        count = "MATCH (q:Question)-[:PHRASING_OF]->(:Template {id: $id}) RETURN count(q) AS n"
        old = ledger.conn.execute(count, {"id": m.subject}).data()[0]["n"]
        assert old >= 1 and ledger.conn.execute(count, {"id": m.opinion}).data()[0]["n"] < old
        weave.link_correction(ledger.conn, m.opinion, m.subject, by="lead", note="")
        assert ledger.conn.execute(count, {"id": m.opinion}).data()[0]["n"] >= old
    finally:
        ledger.close()


# ------------------------------------------------------------------ views.weave (pure)


def thread(answer, question="q", at="1", status="answered", query="Q1", agents=("ada",), **more):
    row = {
        "answer": answer, "question_id": more.pop("question_id", question), "question": question,
        "at": at, "status": status, "path": "registry", "detail": "", "params": None,
        "query": query, "kept_here": False, "recomputed_from": None, "agents": list(agents),
        "plans": [],
    }  # fmt: skip
    return {**row, **more}


def query(qid, **more):
    row = {"id": qid, "question": "x", "written_by": "agent:ada", "at": "1", "graph": "g",
           "reads": [], "filters": [], "corrects": [], "corrected_by": [], "served": 0}  # fmt: skip
    return {**row, **more}


NOTE = {"note": "reads 1 of 2 values of A.b; leaves out c", "named": False}


def test_the_weave_groups_asks_by_agent_and_counts_them():
    threads = [
        thread("a1", "first", "1", agents=("ada",), kept_here=True),
        thread("a2", "second", "2", agents=("bo",)),
        thread("a3", "third", "3", agents=("bo",)),
        thread("a4", "nope", "4", status="refused", query=None, agents=("bo",)),
    ]
    fields = [{"key": "k", "name": "A.b", "kind": "property", "owner": "A", "present": True,
               "queries": 1}]  # fmt: skip
    stored_query = query("Q1", reads=["k"], filters=[{"name": "A.b"}])
    notes = {"a2": [NOTE], "a3": [{"note": "n", "named": True}]}
    shown = views.weave(threads, [stored_query], fields, {"Q1": "medium"}, notes)
    assert shown["counts"] == {
        "asks": 4, "queries": 1, "fields": 1, "questions": 4, "agents": 2, "from_memory": 2,
        "blind": 1, "unasked": 1, "corrected": 0,
    }  # fmt: skip
    assert {a["name"]: a["asks"] for a in shown["agents"]} == {"ada": 1, "bo": 3}
    hows = {a["answer"]: a["how"] for a in shown["asks"]}
    assert hows == {"a1": "taught", "a2": "memory", "a3": "memory", "a4": "refused"}
    asks = {a["answer"]: a for a in shown["asks"]}
    assert asks["a2"]["unasked"] and asks["a2"]["notes"] == [NOTE["note"]]
    assert not asks["a3"]["unasked"]  # its note is about values the question named
    (stored,) = shown["queries"]
    assert stored["asks"] == 3 and stored["agents"] == ["ada", "bo"] and stored["unasked"] == 1
    assert stored["trust"] == "medium" and stored["taught"] is True
    assert stored["written_by"] == "ada" and stored["filters"] == ["A.b"]


def test_a_recomputed_answer_is_not_an_ask_and_marks_the_one_it_replaces():
    threads = [
        thread("old", "q", "1", query="Q1"),
        thread("new", "q", "2", query="Q2", recomputed_from="old"),
    ]
    shown = views.weave(threads, [query("Q1", corrected_by=["Q2"]), query("Q2", corrects=["Q1"])],
                        [], {}, {})  # fmt: skip
    (ask,) = shown["asks"]
    assert ask["answer"] == "old" and ask["recomputed"] is True and ask["corrected"] is True
    assert shown["counts"]["asks"] == 1 and shown["counts"]["corrected"] == 1


def test_a_question_handed_back_and_then_answered_by_the_agent_is_one_ask():
    handed = thread("miss", "q", "1", status="refused", query=None,
                    detail=f"registry: {views.HANDED_BACK}", question_id="Q")  # fmt: skip
    own = thread("run", "q", "2", query="Q1", question_id="Q", kept_here=True)
    shown = views.weave([handed, own], [query("Q1")], [], {}, {})
    assert [a["answer"] for a in shown["asks"]] == ["run"]
    alone = views.weave([handed], [], [], {}, {})
    assert [(a["answer"], a["how"]) for a in alone["asks"]] == [("miss", "unanswered")]


def test_steps_of_a_multi_step_question_count_once_as_the_question():
    threads = [thread(f"s{i}", f"step {i}", str(i), plans=["P1"]) for i in range(3)]
    threads.append(thread("solo", "alone", "9"))
    counts = views.weave(threads, [query("Q1")], [], {}, {})["counts"]
    assert counts["asks"] == 4 and counts["questions"] == 2  # one plan and one plain ask


def test_the_weave_of_a_real_memory_agrees_with_its_statements(mem, conn):
    shown = weave_of(conn)
    counts = shown["counts"]
    assert counts["asks"] == len(shown["asks"]) == 6
    assert counts["queries"] == len(shown["queries"]) == len(weave.queries(conn)) == 2
    assert counts["fields"] == len(shown["fields"]) == len(weave.fields(conn))
    assert counts["agents"] == len(shown["agents"]) == 3
    assert counts["from_memory"] == 3 and counts["blind"] == 1 and counts["unasked"] == 3
    assert counts["corrected"] == 0
    assert {a["answer"] for a in shown["asks"]} == {r["answer"] for r in weave.threads(conn)}
    unasked = {a["answer"] for a in shown["asks"] if a["unasked"]}
    assert unasked == {mem.answers["taught"], *mem.answers["served"][:2]}
    (blind,) = (q for q in shown["queries"] if q["unasked"])
    assert blind["id"] == mem.subject and blind["agents"] == ["ada-agent", "bo-agent", "cy-agent"]


# ------------------------------------------------------------------ frontier, reading notes


def test_the_frontier_groups_unread_fields_and_counts_refusals():
    unread = [
        {"key": "1", "name": "B.x", "kind": "property", "owner": "B"},
        {"key": "2", "name": "B.y", "kind": "property", "owner": "B"},
        {"key": "3", "name": "A.z", "kind": "property", "owner": "A"},
        {"key": "4", "name": "B", "kind": "label", "owner": None},
        {"key": "5", "name": "LINKS", "kind": "relationship", "owner": None},
    ]
    refused = [{"question": "q", "times": 2}, {"question": "r", "times": 1}]
    out = views.frontier(unread, 7, refused)
    assert out["read"] == 7 and out["unread"] == 5
    assert out["untouched"] == ["B", "LINKS"]
    assert [g["owner"] for g in out["groups"]] == ["B", "A"]  # most fields first
    assert out["groups"][0]["fields"] == ["B.x", "B.y"] and out["groups"][0]["untouched"] is True
    assert out["groups"][1]["untouched"] is False
    assert out["refusals"] == 3 and [r["question"] for r in out["refused"]] == ["q", "r"]
    empty = views.frontier([], 0, [])
    assert empty["groups"] == [] and empty["refusals"] == 0 and empty["untouched"] == []


def test_reading_notes_say_what_the_query_left_out_and_that_it_was_corrected():
    notes = views.reading_notes(
        [{"note": "reads 1 of 2 values of A.b; leaves out c", "named": False}], []
    )
    (said,) = notes
    assert "leaves out c" in said and "did not name those values" in said
    word = views.reading_notes(
        [{"note": 'reads "x" as A.b; it is also a value of C.d', "named": False, "kind": "field"}],
        [],
    )
    assert "did not name" not in word[0] and "C.d" in word[0]
    link = {"by": "lead", "question": "every ticket", "recomputed_as": []}
    (said,) = views.reading_notes([], [link])
    assert "since-corrected" in said and "lead" in said and "every ticket" in said
    assert "recomputed" not in said
    (again,) = views.reading_notes([], [{**link, "recomputed_as": ["x"]}])
    assert "recomputed" in again
    assert views.reading_notes([], []) == []
