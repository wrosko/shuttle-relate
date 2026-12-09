"""The visual explorer (`shuttle ui`): every endpoint's JSON shape over a memory store built by
the demo scenario with scripted providers, read-only behaviour, hostile text, the loopback
binding and the structure of the shipped page. Localhost only; no browser, no model, no key."""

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
from shuttle.explorer import server as explorer_server
from shuttle.explorer import views
from shuttle.explorer.server import HOST, Explorer, StoreRef, make_server, page
from shuttle.graph import explore, provenance
from shuttle.graph.ledger import Ledger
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


def fetch(base, path, *, method="GET", host=None):
    request = urllib.request.Request(base + path, method=method)
    if host:
        request.add_header("Host", host)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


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
    assert [s["key"] for s in steps][:3] == ["setup", "first", "paraphrase"] and len(steps) == 10
    assert all(s["status"] == "ok" and s["lines"] for s in steps)
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)
    assert info["statements"]["why"] == provenance._WHY.strip()


def test_graph_returns_every_drawn_node_once_with_edges_between_them(base):
    graph = get(base, "/api/graph")
    assert graph["aggregated"] is False and graph["note"] == ""
    ids = [n["id"] for n in graph["nodes"]]
    assert len(ids) == len(set(ids)) == graph["drawn"]
    by_label = {}
    for node in graph["nodes"]:
        assert set(node) >= {"id", "label", "name", "at"}
        assert node["id"].startswith(node["label"] + ":")
        by_label[node["label"]] = by_label.get(node["label"], 0) + 1
    assert set(by_label) == set(explore.DRAWN)
    assert all(graph["counts"][label] == n for label, n in by_label.items())
    assert graph["total"] == sum(graph["counts"].values()) > graph["drawn"]  # Settings, snapshot
    assert all(e["s"] in set(ids) and e["t"] in set(ids) and e["type"] for e in graph["edges"])
    types = {e["type"] for e in graph["edges"]}
    assert {"GOT", "USED", "FROM_QUERY", "INSTANCE_OF", "USES", "PROPERTY_OF", "ABOUT"} <= types
    templates = [n for n in graph["nodes"] if n["label"] == "Template"]
    assert {t["trust"] for t in templates} <= {"low", "medium", "high"} and templates
    assert [t["id"] for t in graph["templates"]] == sorted(
        (t["id"] for t in templates), key=lambda i: next(n["at"] for n in templates if n["id"] == i)
    )
    properties = [n for n in graph["nodes"] if n.get("kind") == "property"]
    assert properties and all(p["owner"] in set(ids) for p in properties)
    assert any(n.get("used") for n in properties)


def test_a_large_store_is_grouped_and_says_so_and_a_selection_brings_its_own_graph(explorer):
    small = Explorer(explorer.stores, explorer.demo_steps, max_nodes=40)
    graph = small.get("/api/graph", {})
    assert graph["aggregated"] is True
    assert "grouped" in graph["note"] and f"{graph['drawn']:,} nodes" in graph["note"]
    groups = [n for n in graph["nodes"] if "group" in n]
    assert groups and all(g["id"].startswith("group:") for g in groups)
    kept = [n for n in graph["nodes"] if "group" not in n]
    assert {n["label"] for n in kept} == {"Template", "SchemaElement"}
    assert sum(g["group"]["count"] for g in groups) + len(kept) == graph["drawn"]
    assert all(len(g["group"]["sample"]) <= views.SAMPLE for g in groups)
    ids = {n["id"] for n in graph["nodes"]}
    assert all(e["s"] in ids and e["t"] in ids and e["s"] != e["t"] for e in graph["edges"])
    answer = next(e for e in small.get("/api/timeline", {})["events"] if e["path"] == "registry")
    why = small.get("/api/why", {"answer": answer["id"].split(":", 1)[1]})
    sub = {n["id"] for n in why["subgraph"]["nodes"]}
    assert answer["id"] in sub and why["subgraph"]["truncated"] is False
    assert {n["label"] for n in why["subgraph"]["nodes"]} >= {"Answer", "Query", "Template"}
    assert all(e["s"] in sub and e["t"] in sub for e in why["subgraph"]["edges"])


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
    assert why["highlight"][0] == answer["id"] and "subgraph" not in why
    drawn = {n["id"] for n in get(base, "/api/graph")["nodes"]}
    assert set(why["highlight"]) <= drawn


def test_why_for_a_refusal_and_an_ambiguous_answer_says_what_happened(base):
    asked = events(base)
    refused = next(e for e in asked if e["path"] == "refused")["id"].split(":", 1)[1]
    assert get(base, f"/api/why?answer={refused}")["sentences"][0].startswith("Refused")
    ambiguous = next(e for e in asked if e["path"] == "ambiguous")["id"].split(":", 1)[1]
    assert (
        "read this question differently"
        in get(base, f"/api/why?answer={ambiguous}")["sentences"][0]
    )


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
    template_id = get(base, "/api/graph")["templates"][0]["id"].split(":", 1)[1]
    detail = get(base, f"/api/template?id={template_id}")
    assert detail["question"] == SCRIPT["first"]
    assert detail["cypher_text"].startswith("MATCH") and "$team" in detail["cypher_text"]
    assert {p["name"] for p in detail["parameters"]} >= {"team"}
    assert (
        detail["trust"] == "medium" and detail["status"] == "approved" and detail["trust_reasons"]
    )
    assert [e["kind"] for e in detail["evidence"]] == ["agreement"]
    assert detail["evidence"][0]["says"].startswith("Approved because two independently written")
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
    graph = get(base, "/api/graph?store=drift")
    low = [n for n in graph["nodes"] if n["label"] == "Template" and n["trust"] == "low"]
    assert [n["id"] for n in low] == [f"Template:{demoted['template']}"]
    assert [n["name"] for n in graph["nodes"] if n.get("present") is False] == ["Employee.role"]


def test_a_live_check_reports_a_change_the_store_has_not_recorded_yet(explorer):
    main_store, copy = explorer.stores
    pending = Explorer((StoreRef("memory", "Memory", main_store.ledger, copy.data),))
    live = pending.get("/api/drift", {})["live"]
    assert live["changed"] is True and live["removed"] == ["Employee.role"]
    assert live["renames"][0]["to"] == "Employee.job_title"
    assert [t["question"] for t in live["would_demote"]] == [SCRIPT["first"]]


def test_node_returns_properties_and_neighbours_and_search_finds_by_text(base):
    found = get(base, "/api/search?q=HEADCOUNT")["results"]
    assert {r["label"] for r in found} >= {"Question", "Template", "Step"}
    assert get(base, "/api/search?q=employee.ro")["results"][0]["id"] == f"SchemaElement:{ROLE}"
    assert get(base, "/api/search?q=")["results"] == []
    question = next(r for r in found if r["label"] == "Question" and r["text"] == SCRIPT["first"])
    node = get(base, f"/api/node?id={question['id']}")
    assert node["label"] == "Question" and node["properties"]["text"] == question["text"]
    assert {n["type"] for n in node["neighbours"]} >= {"GOT"}
    assert all({"id", "label", "name", "type", "out"} <= set(n) for n in node["neighbours"])
    assert node["highlight"][0] == question["id"]


def test_unknown_things_are_json_errors_and_only_get_from_this_machine_is_answered(base):
    for path in ("/api/nope", "/api/why", "/api/why?answer=missing", "/api/template?id=x",
                 "/api/plan?id=x", "/api/node?id=Settings:1", "/api/impact?element=a|b|c",
                 "/api/graph?store=other", "/etc/passwd"):  # fmt: skip
        status, headers, body = fetch(base, path)
        assert status == 404 and headers["Content-Type"] == "application/json", path
        assert set(json.loads(body)) == {"error"}
    for method in ("POST", "PUT", "DELETE", "PATCH"):
        assert fetch(base, "/api/graph", method=method)[0] == 405
    assert fetch(base, "/api/graph", host="attacker.example")[0] == 403
    assert fetch(base, "/", host="attacker.example:8765")[0] == 403


PATHS = ["/api/stores", "/api/graph", "/api/timeline", "/api/drift", "/api/search?q=role",
         f"/api/impact?element={ROLE}"]  # fmt: skip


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
        template = get(url, "/api/graph")["templates"][0]["id"]
        for store in ("memory", "drift"):
            chosen = [f"/api/why?answer={answer}", f"/api/plan?id={plan}",
                      f"/api/node?id={template}", f"/api/template?id={template[9:]}"]  # fmt: skip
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
        for route in ("/api/stores", "/api/graph", "/api/timeline", "/api/why?answer=a1",
                      "/api/node?id=Question:q1", "/api/node?id=Answer:a1", "/api/search?q=script",
                      "/api/drift", "/api/why?answer=" + quote(HOSTILE),
                      "/api/impact?element=" + quote("g|label|" + HOSTILE)):  # fmt: skip
            status, headers, body = fetch(url, route)
            assert headers["Content-Type"] == "application/json", route
            assert headers["X-Content-Type-Options"] == "nosniff"
            assert b"<" not in body and b">" not in body and b"&" not in body, route
        assert get(url, "/api/timeline")["events"][0]["question"] == HOSTILE
        assert get(url, "/api/node?id=Question:q1")["properties"]["text"] == HOSTILE
        assert get(url, "/api/search?q=onerror")["results"][0]["text"] == HOSTILE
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
    assert ":focus-visible" in html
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


def test_grouping_and_call_counting_are_pure_and_keep_every_node_accounted_for():
    nodes = [{"label": "Template", "id": "t1", "p": {"canonical": "Q?", "at": "1"}}]
    rels = []
    for i in range(30):
        nodes += [
            {"label": "Question", "id": f"q{i}", "p": {"text": f"question {i}", "at": f"2{i:02}"}},
            {"label": "Answer", "id": f"a{i}", "p": {"status": "answered", "at": f"3{i:02}"}},
            {
                "label": "Query",
                "id": f"x{i}",
                "p": {"text": "MATCH (n) RETURN n", "at": f"3{i:02}"},
            },
        ]
        rels += [
            {"from_label": "Question", "from_id": f"q{i}", "type": "GOT", "to_label": "Answer",
             "to_id": f"a{i}", "p": {}},
            {"from_label": "Answer", "from_id": f"a{i}", "type": "FROM_QUERY", "to_label": "Query",
             "to_id": f"x{i}", "p": {}},
        ]  # fmt: skip
        if i < 20:
            rels.append({"from_label": "Query", "from_id": f"x{i}", "type": "INSTANCE_OF",
                         "to_label": "Template", "to_id": "t1", "p": {}})  # fmt: skip
    out = views.graph({"Template": 1, "Question": 30, "Answer": 30, "Query": 30}, nodes, rels,
                      max_nodes=50)  # fmt: skip
    counts = {n["id"]: n["group"]["count"] for n in out["nodes"] if "group" in n}
    assert counts == {
        "group:Question:Template:t1": 20, "group:Answer:Template:t1": 20,
        "group:Query:Template:t1": 20, "group:Question:-": 10, "group:Answer:-": 10,
        "group:Query:-": 10,
    }  # fmt: skip
    bundled = {(e["s"], e["t"]): e["n"] for e in out["edges"]}
    assert bundled[("group:Query:Template:t1", "Template:t1")] == 20
    whole = views.graph({"Template": 1}, nodes, rels, max_nodes=500)
    assert whole["aggregated"] is False and len(whole["nodes"]) == 91
    judgments = [
        {"at": "5", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.25},
        {"at": "6", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.25},
        {"at": "7", "kind": "generate", "method": "model", "model": "w", "latency_s": 2.0},
        {"at": "8", "kind": "choice", "method": "human", "model": "", "latency_s": 0.0},
        {"at": "9", "kind": "choice", "method": "model", "model": "m", "latency_s": 0.5},
    ]
    assert views._calls(judgments, "5", "8") == {
        "decide_calls": 1, "writer_calls": 1, "model_s": 2.25,
    }  # fmt: skip
