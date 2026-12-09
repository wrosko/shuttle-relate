"""The MCP server through the SDK's in-process client. FakeProvider only; tmp_path stores."""

import asyncio
import json

import pytest
from mcp import Client
from mcp.types import Implementation

from shuttle.mcp_server import build_server
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, open_graph
from shuttle.providers import FakeProvider

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
SETTINGS = AskSettings(writer=WriterSettings())
DIRECTOR = "Who directed The Matrix?"
DIRECTED_1 = "MATCH (p:Person)-[:DIRECTED]->(m:Movie {title: $title}) RETURN p.name AS director"
DIRECTED_2 = "MATCH (m:Movie)<-[:DIRECTED]-(d:Person) WHERE m.title = $t RETURN d.name AS name"
FILMS = "Which movies is Keanu Reeves in?"
FILMS_1 = "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) RETURN m.title AS title"
FILMS_2 = (
    "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) "
    "RETURN m.title AS title, m.released AS released ORDER BY released LIMIT 1"
)  # one row: a different result, not only different columns
TOOLS = {
    "describe",
    "definitions",
    "set_definition",
    "ask",
    "resolve",
    "explain",
    "correct",
    "schema",
    "templates",
    "ask_compound",
    "why",
    "impact",
    "drift",
    "plan",
    "recall",
}


def out(cypher, reading="I read this as a test.", **params):
    kinds = {str: "string", int: "integer", float: "float", bool: "boolean"}
    return {
        "answerable": True,
        "reading": reading,
        "missing": "",
        "cypher": cypher,
        "params": [{"name": k, "value": str(v), "type": kinds[type(v)]} for k, v in params.items()],
    }


def writers(primary, second):
    return lambda prompt: primary if prompt.model == OPUS else second


def decisions(**choices):
    def decide(state, question):
        default = 0.9 if question.id == "answerable" else None
        scripted = choices.get(question.id.replace("-", "_"), default)
        return scripted(state) if callable(scripted) else scripted

    return decide


def agreeing():
    return FakeProvider(
        decisions(),
        writers(
            out(
                DIRECTED_1, "I read this as the people who directed the movie.", title="The Matrix"
            ),
            out(DIRECTED_2, t="The Matrix"),
        ),
    )


def disagreeing():
    return FakeProvider(
        decisions(),
        writers(
            out(FILMS_1, "I read this as the titles.", name="Keanu Reeves"),
            out(FILMS_2, "I read this as titles with years.", name="Keanu Reeves"),
        ),
    )


def session(movies_path, ledger, provider, test):
    """Run `test(client)` against a server built on the tmp stores."""
    graph = open_graph(movies_path)

    async def run():
        async with Client(build_server(graph, ledger, provider, SETTINGS)) as client:
            return await test(client)

    return asyncio.run(run())


async def call(client, name, **arguments):
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


def test_fifteen_tools_each_with_a_description(movies_path, ledger):
    async def test(client):
        return (await client.list_tools()).tools

    tools = session(movies_path, ledger, FakeProvider(), test)
    assert {t.name for t in tools} == TOOLS
    assert all(t.description and len(t.description) > 40 for t in tools)
    ask = next(t for t in tools if t.name == "ask")
    assert "reading" in ask.description and "resolve" in ask.description
    by_name = {t.name: t.description for t in tools}
    assert "exactly as they asked" in by_name["ask"] and "do not rephrase" in by_name["ask"]
    assert "verbatim" in by_name["ask_compound"]
    assert "browsing only" in by_name["schema"].lower()
    assert "caller" in by_name["resolve"] and "dependants" in by_name["correct"]


def test_ask_by_writers_then_from_the_registry(movies_path, ledger):
    async def test(client):
        first = await call(client, "ask", question=DIRECTOR)
        # a second question: the stored template answers it, so no writer is needed
        return first, await call(client, "ask", question="Who was the director of The Matrix?")

    first, _ = session(movies_path, ledger, agreeing(), test)
    assert first["status"] == "answered" and first["rows"] == [["Lana Wachowski"]]
    assert (first["path"], first["reused"], first["trust"]) == ("writer", False, "medium")
    assert first["reading"] == "I read this as the people who directed the movie."

    async def again(client):
        return await call(client, "ask", question="Who was the director of The Matrix?")

    script = decisions(template=first["template_id"], param_title="The Matrix")
    second = session(movies_path, ledger, FakeProvider(script), again)
    assert (second["path"], second["reused"], second["rows"]) == (
        "registry",
        True,
        [["Lana Wachowski"]],
    )


def test_ambiguous_then_resolve(movies_path, ledger):
    async def test(client):
        ambiguous = await call(client, "ask", question=FILMS)
        chosen = await call(
            client,
            "resolve",
            answer_id=ambiguous["answer_id"],
            choice="2",
            note="years",
            caller="alice",
        )
        return ambiguous, chosen

    ambiguous, chosen = session(movies_path, ledger, disagreeing(), test)
    assert ambiguous["status"] == "ambiguous"
    assert [c["choice"] for c in ambiguous["candidates"]] == ["1", "2"]
    assert {"reading", "query", "preview", "row_count"} <= set(ambiguous["candidates"][0])
    assert chosen["status"] == "answered" and chosen["columns"] == ["title", "released"]
    assert chosen["trust"] == "high" and "alice" in chosen["trust_reasons"][0]


def test_explain_shows_the_trail(movies_path, ledger):
    async def test(client):
        first = await call(client, "ask", question=DIRECTOR)
        return first, await call(client, "explain", answer_id=first["answer_id"])

    first, trail = session(movies_path, ledger, agreeing(), test)
    assert trail["question"] == DIRECTOR and trail["status"] == "answered"
    assert (trail["path"], trail["trust"], trail["reading"]) == (
        "writer",
        "medium",
        first["reading"],
    )
    assert trail["query"] == DIRECTED_1 and trail["params"] == {"title": "The Matrix"}
    assert trail["template"] is None  # a fresh writer answer has no template yet
    generate = [d for d in trail["decisions"] if d["kind"] == "generate"]
    assert generate and DIRECTED_1.split(" RETURN")[0][:20] in generate[0]["choice"]
    assert {"id", "slot", "probability", "method", "model", "by", "superseded_by"} <= set(
        trail["decisions"][0]
    )


def test_explain_of_a_reused_answer_names_its_template(movies_path, ledger):
    async def first(client):
        return await call(client, "ask", question=DIRECTOR)

    template_id = session(movies_path, ledger, agreeing(), first)["template_id"]

    async def reuse(client):
        answer = await call(client, "ask", question="Who was the director of The Matrix?")
        return await call(client, "explain", answer_id=answer["answer_id"])

    script = decisions(template=template_id, param_title="The Matrix")
    trail = session(movies_path, ledger, FakeProvider(script), reuse)
    assert trail["path"] == "registry" and trail["template"]["template_id"] == template_id


def test_correct_supersedes_and_recompiles(movies_path, ledger):
    async def test(client):
        first = await call(client, "ask", question=DIRECTOR)
        trail = await call(client, "explain", answer_id=first["answer_id"])
        generation = next(d for d in trail["decisions"] if d["kind"] == "generate")
        done = await call(client, "correct", decision_id=generation["id"], choice="", note="wrong")
        return first, generation, done

    first, generation, done = session(movies_path, ledger, agreeing(), test)
    assert done["decision_id"] != generation["id"]
    assert first["answer_id"] in done["affected_answers"]
    assert done["dependants"]["templates"] and first["answer_id"] in done["dependants"]["answers"]
    for item in done["recompiled"]:
        assert item["old_answer_id"] in done["affected_answers"]
        assert item["new"]["status"] in {"answered", "ambiguous", "refused"}


def test_schema(movies_path, ledger):
    async def test(client):
        return await call(client, "schema")

    schema = session(movies_path, ledger, FakeProvider(), test)
    assert schema["graph"] == "movies"
    assert schema["labels"] == ["Actor", "Movie", "Person"]
    assert {"ACTED_IN", "DIRECTED"} <= set(schema["relationship_types"])
    assert "Movie" in schema["text"]


def test_templates_list_and_impact(movies_path, ledger):
    async def test(client):
        empty = await call(client, "templates")
        await call(client, "ask", question=DIRECTOR)
        listed = await call(client, "templates")
        hit = await call(client, "templates", element="DIRECTED")
        miss = await call(client, "templates", element="ACTED_IN")
        return empty, listed, hit, miss

    empty, listed, hit, miss = session(movies_path, ledger, agreeing(), test)
    assert empty["templates"] == []
    (template,) = listed["templates"]
    assert template["question"] and template["trust"] == "medium" and template["query"]
    (impact,) = hit["impact"]
    assert impact["template_id"] == template["template_id"] and "DIRECTED" in impact["via"]
    assert {"question", "status", "trust", "answers"} <= set(impact)
    assert miss["impact"] == []


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("explain", {"answer_id": "nope"}),
        ("resolve", {"answer_id": "nope", "choice": "1"}),
        ("correct", {"decision_id": "nope", "choice": "true"}),
    ],
)
def test_unknown_ids_are_one_line_tool_errors(movies_path, ledger, tool, arguments):
    async def test(client):
        return await client.call_tool(tool, arguments)

    result = session(movies_path, ledger, FakeProvider(), test)
    assert result.is_error
    (block,) = result.content
    assert "nope" in block.text and "\n" not in block.text.strip()
    assert "Traceback" not in block.text


def single_lookup():
    """The compound router says "one lookup", so the plan is one step through `ask`."""
    inner = decisions()

    def decide(state, question):
        return 0.1 if question.id == "compound" else inner(state, question)

    writer = writers(
        out(DIRECTED_1, "I read this as the people who directed the movie.", title="The Matrix"),
        out(DIRECTED_2, t="The Matrix"),
    )
    return FakeProvider(decide, writer)


def test_ask_compound_then_plan_shows_it(movies_path, ledger):
    async def test(client):
        bundle = await call(client, "ask_compound", question=DIRECTOR)
        shown = await call(client, "plan", plan_id=bundle["plan_id"])
        listed = await call(client, "plan")
        return bundle, shown, listed

    bundle, shown, listed = session(movies_path, ledger, single_lookup(), test)
    assert bundle["complete"] and bundle["plan_id"]
    assert {"steps", "trust", "model_calls", "cost_usd"} <= set(bundle)
    (step,) = bundle["steps"]
    assert step["status"] == "answered" and step["rows"] == [["Lana Wachowski"]]
    assert shown["plan_id"] == bundle["plan_id"]
    assert [s["answer"] for s in shown["steps"]] == [step["answer_id"]]
    (item,) = listed["plans"]
    assert item["plan_id"] == bundle["plan_id"] and item["steps"] == 1 and item["question"]
    assert {"at", "kind", "method", "status"} <= set(item)


def test_why_lists_decisions_template_and_evidence(movies_path, ledger):
    async def first(client):
        return await call(client, "ask", question=DIRECTOR)

    written = session(movies_path, ledger, agreeing(), first)

    async def reuse(client):
        answer = await call(client, "ask", question="Who was the director of The Matrix?")
        return await call(client, "why", answer_id=answer["answer_id"])

    script = decisions(template=written["template_id"], param_title="The Matrix")
    trail = session(movies_path, ledger, FakeProvider(script), reuse)
    assert trail["query"] == DIRECTED_1 and trail["decisions"]
    assert trail["template"] == written["template_id"]
    assert trail["evidence"] and trail["schema_elements"]
    assert {"plans", "replaces", "replaced_by"} <= set(trail)


def test_impact_lists_the_templates_an_element_reaches(movies_path, ledger):
    async def test(client):
        first = await call(client, "ask", question=DIRECTOR)
        hit = await call(client, "impact", element="DIRECTED")
        miss = await call(client, "impact", element="ACTED_IN")
        return first, hit, miss

    first, hit, miss = session(movies_path, ledger, agreeing(), test)
    assert hit["element"] == "DIRECTED" and hit["templates"] == [first["template_id"]]
    assert hit["detail"] and hit["detail"][0]["template"] == first["template_id"]
    assert miss["templates"] == [] and miss["answers"] == []


def test_drift_is_a_dry_run_unless_applied(movies_path, ledger):
    async def test(client):
        first = await call(client, "drift")
        second = await call(client, "drift")  # nothing was written, so still no snapshot
        applied = await call(client, "drift", apply=True)
        after = await call(client, "drift")
        return first, second, applied, after

    first, second, applied, after = session(movies_path, ledger, FakeProvider(), test)
    assert first["baseline"] and first["dry_run"] and first["snapshot_id"] == ""
    assert second["baseline"] and second["dry_run"]
    assert applied["baseline"] and not applied["dry_run"] and applied["snapshot_id"]
    assert not after["baseline"] and after["changed"] is False and after["demoted"] == []
    assert after["compared_with"] == applied["snapshot_id"]


@pytest.mark.parametrize(
    "tool, arguments", [("why", {"answer_id": "nope"}), ("plan", {"plan_id": "nope"})]
)
def test_unknown_ids_in_provenance_tools_are_one_line_tool_errors(
    movies_path, ledger, tool, arguments
):
    async def test(client):
        return await client.call_tool(tool, arguments)

    result = session(movies_path, ledger, FakeProvider(), test)
    assert result.is_error
    (block,) = result.content
    assert "nope" in block.text and "\n" not in block.text.strip()
    assert "Traceback" not in block.text


def asked_by(ledger, answer_id):
    """Who the explorer's data function says was given this answer."""
    from shuttle.graph import explore

    return list(explore.why(ledger.conn, answer_id)["context"]["asked_by"])


def test_ask_records_the_caller_and_why_returns_it(movies_path, ledger):
    from shuttle.explorer import views
    from shuttle.graph import explore

    async def test(client):
        return await call(client, "ask", question=DIRECTOR, caller="alice")

    answer = session(movies_path, ledger, agreeing(), test)
    assert asked_by(ledger, answer["answer_id"]) == ["alice"]
    found = explore.why(ledger.conn, answer["answer_id"])
    assert views.why(found, answer["answer_id"])["asked_by"] == "alice"


def test_ask_without_a_caller_records_no_asker(movies_path, ledger):
    async def test(client):
        return await call(client, "ask", question=DIRECTOR)

    answer = session(movies_path, ledger, agreeing(), test)
    assert asked_by(ledger, answer["answer_id"]) == []


def test_ask_compound_records_the_caller_on_each_step(movies_path, ledger):
    async def test(client):
        return await call(client, "ask_compound", question=DIRECTOR, caller="bob")

    bundle = session(movies_path, ledger, agreeing(), test)
    ids = [s["answer_id"] for s in bundle["steps"] if s["answer_id"]]
    assert ids and all(asked_by(ledger, i) == ["bob"] for i in ids)


def test_client_name_is_the_default_caller(movies_path, ledger):
    graph = open_graph(movies_path)

    async def run():
        server = build_server(graph, ledger, agreeing(), SETTINGS)
        info = Implementation(name="sales-bot", version="1")
        async with Client(server, client_info=info) as client:
            return await call(client, "ask", question=DIRECTOR)

    answer = asyncio.run(run())
    assert asked_by(ledger, answer["answer_id"]) == ["sales-bot"]


def test_ask_called_in_process_without_a_caller_answers(movies_path, ledger):
    """`call_tool` outside an MCP session (as bench/ calls the server) has no request context;
    an ask with no `caller` must still answer, not fail with a tool error."""
    graph = open_graph(movies_path)
    server = build_server(graph, ledger, agreeing(), SETTINGS)
    result = asyncio.run(server.call_tool("ask", {"question": DIRECTOR}))
    assert not getattr(result, "is_error", False)
    text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
    assert json.loads(text)["status"] == "answered"
