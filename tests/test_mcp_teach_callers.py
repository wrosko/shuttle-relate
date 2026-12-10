"""The MCP server in teach mode, through the SDK's in-process client: every tool that records a
caller falls back to the client's name, and a refused `ask` carries the stored conclusions a
judge says are about it. FakeProvider only; tmp_path stores; no model call."""

import asyncio
import json

import pytest
from mcp import Client
from mcp.types import Implementation

from shuttle import findings, teach
from shuttle.graph import teach as memory
from shuttle.mcp_server import build_server
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider

FILES = "Which files did ada touch?"
FILES_QUERY = (
    "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
SETTINGS = AskSettings(writer=WriterSettings())


@pytest.fixture
def commits(commits_path):
    graph = open_graph(commits_path, notes=False)
    yield graph
    graph.conn.close()


def decisions(answerable=0.9, fits=None):
    """The answerability check, the result check (passes) and, for `finding_fits`, `fits`
    of the user's question (the first line of the state)."""

    def decide(state, question):
        if question.id == "finding_fits" and fits is not None:
            return fits(state.splitlines()[0])
        return {"answerable": answerable, "verify": 0.9}.get(question.id)

    return decide


def calls(server, steps, client_name=""):
    """Run `steps` (tool name, arguments) in one session; each result as a dict."""

    async def go():
        info = Implementation(name=client_name, version="1") if client_name else None
        async with Client(server, **({"client_info": info} if info else {})) as client:
            out = []
            for name, arguments in steps:
                result = await client.call_tool(name, arguments)
                assert not result.is_error, result.content
                out.append(json.loads(result.content[0].text))
            return out

    return asyncio.run(go())


def test_teaching_without_a_caller_records_the_client_name(commits, ledger):
    server = build_server(
        commits, ledger, FakeProvider(decisions()), SETTINGS, teach=teach.TeachSettings()
    )
    miss, ran = calls(
        server,
        [("ask", {"question": FILES}), ("run", {"query": FILES_QUERY, "question": FILES})],
        client_name="claude-code",
    )
    assert miss["status"] == "not_in_memory" and ran["status"] == "ran"
    assert memory.answer_agent(ledger.conn, ran["answer_id"]) == "claude-code"
    (kept,) = calls(server, [("remember", {"answer_id": ran["answer_id"]})], "claude-code")
    assert kept["served"] and "agent:claude-code" in kept["trust_reasons"][0]
    _, listed = calls(
        server,
        [
            ("set_definition", {"name": "busy file", "meaning": "touched often"}),
            ("definitions", {}),
        ],
        "claude-code",
    )
    (term,) = [d for d in listed["definitions"] if d["name"] == "busy file"]
    assert term["set_by"] == "claude-code"


def test_remember_without_a_caller_keeps_the_runs_author(commits, ledger):
    """A `run` with an id and a `remember` without one: the query is taught by the id that ran
    it, not by the client."""
    server = build_server(
        commits, ledger, FakeProvider(decisions()), SETTINGS, teach=teach.TeachSettings()
    )
    (ran,) = calls(
        server,
        [("run", {"query": FILES_QUERY, "question": FILES, "caller": "ada-agent"})],
        "claude-code",
    )
    (kept,) = calls(server, [("remember", {"answer_id": ran["answer_id"]})], "claude-code")
    assert "agent:ada-agent" in kept["trust_reasons"][0]


def test_without_a_client_name_nothing_changes(commits, ledger):
    """In process (`call_tool`, as the session and bench/ call it) there is no client name: a
    run without a caller is recorded as anonymous, as before."""
    server = build_server(
        commits, ledger, FakeProvider(decisions()), SETTINGS, teach=teach.TeachSettings()
    )
    result = asyncio.run(server.call_tool("run", {"query": FILES_QUERY, "question": FILES}))
    ran = json.loads("\n".join(c.text for c in result.content if getattr(c, "text", None)))
    assert memory.answer_agent(ledger.conn, ran["answer_id"]) == "anonymous"


def noted(commits, ledger, provider):
    """One stored conclusion about ada's files."""
    ran = teach.run(FILES_QUERY, {}, FILES, commits, ledger, caller="ada-agent")
    return findings.note(
        "ada touched src/app.py and src/db.py.", "ada's files", commits, ledger, provider,
        answer_ids=[ran.answer_id], question=FILES, caller="ada-agent",
    ).finding  # fmt: skip


def test_a_refused_ask_carries_the_conclusions_a_judge_says_are_about_it(commits, ledger):
    provider = FakeProvider(decisions(answerable=0.05, fits=lambda q: 0.9 if "ada" in q else 0.05))
    finding = noted(commits, ledger, provider)
    server = build_server(commits, ledger, provider, SETTINGS, teach=teach.TeachSettings())
    about, other = calls(
        server,
        [
            ("ask", {"question": "What did the team conclude about the files ada touched?"}),
            ("ask", {"question": "Which files did bob touch?"}),
        ],
    )
    assert about["status"] == "refused"
    assert [f["finding_id"] for f in about["findings"]] == [finding.id]
    assert "judged" in about["findings_note"]
    # shares the words, and the judge says it is another question: nothing attached
    assert other["status"] == "refused" and "findings" not in other
    asked = [s.splitlines()[0] for s, qs in provider.decide_calls if qs[0].id == "finding_fits"]
    assert any("bob" in line for line in asked)


def test_a_refusal_with_no_stored_conclusions_is_unchanged(commits, ledger):
    provider = FakeProvider(decisions(answerable=0.05))
    server = build_server(commits, ledger, provider, SETTINGS, teach=teach.TeachSettings())
    (refused,) = calls(server, [("ask", {"question": "What is the weather in Oslo?"})])
    assert refused["status"] == "refused"
    assert "findings" not in refused and "findings_note" not in refused
