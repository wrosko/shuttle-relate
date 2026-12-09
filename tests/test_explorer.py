"""The visual explorer (`shuttle ui`): every endpoint's JSON shape over a memory store built by
the demo scenario with scripted providers, read-only behaviour, hostile text, the loopback
binding, the structure of the shipped page, and live asks through the same endpoints with a
scripted provider. Localhost only; no browser, no model, no key."""

import hashlib
import inspect
import json
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import quote

import pytest
import relate

from shuttle import main
from shuttle.cli_ui import demo_explorer
from shuttle.config import load_settings
from shuttle.demo import recording
from shuttle.demo.generate import generate
from shuttle.explorer import live as explorer_live
from shuttle.explorer import server as explorer_server
from shuttle.explorer import views
from shuttle.explorer.live import Live, Session
from shuttle.explorer.server import HOST, Explorer, StoreRef, make_server, page
from shuttle.graph import provenance
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import open_graph
from shuttle.providers import FakeProvider
from tests.test_demo_run import SCRIPT, decide, write

HOSTILE = '<script>alert(1)</script><img src=x onerror=alert(2)> & "quoted" </textarea>'
ROLE = "company|property|Employee.role"


@pytest.fixture(scope="module")
def explorer(tmp_path_factory):
    """The demo scenario run with scripted providers, then replayed into the stores the
    explorer serves: the run's memory store and the copy the schema change was applied to."""
    tmp = tmp_path_factory.mktemp("explorer")
    with pytest.MonkeyPatch.context() as patch:
        (tmp / "empty.env").write_text("")
        patch.setenv("SHUTTLE_ENV_FILE", str(tmp / "empty.env"))
        for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "SHUTTLE_LEDGER"):
            patch.delenv(name, raising=False)
        store = tmp / "company.rl"
        generate(7, "tiny", store)
        folder = tmp / "demo"
        folder.mkdir()
        (folder / "script.json").write_text(json.dumps(SCRIPT))
        fake = FakeProvider(decide, write)
        recorded = recording.record(
            folder / "script.json", folder, store, load_settings(), tmp / "cache",
            backends=(fake, fake),
        )  # fmt: skip
        assert recorded.ok
        return demo_explorer(tmp, store, tmp / "run")


@pytest.fixture(scope="module")
def base(explorer):
    with serving(explorer) as url:
        yield url


class serving:
    """A running explorer server on a free port, stopped on exit."""

    def __init__(self, explorer):
        self.server = make_server(explorer, 0)

    def __enter__(self):
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f"http://{HOST}:{self.server.server_address[1]}"

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def fetch(base, path, *, method="GET", host=None, body=None, headers=None):
    data = (
        None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    )
    request = urllib.request.Request(base + path, method=method, data=data)
    if host:
        request.add_header("Host", host)
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def post(base, path, body, **headers):
    """A POST as the page sends it: JSON, from this origin. Returns (status, JSON)."""
    sent = {"Origin": base, "Content-Type": "application/json", **headers}
    status, _, raw = fetch(base, path, method="POST", body=body, headers=sent)
    return status, json.loads(raw)


def get(base, path):
    status, headers, body = fetch(base, path)
    assert status == 200, body
    assert headers["Content-Type"] == "application/json"
    return json.loads(body)


def events(base, store=""):
    return get(base, f"/api/timeline?store={store}")["events"]


def test_the_server_binds_the_loopback_address_and_nothing_else(explorer):
    server = make_server(explorer, 0)
    try:
        assert server.server_address[0] == "127.0.0.1" == HOST
    finally:
        server.server_close()
    assert list(inspect.signature(make_server).parameters) == ["explorer", "port"]


def test_the_page_is_served_with_a_policy_that_allows_no_outside_resource(base):
    status, headers, body = fetch(base, "/")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert body == page()
    policy = headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy and "connect-src 'self'" in policy
    assert "http" not in policy
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Cache-Control"] == "no-store"


def test_stores_lists_both_demo_stores_and_the_steps_with_their_times(base):
    info = get(base, "/api/stores")
    assert [s["key"] for s in info["stores"]] == ["memory", "drift"]
    assert all(s["file"] == "memory.rl" and "/" not in s["data"] for s in info["stores"])
    steps = info["demo_steps"]
    assert [s["key"] for s in steps][:3] == ["setup", "first", "paraphrase"] and len(steps) == 11
    assert all(s["status"] == "ok" and s["lines"] for s in steps)
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)
    assert info["statements"]["why"] == provenance._WHY.strip()


def test_story_picks_its_beats_from_the_store_by_structure(base):
    asked = events(base)
    story = get(base, "/api/story")
    assert (story["first"], story["again"]) == (0, 1)
    assert (story["disagreed"], story["settled"], story["same"]) == (2, 3, 4)
    assert asked[2]["path"] == "ambiguous" and asked[4]["path"] == "registry"
    by_name = get(base, "/api/impact?element=Employee.role")  # the plain name the CLI takes
    assert by_name == get(base, f"/api/impact?element={quote(ROLE)}")
    assert asked[story["first"]]["path"] == "writers"
    assert asked[story["again"]]["template"] == f"Template:{story['stored']}"
    assert story["field"] == "Employee.role"
    change = story["change"]
    assert change["store"] == "drift" and change["removed"] == []
    assert [(r["from"], r["to"], r["overlap"] > 0.9) for r in change["renamed"]] == [
        ("Employee.role", "Employee.job_title", True)
    ]
    assert change["added"] == ["Employee.job_title"]
    (stopped,) = change["stopped"]
    assert stopped["template"] == story["stored"] and stopped["question"] == SCRIPT["first"]
    assert "Employee.role" in stopped["note"] and stopped["answers"] >= 1
    # the changed copy tells its own story; the unchanged store beside it records no change
    assert get(base, "/api/story?store=drift")["change"] is None


def test_story_is_a_pure_choice_and_an_empty_store_has_none():
    empty = views.story([], [], [], None)
    assert empty == {"first": None, "again": None, "disagreed": None, "settled": None,
                     "same": None, "stored": "", "field": "", "change": None,
                     "taught": None}  # fmt: skip
    asked = [
        {"path": "refused", "status": "refused", "template": ""},
        {"path": "writers", "status": "answered", "template": ""},
        {"path": "registry", "status": "answered", "template": "Template:other"},
        {"path": "registry", "status": "answered", "template": "Template:t1"},
    ]
    fields = [
        {"name": "A", "kind": "label", "templates": ["t1"]},
        {"name": "A.x", "kind": "property", "templates": ["t1"]},
        {"name": "B.y", "kind": "property", "templates": ["other"]},
    ]
    story = views.story(asked, ["t1"], fields, None)
    assert (story["first"], story["again"], story["field"]) == (1, 3, "A.x")
    elsewhere = {"renamed": [{"from": "B.y", "to": "B.z", "overlap": 1.0}], "removed": []}
    assert views.story(asked, ["t1"], fields, elsewhere)["change"] is None  # not this field
    gone = {"renamed": [], "removed": ["A"]}
    story = views.story(asked, ["t1"], fields, gone)
    assert story["field"] == "A" and story["change"] is gone
    unsure = [
        {"path": "ambiguous", "status": "ambiguous", "template": "", "question": "q"},
        {"path": "resolved", "status": "answered", "template": "", "question": "other"},
        {"path": "resolved", "status": "answered", "template": "", "question": "q"},
        {"path": "registry", "status": "answered", "template": "Template:t9", "question": "q"},
    ]
    assert views.disagreement(unsure) == (0, 2) and views.disagreement(unsure[:2]) == (None, None)
    settled = views.story(unsure, [], [], None, ["t9"])
    assert (settled["disagreed"], settled["settled"], settled["same"]) == (0, 2, 3)
    assert views.story(unsure, [], [], None)["same"] is None  # not kept as a stored query


def test_fields_lists_what_stored_queries_read_and_map_counts_the_memory_graph(base):
    fields = get(base, "/api/fields")["fields"]
    by_name = {f["name"]: f for f in fields}
    assert {"Employee", "Employee.role", "MEMBER_OF", "Team.name"} <= set(by_name)
    assert (
        by_name["Employee.role"]["key"] == ROLE and by_name["Employee.role"]["owner"] == "Employee"
    )
    assert all(f["templates"] and f["present"] is True and "note" in f for f in fields)
    assert [f["name"] for f in fields] == sorted(f["name"] for f in fields)
    assert "Product" not in by_name  # in the graph, read by no stored query
    shape = get(base, "/api/map")
    counts = {k["label"]: k["count"] for k in shape["kinds"]}
    assert {"Question", "Answer", "Decision", "Query", "Template", "Evidence", "SchemaElement",
            "Plan", "Step", "Settings", "SchemaSnapshot"} <= set(counts)  # fmt: skip
    assert shape["nodes"] == sum(counts.values())
    links = {(x["source"], x["type"], x["target"]): x["n"] for x in shape["links"]}
    assert links[("Question", "GOT", "Answer")] == counts["Answer"]
    assert {("Answer", "FROM_QUERY", "Query"), ("Query", "INSTANCE_OF", "Template"),
            ("Template", "USES", "SchemaElement"), ("Evidence", "ABOUT", "Template"),
            ("Template", "APPROVED_FROM", "Answer")} <= set(links)  # fmt: skip
    assert shape["relationships"] == sum(links.values()) and all(n > 0 for n in links.values())


def test_timeline_has_every_ask_in_order_with_path_cost_and_running_total(base):
    timeline = get(base, "/api/timeline")
    asked = timeline["events"]
    assert [e["at"] for e in asked] == sorted(e["at"] for e in asked)
    paths = [e["path"] for e in asked]
    assert paths[:2] == ["writers", "registry"]
    assert {"ambiguous", "resolved", "refused", "compound", "recomputed"} <= set(paths)
    first = asked[0]
    assert (first["decide_calls"], first["writer_calls"], first["group"]) == (1, 2, "written")
    assert first["trust"] == "medium" and first["repeat"] is False
    running = [e["running_cost_usd"] for e in asked]
    assert running == sorted(running)
    assert running[-1] == pytest.approx(sum(e["cost_usd"] for e in asked))
    compound = [e for e in asked if e["kind"] == "compound"]
    assert len(compound) == 2 and all(len(e["steps"]) == 2 for e in compound)
    assert (compound[0]["repeat"], compound[1]["repeat"]) == (False, True)
    assert compound[0]["decide_calls"] > 0 == compound[1]["decide_calls"]
    assert all(e["reused_steps"] == e["step_count"] == 2 for e in compound)
    refused = next(e for e in asked if e["path"] == "refused")
    assert refused["writer_calls"] == 0 and refused["refusal_reason"]
    groups = timeline["by_group"]
    assert sum(g["asks"] for g in groups.values()) == timeline["all"]["asks"] == len(asked)
    assert timeline["again"]["writer_calls"] == 0 < timeline["first"]["writer_calls"]


def test_why_explains_a_registry_answer_and_shows_the_real_path_query(base):
    answer = next(e for e in events(base) if e["path"] == "registry")
    answer_id = answer["id"].split(":", 1)[1]
    why = get(base, f"/api/why?answer={answer_id}")
    assert why["cypher"] == provenance._WHY.strip() and why["parameters"] == {
        "answer_id": answer_id
    }
    record = why["record"]
    assert record["path"] == "registry" and record["question"] == SCRIPT["paraphrase"]
    assert isinstance(record["params"], dict) and record["params"]
    assert {d["slot"] for d in record["decisions"]} >= {"template"}
    assert all(0 <= d["probability"] <= 1 and "model" in d for d in record["decisions"])
    text = " ".join(why["sentences"])
    assert "Served from a stored query" in text and "No writer was called" in text
    assert "two independently written queries returned the same result" in text
    labels = {i.split(":", 1)[0] for i in why["highlight"]}
    assert labels >= {"Answer", "Question", "Query", "Template", "Decision", "Evidence",
                      "SchemaElement"}  # fmt: skip
    assert why["highlight"][0] == answer["id"]
    assert why["kept_as"] == [] and why["readings"] == []  # it came from a stored query
    first = get(base, f"/api/why?answer={events(base)[0]['id'].split(':', 1)[1]}")
    assert first["record"]["template"] is None and first["kept_as"] == [record["template"]]


def test_why_for_a_refusal_and_an_ambiguous_answer_says_what_happened(base):
    asked = events(base)
    refused = next(e for e in asked if e["path"] == "refused")["id"].split(":", 1)[1]
    assert get(base, f"/api/why?answer={refused}")["sentences"][0].startswith("Refused")
    ambiguous = next(e for e in asked if e["path"] == "ambiguous")["id"].split(":", 1)[1]
    unsure = get(base, f"/api/why?answer={ambiguous}")
    assert "read this question differently" in unsure["sentences"][0]
    assert [r["choice"] for r in unsure["readings"]] == ["1", "2"]
    assert all(r["reading"] and r["query"].startswith("MATCH") and r["model"]
               for r in unsure["readings"])  # fmt: skip


def test_impact_counts_what_a_schema_property_and_its_label_reach(base):
    reach = get(base, f"/api/impact?element={ROLE}")
    assert reach["element"]["name"] == "Employee.role" and reach["element"]["kind"] == "property"
    assert reach["parameters"] == {"graph": "company", "name": "Employee.role"}
    assert reach["cypher"] == provenance._IMPACT.strip()
    assert len(reach["templates"]) == 1 and len(reach["plans"]) == 2
    assert len(reach["answers"]) == len(set(reach["answers"])) >= 5
    assert reach["detail"][0]["through"] == "Employee.role"
    labels = {i.split(":", 1)[0] for i in reach["highlight"]}
    assert labels == {"SchemaElement", "Template", "Answer", "Plan"}
    label = get(base, "/api/impact?element=company|label|Employee")
    assert ROLE in label["element"]["properties"] and ROLE in label["element"]["used"]
    assert label["templates"] == reach["templates"]
    unused = get(base, "/api/impact?element=company|label|Product")
    assert unused["templates"] == [] and unused["answers"] == []


def test_template_detail_has_the_query_its_parameters_trust_and_evidence_trail(base):
    asked = events(base)
    template_id = next(e for e in asked if e["path"] == "registry")["template"].split(":", 1)[1]
    detail = get(base, f"/api/template?id={template_id}")
    assert detail["approved_from"] == [asked[0]["id"].split(":", 1)[1]]
    assert all("note" in e for e in detail["elements"])
    assert detail["question"] == SCRIPT["first"]
    assert detail["cypher_text"].startswith("MATCH") and "$team" in detail["cypher_text"]
    assert {p["name"] for p in detail["parameters"]} >= {"team"}
    assert (
        detail["trust"] == "medium" and detail["status"] == "approved" and detail["trust_reasons"]
    )
    assert [e["kind"] for e in detail["evidence"]] == ["agreement"]
    assert detail["evidence"][0]["says"].startswith("Kept because two independently written")
    assert len(detail["served"]) == detail["usage_count"] >= 5
    assert all(isinstance(s["params"], dict) and s["question"] for s in detail["served"])
    assert {e["name"] for e in detail["elements"]} >= {"Employee", "Employee.role", "MEMBER_OF"}
    assert detail["highlight"][0] == f"Template:{template_id}"


def test_plan_returns_the_steps_and_which_were_reused(base):
    first, again = (e for e in events(base) if e["kind"] == "compound")
    plan = get(base, f"/api/plan?id={first['id'].split(':', 1)[1]}")
    assert plan["question"] == SCRIPT["compound"]["question"] and plan["kind"] == "compound"
    assert [s["ord"] for s in plan["steps"]] == [1, 2] and plan["reused_steps"] == 2
    assert all(
        s["reused"] and s["answer"] and s["template"] and s["needs"] == [] for s in plan["steps"]
    )
    assert plan["decide_calls"] > 0 and plan["cypher"] == provenance._PLAN_DAG.strip()
    assert {i.split(":", 1)[0] for i in plan["highlight"]} == {"Plan", "Question", "Step", "Answer",
                                                               "Template"}  # fmt: skip
    repeat = get(base, f"/api/plan?id={again['id'].split(':', 1)[1]}")
    assert repeat["decide_calls"] == repeat["generate_calls"] == 0 and repeat["cost_usd"] == 0


def test_drift_shows_the_rename_and_the_demoted_template_only_on_the_changed_copy(base):
    unchanged = get(base, "/api/drift")
    assert unchanged["retired"] == unchanged["added"] == unchanged["demoted"] == []
    assert len(unchanged["snapshots"]) == 1
    assert unchanged["live"]["store"] == "company.rl" and unchanged["live"]["changed"] is False
    drifted = get(base, "/api/drift?store=drift")
    (gone,) = drifted["retired"]
    assert gone["name"] == "Employee.role"
    assert [(r["name"], r["overlap"] > 0.9) for r in gone["renamed_to"]] == [
        ("Employee.job_title", True)
    ]
    assert [e["name"] for e in drifted["added"]] == ["Employee.job_title"]
    (demoted,) = drifted["demoted"]
    assert demoted["question"] == SCRIPT["first"] and "Employee.role" in demoted["note"]
    assert demoted["by"] == "schema-drift" and demoted["answers"] >= 1
    assert len(drifted["snapshots"]) == 2 and drifted["snapshots"][1]["previous"]
    assert drifted["live"]["changed"] is False  # the copy's snapshot already has the new schema
    stale = get(base, f"/api/template?store=drift&id={demoted['template']}")
    assert stale["trust"] == "low" and stale["status"] != "approved"
    assert [e["name"] for e in stale["elements"] if not e["present"]] == ["Employee.role"]
    gone = [f["name"] for f in get(base, "/api/fields?store=drift")["fields"] if not f["present"]]
    assert gone == ["Employee.role"]


def test_a_live_check_reports_a_change_the_store_has_not_recorded_yet(explorer):
    main_store, copy = explorer.stores
    pending = Explorer((StoreRef("memory", "Memory", main_store.ledger, copy.data),))
    live = pending.get("/api/drift", {})["live"]
    assert live["changed"] is True and live["removed"] == ["Employee.role"]
    assert live["renames"][0]["to"] == "Employee.job_title"
    assert [t["question"] for t in live["would_demote"]] == [SCRIPT["first"]]


def test_unknown_things_are_json_errors_and_only_get_from_this_machine_is_answered(base):
    for path in ("/api/nope", "/api/why", "/api/why?answer=missing", "/api/template?id=x",
                 "/api/plan?id=x", "/api/graph", "/api/node?id=Question:1", "/api/search?q=a",
                 "/api/impact?element=a|b|c", "/api/story?store=other", "/etc/passwd"):  # fmt: skip
        status, headers, body = fetch(base, path)
        assert status == 404 and headers["Content-Type"] == "application/json", path
        assert set(json.loads(body)) == {"error"}
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert fetch(base, "/api/story", method=method)[0] == 405
    assert fetch(base, "/api/story", host="attacker.example")[0] == 403
    assert fetch(base, "/", host="attacker.example:8765")[0] == 403


PATHS = ["/api/stores", "/api/story", "/api/timeline", "/api/drift", "/api/fields", "/api/map",
         "/api/live", "/api/progress", f"/api/impact?element={ROLE}"]  # fmt: skip


def test_the_server_only_reads_and_holds_no_connection_between_requests(explorer, monkeypatch):
    opened = []
    real = explorer_server.connect

    def spy(path, *, read_only=True, create=False):
        opened.append((str(path), read_only, create))
        return real(path, read_only=read_only, create=create)

    monkeypatch.setattr(explorer_server, "connect", spy)
    files = [s.ledger for s in explorer.stores] + [s.data for s in explorer.stores]
    before = {str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    with serving(explorer) as url:
        asked = events(url)
        answer = next(e for e in asked if e["path"] == "registry")["id"].split(":", 1)[1]
        plan = next(e for e in asked if e["kind"] == "compound")["id"].split(":", 1)[1]
        template = get(url, "/api/story")["stored"]
        for store in ("memory", "drift"):
            chosen = [f"/api/why?answer={answer}", f"/api/plan?id={plan}",
                      f"/api/template?id={template}"]  # fmt: skip
            for path in [*PATHS, *chosen]:
                get(url, path + ("&" if "?" in path else "?") + f"store={store}")
        # each request closed its connection: a `.rl` file admits one at a time
        for store in explorer.stores:
            Ledger.open(store.ledger, read_only=True).close()
    assert len(opened) > 20 and all(read_only and not create for _, read_only, create in opened)
    assert {str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in files} == before


def test_text_from_the_store_is_only_ever_data(tmp_path):
    """A question holding markup comes back as the same text, JSON-encoded so that no response
    contains a tag, and the page has no way to turn text into markup."""
    path = tmp_path / "memory.rl"
    conn = relate.connect(database=str(path))
    conn.execute(
        """CREATE (q:Question {id: 'q1', text: $text, graph: 'g', at: '2026-01-01T00:00:00'})
           CREATE (q)-[:GOT]->(:Answer {id: 'a1', status: 'refused', row_count: 0, path: '',
                   trust: '', reused: false, refusal_reason: $text, cost_usd: 0.0, detail: $text,
                   reading: '', asked_at: '2026-01-01T00:00:01', at: '2026-01-01T00:00:02'})
           CREATE (:SchemaElement {key: $key, graph: 'g', kind: 'label', name: $text})""",
        {"text": HOSTILE, "key": "g|label|" + HOSTILE},
    )
    conn.close()
    with serving(Explorer((StoreRef("memory", HOSTILE, path),))) as url:
        for route in ("/api/stores", "/api/story", "/api/timeline", "/api/why?answer=a1",
                      "/api/fields", "/api/map", "/api/live", "/api/progress",
                      "/api/drift", "/api/why?answer=" + quote(HOSTILE),
                      "/api/impact?element=" + quote("g|label|" + HOSTILE)):  # fmt: skip
            status, headers, body = fetch(url, route)
            assert headers["Content-Type"] == "application/json", route
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert b"<" not in body and b">" not in body and b"&" not in body, route
        assert get(url, "/api/timeline")["events"][0]["question"] == HOSTILE
        assert get(url, "/api/why?answer=a1")["record"]["question"] == HOSTILE
        hostile = get(url, "/api/impact?element=" + quote("g|label|" + HOSTILE))
        assert hostile["element"]["name"] == HOSTILE
        status, refused = post(url, "/api/ask", {"question": HOSTILE})
        assert status == 403 and "<" not in json.dumps(refused)
        assert get(url, "/api/stores")["stores"][0]["label"] == HOSTILE
    script = page().decode()
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(",
                 "new Function", "srcdoc", "javascript:"):  # fmt: skip
        assert sink not in script, sink


class _Balance(HTMLParser):
    VOID = {"meta", "br", "input", "link", "img", "hr"}

    def __init__(self):
        super().__init__()
        self.stack, self.problems, self.seen, self.urls = [], [], [], []

    def handle_starttag(self, tag, attrs):
        self.seen.append(tag)
        self.urls += [v for k, v in attrs if k in ("src", "href", "action") and v]
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.problems.append(tag)


def test_the_shipped_page_is_one_self_contained_well_formed_file(tmp_path):
    html = page().decode("utf-8")
    assert html.lstrip().lower().startswith("<!doctype html>")
    parser = _Balance()
    parser.feed(html)
    parser.close()
    assert parser.problems == [] and parser.stack == []
    assert parser.seen.count("script") == 1 and parser.seen.count("style") == 1
    assert "link" not in parser.seen and "iframe" not in parser.seen and "img" not in parser.seen
    assert all(url.startswith("#") for url in parser.urls), parser.urls
    outside = set(re.findall(r"""(?:https?:)?//[A-Za-z0-9.-]+\.[a-z]{2,}[^\s"'`)]*""", html))
    assert outside == {"http://www.w3.org/2000/svg"}  # the SVG namespace: a name, never fetched
    assert "@import" not in html and "url(" not in html
    assert 'fetch("/api/stores")' in html and "fetch(`/api/${path}?${query}`" in html
    assert html.count("fetch(") == 2
    assert "prefers-color-scheme: dark" in html and 'data-theme="dark"' in html
    assert ":focus-visible" in html and "prefers-reduced-motion" in html and ":hover::" not in html
    for word in ("governance", "Approved", "approval", "\u2014", "text-transform: uppercase"):
        assert word not in html, word
    for view in ("#/story/1", "#/ask", "#/questions", "#/breaks", "#/map"):
        assert f'href="{view}"' in html, view  # every view is a link: reachable and linkable
    assert html.index('href="#/story/1"') < html.index('href="#/map"')  # the story comes first
    assert '"Content-Type": "application/json"' in html and html.count('method: "POST"') == 1
    node = shutil.which("node")
    if node:
        script = tmp_path / "page.js"
        script.write_text(html.split("<script>", 1)[1].rsplit("</script>", 1)[0])
        checked = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stderr


def test_ui_dry_run_starts_nothing_and_a_missing_store_is_one_line(
    explorer, capsys, monkeypatch, tmp_path
):
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    empty = tmp_path / "empty.env"
    empty.write_text("")
    monkeypatch.setenv("SHUTTLE_ENV_FILE", str(empty))
    ledger = explorer.stores[0].ledger
    assert main(["ui", "--ledger", str(ledger), "--dry-run"]) == 0
    assert "would serve" in capsys.readouterr().out
    assert main(["ui", "--ledger", str(ledger.parent / "absent.rl")]) == 2
    assert "memory store not found" in capsys.readouterr().err
    assert main(["ui"]) == 2
    assert "--demo" in capsys.readouterr().err


def test_call_counting_is_pure_and_counts_one_decision_call_once():
    judgments = [
        {"at": "5", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.25},
        {"at": "6", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.25},
        {"at": "7", "kind": "generate", "method": "model", "model": "w", "latency_s": 2.0},
        {"at": "8", "kind": "choice", "method": "human", "model": "", "latency_s": 0.0},
        {"at": "9", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.5},
    ]
    assert views._calls(judgments, "5", "8") == {
        "decide_calls": 1, "writer_calls": 1, "model_s": 2.25, "one_off_usd": 0.0,
    }  # fmt: skip
    judgments[2]["one_off_usd"] = 0.04  # what a cold prompt cache added to the writer call
    assert views._calls(judgments, "5", "8")["one_off_usd"] == pytest.approx(0.04)
    assert views._calls(judgments, "8", "9")["one_off_usd"] == 0.0


def test_the_one_off_part_of_a_cold_writer_call_is_the_cache_write_beyond_a_warm_read():
    from shuttle.providers import cache_write_premium_usd

    assert cache_write_premium_usd("claude-opus-5-5", 0) == 0.0
    assert cache_write_premium_usd("some-other-model", 10_000) == 0.0
    # 10,000 tokens written at 1.25 x $4.00 per million, instead of read at $0.20 per million
    assert cache_write_premium_usd("claude-opus-5-5", 10_000) == pytest.approx(0.048)
    assert cache_write_premium_usd("writer:claude-opus-5-5", 10_000) == pytest.approx(0.048)


def test_the_teach_beat_shows_who_taught_the_query_and_who_reused_it(base):
    asked = events(base)
    beat = get(base, "/api/story")["taught"]
    miss, ran, again = (asked[beat[k]] for k in ("miss", "ran", "again"))
    assert (miss["path"], ran["path"], again["path"]) == ("handed_back", "agent", "registry")
    assert miss["group"] == ran["group"] == "taught" and again["group"] == "memory"
    assert miss["question"] == ran["question"] == SCRIPT["teach"]["question"]
    assert again["question"] == SCRIPT["teach"]["again"]
    assert (miss["asked_by"], ran["asked_by"], again["asked_by"]) == (
        "finance-bot", "finance-bot", "support-bot",
    )  # fmt: skip
    assert miss["writer_calls"] == ran["writer_calls"] == again["writer_calls"] == 0
    assert again["template"] == f"Template:{beat['stored']}"
    stored = get(base, f"/api/template?id={beat['stored']}")
    assert stored["taught"] is True and stored["checked"] is True
    assert stored["written_by"] == "finance-bot" and stored["trust"] == "medium"
    says = " ".join(e["says"] for e in stored["evidence"])
    assert "Written by finance-bot" in says and "independent check of its result passed" in says
    handed = get(base, f"/api/why?answer={miss['id'].split(':', 1)[1]}")
    assert handed["handed_back"] is True and handed["asked_by"] == "finance-bot"
    assert handed["sentences"][0].startswith("Not in memory yet")
    own = get(base, f"/api/why?answer={ran['id'].split(':', 1)[1]}")
    assert "finance-bot wrote itself" in own["sentences"][0] and own["handed_back"] is False
    reused = get(base, f"/api/why?answer={again['id'].split(':', 1)[1]}")
    assert "taught by finance-bot" in reused["sentences"][0]
    # the first two asks carry the two agents: one worked it out, the other reused it
    assert (asked[0]["asked_by"], asked[1]["asked_by"]) == ("support-bot", "finance-bot")
    assert sum(g["asks"] for g in get(base, "/api/timeline")["by_group"].values()) == len(asked)


def test_a_chosen_reading_is_a_definition_with_who_set_it_on_the_fields_it_reads(base):
    asked = events(base)
    story = get(base, "/api/story")
    settled = asked[story["settled"]]
    why = get(base, f"/api/why?answer={settled['id'].split(':', 1)[1]}")
    stored = get(base, f"/api/template?id={why['kept_as'][0]}")
    (reading,) = [d for d in stored["definitions"] if d["kind"] == "reading"]
    assert reading["set_by"] == "support-bot" and reading["source"] == "caller"
    assert reading["name"] == SCRIPT["ambiguous"]["question"] and reading["text"]
    fields = {f["name"]: f for f in get(base, "/api/fields")["fields"]}
    read = [name for name, f in fields.items() if any(d["id"] == reading["id"]
                                                      for d in f["definitions"])]  # fmt: skip
    assert read and all(k.split("|")[-1] in read for k in reading["elements"] if "|" in k)
    reach = get(base, f"/api/impact?element={quote(read[0])}")
    assert reading["id"] in [d["id"] for d in reach["definitions"]]
    assert fields["Employee.role"]["definitions"] == []  # nobody defined it
    assert views.definitions_for([], ["x"]) == []


# ---------------------------------------------------------------------------- live asks


@pytest.fixture
def asking(explorer, tmp_path):
    """An explorer with live asks on: a copy of the demo graph, a new empty memory store and
    the scripted provider. Yields (base url, explorer, provider, data file)."""
    data = tmp_path / "company.rl"
    shutil.copy(explorer.stores[0].data, data)
    fake = FakeProvider(decide, write)

    def opener():
        settings = recording.ask_settings(load_settings())
        return Session(open_graph(data, notes=False), Ledger.open(tmp_path / "memory.rl"), fake,
                       settings)  # fmt: skip

    questions = [{"question": SCRIPT["first"], "hint": "a first ask", "as": "support-bot"}]
    live = Live(opener, suggested=questions)
    served = Explorer((StoreRef("memory", "Live", tmp_path / "memory.rl", data),), live=live)
    try:
        with serving(served) as url:
            yield url, served, fake, data
    finally:
        live.close()


def test_a_live_ask_runs_the_pipeline_and_the_next_similar_one_is_served_from_memory(asking):
    url, served, fake, data = asking
    before = hashlib.sha256(data.read_bytes()).hexdigest()
    status = get(url, "/api/live")
    assert status["enabled"] is True and status["stores"] == ["company"] and status["asked"] == []
    assert status["suggested"] == [
        {"question": SCRIPT["first"], "hint": "a first ask", "as": "support-bot"}
    ]
    assert status["agents"] == ["support-bot", "finance-bot"]
    assert get(url, "/api/timeline")["events"] == [] and get(url, "/api/story")["first"] is None
    assert get(url, "/api/map")["kinds"][0]["label"] == "SchemaElement"  # the first snapshot
    code, first = post(url, "/api/ask", {"question": SCRIPT["first"], "caller": "support-bot"})
    assert code == 200 and first["outcome"]["status"] == "answered"
    assert first["outcome"]["path"] == "writer" and first["outcome"]["rows"]
    assert first["id"] == f"Answer:{first['outcome']['answer_id']}" and first["wall_s"] > 0
    assert len(fake.generate_calls) == 2
    code, again = post(url, "/api/ask", {"question": SCRIPT["paraphrase"], "caller": "finance-bot"})
    assert code == 200 and again["outcome"]["path"] == "registry"
    assert again["outcome"]["template_id"] == first["outcome"]["template_id"]
    assert len(fake.generate_calls) == 2  # no writer for the second
    asked = get(url, "/api/timeline")["events"]
    assert [e["id"] for e in asked] == [first["id"], again["id"]]
    assert [e["group"] for e in asked] == ["written", "memory"]
    assert [e["asked_by"] for e in asked] == ["support-bot", "finance-bot"]  # who asked is kept
    assert all(e["one_off_usd"] == 0.0 for e in asked)  # the scripted writers cache nothing
    story = get(url, "/api/story")
    assert (story["first"], story["again"], story["change"]) == (0, 1, None)
    template = get(url, f"/api/template?id={story['stored']}")
    assert template["approved_from"] == [first["outcome"]["answer_id"]]
    status = get(url, "/api/live")
    assert [a["id"] for a in status["asked"]] == [first["id"], again["id"]]
    assert status["spent_usd"] == again["spent_usd"] == sum(e["cost_usd"] for e in asked)
    assert get(url, "/api/progress") == {"busy": False, "steps": []}
    assert get(url, "/api/drift")["live"] is None  # the session holds the data graph open
    steps = served.live.session.provider.steps()
    assert steps and all(s["done"] and s["kind"] in ("decide", "write") for s in steps)
    assert hashlib.sha256(data.read_bytes()).hexdigest() == before  # the data graph is only read


def test_a_live_ambiguous_ask_returns_both_readings_and_resolve_serves_the_chosen_one(asking):
    url, _, _, _ = asking
    code, unsure = post(url, "/api/ask", {"question": SCRIPT["ambiguous"]["question"]})
    assert code == 200 and unsure["outcome"]["status"] == "ambiguous"
    assert [c["choice"] for c in unsure["outcome"]["candidates"]] == ["1", "2"]
    answer_id = unsure["outcome"]["answer_id"]
    assert len(get(url, f"/api/why?answer={answer_id}")["readings"]) == 2
    code, chosen = post(url, "/api/resolve", {"answer_id": answer_id, "choice": "1"})
    assert code == 200 and chosen["outcome"]["status"] == "answered"
    assert chosen["outcome"]["trust"] == "high"
    assert [e["path"] for e in get(url, "/api/timeline")["events"]] == ["ambiguous", "resolved"]
    code, twice = post(url, "/api/resolve", {"answer_id": answer_id, "choice": "2"})
    assert code == 422 and "already resolved" in twice["error"]
    code, refused = post(url, "/api/ask", {"question": SCRIPT["unanswerable"]})
    assert code == 200 and refused["outcome"]["status"] == "refused"


def test_live_posts_are_json_same_origin_and_refused_plainly_otherwise(asking, base):
    url, _, fake, _ = asking
    ask = {"question": SCRIPT["first"]}
    for headers in (
        {"Content-Type": "application/json"},  # no Origin
        {"Origin": "http://attacker.example", "Content-Type": "application/json"},
        {"Origin": url.replace("http", "https"), "Content-Type": "application/json"},
    ):
        status, _, body = fetch(url, "/api/ask", method="POST", body=ask, headers=headers)
        assert status == 403 and set(json.loads(body)) == {"error"}, headers
    assert post(url, "/api/ask", ask, **{"Content-Type": "text/plain"})[0] == 415
    assert (
        post(url, "/api/ask", ask, **{"Content-Type": "application/x-www-form-urlencoded"})[0]
        == 415
    )
    assert post(url, "/api/ask", {"question": "x" * (explorer_server.MAX_BODY + 1)})[0] == 415
    origin = {"Origin": url, "Content-Type": "application/json"}
    assert fetch(url, "/api/ask", method="POST", body=b"{not json", headers=origin)[0] == 400
    assert fetch(url, "/api/ask", method="POST", body=b"[1]", headers=origin)[0] == 400
    assert post(url, "/api/ask", {"question": "  "})[0] == 422
    assert post(url, "/api/ask", {"question": 7})[0] == 422
    assert post(url, "/api/ask", {"question": "x" * (explorer_live.MAX_QUESTION + 1)})[0] == 422
    assert fetch(url, "/api/timeline", method="POST", body=ask, headers=origin)[0] == 405
    status, _, _ = fetch(url, "/api/ask", method="POST", body=ask, headers=origin,
                         host="attacker.example")  # fmt: skip
    assert status == 403
    assert fake.decide_calls == [] and fake.generate_calls == []  # nothing above reached a model
    # an explorer with no data graph or no keys answers the same endpoints with the reason
    status, off = post(base, "/api/ask", ask)
    assert status == 403 and "--store" in off["error"]
    assert get(base, "/api/live")["enabled"] is False


def test_without_keys_the_box_is_off_and_names_the_variables_and_a_cap_stops_asks(explorer):
    missing = Live(lambda: pytest.fail("nothing is opened without keys"),
                   missing=["OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"])  # fmt: skip
    status = missing.status()
    assert status["enabled"] is False and status["suggested"] == []
    assert "OPENROUTER_API_KEY and ANTHROPIC_API_KEY are not set" in status["why_off"]
    with pytest.raises(explorer_live.LiveOff, match="OPENROUTER_API_KEY"):
        missing.ask(SCRIPT["first"])
    with serving(Explorer(explorer.stores, live=missing)) as url:
        status, body = post(url, "/api/ask", {"question": SCRIPT["first"]})
        assert status == 403 and "ANTHROPIC_API_KEY" in body["error"]
        assert get(url, "/api/story")["first"] == 0  # the replayed story still reads
    one = Live(lambda: pytest.fail("not opened"), missing=["ANTHROPIC_API_KEY"])
    assert "ANTHROPIC_API_KEY is not set. Put it in .env" in one.why_off()


def test_the_spend_cap_refuses_further_asks_with_a_clear_message(explorer, tmp_path):
    data = tmp_path / "company.rl"
    shutil.copy(explorer.stores[0].data, data)
    fake = FakeProvider(decide, write)

    def opener():
        return Session(open_graph(data, notes=False), Ledger.open(tmp_path / "memory.rl"), fake,
                       recording.ask_settings(load_settings()))  # fmt: skip

    live = Live(opener, cap_usd=0.25)
    try:
        with serving(
            Explorer((StoreRef("memory", "Live", tmp_path / "m.rl", data),), live=live)
        ) as url:
            assert post(url, "/api/ask", {"question": SCRIPT["first"]})[0] == 200
            live.spent_usd = 0.25  # as if the session's asks had cost this much
            status, body = post(url, "/api/ask", {"question": SCRIPT["paraphrase"]})
            assert status == 429 and "$0.25" in body["error"] and "cap" in body["error"]
            assert get(url, "/api/live")["cap_usd"] == 0.25
            assert len(get(url, "/api/timeline")["events"]) == 1  # the refused ask ran nothing
    finally:
        live.close()


def test_suggested_questions_come_from_the_loaded_schema(explorer):
    graph = open_graph(explorer.stores[0].data, notes=False)
    try:
        made = explorer_live.suggestions(graph.schema)
    finally:
        graph.conn.close()
    assert 3 <= len(made) <= 6 and all(s["question"] and s["hint"] for s in made)
    assert len({s["question"] for s in made}) == len(made)
    first, second = made[0]["question"], made[1]["question"]
    assert first != second and first.split("“")[0] == second.split("“")[0]  # only the value differs
    names = set(graph.schema.labels) | set(graph.schema.relationship_types)
    assert all(any(name in s["question"] for name in names) for s in made[:-1])
    assert made[-1]["hint"] == "the data cannot answer this"
    empty = explorer_live.suggestions(type(graph.schema)(graph="g"))
    assert [s["hint"] for s in empty] == ["the data cannot answer this"]


def test_the_top_bar_has_four_items_and_the_other_pages_sit_under_more():
    """Story, The graph, Try it and More; the reference pages and the two switches are one
    click away on the More page, and every old address still opens."""
    html = page().decode("utf-8")
    header = html[html.index("<header>") : html.index("</header>")]
    links = re.findall(r'<a href="([^"]+)" data-view="(\w+)"( hidden)?>([^<]+)</a>', header)
    assert [label for *_, label in links] == ["Story", "Story", "The graph", "Try it", "More"]
    assert [hidden for _, _, hidden, _ in links].count(" hidden") == 1  # one story at a time
    more = html[html.index('<template id="more-page">') : html.index("</template>")]
    for view in ("#/questions", "#/breaks", "#/frontier", "#/map", "#/story/1"):
        assert f'href="{view}"' in more, view
    assert 'id="names"' in more and 'id="theme"' in more
    for view in ("VIEWS.step = ", "VIEWS.tour = ", "VIEWS.more = "):
        assert view in html, view
    # the story's addresses before the landing step was added keep their meaning
    assert 'const OLD_TOUR = ["memory", "reuse", "note", "reading", "correction", "rename"]' in html
    assert html.count('h("summary", {}, "Show more")') == 1  # one disclosure, used by every step
