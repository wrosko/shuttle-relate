"""The demo's recorded memory: `load`, `tour`, `facts` and `lines` (`shuttle.demo.memory`),
`tour_explorer`, and the explorer endpoints that read the memory as a weave. A memory built
with the teach flow and FakeProvider is dumped with the project's own dump function. No model,
no network; stores in tmp_path."""

import hashlib
from pathlib import Path

import pytest
import relate

from shuttle import cli_ui
from shuttle.demo import memory as demo
from shuttle.errors import ShuttleError
from shuttle.explorer.server import Explorer, NotFound, StoreRef, weave_of
from shuttle.graph import connect
from shuttle.graph.dumpio import DumpError, dump_store
from tests.test_blindspots_store import OSLO, build_memory


def fingerprint(path):
    """The bytes of a store file, or of every file in a directory store."""
    path = Path(path)
    files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    digest = hashlib.sha256()
    for file in files:
        digest.update(str(file.relative_to(path) if path.is_dir() else "").encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("demo")
    (tmp / "built").mkdir()
    m = build_memory(tmp / "built")
    data = tmp / "data"
    (data / "demo").mkdir(parents=True)
    dump_store(m.ledger, demo.dump_path(data), "memory")
    return m, data


@pytest.fixture(scope="module")
def loaded(world, tmp_path_factory):
    m, data = world
    out = tmp_path_factory.mktemp("loaded") / "memory.rl"
    return demo.load(data, out), out


@pytest.fixture(scope="module")
def toured(world, loaded):
    m, data = world
    _, store = loaded
    work = store.parent / "work"
    before = (fingerprint(store), fingerprint(m.data))
    result = demo.tour(store, m.data, work)
    return result, work, before, (fingerprint(store), fingerprint(m.data))


# ------------------------------------------------------------------ load


def test_load_builds_the_store_from_the_dump_and_verifies_it(world, loaded):
    m, _ = world
    result, store = loaded
    assert result["ok"] is True and result["store"] == store and store.exists()
    conn = connect(store, read_only=True)
    try:
        names = conn.execute("MATCH (t:Template) RETURN count(t) AS n").data()
    finally:
        conn.close()
    assert names == [{"n": 2}]


def test_load_defaults_the_store_beside_the_dump_folder_and_refuses_to_overwrite(world, tmp_path):
    _, data = world
    copy = tmp_path / "data"
    (copy / "demo").mkdir(parents=True)
    (copy / "demo" / demo.DUMP_NAME).write_bytes(demo.dump_path(data).read_bytes())
    result = demo.load(copy)
    assert result["store"] == copy / demo.STORE_NAME and result["ok"]
    with pytest.raises(DumpError, match="exists"):
        demo.load(copy)
    assert demo.load(copy, force=True)["ok"]


def test_load_without_the_dump_says_which_file_is_missing(tmp_path):
    with pytest.raises(ShuttleError, match="not found"):
        demo.load(tmp_path, tmp_path / "out.rl")


# ------------------------------------------------------------------ tour


def test_the_tour_touches_copies_only(toured):
    _, work, before, after = toured
    assert before == after  # the memory and the data are byte-identical afterwards
    assert (work / demo.STORE_NAME).exists()
    assert (work / demo.CORRECTED / demo.STORE_NAME).exists()
    assert (work / demo.RENAMED / demo.STORE_NAME).exists()


def test_the_tour_picks_the_query_whose_answers_most_went_to_questions_not_naming_its_values(
    world, toured
):
    m, _ = world
    result, *_ = toured
    assert result.subject["id"] == m.subject and result.subject["unasked"] == 3
    assert result.subject["answers"] == 4
    assert result.opinion["id"] == m.opinion and result.opinion["reads"] == "every value"
    assert result.graph == "support"
    assert result.agents == ["ada-agent", "bo-agent", "cy-agent"]


def test_the_correction_is_made_on_a_copy_and_every_answer_is_recomputed(world, toured):
    m, _ = world
    result, work, *_ = toured
    assert result.corrected == work / demo.CORRECTED / demo.STORE_NAME
    done = result.recomputed
    assert len(done["recomputed"]) == 4 and done["skipped"] == [] and done["new"] == m.opinion
    conn = connect(result.corrected, read_only=True)
    try:
        links = conn.execute(
            "MATCH (n:Template)-[c:CORRECTS]->(o:Template) RETURN n.id AS n, o.id AS o, c.by AS by"
        ).data()
    finally:
        conn.close()
    assert links == [{"n": m.opinion, "o": m.subject, "by": demo.CORRECTOR}]
    conn = connect(result.memory, read_only=True)  # the tour's own copy of the memory is unchanged
    try:
        assert conn.execute("MATCH ()-[c:CORRECTS]->() RETURN count(c) AS n").data() == [{"n": 0}]
    finally:
        conn.close()


def test_the_most_read_property_is_renamed_on_a_copy_and_the_drift_check_stops_its_queries(
    toured,
):
    result, work, *_ = toured
    assert result.field == "Ticket.status"  # ties are broken by name
    assert result.fan_out == 2
    # past answers "that came from" the queries: those served from them, not the runs they were
    # kept from
    served = sum(1 for r in result.subject["served"] if r["how"] == "served")
    assert result.field_answers == served == result.stopped_answers
    assert result.renamed == work / demo.RENAMED / demo.STORE_NAME
    assert result.renamed_to == "status" + demo.RENAME_SUFFIX
    assert result.renamed_data.parent == work / demo.RENAMED
    assert result.stopped == result.fan_out  # every query that read the old name
    conn = relate.connect(database=str(result.renamed_data), read_only=True)
    try:
        keys = conn.execute("MATCH (t:Ticket) RETURN keys(t) AS k LIMIT 1").data()[0]["k"]
    finally:
        conn.close()
    assert "status_code" in keys and "status" not in keys


def test_widest_field_and_subject_read_the_memory_itself(loaded):
    _, store = loaded
    conn = connect(store, read_only=True)
    try:
        assert demo.widest_field(conn) == ("Ticket.status", 2)
        assert demo.subject_of(conn)["answers"] == 4
    finally:
        conn.close()


def test_a_memory_with_no_blind_spot_still_gets_the_rename_and_no_correction(tmp_path):
    from tests.test_blindspots_store import EVERY, EVERY_QUERY, KEYED, KEYED_QUERY

    m = build_memory(tmp_path / "m", subject=(EVERY, EVERY_QUERY), opinion=(KEYED, KEYED_QUERY))
    before = (fingerprint(m.ledger), fingerprint(m.data))
    result = demo.tour(m.ledger, m.data, tmp_path / "work")
    assert (fingerprint(m.ledger), fingerprint(m.data)) == before
    assert result.subject is None and result.opinion is None and result.corrected is None
    assert result.recomputed is None and result.renamed is not None and result.stopped >= 1
    facts = demo.facts(result)
    assert facts["subject"] == facts["opinion"] == facts["corrected"] == ""
    text = "\n".join(demo.lines(result))
    assert "A blind spot" not in text and "Corrected once" not in text
    assert "A field is renamed" in text and "uv run shuttle ui --demo" in text


def test_a_blind_spot_with_no_second_opinion_is_shown_but_not_corrected(tmp_path):
    m = build_memory(tmp_path / "m", opinion=None)
    result = demo.tour(m.ledger, m.data, tmp_path / "work")
    assert result.subject["id"] == m.subject and result.opinion is None
    assert result.corrected is None and result.recomputed is None
    text = "\n".join(demo.lines(result))
    assert "A blind spot" in text and "A second opinion" not in text
    assert "Corrected once" not in text


# ------------------------------------------------------------------ facts and lines


def test_facts_are_ids_names_and_counts_read_from_the_tour(world, toured):
    m, _ = world
    result, *_ = toured
    facts = demo.facts(result)
    assert facts["subject"] == m.subject and facts["opinion"] == m.opinion
    assert facts["corrected"] == demo.CORRECTED and facts["renamed"] == demo.RENAMED
    assert facts["corrector"] == demo.CORRECTOR
    assert facts["recomputed"] == 4 and facts["skipped"] == 0
    assert facts["field"] == "Ticket.status" and facts["renamed_to"] == "Ticket.status_code"
    assert facts["fan_out"] == result.fan_out and facts["stopped"] == result.stopped
    assert facts["field_answers"] == result.field_answers
    assert facts["stopped_answers"] == result.stopped_answers
    assert facts["counts"] == result.counts


def test_the_two_readings_are_each_run_once_read_only_and_their_numbers_summed(toured):
    """The corrected stored query and the one that replaced it are run once on the data, with
    the values their answers were run with; the data and the memory are left as they were."""
    result, _, before, after = toured
    assert before == after
    old, new = result.readings
    assert old["id"] == result.subject["id"] and new["id"] == result.opinion["id"]
    first = result.recomputed["recomputed"][0]
    assert new["filled"] == first["filled"]
    for reading in result.readings:
        assert reading["columns"] and reading["row_count"] >= len(reading["rows"])
        numeric = [i for i, c in enumerate(reading["columns"]) if c in reading["summed"]]
        for i in numeric:
            total = sum(row[i] for row in reading["rows"])
            assert abs(reading["summed"][reading["columns"][i]] - total) < 0.01
    assert demo.facts(result)["readings"] == result.readings
    text = "\n".join(demo.lines(result))
    for reading in result.readings:
        assert f"{reading['id'][:8]} returns, run once read-only" in text


def test_only_columns_of_numbers_are_summed():
    columns = ("product", "n", "arr", "flag")
    rows = (("a", 2, 10.25, True), ("b", 1, 0.5, False))
    assert demo._summed(columns, rows) == {"n": 3, "arr": 10.75}
    assert demo._summed(columns, ()) == {}
    assert demo.number(209706.0) == "209,706" and demo.number(1234.5) == "1,234.50"


def test_the_numbers_of_the_tour_are_those_of_the_weave(toured):
    result, *_ = toured
    conn = connect(result.memory, read_only=True)
    try:
        shown = weave_of(conn)
    finally:
        conn.close()
    assert result.counts == shown["counts"]
    assert result.agents == [a["name"] for a in shown["agents"] if a["name"]]
    c = result.counts
    assert c["asks"] == 6 and c["queries"] == 2 and c["agents"] == 3 and c["blind"] == 1


def test_the_terminal_lines_show_the_same_numbers_as_the_facts(toured):
    result, *_ = toured
    facts = demo.facts(result)
    c = facts["counts"]
    lines = demo.lines(result)
    text = "\n".join(lines)
    assert (
        f"{c['agents']} agents (ada-agent, bo-agent, cy-agent) asked the memory "
        f"{c['questions']} times" in text
    )
    assert f"{c['queries']} stored queries read {c['fields']} parts" in text
    assert f"{c['from_memory']} of {c['asks']} answers came from memory" in text
    subject = result.subject
    assert f"stored query {subject['id'][:8]}, written by ada-agent" in text
    assert "leaves out closed" in text
    assert f"{subject['answers']} answers rested on it" in text
    assert f"the note is about {subject['affected']} of them" in text
    assert f"{result.opinion['id'][:8]}" in text and "reads every value of Ticket.status" in text
    assert f"{demo.CORRECTOR} replaced {subject['id'][:8]} with {result.opinion['id'][:8]}" in text
    assert f"{facts['recomputed']} recomputed from the values already stored" in text
    assert f"({facts['skipped']} skipped)" in text
    assert f"{facts['fan_out']} stored queries read it" in text
    assert f"{facts['field_answers']} past answer" in text
    assert f"{facts['stopped']} stored queries stopped being served" in text
    assert f"shuttle recall {subject['id'][:8]} --correct-with {result.opinion['id'][:8]}" in text
    assert "Ticket.status -> Ticket.status_code" in text
    assert lines[-1] == "See it as a graph: uv run shuttle ui --demo"


# ------------------------------------------------------------------ tour_explorer and endpoints


@pytest.fixture(scope="module")
def explorer(world, tmp_path_factory):
    """The demo explorer over the recorded memory; the ten-step replay is replaced by a plain
    store so that no recording is needed."""
    m, data = world
    work = tmp_path_factory.mktemp("ui")
    stand_in = Explorer((StoreRef("memory", "Demo memory store", m.ledger, m.data),))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli_ui, "demo_explorer", lambda *_: stand_in)
        built = cli_ui.tour_explorer(data, m.data, work)
        without = cli_ui.tour_explorer(work, m.data, work / "none")
    return built, without, stand_in


def test_without_the_dump_the_explorer_is_the_replay_alone(explorer):
    _, without, stand_in = explorer
    assert without is stand_in and without.tour is None
    assert without.get("/api/stores", {})["tour"] is None


def test_the_recorded_memory_comes_first_with_the_copies_the_tour_made(explorer):
    built, *_ = explorer
    keys = [s.key for s in built.stores]
    assert keys == ["recorded", demo.CORRECTED, demo.RENAMED, "memory"]
    assert built.stores[0].change == demo.RENAMED
    listed = built.get("/api/stores", {})
    assert [s["key"] for s in listed["stores"]] == keys
    assert listed["tour"]["subject"] and listed["tour"]["field"] == "Ticket.status"
    assert listed["tour"]["counts"]["asks"] == 6 and listed["tour"]["recomputed"] == 4


def test_the_weave_endpoint_agrees_with_the_tour_facts(explorer):
    built, *_ = explorer
    shown = built.get("/api/weave", {"store": "recorded"})
    assert shown["counts"] == built.tour["counts"]
    assert {a["name"] for a in shown["agents"]} == {"ada-agent", "bo-agent", "cy-agent"}
    assert shown["cypher"].lstrip().startswith("MATCH")
    after = built.get("/api/weave", {"store": demo.CORRECTED})
    assert after["counts"]["corrected"] == 1 and after["counts"]["asks"] == shown["counts"]["asks"]
    assert any(a["corrected"] and a["recomputed"] for a in after["asks"])


def test_the_recall_endpoint_reports_one_stored_query_with_its_evidence(explorer):
    built, *_ = explorer
    subject = built.tour["subject"]
    out = built.get("/api/recall", {"store": "recorded", "id": subject[:10]})
    assert out["id"] == subject and out["answers"] == 4 and out["evidence"]
    assert out["notes"][0]["left_out"] == ["closed"] and "MATCH" in out["opinion_cypher"]
    assert "FILTERS" in out["other_field_cypher"]
    assert out["opinions"][0]["id"] == built.tour["opinion"]
    with pytest.raises(NotFound, match="no stored query"):
        built.get("/api/recall", {"store": "recorded", "id": "zzzz"})
    with pytest.raises(NotFound, match="missing parameter"):
        built.get("/api/recall", {"store": "recorded"})
    corrected = built.get("/api/recall", {"store": demo.CORRECTED, "id": subject})
    assert corrected["corrected_by"][0]["by"] == demo.CORRECTOR and corrected["recomputed"] == 4


def test_the_frontier_endpoint_lists_what_nothing_reads_and_what_was_refused(explorer):
    built, *_ = explorer
    out = built.get("/api/frontier", {"store": "recorded"})
    assert out["refusals"] == 1 and out["refused"][0]["question"] == OSLO
    assert out["read"] == built.tour["counts"]["fields"] and out["unread"] > 0
    assert out["parameters"] == {"graph": "support"}
    names = {f for g in out["groups"] for f in g["fields"]} | set(out["untouched"])
    assert "Customer.tier" in names and "Ticket.status" not in names


def test_why_carries_the_blind_spots_and_the_mark_of_a_correction(explorer, world):
    built, *_ = explorer
    m, _ = world
    served = m.answers["served"]
    seen = built.get("/api/why", {"store": "recorded", "answer": served[0]})
    (spot,) = seen["blind_spots"]
    assert spot["left_out"] == ["closed"] and seen["since_corrected"] == []
    assert any("leaves out closed" in s and "did not name those values" in s
               for s in seen["sentences"])  # fmt: skip
    named = built.get("/api/why", {"store": "recorded", "answer": served[2]})
    assert named["blind_spots"] == [] and not any("leaves out" in s for s in named["sentences"])
    other = built.get("/api/why", {"store": "recorded", "answer": m.answers["second"]})
    assert other["blind_spots"] == [] and other["since_corrected"] == []

    after = built.get("/api/why", {"store": demo.CORRECTED, "answer": served[0]})
    (mark,) = after["since_corrected"]
    assert mark["by"] == demo.CORRECTOR and mark["old"] == m.subject and mark["new"] == m.opinion
    assert len(mark["recomputed_as"]) == 1
    assert any("since-corrected" in s and "recomputed" in s for s in after["sentences"])


# ------------------------------------------------------------------ the committed memory

REPO = Path(__file__).resolve().parents[1]


def test_the_committed_memory_loads_and_its_tour_tells_the_documented_story(tmp_path):
    """The shipped dump loads offline, and the story's facts come out of it: three named
    agents, a stored query with a note and a second opinion, one correction that recomputes
    every answer that rested on it, and a renamed field that stops what read it."""
    from shuttle.demo.setup import setup

    data = REPO / "data"
    graph = setup(data, tmp_path / "company.rl").store
    loaded = demo.load(data, tmp_path / "memory.rl")
    assert loaded["ok"]
    result = demo.tour(loaded["store"], graph, tmp_path / "tour")
    facts = demo.facts(result)
    assert sorted(result.agents) == ["finance-bot", "ops-bot", "support-bot"]
    assert facts["counts"]["queries"] > 50 and facts["counts"]["asks"] > 200
    subject, other = result.subject, result.opinion
    assert subject and other and subject["affected"] >= 2 and len(subject["agents"]) >= 2
    assert facts["recomputed"] == subject["answers"] and facts["skipped"] == 0
    assert facts["fan_out"] >= 10 and facts["stopped"] == facts["fan_out"]
    text = "\n".join(demo.lines(result))
    assert subject["id"][:8] in text and other["id"][:8] in text
    # the correcting query ran with the words the answers were asked with, not with the
    # values it was first written for, and the story says it is a second reading
    filled = {str(v["value"]).casefold() for i in result.recomputed["recomputed"]
              for v in i["filled"]}  # fmt: skip
    asked = {str(v).casefold() for row in subject["served"] for v in row["params"].values()}
    assert filled and filled <= asked
    assert "run with" in text and "a second reading, not ground truth" in text
    # the two readings give different results on the same data, both read from it
    old, new = result.readings
    assert old["id"] == subject["id"] and new["id"] == other["id"]
    assert old["summed"] and old["summed"] != new["summed"]


def test_the_documented_statements_are_the_ones_in_the_code():
    from shuttle.graph import weave

    doc = (REPO / "docs" / "memory-queries.md").read_text()
    for name in ("THREADS", "RECALL", "SECOND_OPINION", "OTHER_FIELD", "SINCE_CORRECTED",
                 "UNREAD", "REFUSED"):  # fmt: skip
        assert getattr(weave, name).strip() in doc, name
