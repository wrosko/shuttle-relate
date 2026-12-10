"""Teach mode: a miss is handed back with a brief, the caller's query is run and recorded, and
`remember` keeps it behind one independent result check. FakeProvider only; tmp_path stores."""

import asyncio
import dataclasses
import json

import pytest
from mcp import Client

from shuttle import teach
from shuttle.cli import main
from shuttle.config import load_settings
from shuttle.contracts import (
    EVIDENCE_AGREEMENT,
    EVIDENCE_CALLER,
    EVIDENCE_TAUGHT,
    EVIDENCE_VERIFIED,
    HIGH,
    LOW,
    MEDIUM,
    PATH_AGENT,
    PATH_REGISTRY,
    Answer,
    Evidence,
    NodeType,
    PropertyInfo,
    Refusal,
    RefusalReason,
    RelationshipType,
    SchemaSummary,
)
from shuttle.errors import ConfigError, ShuttleError
from shuttle.graph import TemplateStore, retrieval
from shuttle.graph import teach as memory
from shuttle.mcp_server import build_server
from shuttle.misspath import WriterSettings
from shuttle.pipeline import (
    MISS_TEACH,
    AskSettings,
    open_graph,
    replay,
    settings_from_json,
    settings_json,
)
from shuttle.pipeline import ask as pipeline_ask
from shuttle.providers import FakeProvider
from shuttle.teach.brief import (
    listed_values,
    names_in,
    pattern,
    rank_labels,
    slice_schema,
)
from shuttle.trust import assess

FILES = "Which files did ada touch?"
FILES_QUERY = (
    "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
PARAPHRASE = "What did ada change?"


def decisions(**scripted):
    """Scripted decisions by question id ("-" as "_"); the answerability check says yes and
    the result check passes unless scripted otherwise."""

    def decide(state, question):
        default = {"answerable": 0.9, "verify": 0.9}.get(question.id)
        value = scripted.get(question.id.replace("-", "_"), default)
        return value(state) if callable(value) else value

    return decide


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    graph.conn.close()


def taught(commits, ledger, provider, question=FILES, query=FILES_QUERY, caller="ada-agent"):
    ran = teach.run(query, {}, question, commits, ledger, caller=caller)
    assert isinstance(ran, Answer)
    return ran, teach.remember(ran.answer_id, commits, ledger, provider)


# --------------------------------------------------------------------------- pure parts

SCHEMA = SchemaSummary(
    "shop",
    nodes=(
        NodeType(
            "Ticket", properties=(PropertyInfo("status", "STRING", ("open", "closed"), True),)
        ),
        NodeType("Feature", properties=(PropertyInfo("name", "STRING"),)),
        NodeType("Product", properties=(PropertyInfo("name", "STRING", ("Atlas", "Pulse"), True),)),
        NodeType("Doc"),
    ),
    relationships=(
        RelationshipType("ABOUT_FEATURE", endpoints=(("Ticket", "Feature"),)),
        RelationshipType("HAS_FEATURE", endpoints=(("Product", "Feature"),)),
        RelationshipType("DESCRIBES", endpoints=(("Doc", "Product"),)),
    ),
)


def test_labels_are_ranked_from_hits_on_labels_properties_and_relationships():
    hits = (("label", "Ticket", 4.0), ("property", "Product.name", 2.0),
            ("relationship", "DESCRIBES", 0.4))  # fmt: skip
    assert rank_labels(SCHEMA, hits) == ("Ticket", "Product", "Doc")
    # a label well under the best one is left out; a nearby stored query's labels count
    assert rank_labels(SCHEMA, hits, floor=0.3) == ("Ticket", "Product")
    assert rank_labels(SCHEMA, hits, used=("Feature",), floor=0.3) == (
        "Ticket", "Feature", "Product",
    )  # fmt: skip
    assert rank_labels(SCHEMA, ()) == ()


def test_a_join_route_is_written_in_the_direction_of_the_data():
    hops = [("Ticket", "ABOUT_FEATURE", "Feature"), ("Product", "HAS_FEATURE", "Feature")]
    assert pattern(["Ticket", "Feature", "Product"], hops) == (
        "(:Ticket)-[:ABOUT_FEATURE]->(:Feature)<-[:HAS_FEATURE]-(:Product)"
    )


def test_the_slice_keeps_what_is_inside_and_the_rest_names_what_leaves_it():
    part, rest = slice_schema(SCHEMA, ["Ticket", "Feature"])
    assert part.labels == ("Ticket", "Feature")
    assert part.relationship_types == ("ABOUT_FEATURE",)
    assert rest.labels == ("Product", "Doc")
    assert rest.relationship_types == ("HAS_FEATURE", "DESCRIBES")
    assert "HAS_FEATURE" in rest.compact() and "status" in part.describe()


def test_names_and_coded_values_are_read_from_the_question():
    question = "Which open tickets are about Atlas features, like INV-7?"
    assert names_in(question) == ("Atlas", "INV-7")
    names, words = listed_values(question, SCHEMA, SCHEMA.labels)
    assert names == (("Product.name", "Atlas"),)
    assert words == (("Ticket.status", "open"),)


def test_verified_evidence_makes_medium_and_taught_alone_makes_nothing():
    def evidence(kind, at):
        return Evidence(kind, "x", "", at)

    assert assess([evidence(EVIDENCE_TAUGHT, "1")]).level == LOW
    verified = [evidence(EVIDENCE_TAUGHT, "1"), evidence(EVIDENCE_VERIFIED, "2")]
    assert assess(verified).level == MEDIUM
    assert assess([*verified, evidence(EVIDENCE_AGREEMENT, "3")]).level == MEDIUM
    assert assess([*verified, evidence(EVIDENCE_CALLER, "3")]).level == HIGH


def test_miss_mode_is_a_stored_setting_and_is_checked(commits, ledger):
    settings = AskSettings(miss=MISS_TEACH)
    assert settings_from_json(settings_json(settings)).miss == MISS_TEACH
    assert settings_from_json('{"order": ["registry"]}').miss == "writers"
    with pytest.raises(ConfigError, match="miss mode"):
        pipeline_ask(FILES, commits, ledger, FakeProvider(), AskSettings(miss="guess"))


# --------------------------------------------------------------------------- the schema map


def test_the_schema_map_is_written_once_and_gives_the_join_route(commits, ledger):
    assert memory.map_schema(ledger.conn, commits.schema) is True
    assert memory.map_schema(ledger.conn, commits.schema) is False  # same schema: nothing to do
    routes = memory.join_paths(ledger.conn, commits.name, [("Author", "File"), ("File", "File")])
    by_pair = {(r["start"], r["end"]): r for r in routes}
    route = by_pair[("Author", "File")]
    assert route["labels"] == ["Author", "Commit", "File"]
    assert pattern(route["labels"], route["hops"]) == (
        "(:Author)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)"
    )
    assert by_pair[("File", "File")]["hops"] == [("File", "CO_CHANGED", "File")]
    assert memory.join_paths(ledger.conn, commits.name, []) == ()


def test_schema_elements_are_found_by_name_and_by_stored_value(commits, ledger):
    memory.map_schema(ledger.conn, commits.schema)
    retrieval.ensure_indexes(ledger.conn)
    found = memory.search_elements(ledger.conn, commits.name, "commits by author")
    assert {name for _kind, name, _score in found} >= {"Commit", "Author"}
    by_value = memory.search_elements(ledger.conn, commits.name, "anything in md format")
    assert "File.extension" in {name for _kind, name, _score in by_value}  # "md" is a value


# --------------------------------------------------------------------------- ask: the miss


def test_a_miss_calls_no_writer_and_returns_a_brief(commits, ledger):
    provider = FakeProvider(decisions())
    settings = AskSettings(writer=WriterSettings())  # writers are configured, and not used
    outcome = teach.ask(FILES, commits, ledger, provider, settings)
    assert isinstance(outcome, teach.Miss)
    assert provider.generate_calls == []
    assert [q.id for _state, qs in provider.decide_calls for q in qs] == ["answerable"]
    brief = outcome.brief
    assert brief.whole_schema  # three labels and the question is about all of them
    assert brief.labels[0] == "Author"  # "ada" is stored as an author's handle
    assert ("Author.handle", "ada") in brief.values
    routes = {frozenset((p.start, p.end)): p.pattern for p in brief.join_paths}
    assert routes[frozenset(("Author", "File"))] in (
        "(:Author)-[:AUTHORED]->(:Commit)-[:TOUCHED]->(:File)",
        "(:File)<-[:TOUCHED]-(:Commit)<-[:AUTHORED]-(:Author)",
    )
    assert "File" in brief.labels and "path STRING" in brief.schema
    data = teach.ask_dict(outcome)
    assert data["status"] == "not_in_memory" and data["answer_id"] == outcome.answer_id
    assert "examples" not in data  # memory is empty
    # the miss is on record as a refusal that names why, and nothing claims to answer it
    record = ledger.get_answer(outcome.answer_id)
    assert record.refusal_reason == "not_approved" and "not in memory" in record.detail
    assert TemplateStore(ledger.conn).list(commits.name) == ()


def test_a_question_the_graph_cannot_answer_is_refused_not_handed_back(commits, ledger):
    provider = FakeProvider(decisions(answerable=0.05))
    outcome = teach.ask("What is the weather in Oslo?", commits, ledger, provider)
    assert isinstance(outcome, Refusal) and outcome.reason is RefusalReason.OUT_OF_SCOPE
    assert teach.ask_dict(outcome)["status"] == "refused"


def test_a_question_nothing_in_the_schema_matches_gets_the_whole_schema(commits, ledger):
    outcome = teach.ask("zzz qqq?", commits, ledger, FakeProvider(decisions()))
    assert isinstance(outcome, teach.Miss) and outcome.brief.whole_schema
    assert outcome.brief.schema == commits.schema.describe()


def test_field_meanings_stored_in_memory_are_part_of_the_brief(commits, ledger):
    from shuttle.graph.meanings import MeaningStore

    MeaningStore(ledger.conn).correct(
        commits.name, "property", "Author.handle", "the login the author commits under", by="ops"
    )
    outcome = teach.ask(FILES, commits, ledger, FakeProvider(decisions()))
    assert isinstance(outcome, teach.Miss)
    assert "the login the author commits under" in outcome.brief.schema


def test_without_a_decision_model_the_caller_still_gets_a_brief(commits, ledger):
    taught(commits, ledger, FakeProvider(decisions()))  # one template, so a match is asked
    outcome = teach.ask(PARAPHRASE, commits, ledger, FakeProvider())  # nothing scripted
    assert isinstance(outcome, teach.Miss) and outcome.brief.schema
    # and a query can be taught, but with no result check it is not served
    other = "MATCH (c:Commit) RETURN count(c) AS commits"
    ran = teach.run(other, {}, "How many commits?", commits, ledger)
    kept = teach.remember(ran.answer_id, commits, ledger, FakeProvider())
    assert kept.stored and not kept.served and kept.trust == LOW


# --------------------------------------------------------------------------- run


def test_run_refuses_writes_and_reports_errors_without_recording(commits, ledger):
    write = teach.run("CREATE (:Author {handle: 'eve'})", {}, FILES, commits, ledger)
    assert isinstance(write, teach.RunError) and write.reason == "not_read_only"
    broken = teach.run("MATCH (a:Author RETURN a", {}, FILES, commits, ledger)
    assert isinstance(broken, teach.RunError) and broken.reason == "invalid_query"
    assert teach.run_dict(broken)["status"] == "error"
    assert isinstance(teach.run("", {}, FILES, commits, ledger), teach.RunError)
    assert isinstance(teach.run("RETURN 1", "x", FILES, commits, ledger), teach.RunError)
    assert list(ledger.iter_answers()) == []
    # the graph is unchanged
    count = teach.run("MATCH (a:Author) RETURN count(a) AS n", None, "", commits, ledger)
    assert count.rows.rows == ((2,),)


def test_run_records_only_when_it_is_given_the_question(commits, ledger):
    memory.map_schema(ledger.conn, commits.schema)
    explore = teach.run("MATCH (f:File) RETURN f.path AS path", {}, "", commits, ledger)
    assert explore.answer_id == "" and list(ledger.iter_answers()) == []
    assert "not recorded" in teach.run_dict(explore)["note_recorded"]

    ran = teach.run(
        "MATCH (a:Author {handle: $who})-[:AUTHORED]->(c:Commit) RETURN c.sha AS sha",
        {"who": "ada"}, "Which commits are by ada?", commits, ledger, caller="ada-agent",
    )  # fmt: skip
    assert ran.rows.rows == (("c1",),) and ran.path == PATH_AGENT and ran.trust == LOW
    record = ledger.get_answer(ran.answer_id)
    assert record.path == PATH_AGENT and record.rows_digest and record.row_count == 1
    query = ledger.get_query(record.query_id)
    assert query.params == {"who": "ada"} and str(query.source) == "agent"
    assert memory.answer_agent(ledger.conn, ran.answer_id) == "ada-agent"
    assert set(memory.touched(ledger.conn, record.query_id)) == {
        "Author", "Commit", "AUTHORED", "Author.handle", "Commit.sha",
    }  # fmt: skip


def test_run_cuts_long_results_for_the_caller_and_says_so(commits, ledger):
    many = teach.run("UNWIND range(1, 7) AS n RETURN n", {}, "", commits, ledger)
    shown = teach.run_dict(many, row_limit=3)
    assert shown["rows"] == [[1], [2], [3]] and shown["row_count"] == 7
    assert shown["note"] == "showing the first 3 of 7 rows"
    capped = teach.run(
        "UNWIND range(1, 7) AS n RETURN n", {}, "", commits, ledger, AskSettings(row_cap=5)
    )
    assert capped.rows.truncated and "the store holds more" in teach.run_dict(capped)["note"]


# --------------------------------------------------------------------------- remember


def test_a_taught_query_is_served_after_the_result_check_passes(commits, ledger):
    provider = FakeProvider(decisions())
    ran, kept = taught(commits, ledger, provider)
    assert kept.stored and kept.served and kept.trust == MEDIUM
    assert kept.verified == pytest.approx(0.9)
    assert kept.reasons == ("verified by result-check of a query taught by agent:ada-agent",)
    template = TemplateStore(ledger.conn).get(kept.template_id)
    assert template.proposed_by == "agent:ada-agent" and template.source_answer_id == ran.answer_id
    assert "$p1" in template.template.text and "'ada'" not in template.template.text
    assert [e.kind for e in template.evidence] == [EVIDENCE_TAUGHT, EVIDENCE_VERIFIED]
    assert memory.phrasings(ledger.conn, template.id) == (FILES,)

    # the same question again: from memory, no model call
    before = len(provider.decide_calls)
    again = teach.ask(FILES, commits, ledger, provider)
    assert isinstance(again, Answer) and again.path == PATH_REGISTRY and again.reused
    assert again.rows.rows == ran.rows.rows and len(provider.decide_calls) == before
    assert again.reading == f'The stored query for "{FILES}"'
    assert provider.generate_calls == []


def test_another_wording_is_matched_and_becomes_a_phrasing_of_the_stored_query(commits, ledger):
    _ran, kept = taught(commits, ledger, FakeProvider(decisions()))
    provider = FakeProvider(
        decisions(template=(kept.template_id, 0.95), param_p1="ada", verify=0.9)
    )
    outcome = teach.ask(PARAPHRASE, commits, ledger, provider)
    assert isinstance(outcome, Answer) and outcome.template_id == kept.template_id
    assert outcome.rows.rows == (("src/app.py",), ("src/db.py",))
    assert memory.phrasings(ledger.conn, kept.template_id) == (FILES, PARAPHRASE)
    # the check on this reuse is evidence too
    kinds = [e.kind for e in TemplateStore(ledger.conn).get(kept.template_id).evidence]
    assert kinds == [EVIDENCE_TAUGHT, EVIDENCE_VERIFIED, "checked"]


def test_a_doubtful_match_is_tried_and_its_result_checked(commits, ledger):
    _ran, kept = taught(commits, ledger, FakeProvider(decisions()))

    def provider(verify):
        return FakeProvider(
            decisions(template=(kept.template_id, 0.7), param_p1="ada", verify=verify)
        )

    # the registry alone does not trust a 0.7 match; teach mode tries it and checks the rows
    plain = pipeline_ask(
        PARAPHRASE, commits, ledger, provider(0.9), AskSettings(order=("registry",))
    )
    assert isinstance(plain, Refusal) and "too uncertain" in plain.detail
    served = teach.ask(PARAPHRASE, commits, ledger, provider(0.9))
    assert isinstance(served, Answer) and served.template_id == kept.template_id
    rejected = teach.ask("What has ada altered?", commits, ledger, provider(0.2))
    assert isinstance(rejected, teach.Miss) and "cross-check" in rejected.detail
    below = FakeProvider(decisions(template=(kept.template_id, 0.5), param_p1="ada"))
    assert isinstance(teach.ask("Ada's edits?", commits, ledger, below), teach.Miss)


def test_a_query_that_fails_the_result_check_is_kept_and_not_served(commits, ledger):
    wrong = "MATCH (f:File) RETURN f.path AS path ORDER BY path"  # every file, not ada's
    provider = FakeProvider(decisions(verify=0.2))
    _ran, kept = taught(commits, ledger, provider, query=wrong)
    assert kept.stored and not kept.served and kept.trust == LOW
    assert kept.verified == pytest.approx(0.2) and "did not confirm" in kept.detail
    assert teach.remembered_dict(kept)["served"] is False

    # it does not answer the question again; it is offered as an unverified example
    outcome = teach.ask(FILES, commits, ledger, provider)
    assert isinstance(outcome, teach.Miss)
    (example,) = outcome.brief.examples
    assert example.query == wrong and example.trust == LOW and "unverified" in example.note
    assert teach.ask_dict(outcome)["examples"][0]["note"].startswith("unverified")


def test_a_result_with_no_rows_is_never_verified(commits, ledger):
    provider = FakeProvider(decisions())
    empty = "MATCH (a:Author {handle: 'nobody'})-[:AUTHORED]->(c:Commit) RETURN c.sha AS sha"
    _ran, kept = taught(commits, ledger, provider, "Which commits are by nobody?", empty)
    assert kept.stored and not kept.served and "no rows" in kept.detail
    assert provider.decide_calls == []  # nothing to judge, so no check was asked


def test_remember_says_why_a_query_cannot_be_stored(commits, ledger):
    provider = FakeProvider(decisions())
    refusal = teach.ask("zzz?", commits, ledger, provider)
    with pytest.raises(ShuttleError, match="no query to remember"):
        teach.remember(refusal.answer_id, commits, ledger, provider)
    with pytest.raises(ShuttleError):
        teach.remember("no-such-answer", commits, ledger, provider)
    # a query the pattern reader cannot tie to the schema is not stored
    odd = teach.run("MATCH (x:Author) RETURN x.nickname AS n", {}, "Nicknames?", commits, ledger)
    kept = teach.remember(odd.answer_id, commits, ledger, provider)
    assert not kept.stored and "Author.nickname" in kept.detail


def test_remember_twice_and_by_a_second_agent_adds_wordings_not_duplicates(commits, ledger):
    provider = FakeProvider(decisions())
    ran, first = taught(commits, ledger, provider)
    again = teach.remember(ran.answer_id, commits, ledger, provider)
    assert again.template_id == first.template_id and again.served
    _other, second = taught(commits, ledger, provider, "Files ada worked on?", caller="bo-agent")
    assert second.template_id == first.template_id and "already stored" in second.detail
    template = TemplateStore(ledger.conn).get(first.template_id)
    assert [(e.kind, e.by) for e in template.evidence if e.kind == EVIDENCE_TAUGHT] == [
        (EVIDENCE_TAUGHT, "agent:ada-agent"), (EVIDENCE_TAUGHT, "agent:bo-agent"),
    ]  # fmt: skip
    assert len(TemplateStore(ledger.conn).list(commits.name)) == 1
    assert memory.phrasings(ledger.conn, first.template_id) == (FILES, "Files ada worked on?")


def test_a_failed_reuse_stops_a_taught_query_being_served_only_for_its_own_question(
    commits, ledger
):
    _ran, kept = taught(commits, ledger, FakeProvider(decisions()))
    doubtful = FakeProvider(decisions(template=(kept.template_id, 0.92), param_p1="bo", verify=0.1))
    outcome = teach.ask("What did bo change?", commits, ledger, doubtful)
    assert isinstance(outcome, teach.Miss) and "cross-check" in outcome.detail
    # another wording: that match or its value was wrong, not the taught query
    assert TemplateStore(ledger.conn).get(kept.template_id).trust == MEDIUM
    settings = AskSettings()
    repeats_off = dataclasses.replace(
        settings, registry=dataclasses.replace(settings.registry, exact_repeats=False)
    )
    own = FakeProvider(decisions(template=(kept.template_id, 0.92), param_p1="ada", verify=0.1))
    assert isinstance(teach.ask(FILES, commits, ledger, own, repeats_off), teach.Miss)
    assert TemplateStore(ledger.conn).get(kept.template_id).trust == LOW


def test_a_fresh_passing_check_answers_older_failures_and_the_step_says_so(commits, ledger):
    """QA: re-teaching a demoted query printed "it will not be served" beside "an independent
    check put p=0.81", with `verify_min` 0.7: older failures outweighed the fresh check."""
    taught_once = Evidence(EVIDENCE_TAUGHT, "agent:a", "q", "2026-01-01T00:00:00")
    verified = Evidence(EVIDENCE_VERIFIED, "result-check", "p=0.8", "2026-01-01T00:00:01")
    failed = Evidence("check_failed", "result-check", "q (p=0.10)", "2026-01-01T00:00:02")
    assert assess([taught_once, verified, failed]).level == LOW
    again = Evidence(EVIDENCE_VERIFIED, "result-check", "p=0.81", "2026-01-01T00:00:03")
    assert assess([taught_once, verified, failed, again]).level == MEDIUM


def test_a_teach_session_replays_from_the_memory_store_alone(commits, ledger):
    provider = FakeProvider(decisions())
    teach.ask(FILES, commits, ledger, provider)
    taught(commits, ledger, provider)
    teach.ask(FILES, commits, ledger, provider)
    report = replay(commits, ledger)
    assert report.model_calls == 0 and report.diverged == ()
    assert len(report.items) == 2  # the miss and the repeat; the agent's own run is skipped


# --------------------------------------------------------------------------- search, related


def test_search_finds_a_stored_query_through_a_wording_its_own_text_lacks(commits, ledger):
    provider = FakeProvider(decisions())
    _ran, kept = taught(commits, ledger, provider)
    odd = "MATCH (c:Commit) RETURN c.sha AS sha, c.files_changed AS n ORDER BY n DESC LIMIT 1"
    taught(commits, ledger, provider, "Biggest commit?", odd)
    question = teach.ask("zebra crossing?", commits, ledger, provider).question
    memory.link_phrasing(ledger.conn, question.id, kept.template_id)
    teach.prepare(commits, ledger, provider)
    ranked = memory.search_templates(ledger.conn, commits.name, "zebra", None)
    assert ranked[0][0] == kept.template_id
    with_vectors = memory.search_templates(
        ledger.conn, commits.name, "zebra", provider.embed(["zebra"])[0]
    )
    assert with_vectors[0][0] == kept.template_id


def test_related_walks_shared_schema_elements(commits, ledger):
    provider = FakeProvider(decisions())
    _ran, files = taught(commits, ledger, provider)
    by_author = (
        "MATCH (a:Author)-[:AUTHORED]->(c:Commit) RETURN a.handle AS author, count(c) AS n "
        "ORDER BY author"
    )
    _ran, authors = taught(commits, ledger, provider, "Commits per author?", by_author)
    docs = "MATCH (f:File {extension: 'md'}) RETURN f.path AS path"
    _ran, other = taught(commits, ledger, provider, "Which files are markdown?", docs)
    related = teach.related(ledger, authors.template_id)
    assert [r["template_id"] for r in related] == [files.template_id]
    assert {"Author", "Commit", "AUTHORED"} <= set(related[0]["via"])
    assert {r["template_id"] for r in teach.related(ledger, files.template_id)} == {
        authors.template_id, other.template_id,
    }  # fmt: skip
    answer = teach.ask("Commits per author?", commits, ledger, provider)
    shown = teach.ask_dict(answer, teach.related(ledger, answer.template_id))
    assert shown["related"][0]["question"] == FILES
    rows = memory.taught(ledger.conn, commits.name)
    assert {r["taught_by"] for r in rows} == {"agent:ada-agent"} and len(rows) == 3


# --------------------------------------------------------------------------- MCP, CLI, config


def call(server, name, **arguments):
    async def go():
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
            return json.loads(result.content[0].text)

    return asyncio.run(go())


def test_the_mcp_server_serves_teach_mode_end_to_end(commits, ledger):
    provider = FakeProvider(decisions())
    settings = AskSettings(writer=WriterSettings())
    server = build_server(commits, ledger, provider, settings, teach=teach.TeachSettings())

    async def names():
        async with Client(server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert {"ask", "run", "remember", "ask_deep"} <= asyncio.run(names())
    plain = build_server(commits, ledger, provider, settings)

    async def plain_names():
        async with Client(plain) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert not {"run", "remember", "ask_deep"} & asyncio.run(plain_names())

    miss = call(server, "ask", question=FILES)
    assert miss["status"] == "not_in_memory" and "join_paths" in miss and "next" in miss
    ran = call(server, "run", query=FILES_QUERY, question=FILES, caller="mcp-agent")
    assert ran["status"] == "ran" and ran["rows"] == [["src/app.py"], ["src/db.py"]]
    kept = call(server, "remember", answer_id=ran["answer_id"])
    assert kept["status"] == "remembered" and kept["served"] is True
    assert "agent:mcp-agent" in kept["trust_reasons"][0]
    hit = call(server, "ask", question=FILES)
    assert hit["status"] == "answered" and hit["path"] == "registry" and hit["reused"]
    assert call(server, "run", query="CREATE (:X)")["status"] == "error"
    assert provider.generate_calls == []


@pytest.fixture
def env(tmp_path, monkeypatch, commits_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SHUTTLE_ENV_FILE", raising=False)
    monkeypatch.setenv("SHUTTLE_DECIDE_BACKEND", "fake")  # picks the first option; says yes
    monkeypatch.delenv("SHUTTLE_LEDGER", raising=False)
    monkeypatch.setenv("SHUTTLE_SCHEMA_NOTES", "off")
    return ["--store", str(commits_path), "--ledger", str(tmp_path / "ledger.rl")]


def test_the_command_line_asks_runs_and_remembers(env, capsys):
    assert main(["ask", FILES, *env, "--miss", "teach"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("not in memory") and "(:Author)-[:AUTHORED]->(:Commit)" in out

    assert main(["run", "CREATE (:X)", *env, "--dry-run"]) == 0
    assert "refused" in capsys.readouterr().out
    assert main(["run", FILES_QUERY, "--params", "[]", *env]) == 2
    assert "JSON object" in capsys.readouterr().err
    assert main(["run", FILES_QUERY, "--question", FILES, "--caller", "cli", *env, "--json"]) == 0
    ran = json.loads(capsys.readouterr().out)
    assert ran["rows"] == [["src/app.py"], ["src/db.py"]]

    assert main(["remember", ran["answer_id"], *env, "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert main(["remember", ran["answer_id"], *env, "--json"]) == 0
    kept = json.loads(capsys.readouterr().out)
    assert kept["served"] is True and kept["trust"] == "medium"

    assert main(["ask", FILES, *env, "--miss", "teach", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == "registry"
    assert main(["related", kept["template_id"], "--ledger", env[3]]) == 0
    assert "no stored query shares" in capsys.readouterr().out


def test_miss_mode_is_configuration(tmp_path):
    def load(**env):
        return load_settings({"SHUTTLE_ENV_FILE": "/dev/null", **env}, tmp_path)

    assert load().miss == "teach"  # the MCP server's default; `shuttle ask` keeps the writers
    assert load(SHUTTLE_MISS="writers").miss == "writers"
    cheap = load(SHUTTLE_MISS="cheap")
    assert cheap.miss == "writers" and cheap.writer_primary == cheap.writer_second
    assert "SHUTTLE_MISS" in load().describe()
    with pytest.raises(ConfigError, match="SHUTTLE_MISS"):
        load(SHUTTLE_MISS="guess")
