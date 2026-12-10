"""The explorer's Findings page: its three endpoints over a memory store with findings (a
finding with a dead-end step, a run again and a replaced finding), the empty case, freshness
when the data is missing, the connection rule, the page's own structure, and the demo wiring
(`tour_explorer` with a findings layer in the data folder adds one store and changes nothing
else). FakeProvider only; stores in tmp_path; no model call, no network."""

import hashlib
import json

import pytest
import relate

from shuttle import cli_ui, findings
from shuttle.cli_ui import FINDINGS, FINDINGS_LABEL
from shuttle.contracts import Answer
from shuttle.demo import findings_layer
from shuttle.demo import memory as demo
from shuttle.errors import ShuttleError
from shuttle.explorer.server import Explorer, NotFound, StoreRef, page
from shuttle.graph import Ledger
from shuttle.graph.dumpio import dump_store
from shuttle.pipeline import open_graph
from shuttle.providers import FakeProvider
from tests.test_blindspots_store import build_memory
from tests.test_explorer import fetch, get, serving
from tests.test_findings import (
    BROKEN,
    NOTHING,
    TITLE,
    TOGETHER,
    TOUCHED,
    investigated,
)

TICKETS = "MATCH (t:Ticket) RETURN t.status AS status, count(t) AS n ORDER BY status"
SECOND = "Which files are the pair, in one sentence?"


def same(a, b):
    """Two endpoint payloads as the wire would carry them (a NaN is not equal to itself)."""
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def unstamped(value):
    """A payload without the times each tour stamps on the copies it makes, and with lists
    in a fixed order (the tour lists tied stored queries in either order from run to run)."""
    if isinstance(value, dict):
        return {k: unstamped(v) for k, v in value.items() if k not in ("at", "when", "checked_at")}
    if isinstance(value, list):
        return sorted((unstamped(v) for v in value), key=lambda v: json.dumps(v, default=str))
    return value


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def world(commits_path, tmp_path):
    """A memory store over the commits graph: ada-agent's finding (supports, an empty run, a
    failed run, a run it did not cite), a run again by bo-agent with another value, and a
    later finding by bo-agent that replaces it."""
    path = tmp_path / "memory.rl"
    graph = open_graph(commits_path, notes=False)
    ledger = Ledger.open(path)
    provider = FakeProvider(
        lambda state, question: {"answerable": 0.9, "verify": 0.9}.get(question.id)
    )
    try:
        first, answer, _ = investigated(graph, ledger, provider)
        again = findings.rerun(first.id, graph, ledger, params={"who": "bo"}, caller="bo-agent")
        out = teach_run(graph, ledger, "bo-agent")
        later = findings.note(
            "Only the pair of files changes together.", "The pair is the answer", graph, ledger,
            provider, answer_ids=[out], question=SECOND, supersedes=first.id, caller="bo-agent",
        ).finding  # fmt: skip
    finally:
        ledger.close()
        graph.conn.close()
    explorer = Explorer(
        (StoreRef("memory", "Memory with findings", path, commits_path, graph.name),)
    )
    return {"explorer": explorer, "first": first, "later": later, "again": again.plan_id,
            "path": path, "data": commits_path, "answer": answer}  # fmt: skip


def teach_run(graph, ledger, caller):
    from shuttle import teach

    out = teach.run(TOGETHER, {}, SECOND, graph, ledger, caller=caller)
    assert isinstance(out, Answer)
    return out.answer_id


def test_the_list_has_every_finding_newest_first_without_running_a_query(world):
    listed = world["explorer"].get("/api/findings", {})
    assert listed["store"] == "memory" and listed["label"] == "Memory with findings"
    assert [f["title"] for f in listed["findings"]] == [world["later"].title, TITLE]
    newer, older = listed["findings"]
    assert (newer["status"], older["status"]) == ("current", "superseded")
    assert older["superseded_by"] == [world["later"].id] and older["by"] == "ada-agent"
    assert older["dead_ends"] == 2 and older["steps"] == 5 and older["reruns"] == 1
    assert [r["row_count"] for r in older["rests_on"]] == [2, 1]
    assert all("freshness" not in f for f in listed["findings"])
    assert (
        listed["capped"] is False and listed["check"] == findings.FindingSettings().check_findings
    )


def test_one_finding_with_its_flow_reruns_paths_and_freshness(world):
    ex = world["explorer"]
    first = world["first"]
    d = ex.get("/api/finding", {"id": first.id[:10]})
    assert d["store"] == "memory" and d["finding"]["finding_id"] == first.id
    steps = d["finding"]["flow"]["steps"]
    assert [(s["step"], s["role"], s["outcome"]) for s in steps] == [
        (1, "support", "rows"), (2, "dead_end", "empty"), (3, "dead_end", "error"),
        (4, "explored", "rows"), (5, "support", "rows"),
    ]  # fmt: skip
    assert (
        steps[0]["query"] == TOUCHED
        and steps[1]["query"] == NOTHING
        and steps[2]["query"] == BROKEN
    )
    rerun = d["finding"]["flow"]["reworked_as"]
    assert [(r["by"], r["changed"]) for r in rerun] == [("bo-agent", "step 1: values who")]
    assert [x["finding_id"] for x in d["replaced_by"]] == [world["later"].id] and d[
        "replaces"
    ] == []
    assert d["freshness"]["status"] == "supported" and "all 2 queries" in d["freshness"]["detail"]
    labels = {i.split(":", 1)[0] for i in d["highlight"]}
    assert labels >= {"Answer", "Query", "SchemaElement"}
    assert f"Answer:{world['answer']}" in d["highlight"] and not any(
        i.startswith("Finding:") for i in d["highlight"]
    )
    assert any(p["path"][-1].startswith("SchemaElement") for p in d["paths"])
    # without the check, nothing runs and the field is null
    assert ex.get("/api/finding", {"id": first.id, "check": "0"})["freshness"] is None
    newer = ex.get("/api/finding", {"id": world["later"].id, "check": "0"})
    assert [x["finding_id"] for x in newer["replaces"]] == [first.id]
    # the run again, by plan id, with its own steps
    run = ex.get("/api/finding", {"id": first.id, "run": world["again"], "check": "0"})["run"]
    assert run["by"] == "bo-agent" and run["changed"] == "step 1: values who"
    assert [s["step"] for s in run["flow"]["steps"]] == [1, 2, 4, 5]
    assert run["flow"]["derived_from"][0]["plan_id"] == first.flow.plan_id
    with pytest.raises(NotFound):
        ex.get("/api/finding", {"id": first.id, "run": "nope"})
    with pytest.raises(NotFound):
        ex.get("/api/finding", {"id": "0000000000"})
    with pytest.raises(NotFound):
        ex.get("/api/finding", {})


def test_freshness_is_its_own_request_and_says_when_rows_changed(world):
    ex, first = world["explorer"], world["first"]
    ok = ex.get("/api/finding_freshness", {"id": first.id})
    assert ok["finding_id"] == first.id and ok["freshness"]["status"] == "supported"
    # the data changes under the finding: one of the two queries now returns other rows
    conn = relate.connect(database=str(world["data"]))
    conn.execute("MATCH (:File)-[c:CO_CHANGED]->(:File) SET c.times = 9")
    conn.close()
    after = ex.get("/api/finding_freshness", {"id": first.id})["freshness"]
    assert after["status"] == "rows_changed" and "1 of 2" in after["detail"]
    assert {c["status"] for c in after["checks"]} == {"supported", "rows_changed"}


def test_without_the_data_graph_freshness_cannot_be_checked_and_says_why(world):
    bare = Explorer((StoreRef("memory", "Memory", world["path"], None, "commits"),))
    fresh = bare.get("/api/finding", {"id": world["first"].id})["freshness"]
    assert fresh["status"] == "cannot_check" and "data graph" in fresh["detail"]
    broken = Explorer(
        (StoreRef("memory", "Memory", world["path"], world["path"].parent / "gone.rl", "commits"),)
    )
    fresh = broken.get("/api/finding_freshness", {"id": world["first"].id})["freshness"]
    assert fresh["status"] == "cannot_check" and "could not be read" in fresh["detail"]


def test_no_findings_means_an_empty_list_and_plain_not_found(tmp_path, commits_path):
    path = tmp_path / "empty-memory.rl"
    Ledger.open(path).close()
    ex = Explorer((StoreRef("memory", "Memory", path, commits_path),))
    assert ex.get("/api/findings", {}) == {
        "store": "", "label": "", "graph": "", "findings": [], "capped": False,
    }  # fmt: skip
    with pytest.raises(NotFound):
        ex.get("/api/finding", {"id": "abcdefabcdef"})
    with serving(ex) as url:
        status, _, body = fetch(url, "/api/finding?id=abcdefabcdef")
        assert status == 404 and "no findings" in json.loads(body)["error"]


def test_the_page_reads_the_first_store_that_has_findings(world, tmp_path):
    empty = tmp_path / "other.rl"
    Ledger.open(empty).close()
    ex = Explorer(
        (
            StoreRef("plain", "Plain", empty, world["data"]),
            StoreRef("memory", "With findings", world["path"], world["data"], "commits"),
        )
    )
    assert ex.get("/api/findings", {})["store"] == "memory"
    assert ex.get("/api/findings", {"store": "plain"})["findings"] == []  # the one it names


def test_requests_hold_no_connection_and_write_nothing(world):
    files = [world["path"], world["data"]]
    before = [digest(f) for f in files]
    with serving(world["explorer"]) as url:
        first = world["first"].id
        for path in (
            "/api/findings", f"/api/finding?id={first}", f"/api/finding_freshness?id={first}",
            f"/api/finding?id={first}&run={world['again']}",
        ):  # fmt: skip
            get(url, path)
            Ledger.open(world["path"], read_only=True).close()  # the one connection was closed
            open_graph(world["data"], notes=False).conn.close()
    assert [digest(f) for f in files] == before


def test_text_written_by_an_agent_is_only_ever_data(commits_path, tmp_path):
    hostile = '<script>alert(1)</script> & "x" <img src=x onerror=alert(2)>'
    path = tmp_path / "hostile.rl"
    graph = open_graph(commits_path, notes=False)
    ledger = Ledger.open(path)
    try:
        out = teach_answer(graph, ledger)
        findings.note(hostile, hostile, graph, ledger, FakeProvider(), answer_ids=[out],
                      question=SECOND, caller=hostile)  # fmt: skip
    finally:
        ledger.close()
        graph.conn.close()
    ex = Explorer((StoreRef("memory", "m", path, commits_path, graph.name),))
    with serving(ex) as url:
        for route in ("/api/findings", f"/api/finding?id={findings_id(path)}"):
            status, headers, body = fetch(url, route)
            assert status == 200 and headers["Content-Type"] == "application/json"
            assert b"<" not in body and b">" not in body and b"&" not in body
        assert get(url, "/api/findings")["findings"][0]["title"] == hostile


def teach_answer(graph, ledger):
    return teach_run(graph, ledger, "ada-agent")


def findings_id(path):
    ledger = Ledger.open(path, read_only=True)
    try:
        return findings.listed(ledger, "commits")[0].id
    finally:
        ledger.close()


def test_the_page_has_a_findings_view_under_more_and_stays_calm():
    html = page().decode("utf-8")
    more = html[html.index('<template id="more-page">') : html.index("</template>")]
    assert 'href="#/findings"' in more
    header = html[html.index("<header>") : html.index("</header>")]
    assert "findings" not in header.lower()  # the top bar keeps its four items
    assert "VIEWS.findings = " in html and "findingLit(" in html
    assert html.count('h("summary", {}, "Show more")') == 1  # the story's own disclosure
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert sink not in html
    for word in ("governance", "control", "approval", "—", "text-transform: uppercase"):
        assert word not in html.replace("controls", "").replace("Controls", ""), word


# ------------------------------------------------------------------ the demo wiring


LAYER = {
    "version": findings_layer.VERSION,
    "about": {},
    "investigations": [
        {
            "caller": "ada-agent",
            "question": "How are tickets spread over statuses?",
            "steps": [{"query": TICKETS, "params": {}, "question": "", "cited": True,
                       "purpose": "count tickets by status"}],
            "finding": {"title": "Tickets by status", "text": "Most tickets are open.",
                        "kind": "finding", "entities": []},
        }
    ],
    "reruns": [{"investigation": 0, "caller": "bo-agent", "overrides": {}, "from_step": 1}],
}  # fmt: skip


@pytest.fixture(scope="module")
def tour(tmp_path_factory):
    """Two data folders over the same recorded memory, one with a findings layer."""
    tmp = tmp_path_factory.mktemp("wiring")
    (tmp / "built").mkdir()
    m = build_memory(tmp / "built")
    out = {}
    for name in ("with", "without"):
        data = tmp / name
        (data / "demo").mkdir(parents=True)
        dump_store(m.ledger, demo.dump_path(data), "memory")
        out[name] = data
    layer = findings_layer.layer_path(out["with"])
    layer.write_text(json.dumps(LAYER))
    built = {}
    for name, data in out.items():
        stand_in = Explorer((StoreRef("memory", "Demo memory store", m.ledger, m.data),))
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(cli_ui, "demo_explorer", lambda *_, s=stand_in: s)
            built[name] = cli_ui.tour_explorer(data, m.data, tmp / f"work-{name}")
    return m, out, built


def test_a_layer_adds_one_store_last_and_nothing_else_changes(tour):
    m, data, built = tour
    with_layer, without = built["with"], built["without"]
    keys = [s.key for s in without.stores]
    assert [s.key for s in with_layer.stores] == [*keys, FINDINGS]
    extra = with_layer.stores[-1]
    assert extra.label == FINDINGS_LABEL and extra.data == m.data and extra.graph
    assert [(s.key, s.label, s.change) for s in with_layer.stores[:-1]] == [
        (s.key, s.label, s.change) for s in without.stores
    ]  # fmt: skip
    assert with_layer.tour == without.tour and with_layer.demo_steps == without.demo_steps
    for key in keys:
        for path in ("/api/weave", "/api/story", "/api/timeline"):
            a = with_layer.get(path, {"store": key})
            b = without.get(path, {"store": key})
            if key in ("recorded", "memory"):
                assert same(unstamped(a), unstamped(b)), (key, path)
    assert with_layer.get("/api/weave", {"store": "recorded"})["counts"] == without.tour["counts"]
    assert findings_layer.layer_path(data["with"]).is_file()


def test_the_page_reads_the_copy_and_the_story_stores_hold_no_finding(tour):
    _, _, built = tour
    with_layer, without = built["with"], built["without"]
    listed = with_layer.get("/api/findings", {})
    assert listed["store"] == FINDINGS and [f["title"] for f in listed["findings"]] == [
        "Tickets by status"
    ]
    assert listed["findings"][0]["reruns"] == 1
    for store in with_layer.stores[:-1]:
        assert with_layer.get("/api/findings", {"store": store.key})["findings"] == []
    assert without.get("/api/findings", {})["store"] == ""
    fresh = with_layer.get("/api/finding", {"id": listed["findings"][0]["finding_id"]})
    assert fresh["freshness"]["status"] == "supported"


def test_a_layer_that_does_not_replay_leaves_the_explorer_as_it_was(tour, tmp_path, capsys):
    m, data, built = tour
    bad = tmp_path / "data"
    (bad / "demo").mkdir(parents=True)
    (bad / "demo" / demo.DUMP_NAME).write_bytes(demo.dump_path(data["with"]).read_bytes())
    findings_layer.layer_path(bad).write_text(json.dumps({**LAYER, "version": 99}))
    stand_in = Explorer((StoreRef("memory", "Demo memory store", m.ledger, m.data),))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cli_ui, "demo_explorer", lambda *_: stand_in)
        explorer = cli_ui.tour_explorer(bad, m.data, tmp_path / "work")
    assert [s.key for s in explorer.stores] == [s.key for s in built["without"].stores]
    assert "findings layer was not applied" in capsys.readouterr().out


def test_the_layer_helper_refuses_a_file_that_is_not_a_layer(tmp_path):
    path = tmp_path / "findings.json"
    path.write_text("[]")
    with pytest.raises(ShuttleError):
        findings_layer.read(path)
