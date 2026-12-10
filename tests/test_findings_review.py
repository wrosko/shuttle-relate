"""Regression tests for the review of the findings tools: a finding is only run on its own
graph, `replace` swaps whole values only and says when it matched nothing, `find` filters
before each arm is cut and has a vector floor, freshness honours its row cap, and a step
recorded as an error stays skipped unless overridden. FakeProvider only; tmp_path stores; no
model call and no network."""

import json

import pytest

from shuttle import findings
from shuttle.cli import main
from shuttle.errors import ShuttleError
from shuttle.findings import swap
from shuttle.mcp_server import build_server
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider
from shuttle.providers.embedding import DIMS
from tests.test_findings import (
    BROKEN,
    QUESTION,
    TOUCHED,
    call,
    change_data,
    count,
    decide,
    investigated,
    ran,
)

INLINE = (
    "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
ADA_FILES = (("src/app.py",), ("src/db.py",))


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    if not graph.conn.closed:
        graph.conn.close()


@pytest.fixture
def provider():
    return FakeProvider(decide)


def noted(commits, ledger, provider, query, params=None, **more):
    answer = ran(commits, ledger, query, params)
    return findings.note("ada's files", "ada files", commits, ledger, provider,
                         answer_ids=[answer], caller="ada-agent", **more).finding  # fmt: skip


# --------------------------------------------------------------------------- 1: graph guard


def test_rerun_and_freshness_refuse_a_finding_of_another_graph(
    commits, support_path, ledger, provider
):
    finding = noted(commits, ledger, provider, "MATCH (n) RETURN count(n) AS n")
    plans, answers = count(ledger, "Plan"), count(ledger, "Answer")
    other = open_graph(support_path, notes=False)
    try:
        for dry in (True, False):
            with pytest.raises(ShuttleError, match="recorded on graph 'commits', not on 'support'"):
                findings.rerun(finding.id, other, ledger, caller="bo", dry_run=dry)
        with pytest.raises(ShuttleError, match="recorded on graph 'commits', not on 'support'"):
            findings.freshness(finding.id, other, ledger)
        # a flow's plan id is refused the same way
        with pytest.raises(ShuttleError, match="not on 'support'"):
            findings.rerun(finding.flow.plan_id, other, ledger, dry_run=True)
        # over MCP, on a server whose graph is the other one
        server = build_server(other, ledger, provider, AskSettings(writer=WriterSettings()),
                              teach=findings_teach())  # fmt: skip
        refused = call(server, "rerun", id=finding.id, caller="bo")
        assert "'commits'" in refused["error"] and "'support'" in refused["error"]
    finally:
        other.conn.close()
    assert (count(ledger, "Plan"), count(ledger, "Answer")) == (plans, answers)
    # on its own graph it still runs and checks
    assert findings.freshness(finding.id, commits, ledger).status == "supported"
    assert findings.rerun(finding.id, commits, ledger, dry_run=True).steps[0].matches_recorded


def findings_teach():
    from shuttle import teach

    return teach.TeachSettings()


def test_findings_show_with_the_store_of_another_graph_is_an_error(
    commits_path, support_path, tmp_path, capsys
):
    from shuttle.graph.ledger import Ledger

    memory = tmp_path / "memory.rl"
    led = Ledger.open(memory)
    graph = open_graph(commits_path, notes=False)
    try:
        finding = noted(graph, led, FakeProvider(decide), "MATCH (n) RETURN count(n) AS n")
    finally:
        graph.conn.close()
        led.close()
    capsys.readouterr()
    shown = ["findings", "show", finding.id[:10], "--ledger", str(memory), "--json"]
    assert main([*shown, "--store", str(support_path)]) == 2
    err = capsys.readouterr().err
    assert "'commits'" in err and "'support'" in err
    assert main([*shown, "--store", str(commits_path)]) == 0
    assert json.loads(capsys.readouterr().out)["freshness"]["status"] == "supported"


# --------------------------------------------------------------------------- 2: whole values


def test_replace_swaps_whole_literals_only():
    query = (
        "MATCH (c:Commit)-[:TOUCHED*1..2]->(f:File {path: 'src/app.py'}) // 1 'ada'\n"
        "WHERE c.files_changed >= 1 AND c.sha IN ['c1', \"c2\"] AND f.path <> 'ada.py' "
        "RETURN c.sha AS sha, f.path AS path, [1, 2][0..1] AS xs ORDER BY sha SKIP 1 LIMIT 1"
    )
    text, used = swap.swap_text(query, {"1": "2"})
    assert used == ("1",)
    assert "c.files_changed >= 2" in text and "SKIP 1 LIMIT 1" in text
    assert "*1..2" in text and "[0..1]" in text and "// 1 'ada'" in text
    assert "[2, 2]" in text  # a number in a list is a value
    # identifiers, labels, property names and parts of longer values are never touched
    text, used = swap.swap_text(query, {"a": "b", "app": "x", "c": "d", "Commit": "Author"})
    assert (text, used) == (query, ())
    # a double-quoted value, and one pass: {"c1": "c2", "c2": "c3"} does not chain
    text, used = swap.swap_text(query, {"c1": "c2", "c2": "c3"})
    assert "['c2', \"c3\"]" in text and set(used) == {"c1", "c2"}
    # a quote in the new value is escaped, so it cannot end the literal
    text, _ = swap.swap_text("RETURN 'ada' AS x", {"ada": "o'neil"})
    assert text == "RETURN 'o\\'neil' AS x"
    text, _ = swap.swap_text('RETURN "ada" AS x', {"ada": 'say "hi" \\ now'})
    assert text == 'RETURN "say \\"hi\\" \\\\ now" AS x'
    # an escaped literal is compared by its value
    assert swap.swap_text("RETURN 'o\\'neil' AS x", {"o'neil": "bo"})[0] == "RETURN 'bo' AS x"
    # a number for a number; a negative one is bracketed
    assert swap.swap_text("RETURN 1 + 1 AS x", {"1": "-3"})[0] == "RETURN (-3) + (-3) AS x"
    with pytest.raises(ShuttleError, match="give a number"):
        swap.swap_text("RETURN 1 AS x", {"1": "one"})
    # a quantifier is syntax
    assert swap.swap_text("MATCH (a)-[:R]->{1,3}(b) RETURN 1", {"1": "5"})[0].endswith(
        "{1,3}(b) RETURN 5"
    )
    values, used = swap.swap_values({"who": "ada", "n": 1, "xs": ["ada", "bo"], "b": True},
                                    {"ada": "bo", "1": "4"})  # fmt: skip
    # a number passed as a parameter is named with `params` (it may be a LIMIT)
    assert values == {"who": "bo", "n": 1, "xs": ["bo", "bo"], "b": True}
    assert used == ("ada",)


def test_rerun_replace_leaves_limits_names_and_quoting_intact(commits, ledger, provider):
    query = "MATCH (c:Commit) WHERE c.files_changed >= 1 RETURN c.sha AS sha ORDER BY sha LIMIT 1"
    finding = noted(commits, ledger, provider, query)
    done = findings.rerun(finding.id, commits, ledger, replace={"1": "2"}, dry_run=True)
    assert done.steps[0].query == query.replace(">= 1", ">= 2")
    assert done.changed == "step 1: text 1 -> 2"
    inline = noted(commits, ledger, provider, INLINE)
    quoted = findings.rerun(inline.id, commits, ledger, replace={"ada": "o'neil"}, dry_run=True)
    assert quoted.steps[0].outcome == "empty" and "'o\\'neil'" in quoted.steps[0].query
    # text that would close the literal and add a condition stays one value
    sneaky = "nobody' OR true OR a.handle = '"
    tried = findings.rerun(inline.id, commits, ledger, replace={"ada": sneaky}, dry_run=True)
    assert tried.steps[0].outcome == "empty" and tried.steps[0].rows == ()
    # the swap is the value only: the aliases and labels of the query are as written
    same = findings.rerun(inline.id, commits, ledger, replace={"ada": "bo"}, dry_run=True)
    assert same.steps[0].rows == (("README.md",),)
    assert same.steps[0].query == INLINE.replace("'ada'", "'bo'")


# --------------------------------------------------------------------------- 3: unmatched


def test_a_replace_or_params_that_matches_nothing_is_an_error(commits, ledger, provider):
    finding = noted(commits, ledger, provider, TOUCHED, {"who": "ada"})
    inline = noted(commits, ledger, provider, INLINE)
    answers = count(ledger, "Answer")
    with pytest.raises(ShuttleError, match="'Ada' matches no value"):
        findings.rerun(finding.id, commits, ledger, replace={"Ada": "bo"})
    with pytest.raises(ShuttleError, match="part of a name, keyword"):
        findings.rerun(inline.id, commits, ledger, replace={"Author": "x"})
    with pytest.raises(ShuttleError, match="values that contain it: 'ada'"):
        findings.rerun(inline.id, commits, ledger, replace={"ad": "bo"})
    with pytest.raises(ShuttleError, match="no step of the flow has a value named 'author'"):
        findings.rerun(finding.id, commits, ledger, params={"author": "bo"})
    # one pair that matches and one that does not: still an error, and nothing ran
    with pytest.raises(ShuttleError, match="'zed' matches no value"):
        findings.rerun(inline.id, commits, ledger, replace={"ada": "bo", "zed": "x"})
    assert count(ledger, "Answer") == answers


def test_the_command_line_reports_a_replace_that_matches_nothing(
    commits_path, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")
    monkeypatch.setenv("SHUTTLE_GENERATE_BACKEND", "fake")
    env = ["--store", str(commits_path), "--ledger", str(tmp_path / "m.rl")]
    assert main(["run", INLINE, "--question", QUESTION, "--caller", "a", "--json", *env]) == 0
    answer = json.loads(capsys.readouterr().out)["answer_id"]
    assert main(["note", "ada's files", "--title", "t", "--answer", answer, "--json", *env]) == 0
    finding = json.loads(capsys.readouterr().out)["finding_id"]
    assert main(["rerun", finding, "--replace", "Ada=bo", "--dry-run", *env]) == 2
    captured = capsys.readouterr()
    assert "matches no value" in captured.err and "match the record" not in captured.out
    assert main(["rerun", finding, "--replace", "ada=bo", "--dry-run", *env]) == 0
    assert "text ada -> bo" in capsys.readouterr().out


# --------------------------------------------------------------------------- 4: filters


def test_filters_hold_inside_each_arm_before_it_is_cut(commits, ledger, provider):
    a = ran(commits, ledger, TOUCHED, {"who": "ada"}, caller="ada-agent")
    b = ran(commits, ledger, "MATCH (c:Commit) RETURN count(c) AS n", caller="bo-agent",
            question="how many commits?")  # fmt: skip
    findings.note("ada files are app and db, ada ada files", "ada files", commits, ledger,
                  provider, answer_ids=[a], caller="ada-agent")  # fmt: skip
    wanted = findings.note(
        "there are two commits; ada wrote one",
        "commit count",
        commits,
        ledger,
        provider,
        answer_ids=[b],
        caller="bo-agent",
    ).finding
    only_bo = findings.Filters(agent="bo-agent")
    for chosen in (provider, None):  # with and without the vector arm
        hits = findings.find("ada files", commits, ledger, chosen, filters=only_bo,
                             settings=findings.FindingSettings(k=1, check=False))  # fmt: skip
        assert [h.finding.id for h in hits] == [wanted.id]
        assert "text" in hits[0].matched


# --------------------------------------------------------------------------- 5: vector floor


class TopicProvider(FakeProvider):
    """An embedding "model" for tests: one axis per topic word, so cosines are known."""

    TOPICS = ("ada", "revenue", "files")

    @property
    def embedding_model(self):
        return f"topics@{DIMS}"

    def embed(self, texts):
        out = []
        for text in texts:
            vector = [0.0] * DIMS
            for n, topic in enumerate(self.TOPICS):
                if topic in text.lower():
                    vector[n] = 1.0
            vector[DIMS - 1] = 0.0 if any(vector) else 1.0
            norm = sum(x * x for x in vector) ** 0.5
            out.append(tuple(x / norm for x in vector))
        return tuple(out)

    def embed_query(self, texts):
        return self.embed(texts)


def test_an_unrelated_question_is_a_miss_with_the_hash_embedder(commits, ledger, provider):
    finding = noted(commits, ledger, provider, TOUCHED, {"who": "ada"})
    for question in ("quarterly revenue by region", "zzz qqq", "???"):
        assert findings.find(question, commits, ledger, provider, check=False) == ()
        assert findings.found_dict(())["status"] == "none"
    hits = findings.find("which files did ada touch", commits, ledger, provider, check=False)
    assert hits[0].finding.id == finding.id and "vector" in hits[0].matched


def test_with_a_model_the_vector_arm_has_a_cosine_floor(commits, ledger):
    model = TopicProvider(decide)
    finding = noted(commits, ledger, model, TOUCHED, {"who": "ada"})
    # cosine 0: under the floor, and no text arm reaches it
    assert findings.find("quarterly revenue by region", commits, ledger, model,
                         check=False) == ()  # fmt: skip
    # a wording with no word in common but the same "topic" is a vector match
    hits = findings.find("Adalbert?", commits, ledger, model, check=False)
    assert [h.finding.id for h in hits] == [finding.id] and "vector" in hits[0].matched
    # the floor is a setting: at cosine -1 every finding passes
    loose = findings.FindingSettings(check=False, vector_min_cos=-1.0)
    hits = findings.find("quarterly revenue by region", commits, ledger, model, settings=loose)
    assert [h.matched for h in hits] == [("vector",)]


# --------------------------------------------------------------------------- 6: row cap


def test_freshness_reads_under_its_own_row_cap_never_below_the_recorded_rows(
    commits, commits_path, ledger, provider
):
    finding = noted(commits, ledger, provider, "MATCH (f:File) RETURN f.path AS p")
    small = findings.FindingSettings(check_row_cap=2)
    fresh = findings.freshness(finding.id, commits, ledger, small)
    assert fresh.status == "supported"  # 3 rows then: the check reads at least 3
    grown = change_data(commits, commits_path, "CREATE (:File {path: 'x.py'}), (:File {path: 'y'})")
    fresh = findings.freshness(finding.id, grown, ledger, small)
    assert fresh.status == "rows_changed"
    assert fresh.checks[0].detail == "3 rows then, more than 3 now"
    one = noted(grown, ledger, provider, "MATCH (f:File {path: 'x.py'}) RETURN f.path AS p")
    assert findings.freshness(one.id, grown, ledger, small).status == "supported"
    more = change_data(grown, commits_path, "CREATE (:File {path: 'x.py'}), (:File {path: 'x.py'})")
    try:
        fresh = findings.freshness(one.id, more, ledger, small)
        assert fresh.checks[0].detail == "1 rows then, more than 2 now"  # the setting is read
    finally:
        more.conn.close()


# --------------------------------------------------------------------------- 7: skipped steps


def test_replace_and_params_leave_steps_recorded_as_errors_skipped(commits, ledger, provider):
    # a recorded attempt that did not parse, with a value of its own
    ran(commits, ledger, "MATCH (f:File {path: 'ada', ext: 'zed' RETURN f", {"lim": 1})
    answer = ran(commits, ledger, INLINE)
    finding = findings.note("x", "t", commits, ledger, provider, answer_ids=[answer],
                            caller="ada-agent").finding  # fmt: skip
    assert [(s.role, s.outcome) for s in finding.flow.steps] == [
        ("dead_end", "error"), ("support", "rows"),
    ]  # fmt: skip
    for dry in (True, False):
        done = findings.rerun(finding.id, commits, ledger, replace={"ada": "bo"}, dry_run=dry)
        assert [s.outcome for s in done.steps] == ["skipped", "rows"]
        assert not done.steps[0].overridden and done.changed == "step 2: text ada -> bo"
    # a value that only the skipped step has is an error, not a silent no-op
    with pytest.raises(ShuttleError, match="only steps recorded as errors or refusals have it"):
        findings.rerun(finding.id, commits, ledger, replace={"zed": "x"}, dry_run=True)
    with pytest.raises(ShuttleError, match="only steps recorded as errors .* named 'lim'"):
        findings.rerun(finding.id, commits, ledger, params={"lim": 2}, dry_run=True)
    # overriding the step runs it
    fixed = findings.rerun(
        finding.id,
        commits,
        ledger,
        dry_run=True,
        overrides={"1": {"query": "MATCH (f:File) RETURN count(f) AS n"}},
    )
    assert fixed.steps[0].outcome == "rows"


def test_a_dry_rerun_labels_a_failed_step_as_the_real_run_does(commits, ledger, provider):
    finding = noted(commits, ledger, provider, TOUCHED, {"who": "ada"})
    for query, reason in ((BROKEN, "invalid_query"), ("MATCH (f:File) DELETE f", "not_read_only")):
        labels = []
        for dry in (True, False):
            done = findings.rerun(finding.id, commits, ledger, dry_run=dry,
                                  overrides={"1": {"query": query}})  # fmt: skip
            labels.append((done.steps[0].outcome, done.steps[0].detail.split(":")[0]))
        assert labels == [("error", reason), ("error", reason)]


# --------------------------------------------------------------------------- 8: mixed models


def test_findings_of_another_embedding_model_do_not_switch_the_vector_arm_off(
    commits, ledger, provider
):
    finding = noted(commits, ledger, provider, TOUCHED, {"who": "ada"})
    other = ran(commits, ledger, "MATCH (c:Commit) RETURN count(c) AS n", question="commits?")
    two = findings.note("two commits by ada and bo", "commit count", commits, ledger, provider,
                        answer_ids=[other]).finding  # fmt: skip
    ledger.conn.execute("MATCH (f:Finding {id: $id}) SET f.embedding_model = 'other@256'",
                        {"id": two.id})  # fmt: skip
    hits = findings.find("which files did ada touch", commits, ledger, provider, check=False)
    by_id = {h.finding.id: h.matched for h in hits}
    assert "vector" in by_id[finding.id]
    assert "vector" not in by_id.get(two.id, ())  # its vector is of another model


# --------------------------------------------------------------------------- MCP error paths


def test_mcp_rerun_and_find_errors_are_tool_errors(commits, ledger, provider):
    finding, _, _ = investigated(commits, ledger, provider)
    server = build_server(commits, ledger, provider, AskSettings(writer=WriterSettings()),
                          teach=findings_teach())  # fmt: skip
    assert "no finding with id" in call(server, "rerun", id="zzzzzzzz")["error"]
    assert "may give" in call(server, "rerun", id=finding.id,
                              overrides={"1": {"cypher": "x"}})["error"]  # fmt: skip
    assert "nothing from 9 on" in call(server, "rerun", id=finding.id, from_step=9)["error"]
    assert "matches no value" in call(server, "rerun", id=finding.id,
                                      replace={"Ada": "bo"})["error"]  # fmt: skip
    assert "kind must be one of" in call(server, "find", question="x", kind="hunch")["error"]
