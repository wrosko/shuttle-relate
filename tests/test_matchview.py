"""How an answer from memory was matched: the arms and elements the one search statement
reports, the recording that keeps what the match did, the stages built from it for the page,
and the session's search threshold. FakeProvider only; tmp_path stores."""

import pytest

from shuttle import matchlog, teach
from shuttle.contracts import Answer, QueryTemplate, TemplateRecord
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.graph.ledger import _DECISIONS
from shuttle.graph.trace import Statement
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider
from shuttle.registry.match import RegistrySettings, candidates
from shuttle.retrieve import shortlist_templates
from shuttle.session import matchview
from shuttle.session.model import Step
from shuttle.session.toolbox import SESSION_TEACH, Toolbox
from shuttle.teach import TeachSettings
from shuttle.teach.flow import ask_settings
from tests.test_retrieval import EMBED, build
from tests.test_retrieval import registry as registry  # noqa: F401 (fixture)
from tests.test_session import FILES, PARAPHRASE, Agent, decide, say, teach_files, use

# --------------------------------------------------------------------------- the statement


def ranked(conn, question, vector=True):
    qvec = EMBED.embed([question])[0] if vector else None
    return {r["id"]: r for r in retrieval.hybrid_ranked(conn, "g", question, qvec)}


def test_the_hybrid_statement_says_which_arms_found_each_template(ledger, registry):  # noqa: F811
    conn = ledger.conn
    conn.execute("MATCH (e:SchemaElement {name: 'Region.code'}) SET e.values = ['EMEA', 'APAC']")
    build(conn)
    # a value only the schema route knows: found by the graph arm, through the element
    rows = ranked(conn, "anything in EMEA", vector=False)
    assert rows["revenue"]["arms"] == ["graph"]
    assert ["Region.code"] in rows["revenue"]["vias"]
    # words of the stored question: the text arm found it
    rows = ranked(conn, "Who directed a given movie?")
    assert "text" in rows["directors"]["arms"] and "vector" in rows["directors"]["arms"]
    # the plain shortlist is unchanged: (id, fused score), best first
    shortlist = retrieval.hybrid_shortlist(conn, "g", "Who directed a given movie?", None)
    assert shortlist[0][0] == "directors" and isinstance(shortlist[0][1], float)


def test_the_recording_keeps_each_search_with_its_purpose_and_hits(ledger, registry):  # noqa: F811
    conn = ledger.conn
    conn.execute("MATCH (e:SchemaElement {name: 'Region.code'}) SET e.values = ['EMEA']")
    build(conn)
    retrieval.hybrid_shortlist(conn, "g", "anything in EMEA", None)  # nothing open: not kept
    with matchlog.recording() as log:
        retrieval.hybrid_shortlist(
            conn, "g", "anything in EMEA", EMBED.embed(["x"])[0], purpose=matchlog.BRIEF_EXAMPLES
        )
    assert not matchlog.active() and len(log) == 1
    run = log[0]
    assert run.purpose == matchlog.BRIEF_EXAMPLES and run.statement == retrieval.HYBRID
    assert run.arms == ("text", "vector", "graph") and run.graph == "g"
    assert dict(run.params)["qvec"] == "(the question's vector)"  # never the vector itself
    top = next(h for h in run.hits if h.id == "revenue")
    assert "graph" in top.arms and top.via == ("Region.code",)
    assert [h.rank for h in run.hits] == list(range(1, len(run.hits) + 1))


FILES_QUERY = (
    "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    graph.conn.close()


def test_the_teach_search_names_the_wording_arms(commits, ledger):
    provider = FakeProvider(lambda state, q: {"verify": 0.9}.get(q.id, 0.9))
    ran = teach.run(FILES_QUERY, {}, FILES, commits, ledger, caller="a")
    assert isinstance(ran, Answer)
    kept = teach.remember(ran.answer_id, commits, ledger, provider)
    question = teach.ask("zebra crossing?", commits, ledger, provider).question
    memory.link_phrasing(ledger.conn, question.id, kept.template_id)
    teach.prepare(commits, ledger, provider)
    with matchlog.recording() as log:
        memory.search_templates(ledger.conn, commits.name, "zebra", None, purpose="x")
    (run,) = log
    assert run.statement == memory.SEARCH_NO_VECTOR and run.purpose == "x"
    assert run.hits[0].id == kept.template_id and run.hits[0].arms == ("wording text",)


# --------------------------------------------------------------------------- the threshold


def store_of(conn, servable, unservable=3, other_graph=4):
    """`servable` approved stored queries of graph "g", others it may not serve, and some of
    another graph; all indexed as the session indexes them."""
    store = TemplateStore(conn)
    topics = ["invoices", "tickets", "commits", "movies", "regions", "staff", "orders", "files"]

    def add(i, graph, approve):
        word = topics[i % len(topics)]
        store.add(
            TemplateRecord(
                template=QueryTemplate(
                    id=f"{graph}{i}", text="MATCH (n) RETURN n", graph=graph,
                    description=f"{word} number {i}", uses=(f"{word.title()}.name",),
                ),
                canonical_question=f"Which {word} have code {i}?",
                proposed_by="tester",
                status="approved" if approve else "proposed",
                approved_by="reviewer" if approve else "",
            ),
            {f"{word.title()}.name": "property"},
        )  # fmt: skip

    for i in range(servable):
        add(i, "g", True)
    for i in range(servable, servable + unservable):
        add(i, "g", False)
    for i in range(other_graph):
        add(100 + i, "h", True)
    return store


QUESTIONS = ("Which invoices are overdue?", "zebra crossing", "what is it", "code 3", "staff 999")


@pytest.mark.parametrize(("servable", "unservable"), [(2, 3), (5, 3), (12, 3), (15, 0)])
def test_the_session_search_shows_the_judge_the_same_stored_queries(ledger, servable, unservable):
    """From the second stored query on the session searches first. At or below the shortlist
    size the search returns every servable stored query, so the decision model is shown the
    same set as the library default (no search there); only the order differs."""
    store = store_of(ledger.conn, servable, unservable)
    templates = store.list("g")
    provider = FakeProvider()
    session = ask_settings(AskSettings(), SESSION_TEACH)
    default = ask_settings(AskSettings(), TeachSettings())
    assert session.retrieval.above == 1 and default.retrieval.above == 15
    assert session.retrieval.top == default.retrieval.top == 15
    for question in QUESTIONS:
        with matchlog.recording() as log:
            searched = shortlist_templates(
                question, templates, ledger.conn, provider, session.retrieval, writable=True
            )
        plain = shortlist_templates(
            question, templates, ledger.conn, provider, default.retrieval, writable=True
        )
        assert plain == tuple(templates)  # the library default did not search
        assert any(isinstance(r, matchlog.SearchRun) for r in log)  # the session did
        shown = {t.id for t in candidates(question, searched, RegistrySettings())}
        every = {t.id for t in candidates(question, plain, RegistrySettings())}
        assert shown == every and len(every) == servable


def test_the_live_session_uses_the_session_threshold(tmp_path, commits_path):
    box = Toolbox(commits_path, tmp_path / "m.rl", lambda ledger: FakeProvider(decide))
    try:
        assert box._teach is SESSION_TEACH and SESSION_TEACH.shortlist_above == 1
        assert TeachSettings().shortlist_above == 15  # the library default is unchanged
    finally:
        box.close()


# --------------------------------------------------------------------------- the stages


def ev(kind, **facts):
    return matchlog.Event(kind, tuple(facts.items()))


SEARCH = matchlog.SearchRun(
    matchlog.MATCH_SHORTLIST,
    "CALL { ... } RETURN t.id AS id, score, arms, vias",
    (("graph", "g"),),
    ("text", "graph", "wording text", "vector", "wording vector"),
    (
        matchlog.Hit("t1", 1, 0.07, ("text", "vector"), ()),
        matchlog.Hit("t2", 2, 0.03, ("graph",), ("Invoice.status",)),
        matchlog.Hit("t3", 3, 0.02, ("vector",)),
        matchlog.Hit("t4", 4, 0.01, ("vector",)),
    ),
    1.5,
    "g",
)
QUESTION_OF = {"t1": "Which invoices are overdue?", "t2": "Invoices by status?"}
DECISIONS = {
    "d-template": {"choice": "t1", "probability": 0.93, "model": "judge-1",
                   "probabilities": [["t1", 0.93], ["t2", 0.05], ["none", 0.02]]},
    "d-status": {"choice": "overdue", "probability": 0.88, "model": "judge-1"},
    "d-verify": {"choice": "true", "probability": 0.91, "model": "judge-1"},
}  # fmt: skip


def hit(*observed, params=None, taught=None):
    data = {
        "status": "answered", "answer_id": "a1", "template_id": "t1", "row_count": 2,
        "rows": [["x"], ["y"]], "params": params or {}, "taught_with": taught or {},
    }  # fmt: skip
    ran = Statement("MATCH (i:Invoice {status: $status}) RETURN i", 2.4, ("status",))
    return Step("ask", {"question": "q"}, data, observed=observed, data_statements=(ran,))


def judged(options=3):
    return ev(matchlog.DECISION, slot="template", decision_id="d-template", method="model",
              options=options)  # fmt: skip


def stages(step):
    return {
        s["key"]: s for s in matchview.match_stages(step, DECISIONS, QUESTION_OF, "hash-bow@256")
    }


def test_a_searched_match_shows_every_stage_from_what_was_recorded():
    step = hit(
        ev(matchlog.SHORTLIST, ran=True, templates=4, above=1, kept=4),
        SEARCH,
        judged(),
        ev(matchlog.DECISION, slot="param-status", decision_id="d-status", method="model"),
        ev(matchlog.DECISION, slot="verify", decision_id="d-verify", method="model"),
        ev(matchlog.CHECK, ran=True, p=0.91, min=0.7, below=0.97, passed=True),
        params={"status": "overdue", "limit": 5},
        taught={"status": "paid", "limit": 5},
    )
    got = stages(step)
    assert list(got) == ["search", "judge", "values", "run", "check"]
    search = got["search"]
    assert search["how"] == "search" and search["statement"].startswith("CALL {")
    assert [c["id"] for c in search["candidates"]] == ["t1", "t2", "t3"]  # the top three
    assert search["candidates"][1] == {
        "id": "t2", "question": "Invoices by status?", "rank": 2, "score": 0.03,
        "arms": ["graph"], "via": ["Invoice.status"],
    }  # fmt: skip
    assert search["vector_kind"] == "word-overlap vector" and search["seen"] == 2
    judge = got["judge"]
    assert judge["p"] == 0.93 and judge["model"] == "judge-1" and judge["seen"] == 2
    assert judge["runner_up"] == {"id": "t2", "question": "Invoices by status?", "p": 0.05}
    values = {v["name"]: v for v in got["values"]["values"]}
    assert values["status"]["how"] == "from the question" and values["status"]["p"] == 0.88
    assert values["limit"]["how"] == "kept as stored" and "p" not in values["limit"]
    assert got["run"]["rows"] == 2 and got["run"]["statement"].startswith("MATCH (i:Invoice")
    assert got["check"]["ran"] and got["check"]["passed"] and got["check"]["p"] == 0.91
    assert matchview.vector_kind("model2vec:potion@256") == "learned vector"
    # each model decision opens to what was recorded: choice, p, the other options, model
    assert search["ranked"] == 4
    assert judge["recorded"][:3] == [
        ["choice", "Which invoices are overdue?"],
        ["p", "0.93"],
        ["p 0.05", "Invoices by status?"],
    ]
    assert ["model", "judge-1"] in judge["recorded"] and ["decision id", "d-template"] in (
        judge["recorded"]
    )
    assert ["$status", "overdue · from the question · p 0.88 · taught paid"] in (
        got["values"]["recorded"]
    )
    assert ["p", "0.91"] in got["check"]["recorded"] and ["verdict", "passed"] in (
        got["check"]["recorded"]
    )


def test_with_no_search_the_judge_saw_every_stored_query_and_a_certain_match_is_not_checked():
    step = hit(
        ev(matchlog.SHORTLIST, ran=False, reason="few", templates=1, above=15),
        judged(options=2),
        ev(matchlog.CHECK, ran=False, reason="certain", p=0.98, below=0.97),
    )
    got = stages(step)
    assert got["search"]["how"] == "all" and got["search"]["seen"] == 1
    assert "statement" not in got["search"] and "candidates" not in got["search"]
    assert "values" not in got  # the stored query has no parameters
    assert got["check"]["ran"] is False and got["check"]["reason"] == "certain"
    assert got["check"]["fact"].startswith("skipped: match was certain")


@pytest.mark.parametrize("of", ["asked", "canonical"])
def test_an_exact_repeat_has_no_judge_and_says_so(of):
    without_search = hit(
        ev(matchlog.SHORTLIST, ran=False, reason="few", templates=1, above=15),
        ev(matchlog.REPEAT, template_id="t1", of=of),
        ev(matchlog.CHECK, ran=False, reason="repeat", p=1.0, below=0.97),
        params={"status": "overdue"},
        taught={"status": "paid"},
    )
    got = stages(without_search)
    assert list(got) == ["search", "values", "run", "check"]
    assert got["search"]["how"] == "repeat" and got["search"]["repeat"] == of
    said = "asked before" if of == "asked" else "own question"
    assert said in got["search"]["fact"] and "no model call" in got["search"]["fact"]
    assert got["values"]["values"][0]["how"] == "repeat"
    assert got["check"]["reason"] == "repeat"
    # the search ran first (above the threshold): it is shown, and said not to have decided
    searched = hit(SEARCH, ev(matchlog.REPEAT, template_id="t1", of=of))
    search = stages(searched)["search"]
    assert search["how"] == "repeat" and search["candidates"]
    assert "did not use it" in search["fact"] and "seen" not in search


def test_a_miss_shows_the_search_and_judge_only_and_nothing_unrecorded_is_invented():
    miss = Step(
        "ask", {}, {"status": "not_in_memory", "answer_id": "a2"},
        observed=(SEARCH, ev(matchlog.DECISION, slot="template", decision_id="d-none",
                             method="model", options=4)),
    )  # fmt: skip
    decisions = {"d-none": {"choice": "none", "probability": 0.8, "model": "judge-1",
                            "probabilities": [["none", 0.8], ["t1", 0.15]]}}  # fmt: skip
    got = matchview.match_stages(miss, decisions, QUESTION_OF, "hash-bow@256")
    assert [s["key"] for s in got] == ["search", "judge"]
    assert "none of the 3 stored queries" in got[1]["fact"]
    assert got[1]["runner_up"]["id"] == "t1"
    # nothing recorded: no stage at all
    assert matchview.match_stages(Step("ask", {}, {"status": "answered"}), {}, {}, "") == []
    # a decision the ledger did not give back is left out, not guessed
    assert matchview.judge_stage(hit(judged()), {}, {}) is None


def test_relate_search_comes_from_the_trace_and_names_what_it_was_for():
    search = Statement(
        "MATCH (t:Template) SEARCH t IN (FULLTEXT INDEX tpl_text FOR $q LIMIT 3) SCORE AS s "
        "RETURN t", 1.0,
    )  # fmt: skip
    plain = Statement("MATCH (t:Template) RETURN t", 1.0)
    assert matchview.relate_search(Step("ask", {}, {}, statements=(plain,))) == {
        "ran": False, "for": []
    }  # fmt: skip
    brief = matchlog.SearchRun(matchlog.BRIEF_EXAMPLES, search.text)
    step = Step("ask", {}, {}, statements=(plain, search), observed=(brief,))
    assert matchview.relate_search(step) == {"ran": True, "for": ["brief examples"]}
    other = Statement("MATCH (f:Finding) SEARCH f IN (VECTOR INDEX f_vec FOR $v LIMIT 3) "
                      "SCORE AS s RETURN f", 1.0)  # fmt: skip
    step = Step("find", {}, {}, statements=(other,))
    assert matchview.relate_search(step) == {"ran": True, "for": ["other"]}


def test_the_path_stage_is_the_statement_that_walks_a_path():
    walk = Statement("MATCH p = (a:Answer {id: $id})-[:RECOMPILED_FROM]->+(b) RETURN p", 3.0)
    step = Step(
        "why", {"answer_id": "a1"}, {}, statements=(Statement("MATCH (n) RETURN n", 1), walk)
    )
    stage = matchview.path_stage(step)
    assert stage["key"] == "path" and stage["statement"] == walk.text
    assert "variable-length path" in stage["features"]
    assert matchview.path_stage(Step("why", {}, {})) is None


# --------------------------------------------------------------------------- the session


def test_a_step_keeps_what_its_match_did_and_not_the_sessions_own_reads(tmp_path, commits_path):
    from shuttle.session.loop import run_exchange

    box = Toolbox(commits_path, tmp_path / "m.rl", lambda ledger: FakeProvider(decide))
    try:
        first = run_exchange(Agent(*teach_files()), box, "agent-a", FILES)
        miss = first.steps[0]
        assert any(isinstance(r, matchlog.Event) and r.kind == matchlog.SHORTLIST
                   for r in miss.observed)  # fmt: skip
        again = run_exchange(Agent([use("ask", question=PARAPHRASE)], [say("ok")]), box, "b",
                             PARAPHRASE)  # fmt: skip
        served = again.steps[0]
        kinds = [r.kind for r in served.observed if isinstance(r, matchlog.Event)]
        assert matchlog.DECISION in kinds and matchlog.CHECK in kinds
        # the session's own read of what was spent, after the call, is no statement of the step
        assert served.statements and served.statements[-1].text != _DECISIONS
    finally:
        box.close()


def test_the_page_gets_how_each_ask_was_matched_and_why_carries_it(commits_path, tmp_path):
    from tests.test_session import wait, web_session

    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE)],
        [say("Two files.")],
    )
    session = web_session(commits_path, tmp_path, agent)
    try:
        session.do("ask", "agent-a", FILES)
        first = wait(session)
        miss = next(e for e in first["events"] if e["t"] == "step" and e["tool"] == "ask")
        assert miss["status"] == "not_in_memory" and miss["match"][0]["key"] == "search"
        assert miss["match"][0]["how"] == "all" and miss["match"][0]["seen"] == 0
        assert isinstance(miss["relate_search"], bool) and miss["relate_search"]
        assert "match shortlist" not in miss["relate_search_for"]  # no stored query to search
        others = [e for e in first["events"] if e["t"] == "step" and e["tool"] != "ask"]
        assert all("match" not in e for e in others)

        session.do("ask", "agent-b", PARAPHRASE)
        second = wait(session)
        served = next(
            e
            for e in session.state(after=first["next"])["events"]
            if e["t"] == "step" and e["tool"] == "ask"
        )
        keys = [s["key"] for s in served["match"]]
        assert served["status"] == "answered" and keys[:2] == ["search", "judge"]
        assert "run" in keys and "check" in keys
        # one stored query: no search ran, the judge was shown it alone
        assert served["match"][0]["how"] == "all" and served["match"][0]["seen"] == 1
        assert served["relate_search"] is False and served["relate_search_for"] == []
        judge = served["match"][1]
        assert judge["p"] == 0.95 and judge["model"]

        session.do("why")
        wait(session)
        why = session.state(after=second["next"])["events"][-1]
        assert why["t"] == "why" and why["answer_id"] == served["answer_id"]
        assert why["match"][: len(keys)] == served["match"]
        assert why["match"][-1]["key"] == "path" and why["match"][-1]["statement"]
    finally:
        session.close()
