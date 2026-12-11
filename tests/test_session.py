"""The live session (`shuttle try`): the agent loop, the traced toolbox, the narration and the
commands. A scripted agent and FakeProvider stand in for the models; stores are in tmp_path."""

import datetime as dt
import json

import httpx
import pytest
import relate

from shuttle import cli_try
from shuttle.cli import main
from shuttle.errors import ProviderError, QuotaError, StoreError
from shuttle.graph import connect, live
from shuttle.graph.trace import Statement, Traced, features, headline
from shuttle.providers import FakeProvider
from shuttle.providers.agent import AgentReply, AnthropicAgent
from shuttle.session import narrate
from shuttle.session.loop import default_supersedes, needs_reminder, run_exchange
from shuttle.session.model import (
    FROM_FINDING,
    FROM_MEMORY,
    TRY_HEADINGS,
    WORKED_OUT,
    Change,
    Step,
    Tour,
    TourStep,
    Try,
)
from shuttle.session.prompts import NOTE_REMINDER, REMINDER
from shuttle.session.shell import Shell
from shuttle.session.toolbox import Toolbox, account_problem
from shuttle.session.tours import CHANGES, COMPANY, READINGS, RETAIL, TOURS

FILES = "Which files did ada touch?"
FILES_QUERY = (
    "MATCH (a:Author {handle: 'ada'})-[:AUTHORED]->(:Commit)-[:TOUCHED]->(f:File) "
    "RETURN DISTINCT f.path AS path ORDER BY path"
)
PARAPHRASE = "What did ada change?"
BILLING = [
    """CREATE (a:Customer {name: 'Acme', segment: 'SMB'}),
              (b:Customer {name: 'Birch', segment: 'Enterprise'}),
              (a)-[:HAS_SUBSCRIPTION]->(s1:Subscription {billing_cycle: 'monthly'}),
              (b)-[:HAS_SUBSCRIPTION]->(s2:Subscription {billing_cycle: 'annual'}),
              (s1)-[:HAS_INVOICE]->(:Invoice {status: 'overdue', amount: 300.0}),
              (s1)-[:HAS_INVOICE]->(:Invoice {status: 'overdue', amount: 200.0}),
              (s2)-[:HAS_INVOICE]->(:Invoice {status: 'overdue', amount: 100.0}),
              (s2)-[:HAS_INVOICE]->(:Invoice {status: 'paid', amount: 900.0})""",
]
OVERDUE = (
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->"
    "(i:Invoice {status: 'overdue'}) RETURN c.name AS customer, sum(i.amount) AS owed "
    "ORDER BY owed DESC"
)


def decide(state, question):
    """The decision model of these tests: the first stored query fits, the first value is
    chosen, the data can answer, and a result check passes."""
    if question.id == "template":
        return (question.options[0].id, 0.95)
    if question.options:
        return question.options[0].id
    return 0.9


def use(name, **args):
    return {"type": "tool_use", "id": f"tu_{name}_{len(args)}", "name": name, "input": args}


def say(text):
    return {"type": "text", "text": text}


def result_of(messages, tool=""):
    """The JSON of the last tool result in the conversation (of `tool` when several)."""
    for message in reversed(messages):
        if message["role"] != "user" or isinstance(message["content"], str):
            continue
        for block in reversed(message["content"]):
            if block.get("type") == "tool_result" and (not tool or tool in block["tool_use_id"]):
                return json.loads(block["content"])
    raise AssertionError("no tool result yet")


class Agent:
    """A scripted agent: each turn is a list of content blocks, or a function of the
    conversation so far that returns one."""

    model = "scripted"

    def __init__(self, *turns, cost=0.001):
        self.turns, self.cost, self.seen, self.systems = list(turns), cost, [], []

    def reply(self, system, tools, messages):
        self.seen.append([dict(m) for m in messages])
        self.systems.append(system)
        turn = self.turns.pop(0)
        content = turn(messages) if callable(turn) else turn
        stop = "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn"
        if content and content[0].get("type") == "stop":
            return AgentReply((), content[0]["reason"], cost_usd=self.cost)
        return AgentReply(tuple(content), stop, cost_usd=self.cost)


def teach_files(question=FILES):
    """The turns of an agent that works a question out and teaches it."""
    return [
        [use("ask", question=question), use("find", question=question)],
        [use("run", query=FILES_QUERY, question=question)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("ada touched two files.\nSource: a query I wrote now.")],
    ]


@pytest.fixture
def toolbox(tmp_path, commits_path):
    box = Toolbox(commits_path, tmp_path / "memory.rl", lambda ledger: FakeProvider(decide))
    yield box
    box.close()


@pytest.fixture
def billing(tmp_path):
    path = tmp_path / "billing.rl"
    conn = relate.connect(database=str(path))
    for statement in BILLING:
        conn.execute(statement)
    conn.close()
    box = Toolbox(path, tmp_path / "memory.rl", lambda ledger: FakeProvider(decide))
    yield box
    box.close()


# ------------------------------------------------------------------------------- trace


def test_features_are_read_from_the_statement_text():
    fused = (
        "CALL { MATCH (t:Template) SEARCH t IN (FULLTEXT INDEX tpl_text FOR $q LIMIT $k) SCORE "
        "AS s RETURN t UNION ALL MATCH (t:Template) SEARCH t IN (VECTOR INDEX tpl_vec FOR $v "
        "LIMIT $k) SCORE AS s RETURN t } RETURN t"
    )
    assert features(fused) == (
        "full-text search",
        "vector search",
        "2 searches fused by rank in one statement",
    )
    route = "MATCH p = SHORTEST 1 (a)-[:JOINS]-{1,4}(b) RETURN p"
    assert features(route) == ("shortest path", "variable-length path")
    assert features("MATCH (a)-[:RECOMPILED_FROM]->+(b) RETURN b") == ("variable-length path",)
    assert features("MATCH (n:Template {id: $id}) RETURN n") == ()
    # creating an index is not a search
    assert features("CREATE FULLTEXT INDEX x IF NOT EXISTS FOR (n:T) ON EACH [n.t]") == ()


def test_headline_keeps_feature_reads_once_richest_first():
    plain = Statement("MATCH (n) RETURN n", 1.0)
    write = Statement("MATCH (f:Finding) SET f.e = vector($e, 256, FLOAT32)", 1.0)
    path = Statement("MATCH (a)-[:X]->+(b) RETURN b", 1.0)
    route = Statement("MATCH p = SHORTEST 1 (a)-[:JOINS]-{1,4}(b) RETURN p", 1.0)
    assert headline([plain, write, path, route, path]) == [route, path]
    assert write.writes and not path.writes


def test_traced_connection_logs_what_runs_and_behaves_like_the_connection(tmp_path):
    traced = Traced(connect(tmp_path / "t.rl", read_only=False, create=True))
    traced.execute("CREATE (:Thing {name: $name})", {"name": "a"})
    assert traced.execute("MATCH (t:Thing) RETURN t.name AS name").data() == [{"name": "a"}]
    taken = traced.take()
    assert [s.writes for s in taken] == [True, False]
    assert taken[0].params == ("name",) and all(s.ms >= 0 for s in taken)
    assert traced.take() == []
    with pytest.raises(relate.Error):
        traced.execute("MATCH (t RETURN t")
    assert len(traced.take()) == 1  # a failed statement is logged too
    traced.close()


# ------------------------------------------------------------------------------- the loop


def test_a_question_is_worked_out_taught_and_then_served_to_another_agent(toolbox):
    events = []
    first = run_exchange(Agent(*teach_files()), toolbox, "agent-a", FILES, on_event=events.append)
    assert [s.tool for s in first.steps] == ["ask", "find", "run", "remember"]
    assert [s.status for s in first.steps] == ["not_in_memory", "none", "ran", "remembered"]
    assert first.source == WORKED_OUT and first.answer.startswith("ada touched two files")
    assert first.template_id and not first.reminded and first.turns == 4
    assert first.agent_usd == pytest.approx(0.004)
    assert [kind for kind, _ in events].count("step") == 4 and events[-1][0] == "answer"
    # every tool call was made in the agent's name, whatever the model passed
    assert all(s.args.get("caller") == "agent-a" for s in first.steps)
    # the memory step carries the statements Relate ran for it; the miss asked for join routes
    assert first.steps[0].statements and any(
        "shortest path" in s.features for s in first.steps[0].statements
    )

    second = run_exchange(
        Agent(
            [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
            [say("Two files.\nSource: a stored query.")],
        ),
        toolbox,
        "agent-b",
        PARAPHRASE,
    )
    served = second.steps[0]
    assert served.status == "answered" and served.data["reused"] is True
    assert served.data["row_count"] == 2 and served.data["rows"] == [["src/app.py"], ["src/db.py"]]
    assert second.source == FROM_MEMORY and second.template_id == first.template_id
    assert second.answer_id == served.data["answer_id"]


def test_an_agent_that_does_not_teach_is_reminded_once(toolbox):
    agent = Agent(
        [use("ask", question=FILES)],
        [use("run", query=FILES_QUERY, question=FILES)],
        [say("Two files.")],  # about to finish without teaching the memory
        lambda m: [use("remember", answer_id=result_of(m, "run")["answer_id"])],
        [say("Two files.\nSource: a query I wrote now.")],
    )
    events = []
    exchange = run_exchange(agent, toolbox, "agent-a", FILES, on_event=events.append)
    assert exchange.reminded and exchange.last("remember", "remembered")
    assert ("reminded", "teach") in events
    assert agent.seen[3][-1] == {"role": "user", "content": REMINDER}
    assert exchange.answer.endswith("Source: a query I wrote now.")

    # reminded once only: an agent that still does not teach is taken at its word
    stubborn = Agent(
        [use("run", query=FILES_QUERY, question="Which files?")], [say("Two.")], [say("Two.")]
    )
    again = run_exchange(stubborn, toolbox, "agent-c", "Which files?")
    assert again.reminded and again.answer == "Two." and not stubborn.turns


def test_an_answer_over_several_runs_without_a_conclusion_is_reminded_to_note(toolbox):
    commits = "MATCH (c:Commit) RETURN count(c) AS commits"
    q = "What did ada touch, and how many commits are there?"
    agent = Agent(
        [use("run", query=FILES_QUERY, question=q), use("run", query=commits, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],  # one step only
        [say("Two files; some commits.")],
        lambda m: [
            use(
                "note",
                text="ada touched two files.",
                title="ada",
                question=q,
                answer_ids=[s.data["answer_id"] for s in ran],
            )
        ],
        [say("Two files; some commits.\nSource: queries I wrote now.")],
    )
    events, ran = [], []
    on = lambda e: (events.append(e), e[0] == "step" and e[1].tool == "run" and ran.append(e[1]))  # noqa: E731
    exchange = run_exchange(agent, toolbox, "agent-a", q, on_event=on)
    assert ("reminded", "note") in events
    assert exchange.last("note") and agent.seen[3][-1]["content"] == NOTE_REMINDER
    # one run with rows after a run with none is a retry, not an investigation
    retry = Agent(
        [
            use(
                "run",
                query="MATCH (a:Author {handle: 'nobody'}) RETURN a.handle AS h",
                question=FILES,
            )
        ],
        [use("run", query=FILES_QUERY, question=FILES)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("Two files.")],
    )
    assert not run_exchange(retry, toolbox, "agent-b", FILES).reminded


def test_no_reminder_without_a_recorded_run_or_when_switched_off(toolbox):
    quiet = Agent([use("ask", question=FILES)], [say("I cannot tell.")])
    exchange = run_exchange(quiet, toolbox, "agent-a", FILES)
    assert not exchange.reminded and not needs_reminder(exchange)
    off = Agent([use("run", query=FILES_QUERY, question=FILES)], [say("Two.")])
    assert not run_exchange(off, toolbox, "agent-a", FILES, remind=False).reminded


def test_the_loop_stops_on_budget_turn_cap_and_a_stop_reason(toolbox):
    spent = run_exchange(
        Agent(*teach_files()), toolbox, "a", FILES, budget_left=lambda e: 0.0015 - e.cost_usd
    )
    assert spent.failure == "the session's spending limit is reached" and spent.turns == 2
    assert not spent.answer and spent.source == "not answered"

    capped = run_exchange(Agent(*teach_files()), toolbox, "a", "Which?", max_turns=1)
    assert capped.failure == "no answer after 1 model turns"

    refused = run_exchange(Agent([{"type": "stop", "reason": "refusal"}]), toolbox, "a", FILES)
    assert refused.failure == "the model declined to answer" and not refused.steps


def test_an_unknown_tool_and_a_failing_query_go_back_to_the_agent(toolbox):
    agent = Agent(
        [use("drop_everything")],
        [use("run", query="MATCH (a:Author RETURN a", question=FILES)],
        [say("I could not run it.")],
    )
    exchange = run_exchange(agent, toolbox, "a", FILES)
    unknown, broken = exchange.steps
    assert unknown.error and "unknown tool" in unknown.text
    assert broken.status == "error" and not broken.error
    sent = agent.seen[1][-1]["content"][0]
    assert sent["is_error"] is True and sent["type"] == "tool_result"
    assert narrate.step_lines(broken)[1] == "the query failed"


def test_an_account_problem_in_a_tool_stops_the_session_with_one_line(toolbox, monkeypatch):
    def refused(state, questions):
        raise ProviderError("OpenRouter rejected the key in OPENROUTER_API_KEY (HTTP 401)")

    run_exchange(
        Agent(*teach_files()), toolbox, "a", FILES
    )  # one stored query, so a match is asked
    monkeypatch.setattr(toolbox.provider, "decide", refused)
    with pytest.raises(ProviderError, match="OpenRouter rejected the key") as raised:
        run_exchange(Agent([use("ask", question=PARAPHRASE)]), toolbox, "b", PARAPHRASE)
    assert "\n" not in str(raised.value)
    assert account_problem("HTTP 402: the account has no credit left")
    assert account_problem("the key has reached its own spending limit")
    assert not account_problem("invalid_query: unexpected token")


# ------------------------------------------------------------------------------- narration


def test_a_long_query_breaks_between_the_parts_of_a_path():
    query = (
        "MATCH (c:Customer {plan_tier: $tier})-[:HAS_SUBSCRIPTION]->(:Subscription)"
        "-[:HAS_INVOICE]->(i:Invoice {status: $status}) RETURN count(i) AS overdue_invoices"
    )
    lines = narrate.wrap_query(query, 80)
    assert lines[0] == "MATCH (c:Customer {plan_tier: $tier})-[:HAS_SUBSCRIPTION]->(:Subscription)"
    assert lines[1].startswith("-[:HAS_INVOICE]->(i:Invoice {status: $status})")
    assert "".join(lines).replace(" ", "") == query.replace(" ", "")
    assert narrate.query_lines("RETURN $a", {"a": 1})[-1] == "with $a = 1"


def test_table_aligns_cuts_and_counts():
    lines = narrate.table(["customer", "owed"], [["Acme", 500.0], ["Birch", 100.0]], limit=1)
    assert lines == ["customer  owed", "Acme      500.00", "... 2 rows in all"]
    assert narrate.table([], [[1]]) == []
    assert narrate.value(True) == "true" and narrate.value(1234567.5) == "1,234,567.50"
    assert narrate.value(2022) == "2022" and narrate.value(None) == ""


def test_steps_read_as_what_the_agent_did(toolbox):
    exchange = run_exchange(Agent(*teach_files()), toolbox, "agent-a", FILES)
    miss, none, ran, kept = (narrate.step_lines(s) for s in exchange.steps)
    assert miss[:2] == ("asked the memory for a stored query", "not in memory")
    assert any("shortest paths over the schema" in line for line in miss[2])
    assert none[:2] == ("asked the memory for a stored conclusion", "none stored on this")
    assert ran[:2] == ("wrote a query and ran it on the data", "2 rows")
    assert "src/app.py" in ran[2] and any(line.startswith("MATCH (a:Author") for line in ran[2])
    assert kept[1] == "kept: the next agent that asks this gets it from memory"
    assert kept[2] == ["an independent check put p=0.90 on these rows answering the question"]
    assert "shortest path" in narrate.relate_note(exchange.steps[0].statements)
    assert narrate.relate_note(()) == ""
    assert "worked out now" in narrate.closing(exchange)

    served = run_exchange(
        Agent([use("ask", question=PARAPHRASE)], [say("Two.")]), toolbox, "agent-b", PARAPHRASE
    )
    did, outcome, detail = narrate.step_lines(served.steps[0])
    assert outcome == "found; run on the data now: 2 rows"
    assert detail[0] == f'The stored query for "{FILES}"'
    assert any(line.startswith("trust medium:") for line in detail)
    closing = narrate.closing(served, worked_out_s=6.54)
    assert "answered from memory (working it out took 6.5 s)" in closing
    # no id of a node appears in what a person reads
    printed = "\n".join(line for step in exchange.steps for line in narrate.step_lines(step)[2])
    assert (
        exchange.template_id not in printed and exchange.steps[2].data["answer_id"] not in printed
    )


def test_a_refusal_and_an_unverified_query_are_said_plainly():
    refused = Step("ask", {}, {"status": "refused", "detail": "the schema holds no salaries"})
    assert narrate.step_lines(refused)[1].startswith("refused")
    weak = Step("remember", {}, {"status": "remembered", "served": False, "verified": 0.09})
    assert narrate.step_lines(weak)[1] == "kept as an unverified example; it will not be served"
    failed = Step("find", {}, None, "Error: boom", True)
    assert narrate.step_lines(failed)[1:] == ("failed", ["Error: boom"])


def test_a_correction_names_the_stored_conclusions_that_rest_on_it():
    # recall returns each resting finding's freshness as a bare status string
    data = {
        "served": [],
        "corrected": {"answers": 1},
        "recompute": {"recomputed": [], "skipped": []},
        "findings": [{"title": "Top five", "freshness": "rows_changed", "detail": "x"}],
    }
    did, outcome, detail = narrate.step_lines(Step("recall", {"correct_with": "t2"}, data))
    assert outcome == "1 answer marked, 0 recomputed, none deleted"
    assert any("Top five" in line and "CHANGED" in line for line in detail)


def test_a_finding_is_shown_with_its_steps_and_whether_it_still_holds():
    finding = {
        "title": "Overdue by segment",
        "by": "finance-agent",
        "text": "SMB owes most.",
        "freshness": {"status": "rows_changed", "detail": "1 of 2 queries return other rows now"},
        "flow": {
            "steps": [
                {"step": 1, "role": "support", "purpose": "split by segment", "row_count": 4},
                {"step": 2, "role": "dead_end", "purpose": "by region", "detail": "no rows"},
            ]
        },
    }
    lines = narrate.finding_lines(finding)
    assert lines[0] == '"Overdue by segment", written by finance-agent'
    assert any(line.startswith("CHANGED: the data is not what it was") for line in lines)
    assert "  1. split by segment (4 rows)" in lines
    assert "  2. by region (led nowhere: no rows)" in lines
    fresh = dict(finding, freshness={"status": "supported"})
    assert any(line.startswith("checked now:") for line in narrate.finding_lines(fresh))
    # matched on the question itself: shown whole
    step = Step("find", {}, {"status": "found", "findings": [dict(finding, word_overlap=0.8)]})
    assert narrate.step_lines(step)[1] == "found 1" and len(narrate.step_lines(step)[2]) == 7
    assert narrate.close_finding({"matched": ["fields", "questions"], "word_overlap": 0.1})
    # matched through a field or loose text only: one line and whether it still holds
    loose = Step("find", {}, {"status": "found", "findings": [dict(finding, word_overlap=0.2)]})
    did, outcome, detail = narrate.step_lines(loose)
    assert outcome == "nothing on this question; 1 on a nearby subject"
    assert detail[0] == '"Overdue by segment", written by finance-agent' and len(detail) == 3


def test_a_correction_lists_who_got_which_answer():
    data = {
        "served": [{}, {}],
        "corrected": {"answers": 2},
        "recompute": {
            "recomputed": [
                {
                    "question": "What do enterprise accounts owe?",
                    "agents": ["ops-agent"],
                    "filled": [{"field": "Customer.segment", "value": "Enterprise"}],
                    "old_rows": 1,
                    "new_rows": 1,
                }
            ],
            "skipped": [{"answer": "x", "question": "And SMB?", "why": "no stored value for $p1"}],
        },
        "findings": [{"title": "Overdue by segment", "freshness": {"status": "supported"}}],
    }
    did, outcome, detail = narrate.step_lines(Step("recall", {"correct_with": "t2"}, data))
    assert did == "corrected the stored query once, for every agent"
    assert outcome == "2 answers marked, 1 recomputed, none deleted"
    assert detail[0] == 'ops-agent asked "What do enterprise accounts owe?"'
    assert " ".join(" ".join(detail[1:3]).split()) == (
        "run again on the corrected query with Customer.segment = Enterprise: 1 row then, 1 row now"
    )
    assert 'not recomputed: "And SMB?" (no stored value for $p1)' in detail
    assert any("a stored conclusion rests on it" in line for line in detail)
    assert not any("served from now on" in line for line in detail)
    data["corrected"] = {"answers": 2, "served": True, "by": "you"}
    _did, _outcome, detail = narrate.step_lines(Step("recall", {"correct_with": "t2"}, data))
    assert "the correcting query is served from now on: you approved it" in " ".join(detail)


def test_a_check_that_passed_but_did_not_make_the_query_served_says_why():
    detail = "the result check passed (p=0.81), but it is still not served: correction by you"
    step = Step("remember", {}, {"verified": 0.81, "served": False, "detail": detail})
    did, outcome, lines = narrate.step_lines(step)
    assert outcome == "kept, but it will not be served" and "correction by you" in lines[-1]
    looked = narrate.step_lines(
        Step("recall", {}, {"served": [{"agents": ["a"], "question": "q"}]})
    )
    assert looked[1] == "1 answer" and looked[2] == ['a: "q"']


# ------------------------------------------------------------------------------- the session


def shell_for(toolbox, agent, **kwargs):
    printed = []
    return Shell(toolbox, agent, out=printed.append, **kwargs), printed


def test_why_relate_and_memory_show_the_graph_behind_an_answer(toolbox):
    shell, printed = shell_for(
        toolbox,
        Agent(
            *teach_files(),
            [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
            [say("Two files.")],
        ),
    )
    shell.handle("/why")
    assert printed[-1] == "No answer yet to explain. Ask a question first."
    shell.handle(FILES)
    shell.handle("/as agent-b")
    shell.handle(PARAPHRASE)
    text = "\n".join(printed)
    assert (
        "[agent-a] Which files did ada touch?" in text and "[agent-b] What did ada change?" in text
    )
    assert "answered from memory (working it out took" in text
    assert "  [1]" in text and "Relate statements for this" in text

    del printed[:]
    shell.handle("/why")
    text = "\n".join(printed)
    assert "why this answer: a path in the memory graph (no model call)" in text
    assert f'question            "{PARAPHRASE}"' in text
    assert f'first written for "{FILES}" by agent-a' in text
    assert "judged" in text and "evidence" in text and "verified" in text
    assert "File.path" in text and "TOUCHED" in text

    del printed[:]
    shell.handle("/relate")
    text = "\n".join(printed)
    assert "variable-length path" in text and "MATCH (a:Answer {id: $answer_id})" in text
    assert "-- parameters: $answer_id" in text
    # a step with no search or path in it still shows its largest read
    plain = narrate.relate_lines([Statement("MATCH (n:Thing) RETURN n", 1.0, ("id",))])
    assert plain[2].startswith("-- no index search or path in this step; its largest read")
    assert plain[-1] == "MATCH (n:Thing) RETURN n"
    shell.handle("/relate 9")
    assert printed[-1] == "/relate takes a step number from 1 to 1"

    del printed[:]
    shell.handle("/memory")
    text = "\n".join(printed)
    assert "one Relate file" in text and "1 stored query:" in text
    assert f'"{FILES}" by agent-a; served; answered 1 time from memory to' in text
    assert "0 stored conclusions:" in text
    shell.handle("/cost")
    assert printed[-1].startswith("2 questions: $0.0060 (agent $0.0060 on scripted")
    assert shell.handle("/nonsense") and printed[-1].startswith("unknown command /nonsense")
    assert shell.handle("/quit") is False


def test_a_follow_up_carries_the_last_exchange_and_another_agent_starts_clean(toolbox):
    agent = Agent(*teach_files(), [say("Only two.")], [say("I know nothing of that.")])
    shell, _ = shell_for(toolbox, agent)
    shell.handle(FILES)
    shell.handle("and how many is that?")
    follow_up = agent.seen[-1][0]["content"]
    assert "Earlier in this session" in follow_up and FILES in follow_up
    assert follow_up.endswith("Now: and how many is that?")
    shell.handle("/as agent-b")
    shell.handle("and how many is that?")
    assert agent.seen[-1][0]["content"] == "and how many is that?"


def test_correct_replaces_a_stored_query_and_recomputes_what_used_it(billing):
    # the corrected query takes the same values as the old one, so earlier answers can be redone
    segment = OVERDUE.replace("RETURN", "WHERE c.segment IS NOT NULL RETURN")
    q = "What do enterprise accounts owe?"
    agent = Agent(
        # one agent teaches a reading, another is served it
        [use("ask", question=q)],
        [use("run", query=OVERDUE, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("600 in all.")],
        [use("ask", question="How much do enterprise accounts owe us?")],
        [say("600.")],
        # the correction: a new query, taught, then one recall that corrects and recomputes
        [use("run", query=segment, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        lambda m: [
            use(
                "recall",
                template_id=shell.exchanges[1].template_id,
                correct_with=result_of(m)["template_id"],
                recompute=True,
                note="enterprise is a segment",
            )
        ],
        [say("The query now filters on the segment; two answers were recomputed.")],
    )
    shell, printed = shell_for(billing, agent)
    shell.handle("/correct it is wrong")
    assert printed[-1].startswith("/correct needs an answer that came from a stored query")
    shell.handle(q)
    shell.handle("/as ops-agent")
    shell.handle("How much do enterprise accounts owe us?")
    assert shell.exchanges[1].source == FROM_MEMORY
    del printed[:]
    shell.handle("/correct enterprise means the customer segment")
    sent = agent.seen[6][0]["content"]
    assert (
        shell.exchanges[1].template_id in sent and "enterprise means the customer segment" in sent
    )
    # the query as the memory holds it, literals lifted into parameters
    assert "(i:Invoice {status: $p1}) RETURN c.name AS customer" in sent
    assert f"It was stored for the question: {q}" in sent
    text = "\n".join(printed)
    assert (
        "corrected the stored query once, for every agent: 2 answers marked, 2 recomputed" in text
    )
    assert 'ops-agent asked "How much do enterprise accounts owe us?"' in text
    assert shell.exchanges[-1].who == "you"
    # the old query is no longer served; nothing was deleted
    held = live.summary(billing.ledger.conn)
    states = {bool(query["corrected_by"]) for query in held["queries"]}
    assert len(held["queries"]) == 2 and states == {True, False}
    del printed[:]
    shell.handle("/memory")
    assert any("corrected, no longer served" in line for line in printed)


def test_change_writes_only_to_a_working_copy_and_a_stored_conclusion_is_flagged(billing):
    q = "Who owes the most?"
    agent = Agent(
        [use("run", query=OVERDUE, question=q)],
        lambda m: [
            use(
                "note",
                text="Acme owes the most: 500.",
                title="Largest overdue balance",
                question=q,
                answer_ids=[result_of(m)["answer_id"]],
            )
        ],
        [say("Acme, 500.")],
        [use("find", question=q)],
        [say("Acme, by a stored finding.")],
        [use("find", question=q)],
        [say("It changed.")],
    )
    tour = Tour("billing", "a test", (), Change("pay_largest_overdue", "the largest debtor pays"))
    shell, printed = shell_for(billing, agent, tour=tour)
    shell.handle("/change")
    assert printed[-1].startswith("/change writes to the data, so it only runs on the session's")

    shell.working_copy = True
    shell.handle(q)
    assert shell.exchanges[0].last("note") and not shell.exchanges[0].reminded
    shell.handle("/as agent-b")
    shell.handle(q)
    found = shell.exchanges[1].steps[0].data["findings"][0]
    assert found["freshness"]["status"] == "supported" and shell.exchanges[1].source == FROM_FINDING
    del printed[:]
    shell.handle("/change")
    assert any("Acme paid its 2 overdue invoices (500.00)" in line for line in printed)
    assert any("The memory was not told." in line for line in printed)
    shell.handle(q)
    again = shell.exchanges[2].steps[0].data["findings"][0]
    assert again["freshness"]["status"] == "rows_changed"
    assert any(line.strip().startswith("CHANGED: the data is not what it was") for line in printed)
    # a statement of the user's own, and a bad one as one line
    shell.handle(
        "/change MATCH (c:Customer {name: 'Birch'}) SET c.segment = 'SMB' RETURN c.name AS n"
    )
    assert any("applied to" in line and "Birch" in line for line in printed)
    shell.handle("/change MATCH (c RETURN c")
    assert printed[-1].startswith("shuttle: the change was not applied:")
    shell.handle("/memory")
    assert any(
        '"Largest overdue balance" by agent-a; rests on 1 answer; current' in line
        for line in printed
    )


def _stored_overdue(billing, q, who="agent-a"):
    """A conclusion on who owes the most, stored by `who`; its finding id."""
    agent = Agent(
        [use("run", query=OVERDUE, question=q)],
        lambda m: [
            use(
                "note",
                text="Acme owes the most: 500.",
                title="Largest overdue balance",
                question=q,
                answer_ids=[result_of(m)["answer_id"]],
            )
        ],
        [say("Acme, 500.")],
    )
    exchange = run_exchange(agent, billing, who, q)
    return exchange.last("note", "noted").data["finding_id"]


def _redo(q, *, find=True, **note_args):
    """The turns of an agent that (optionally) finds the conclusion, runs the query again and
    stores the new conclusion with `note_args` added."""
    turns = [[use("find", question=q)]] if find else []
    return turns + [
        [use("run", query=OVERDUE, question=q)],
        lambda m: [
            use(
                "note",
                text="Birch owes the most: 100.",
                title="Largest overdue balance, again",
                question=q,
                answer_ids=[result_of(m, "run")["answer_id"]],
                **note_args,
            )
        ],
        [say("Birch, 100.")],
    ]


def test_a_note_that_redoes_a_conclusion_flagged_out_of_date_replaces_it(billing):
    q = "Who owes the most?"
    old = _stored_overdue(billing, q)
    billing.change_data(CHANGES["pay_largest_overdue"])
    exchange = run_exchange(Agent(*_redo(q)), billing, "agent-b", q)
    flagged = exchange.steps[0].data["findings"][0]
    assert flagged["finding_id"] == old and flagged["freshness"]["status"] == "rows_changed"
    noted = exchange.last("note", "noted")
    assert noted.supplied == {"supersedes": old}  # the agent left it out; the session gave it
    assert noted.args["supersedes"] == old and noted.data["supersedes"] == [old]
    # the old one is now replaced: a later find no longer returns it
    later = run_exchange(Agent([use("find", question=q)], [say("ok")]), billing, "agent-c", q)
    assert [f["finding_id"] for f in later.steps[0].data["findings"]] == [noted.data["finding_id"]]
    # the shell says the session made the link
    printed = []
    Shell(billing, Agent(), out=printed.append)._show(("step", noted))
    assert any("the session linked it to the conclusion flagged out of date" in p for p in printed)


def test_an_explicit_supersedes_is_kept(billing):
    q = "Who owes the most?"
    old = _stored_overdue(billing, q)
    other = _stored_overdue(billing, "Which customer owes the most money?", who="agent-x")
    billing.change_data(CHANGES["pay_largest_overdue"])
    exchange = run_exchange(Agent(*_redo(q, supersedes=other)), billing, "agent-b", q)
    noted = exchange.last("note", "noted")
    assert noted.supplied == {} and noted.data["supersedes"] == [other] != [old]


def test_no_conclusion_flagged_out_of_date_means_nothing_is_replaced(billing):
    q = "Who owes the most?"
    _stored_overdue(billing, q)
    exchange = run_exchange(Agent(*_redo(q)), billing, "agent-b", q)  # the data did not change
    assert exchange.steps[0].data["findings"][0]["freshness"]["status"] == "supported"
    noted = exchange.last("note", "noted")
    assert noted.supplied == {} and not noted.args.get("supersedes")
    assert "supersedes" not in noted.data


def test_a_conclusion_flagged_in_an_earlier_exchange_is_not_carried_over(billing):
    q = "Who owes the most?"
    _stored_overdue(billing, q)
    billing.change_data(CHANGES["pay_largest_overdue"])
    flagged = run_exchange(Agent([use("find", question=q)], [say("It changed.")]), billing, "b", q)
    assert flagged.steps[0].data["findings"][0]["freshness"]["status"] == "rows_changed"
    # the same asker, the next exchange: no find in it, so nothing was flagged in it
    again = run_exchange(Agent(*_redo(q, find=False)), billing, "b", q)
    noted = again.last("note", "noted")
    assert noted.supplied == {} and "supersedes" not in noted.data


def _flagged(*findings, question="Who owes the most?"):
    """An exchange whose one `find` returned `findings`: (id, freshness[, more fields])."""
    from shuttle.session.model import Exchange

    data = {
        "status": "found",
        "findings": [
            {"finding_id": f[0], "freshness": {"status": f[1]}, "kind": "finding",
             "question": question, **(f[2] if len(f) > 2 else {})}
            for f in findings
        ],
    }  # fmt: skip
    exchange = Exchange(who="a", question=question)
    exchange.steps.append(Step("find", {"question": question}, data))
    return exchange


def test_the_default_supersedes_needs_exactly_one_matching_conclusion_out_of_date():
    q = "Who owes the most?"
    note = {"question": q}
    assert default_supersedes(_flagged(("f1", "rows_changed")), note) == "f1"
    assert default_supersedes(_flagged(("f1", "rows_changed")), {}) == "f1"
    # an `ask` miss lists them in short, with the bare status
    miss = _flagged(question=q)
    miss.steps[0] = Step("ask", {"question": q}, {"status": "not_in_memory", "findings": [
        {"finding_id": "f1", "freshness": "rows_changed", "kind": "finding"}]})  # fmt: skip
    assert default_supersedes(miss, note) == "f1"
    # the agent's own choice stands
    assert default_supersedes(_flagged(("f1", "rows_changed")), {**note, "supersedes": "f9"}) == ""
    # nothing out of date, two out of date, one already replaced by a later conclusion
    assert default_supersedes(_flagged(("f1", "supported")), note) == ""
    assert default_supersedes(_flagged(("f1", "rows_changed"), ("f2", "rows_changed")), note) == ""
    gone = _flagged(("f1", "rows_changed", {"superseded_by": ["f3"]}))
    assert default_supersedes(gone, note) == ""
    # another kind, another question
    assert default_supersedes(_flagged(("f1", "rows_changed")), {"kind": "dead_end"}) == ""
    assert default_supersedes(_flagged(("f1", "rows_changed")), {"question": "Who paid?"}) == ""
    # a note of this exchange already replaced it: a second note does not replace it again
    done = _flagged(("f1", "rows_changed"))
    done.steps.append(Step("note", {}, {"status": "noted", "supersedes": ["f1"]}))
    assert default_supersedes(done, note) == ""
    # a failed note replaced nothing: the retry still gets it
    failed = _flagged(("f1", "rows_changed"))
    failed.steps.append(Step("note", {"supersedes": "f1"}, None, "Error: not kept", True))
    assert default_supersedes(failed, note) == "f1"


def test_the_tour_runs_step_by_step_and_picks_the_correction_that_fits(toolbox):
    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", "worked out and taught"),
            TourStep("why", look_for="the path"),
            TourStep(
                "correct",
                who="you",
                look_for="one correction",
                when=(("AUTHORED", "wrong author"),),
            ),
        ),
    )
    agent = Agent(*teach_files(), [say("Nothing to change.")])
    shell, printed = shell_for(toolbox, agent, tour=tour)
    assert shell.who == "agent-a"
    shell.handle("/tour")
    assert printed[0].startswith("> 1. agent-a asks: Which files did ada touch?")
    assert shell.handle("") and "step 1 of 3: worked out and taught" in printed
    shell.handle("")
    assert "step 2 of 3: the path" in printed
    shell.handle("")
    assert "wrong author" in agent.seen[-1][0]["content"]
    shell.handle("")
    assert printed[-1] == "No suggested step left. Type a question of your own, or /quit."


def test_the_session_stops_asking_at_its_budget(toolbox):
    shell, printed = shell_for(toolbox, Agent(*teach_files(), cost=0.3), budget_usd=1.0)
    shell.handle(FILES)
    assert shell.spent_usd == pytest.approx(1.2)
    shell.handle(PARAPHRASE)
    assert printed[-1].startswith("This session has spent $1.2000 of its $1.00 budget")
    assert len(shell.exchanges) == 1


def test_shipped_tours_are_well_formed():
    assert set(TOURS) == set(cli_try.DUMPS)
    kinds = {step.kind for step in COMPANY.steps}
    assert kinds == {"ask", "why", "correct", "change"}
    assert all(step.who and step.text for step in COMPANY.steps if step.kind == "ask")
    assert all(step.look_for for tour in TOURS.values() for step in tour.steps)
    assert COMPANY.change.name in CHANGES
    assert all(hasattr(Shell, f"do_{k}") for k in kinds - {"ask"})
    # the retail tour tells the same story under the company tour's five headings
    assert {step.kind for step in RETAIL.steps} == kinds
    assert all(step.who and step.text for step in RETAIL.steps if step.kind == "ask")
    headings = [heading for heading, _ in COMPANY.watch]
    assert [s.shows for s in RETAIL.steps] == sorted(
        (s.shows for s in RETAIL.steps), key=headings.index
    )
    assert {s.shows for s in RETAIL.steps} == set(headings) == set(dict(RETAIL.watch))
    assert RETAIL.change.name in CHANGES and len(RETAIL.more) == 3
    correct = next(s for s in RETAIL.steps if s.kind == "correct")
    assert correct.when and correct.when[0][0] in "any stored query"  # always applies
    # the page labels a command step with the tour's own words
    assert all(s.label for t in TOURS.values() for s in t.steps if s.kind in ("correct", "change"))
    for tour in TOURS.values():  # a question that repeats is asked by another agent
        asks = [s for s in tour.steps if s.kind == "ask"]
        assert len({s.who for s in asks}) >= 3 and tour.title and tour.more


# ------------------------------------------------------------------------------- the command


def args_for(tmp_path, *extra):
    return [
        "try",
        "--store",
        str(tmp_path / "commits.rl"),
        "--memory",
        str(tmp_path / "m.rl"),
        *extra,
    ]


def test_try_dry_run_says_what_it_would_use_and_writes_nothing(commits_path, tmp_path, capsys):
    assert main(args_for(tmp_path, "--dry-run")) == 0
    out = capsys.readouterr().out
    assert "claude-haiku-5-5 (Anthropic API)" in out and "Nothing was written" in out
    assert not (tmp_path / "m.rl").exists()


def test_try_without_keys_is_one_line_that_says_what_to_do(
    commits_path, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("SHUTTLE_ENV_FILE", "/dev/null")
    for name in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert main(args_for(tmp_path)) == 2
    err = capsys.readouterr().err.strip()
    # both keys are named, and the keyless command works from a fresh clone
    assert err.startswith(
        "shuttle: Missing ANTHROPIC_API_KEY (the agent), OPENROUTER_API_KEY (shuttle's judgments)."
    )
    assert "`uv run shuttle demo setup && uv run shuttle demo run`" in err
    assert "\n" not in err and not (tmp_path / "m.rl").exists()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert main(args_for(tmp_path)) == 2
    err = capsys.readouterr().err
    assert err.startswith("shuttle: Missing OPENROUTER_API_KEY (shuttle's judgments). Put it in")
    assert "ANTHROPIC_API_KEY" not in err
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert main(args_for(tmp_path)) == 2
    err = capsys.readouterr().err
    assert err.startswith("shuttle: Missing ANTHROPIC_API_KEY (the agent). Put it in")
    assert "OPENROUTER_API_KEY" not in err
    assert main(["try", "--store", str(tmp_path / "absent.rl")]) == 2
    assert "Relate store not found" in capsys.readouterr().err


def test_a_store_open_elsewhere_is_one_line(tmp_path):
    held = relate.connect(database=str(tmp_path / "busy.rl"))
    try:
        import subprocess
        import sys

        code = (
            "from shuttle.graph import connect\nfrom shuttle.errors import StoreError\n"
            f"try:\n    connect({str(tmp_path / 'busy.rl')!r}, read_only=False)\n"
            "except StoreError as e:\n    print(e)\n"
        )
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
    finally:
        held.close()
    assert "is open in another process" in out and "Stop the other shuttle process" in out
    assert len(out.strip().splitlines()) == 1
    with pytest.raises(StoreError, match="Relate store not found"):
        connect(tmp_path / "absent.rl")


def test_try_runs_a_session_from_typed_lines(commits_path, tmp_path, monkeypatch):
    monkeypatch.setenv("SHUTTLE_ENV_FILE", "/dev/null")
    lines = iter([FILES, "/memory", "/change", "/quit"])
    printed = []
    parsed = cli_try_args(args_for(tmp_path))
    cli_try._try(
        parsed,
        client=Agent(*teach_files()),
        provider_for=lambda ledger: FakeProvider(decide),
        read=lambda prompt: next(lines),
        out=printed.append,
    )
    text = "\n".join(printed)
    assert "it is empty" in text and "taught the query to the memory" in text
    assert "1 stored query:" in text
    assert "Your store is opened read-only and is never written." in text
    assert "1 question: $0.0040" in text and (tmp_path / "m.rl").exists()
    # a second session finds what the first one left
    printed.clear()
    cli_try._try(
        parsed,
        client=Agent(),
        provider_for=lambda ledger: FakeProvider(decide),
        read=lambda prompt: "/quit",
        out=printed.append,
    )
    assert any("it already holds 1 stored queries and 0 conclusions" in line for line in printed)


def cli_try_args(argv):
    from shuttle.cli import _parser

    return _parser().parse_args(argv)


def test_try_builds_a_working_copy_of_the_shipped_data_and_fresh_resets_it(tmp_path, monkeypatch):
    from shuttle.demo.setup import data_dir

    monkeypatch.setenv("SHUTTLE_ENV_FILE", "/dev/null")
    data = tmp_path / "data"
    data.mkdir()
    (data / "company-small.jsonl.gz").write_bytes(
        (data_dir() / "company-small.jsonl.gz").read_bytes()
    )
    run = lambda *extra: cli_try._try(  # noqa: E731
        cli_try_args(["try", "--data-dir", str(data), "--tour", *extra]),
        client=Agent(),
        provider_for=lambda ledger: FakeProvider(decide),
        out=lambda line: None,
    )
    with pytest.raises(IndexError):  # the scripted agent has no turns: the first step asks it
        run()
    store, memory = data / "live" / "company.rl", data / "live" / "company-memory.rl"
    assert store.exists() and memory.exists()
    conn = connect(store, read_only=False)
    conn.execute("MATCH (i:Invoice) SET i.status = 'paid'")
    conn.close()
    with pytest.raises(IndexError):
        run("--fresh")
    conn = connect(store)
    assert conn.execute("MATCH (i:Invoice {status: 'overdue'}) RETURN count(i) AS n").data()[0]["n"]
    conn.close()


def test_a_stored_query_whose_rows_change_is_served_once_at_low_trust_then_retired(billing):
    q = "Who owes us money?"
    teach = [
        [use("run", query=OVERDUE, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("Acme and Birch.")],
    ]
    run_exchange(Agent(*teach), billing, "agent-a", q)
    assert billing.call("ask", {"question": "Who owes money?"}, "agent-b").data["trust"] == "medium"
    billing.change_data(CHANGES["pay_largest_overdue"])
    served = billing.call("ask", {"question": "Who owes money?"}, "agent-b")
    assert served.status == "answered" and served.data["trust"] == "low"
    detail = "\n".join(narrate.step_lines(served)[2])
    assert "returned other rows the last time it ran" in detail and "answer (" not in detail
    assert billing.call("ask", {"question": "Who owes money?"}, "agent-c").status == (
        "not_in_memory"
    )
    held = live.summary(billing.ledger.conn)["queries"]
    assert [q["contradictions"] for q in held] == [1]
    listed = narrate.memory_lines(live.summary(billing.ledger.conn), "m.rl")
    assert any("not served (its rows differed between two runs)" in line for line in listed)


RETAIL_DATA = """
CREATE (a:Customer {CustomerID: '101'}), (b:Customer {CustomerID: '102'}),
       (uk:Country {Country: 'United Kingdom'}), (nl:Country {Country: 'Netherlands'}),
       (p:Product {StockCode: '85123A', Description: 'WHITE HANGING HEART'}),
       (q:Product {StockCode: 'POST', Description: 'POSTAGE'}),
       (i1:Invoice {Invoice: '500001', InvoiceDate: datetime('2011-09-01T10:00:00')}),
       (i2:Invoice {Invoice: '500002', InvoiceDate: datetime('2011-09-02T10:00:00')}),
       (i3:Invoice {Invoice: '500003', InvoiceDate: datetime('2011-09-03T10:00:00')}),
       (c1:Invoice {Invoice: 'C500004', InvoiceDate: datetime('2011-09-04T10:00:00')}),
       (a)-[:PLACED]->(i1), (a)-[:PLACED]->(i2), (b)-[:PLACED]->(i3), (b)-[:PLACED]->(c1),
       (i1)-[:SHIPPED_TO]->(nl), (i2)-[:SHIPPED_TO]->(nl), (i3)-[:SHIPPED_TO]->(uk),
       (c1)-[:SHIPPED_TO]->(uk),
       (i1)-[:CONTAINS {Quantity: 100, Price: 2.5}]->(p),
       (i1)-[:CONTAINS {Quantity: 1, Price: 18.0}]->(q),
       (i2)-[:CONTAINS {Quantity: 10, Price: 2.5}]->(p),
       (i3)-[:CONTAINS {Quantity: 40, Price: 2.5}]->(p),
       (c1)-[:CONTAINS {Quantity: -4, Price: 2.5}]->(p)
"""
CANCELLED = (
    "MATCH (c:Customer)-[:PLACED]->(i:Invoice) RETURN c.CustomerID AS customer, "
    "count(i) AS invoices, sum(CASE WHEN i.Invoice STARTS WITH 'C' THEN 1 ELSE 0 END) AS "
    "cancelled ORDER BY customer"
)


@pytest.fixture
def retail(tmp_path):
    path = tmp_path / "retail.rl"
    conn = relate.connect(database=str(path))
    conn.execute(RETAIL_DATA)
    conn.close()
    box = Toolbox(path, tmp_path / "memory.rl", lambda ledger: FakeProvider(decide))
    yield box
    box.close()


def test_the_retail_change_cancels_the_top_customers_largest_order(retail):
    said = retail.change_data(CHANGES["cancel_largest_order"])
    assert said == (
        "customer 101 cancelled order 500001 (268.00, 2 lines); the data now holds "
        "cancellation invoice C500005"
    )
    lines = (
        "MATCH (c:Customer {CustomerID: '101'})-[:PLACED]->(i:Invoice {Invoice: 'C500005'})"
        "-[r:CONTAINS]->(p:Product), (i)-[:SHIPPED_TO]->(k:Country) "
        "RETURN p.StockCode AS code, r.Quantity AS q, r.Price AS price, k.Country AS country, "
        "toString(i.InvoiceDate) AS at ORDER BY code"
    )
    step = retail.call("run", {"query": lines})
    assert [row[:4] for row in step.data["rows"]] == [
        ["85123A", -100, 2.5, "Netherlands"],
        ["POST", -1, 18.0, "Netherlands"],
    ]
    assert step.data["rows"][0][4].startswith("2011-09-02T10:00")  # a day after the order
    # cancelling again takes the same customer's next order, under the next number
    assert "cancelled order 500002" in retail.change_data(CHANGES["cancel_largest_order"])
    assert (
        "C500006"
        in retail.call("run", {"query": CANCELLED.replace("count(i)", "max(i.Invoice)")}).text
    )
    assert retail.change_data(CHANGES["cancel_largest_order"]) == (
        "nothing changed: the top customer has no order left to cancel"
    )


def test_a_retail_conclusion_is_flagged_after_the_change_and_numbers_are_tidied(retail):
    q = "Which customers cancel most?"
    share = "17.857142857142858"
    agent = Agent(
        [use("run", query=CANCELLED, question=q)],
        [use("run", query=CANCELLED + " LIMIT 5", question=q)],
        lambda m: [
            use(
                "note",
                text=f"102 cancels {share}% of its invoices; 101 none.",
                title="Cancellations of the top customers",
                question=q,
                answer_ids=[result_of(m)["answer_id"]],
            )
        ],
        [say(f"102 cancels the most: {share}% of its invoices.")],
        [use("find", question=q)],
        [say("It changed.")],
    )
    shell, printed = shell_for(retail, agent, working_copy=True, tour=RETAIL)
    shell.ask("risk-a", q)
    text = "\n".join(printed)
    assert "102 cancels the most: 17.8571% of its invoices." in text  # the answer, tidied
    assert "102 cancels 17.8571% of its invoices" in text  # the stored conclusion, tidied
    assert share not in text
    printed.clear()
    shell.handle("/change")
    assert any("customer 101 cancelled order 500001" in line for line in printed)
    shell.ask("risk-b", q)
    text = "\n".join(printed)
    assert "CHANGED: the data is not what it was when this was written" in text
    assert "17.8571%" in text and share not in text


def test_the_memory_graph_shows_a_conclusion_with_tidy_numbers():
    from shuttle.session import graphview

    graph = {
        "nodes": [
            {
                "label": "Finding",
                "id": "f",
                "text": "share 0.17857142857142858",
                "steps": ["sum 10698.800000000001"],
            },
            {"label": "Question", "id": "q", "text": "share 0.17857142857142858?"},
        ],
        "edges": [],
    }
    tidied = graphview.tidied(graph)
    assert tidied["nodes"][0]["text"] == "share 0.1786"
    assert tidied["nodes"][0]["steps"] == ["sum 10,698.80"]
    assert tidied["nodes"][1] == graph["nodes"][1]  # only conclusions are rewritten
    assert graph["nodes"][0]["text"] == "share 0.17857142857142858"  # the input is left alone


def test_the_agent_is_told_the_date_the_session_started(toolbox):
    from shuttle.session import prompts

    agent = Agent([say("ada touched two files.")])
    shell, _ = shell_for(toolbox, agent, today=dt.date(2031, 2, 3))
    shell.ask("agent-a", FILES)
    assert agent.systems[-1] == (
        prompts.SYSTEM,
        "Today's date is 2031-02-03. Use it only when the question depends on the date, for "
        "words such as today, current, this year or recent.",
    )
    # the date goes after the prompt-cache marker: the cached prefix stays the same every day
    from shuttle.providers.agent import system_blocks

    blocks = system_blocks(agent.systems[-1])
    assert blocks[0] == {
        "type": "text", "text": prompts.SYSTEM, "cache_control": {"type": "ephemeral"}
    }  # fmt: skip
    assert blocks[1] == {"type": "text", "text": agent.systems[-1][1]}
    # without a date given, the system clock's at the start; the bare prompt carries none
    assert Shell(toolbox, agent).today == dt.date.today()
    assert "Today's date" not in prompts.SYSTEM
    assert run_exchange.__kwdefaults__["system"] == prompts.SYSTEM


def test_the_prepared_change_pays_the_largest_overdue_balance(billing):
    said = billing.change_data(CHANGES["pay_largest_overdue"])
    assert said.startswith("Acme paid its 2 overdue invoices (500.00)")
    assert billing.change_data(CHANGES["pay_largest_overdue"]).startswith(
        "Birch paid its 1 overdue"
    )
    assert billing.change_data(CHANGES["pay_largest_overdue"]) == (
        "nothing changed: no invoice is overdue"
    )
    # the session still reads the data afterwards
    step = billing.call("run", {"query": "MATCH (i:Invoice {status: 'paid'}) RETURN count(i) AS n"})
    assert step.data["rows"] == [[4]]


def test_the_recorded_replay_page_never_asks_live_because_keys_are_set(
    tmp_path, monkeypatch, capsys
):
    from shuttle import cli_ui
    from shuttle.explorer import server

    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    stand_in = server.Explorer(
        (server.StoreRef("memory", "m", tmp_path / "m.rl", tmp_path / "d.rl"),)
    )
    monkeypatch.setattr(cli_ui, "_demo_store", lambda args: (tmp_path, tmp_path / "d.rl"))
    monkeypatch.setattr(cli_ui, "tour_explorer", lambda *a: stand_in)
    monkeypatch.setattr(cli_ui, "_demo_questions", lambda path: [])
    args = cli_try_args(["ui", "--demo"])
    from shuttle.config import load_settings

    explorer = cli_ui._explorer(args, load_settings(), tmp_path)
    assert explorer.live is not None and not explorer.live.enabled
    assert explorer.live.why_off().startswith("This is the recorded replay")


# ------------------------------------------------------------------------------- the agent client


class _Messages:
    def __init__(self, outcome):
        self.outcome, self.requests = outcome, []

    def create(self, **request):
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class _Sdk:
    def __init__(self, outcome):
        self.messages = _Messages(outcome)
        self.models = type("M", (), {"retrieve": lambda _self, model: self.messages.create()})()


class _Usage:
    input_tokens, output_tokens = 10, 20
    cache_read_input_tokens, cache_creation_input_tokens = 1000, 0


class _Message:
    stop_reason, model, usage = "tool_use", "claude-haiku-5-5", _Usage()

    def to_dict(self, mode="json"):
        return {"content": [{"type": "tool_use", "id": "t", "name": "ask", "input": {}}]}


def test_the_agent_request_is_laid_out_for_prompt_caching():
    sdk = _Sdk(_Message())
    reply = AnthropicAgent("unused", client=sdk).reply(
        "the system prompt", [{"name": "ask"}], [{"role": "user", "content": "q"}]
    )
    request = sdk.messages.requests[0]
    assert request["system"] == [
        {"type": "text", "text": "the system prompt", "cache_control": {"type": "ephemeral"}}
    ]
    assert request["model"] == "claude-haiku-5-5" and request["tools"] == [{"name": "ask"}]
    assert request["output_config"] == {"effort": "low"}
    assert "temperature" not in request and "tool_choice" not in request
    assert reply.stop_reason == "tool_use" and reply.content[0]["name"] == "ask"
    assert reply.usage.cache_read_input_tokens == 1000
    assert reply.cost_usd == pytest.approx((10 * 0.10 + 1000 * 0.01 + 20 * 0.50) / 1e6)


def test_agent_api_errors_become_one_line_that_says_what_to_do():
    import anthropic

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def status(cls, code, message):
        return cls(message, response=httpx.Response(code, request=request), body=None)

    def raised(error):
        with pytest.raises(ProviderError) as caught:
            AnthropicAgent("unused", client=_Sdk(error)).reply("s", [], [])
        assert "\n" not in str(caught.value)
        return caught.value

    rejected = raised(status(anthropic.AuthenticationError, 401, "invalid x-api-key"))
    assert (
        str(rejected) == "Anthropic rejected the key in ANTHROPIC_API_KEY: check the value in .env"
    )
    broke = raised(
        status(anthropic.BadRequestError, 400, "Your credit balance is too low to access the API")
    )
    assert isinstance(broke, QuotaError) and "credit balance is too low" in str(broke)
    denied = raised(status(anthropic.PermissionDeniedError, 403, "model not allowed"))
    assert "may not use claude-haiku-5-5 (HTTP 403)" in str(denied)
    limited = raised(status(anthropic.PermissionDeniedError, 403, "workspace usage limit reached"))
    assert isinstance(limited, QuotaError)
    assert "rate limit" in str(raised(status(anthropic.RateLimitError, 429, "slow down")))
    assert "could not reach" in str(raised(anthropic.APIConnectionError(request=request)))
    with pytest.raises(ProviderError, match="rejected the key"):
        AnthropicAgent("u", client=_Sdk(status(anthropic.AuthenticationError, 401, "no"))).check()


# ------------------------------------------------------------------------------- the page


def web_session(commits_path, tmp_path, agent, tour=None):
    from shuttle.session import web

    session = web.WebSession(facts={"model": "scripted", "memory_path": "m.rl"})
    session.open(
        lambda emit: web.WebShell(
            Toolbox(commits_path, tmp_path / "web.rl", lambda ledger: FakeProvider(decide)),
            agent,
            tour=tour,
            emit=emit,
        )
    )
    return session


def wait(session):
    import time

    for _ in range(400):
        if not session.state()["busy"]:
            return session.state()
        time.sleep(0.01)
    raise AssertionError("the session stayed busy")


def test_the_page_session_sends_the_same_steps_as_events(commits_path, tmp_path):
    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", "worked out and taught", shows="First"),
            TourStep("ask", PARAPHRASE, "agent-b", "from memory", shows="Again"),
            TourStep("why", look_for="the path", shows="Again"),
        ),
        more=("How many commits?",),
    )
    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
        [say("Two files.")],
    )
    session = web_session(commits_path, tmp_path, agent, tour)
    try:
        start = session.state()
        assert start["error"] == "" and start["next_step"] == 0 and not start["busy"]
        assert [s["shows"] for s in start["steps"]] == ["First", "Again", "Again"]
        assert start["more"] == ["How many commits?"] and start["memory"]["queries"] == 0
        assert start["memory_path"] == "m.rl" and not start["can_why"]
        things = {t["name"]: t for t in start["shape"]["things"]}
        assert "path" in things["File"]["fields"] and things["Commit"]["count"] > 0
        assert {"from": "Author", "type": "AUTHORED", "to": "Commit"}.items() <= (
            next(link for link in start["shape"]["links"] if link["type"] == "AUTHORED").items()
        )

        assert session.do("next") == ""
        first = wait(session)
        kinds = [e["t"] for e in first["events"]]
        # the session's own events, as before; `data` and `memory` events for the two graphs
        # run between them (see the graph tests below)
        assert [k for k in kinds if k not in ("data", "memory", "doing")] == [
            "intro", "question", "step", "step", "step", "step", "answer", "closing"
        ]  # fmt: skip
        assert kinds[0] == "memory" and first["events"][0]["start"]
        steps = [e for e in first["events"] if e["t"] == "step"]
        ran = steps[2]
        assert ran["did"] == "wrote a query and ran it on the data" and ran["outcome"] == "2 rows"
        assert ran["query"].startswith("MATCH (a:Author") and ran["rows"] == [
            ["src/app.py"],
            ["src/db.py"],
        ]
        assert ran["columns"] == ["path"] and ran["lines"] == []  # the query and rows are data
        miss = steps[0]
        assert "shortest path" in miss["relate"]["note"] and miss["relate"]["count"] > 0
        assert any("SHORTEST" in line for line in miss["relate"]["lines"])
        closing = first["events"][-1]
        assert closing["source"] == WORKED_OUT and closing["can_why"] and closing["can_correct"]
        assert first["memory"]["queries"] == 1 and first["memory"]["stored"][0]["state"] == "served"
        assert [p["label"] for p in first["memory"]["grown"]] == ["", f"agent-a: {FILES}"]

        # only what is new is sent again
        assert session.state(after=first["next"])["events"] == []
        session.do("next")
        second = wait(session)
        new = session.state(after=first["next"])["events"]
        assert new[-1]["source"] == FROM_MEMORY and new[-1]["before"] is not None
        served = next(e for e in new if e["t"] == "step" and e["tool"] == "ask")
        assert served["row_count"] == 2 and served["lines"][0].startswith("The stored query for")
        assert second["memory"]["stored"][0]["agents"] == ["agent-b"]

        session.do("next")
        third = wait(session)
        why = session.state(after=second["next"])["events"][-1]
        assert why["t"] == "why" and why["path"]["question"] == PARAPHRASE
        assert why["path"]["stored"] and why["path"]["written_for"] == FILES
        assert why["path"]["written_by"] == "agent-a" and "File.path" in why["path"]["fields"]
        assert any("verified" in e for e in why["path"]["evidence"])
        assert third["next_step"] == 3 and third["spent"] == pytest.approx(0.006)

        # refusals are said, not queued
        assert session.do("ask", "x", "  ") == "type a question first"
        assert session.do("drop") == "unknown action 'drop'"
    finally:
        session.close()


def test_more_to_try_rides_the_state_and_marks_what_each_question_did(commits_path, tmp_path):
    tour = Tour(
        "commits",
        "a test",
        (TourStep("ask", "How many commits?", "agent-b", "first", shows="First"),),
        tries=(
            Try("New", FILES, "agent-a"),
            Try("Other words", PARAPHRASE, "agent-a", after=FILES, short="ada's files"),
            Try("Other value", "Which files did bob touch?", "agent-c", after="How many commits?"),
        ),
    )
    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
        [say("Two files.")],
    )
    session = web_session(commits_path, tmp_path, agent, tour)
    try:
        start = session.state()["tries"]
        assert [t["heading"] for t in start["items"]] == ["New", "Other words", "Other value"]
        assert (start["ran"], start["from_memory"]) == (0, 0)
        new, words, value = start["items"]
        assert new["ready"] and new["hint"] == "" and new["result"] is None
        # what it depends on was not asked yet: dimmed, with a hint naming it
        assert not words["ready"] and words["hint"] == "after: ada's files"
        assert not value["ready"] and value["hint"] == "after: step 1"
        # never the asker of the tour step it depends on, nor the asker of the row before it
        # (Run all asks the rows in order: that one would be a follow-up)
        assert value["who"] not in ("agent-b", words["who"])

        session.do("ask", new["who"], FILES)
        after = wait(session)["tries"]
        assert after["items"][0]["result"]["verdict"] == "Worked out now"
        assert after["items"][0]["result"]["who"] == "agent-a"
        words = after["items"][1]
        # ready now, and asked by someone other than agent-a, who taught it
        assert words["ready"] and words["hint"] == "" and words["who"] != "agent-a"

        session.do("ask", words["who"], PARAPHRASE)
        done = wait(session)["tries"]
        assert done["items"][1]["result"]["verdict"] == "From memory"
        assert isinstance(done["items"][1]["result"]["seconds"], float)
        assert (done["ran"], done["from_memory"]) == (2, 1)
    finally:
        session.close()


def test_the_page_server_is_local_json_only_and_reports_a_failed_start(commits_path, tmp_path):
    import threading
    import urllib.error
    import urllib.request

    from shuttle.session import web

    def call(server, path, body=None, headers=None):
        url = f"http://127.0.0.1:{server.server_address[1]}{path}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    agent = Agent([say("I cannot tell.")], [{"type": "stop", "reason": "refusal"}])
    session = web_session(commits_path, tmp_path, agent)
    server = web.make_server(session, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = call(server, "/")
        assert status == 200 and b"shuttle: live session" in body and b"Suggested steps" in body
        assert call(server, "/api/state", headers={"Host": "evil.example"})[0] == 403
        assert call(server, "/api/do", {"action": "ask"}, {"Content-Type": "text/plain"})[0] == 403
        json_type = {"Content-Type": "application/json"}
        status, body = call(server, "/api/do", {"action": "ask", "text": ""}, json_type)
        assert status == 409 and json.loads(body)["error"] == "type a question first"
        assert (
            call(server, "/api/do", {"action": "ask", "who": "me", "text": FILES}, json_type)[0]
            == 202
        )
        state = wait(session)
        assert state["who"] == "me" and state["events"][1] == {
            "t": "question",
            "who": "me",
            "text": FILES,
        }
        assert state["events"][-1]["t"] == "closing"
        # a model that declines is said on the page; the session goes on
        session.do("ask", "me", FILES)
        assert wait(session)["events"][-1]["failure"] == "the model declined to answer"
        assert call(server, "/nothing")[0] == 404
    finally:
        server.shutdown()
        server.server_close()
        session.close()

    failed = web.WebSession(error="Missing ANTHROPIC_API_KEY (the agent). Put it in .env")
    assert failed.state()["error"].startswith("Missing ANTHROPIC_API_KEY")
    assert failed.do("next").startswith("Missing ANTHROPIC_API_KEY")
    failed.close()
    busy = web.WebSession()  # a store that cannot be opened is a failed start, said on the page
    busy.open(lambda emit: connect(tmp_path / "absent.rl"))
    assert "Relate store not found" in busy.state()["error"]
    busy.close()


def data_sets(commits_path, support_path, tmp_path, first_agent, budget=1.0, hold=None):
    """The page's two data sets: commits (open) and support (opened on the first switch)."""
    from shuttle.session import web

    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", "worked out", shows="First"),
            TourStep("ask", PARAPHRASE, "agent-b", "from memory", shows="Again"),
        ),
    )
    first = web_session(commits_path, tmp_path, first_agent, tour)
    opened = []

    def opener(name):
        opened.append(name)
        other = Tour("support", "another test", (TourStep("ask", "How many tickets?", "s-a", "x"),))

        def build(emit):
            if hold is not None:
                hold.wait(5)
            box = Toolbox(
                support_path, tmp_path / "support-memory.rl", lambda ledger: FakeProvider(decide)
            )
            return web.WebShell(box, Agent([say("Two tickets.")]), tour=other, emit=emit)

        return {"model": "scripted", "data_title": "the support data"}, build

    sets = web.DataSets(
        first,
        "commits",
        names=("commits", "support"),
        titles={"commits": "Commits", "support": "Support"},
        opener=opener,
        budget=budget,
    )
    return sets, opened


def settle(sets):
    import time

    for _ in range(600):
        state = sets.state()
        if not state["busy"] and not state["loading"]:
            return state
        time.sleep(0.01)
    raise AssertionError("the page stayed busy")


def test_the_page_switches_data_sets_and_each_keeps_its_own_state(
    commits_path, support_path, tmp_path
):
    from shuttle.graph import Ledger

    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
        [say("Two files.")],
    )
    sets, opened = data_sets(commits_path, support_path, tmp_path, agent, budget=0.5)
    try:
        start = sets.state()
        assert start["data"] == "commits" and start["loading"] == "" and opened == []
        assert [(d["name"], d["title"], d["open"]) for d in start["data_sets"]] == [
            ("commits", "Commits", True),
            ("support", "Support", False),
        ]
        assert sets.do("next") == ""
        before = settle(sets)
        assert before["done"] == [0] and before["memory"]["queries"] == 1
        log = len(before["events"])

        assert sets.do("switch", "", "nowhere").startswith("there is no data set")
        assert sets.do("switch", "", "support") == ""
        there = settle(sets)
        # its own tour, memory and event log; the spend and the budget are the page's
        assert there["data"] == "support" and opened == ["support"]
        assert there["data_title"] == "the support data" and there["steps"][0]["who"] == "s-a"
        assert there["memory"]["queries"] == 0 and there["done"] == []
        assert not any(e["t"] == "question" for e in there["events"])
        assert there["spent"] == pytest.approx(before["spent"]) and there["budget"] == 0.5
        assert sets.current.shell.budget_usd == pytest.approx(0.5 - before["spent"])
        sets.do("next")
        asked = settle(sets)
        assert asked["spent"] == pytest.approx(before["spent"] + 0.001)

        assert sets.do("switch", "", "commits") == ""  # opened before: at once
        back = sets.state()
        assert back["data"] == "commits" and opened == ["support"]
        assert back["done"] == [0] and back["next_step"] == 1
        assert back["memory"]["queries"] == 1 and len(back["events"]) == log
        assert back["shelf"] == before["shelf"]
        assert back["spent"] == pytest.approx(asked["spent"])
        # and it goes on where it was: step 2 comes from the memory step 1 taught
        sets.do("next")
        assert settle(sets)["events"][-1]["source"] == FROM_MEMORY
    finally:
        sets.close()
    # every data set's files are closed: they open again
    for path in (tmp_path / "web.rl", tmp_path / "support-memory.rl"):
        Ledger.open(path).close()


def test_the_page_refuses_a_switch_while_a_question_runs(commits_path, support_path, tmp_path):
    import threading

    gate = threading.Event()

    def slow(messages):
        gate.wait(5)
        return [say("Done.")]

    hold = threading.Event()
    sets, opened = data_sets(commits_path, support_path, tmp_path, Agent(slow), hold=hold)
    try:
        assert sets.do("ask", "agent-a", FILES) == ""
        assert "still working" in sets.do("switch", "", "support")
        gate.set()
        settle(sets)
        assert sets.state()["data"] == "commits" and opened == []
        assert sets.do("switch", "", "support") == ""
        # while a data set loads, nothing else is taken
        loading = sets.state()
        assert loading["loading"] == "support" and loading["data"] == "commits"
        assert "still loading" in sets.do("ask", "agent-a", FILES)
        assert "still loading" in sets.do("switch", "", "commits")
        hold.set()
        assert settle(sets)["data"] == "support"
    finally:
        sets.close()


def test_a_data_set_that_cannot_open_is_said_and_the_page_stays(commits_path, tmp_path):
    from shuttle.errors import StoreError
    from shuttle.session import web

    first = web_session(commits_path, tmp_path, Agent())

    def opener(name):
        def build(emit):
            raise StoreError("Relate store not found: elsewhere.rl")

        return {}, build

    sets = web.DataSets(first, "commits", names=("commits", "x"), opener=opener)
    try:
        assert sets.do("switch", "", "x") == ""
        state = settle(sets)
        assert state["data"] == "commits" and "not found" in state["switch_error"]
    finally:
        sets.close()
    single = web.DataSets(web_session(commits_path, tmp_path / "b", Agent()), "commits")
    try:  # without an opener (--store, --memory) there is nothing to switch to
        assert single.state()["data_sets"] == [] and single.do("switch", "", "x")
    finally:
        single.close()


def test_try_web_starts_the_page_or_says_on_it_why_not(commits_path, tmp_path, monkeypatch):
    monkeypatch.setenv("SHUTTLE_ENV_FILE", "/dev/null")
    for name in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    seen, printed = {}, []

    def serve(server):
        import urllib.request

        url = f"http://127.0.0.1:{server.server_address[1]}/api/state"
        import threading

        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with urllib.request.urlopen(url, timeout=5) as reply:
            seen.update(json.loads(reply.read()))
        server.shutdown()

    argv = args_for(tmp_path, "--web", "--port", "0")
    cli_try._try(
        cli_try_args(argv),
        client=Agent(),
        provider_for=lambda ledger: FakeProvider(decide),
        serve=serve,
        out=printed.append,
    )
    assert seen["error"] == "" and seen["model"] == "claude-haiku-5-5" and not seen["working_copy"]
    assert seen["memory"]["queries"] == 0 and seen["shape"]["things"]
    assert seen["data_sets"] == []  # a store of your own: no data-set switch
    assert printed[0].startswith("shuttle try: the live session is at http://127.0.0.1:")
    # without keys the page is served and says what the terminal says
    seen.clear(), printed.clear()
    cli_try._try(cli_try_args(argv), serve=serve, out=printed.append)
    assert seen["error"].startswith("Missing ANTHROPIC_API_KEY (the agent), OPENROUTER_API_KEY")
    assert printed[0] == f"shuttle: {seen['error']}" and "steps" not in seen


def test_the_page_hears_a_failure_mid_question_and_the_session_goes_on(commits_path, tmp_path):
    import threading

    from shuttle.errors import ProviderError

    gate = threading.Event()

    def out_of_credit(messages):
        gate.wait(5)
        raise ProviderError("ANTHROPIC_API_KEY: the account is out of credit.")

    agent = Agent(out_of_credit, *teach_files())
    session = web_session(commits_path, tmp_path, agent)
    try:
        assert session.do("ask", "agent-a", FILES) == ""
        # one question at a time: a second click while the agent works is refused, not queued
        assert "still working" in session.do("ask", "agent-b", PARAPHRASE)
        gate.set()
        failed = wait(session)
        errors = [e for e in failed["events"] if e["t"] == "error"]
        assert [e["text"] for e in errors] == ["ANTHROPIC_API_KEY: the account is out of credit."]
        assert failed["memory"]["queries"] == 0

        assert session.do("ask", "agent-a", FILES) == ""  # the server and the memory go on
        after = wait(session)
        assert after["events"][-1]["t"] == "closing" and after["memory"]["queries"] == 1
        assert session.do("change") == ""  # no working copy here: said in the stream, no write
        said = wait(session)["events"][-1]
        assert said["t"] == "change" and not said["applied"]
        assert "only runs on the session's own copy" in " ".join(said["lines"])
    finally:
        session.close()


# ------------------------------------------------------------------------------- the graphs


def test_statements_on_the_data_are_kept_and_the_connection_stays_a_relate_connection(tmp_path):
    from shuttle.graph.store import Connection
    from shuttle.graph.trace import watch

    conn = relate.connect(database=str(tmp_path / "t.rl"))
    heard = []
    seen = watch(conn, heard.append)
    assert isinstance(conn, Connection)  # code that checks the type still takes it
    conn.execute("CREATE (:Thing {name: $name})", {"name": "a"})
    cursor = conn.cursor()
    cursor.execute("MATCH (t:Thing) WHERE t.name = $name RETURN t.name AS name", {"name": "a"})
    assert cursor.fetchall()[0]["name"] == "a"
    assert [s.text.split()[0] for s in heard] == ["CREATE", "MATCH"] and heard == seen.log
    assert heard[1].values == (("name", "a"),) and heard[1].params == ("name",)
    assert len(seen.take()) == 2 and seen.take() == []
    conn.close()


def test_a_step_carries_the_statements_it_ran_on_the_data(toolbox):
    heard = []
    toolbox.on_data = lambda statement, tool: heard.append((tool, statement.text))
    ran = toolbox.call("run", {"query": FILES_QUERY, "question": FILES}, "agent-a")
    assert [" ".join(s.text.split()) for s in ran.data_statements] == [FILES_QUERY]
    assert heard == [("run", FILES_QUERY)]
    taught = toolbox.call("remember", {"answer_id": ran.data["answer_id"]}, "agent-a")
    assert taught.data_statements and all(tool == "remember" for tool, _ in heard[1:])
    # the memory's own statements are kept apart from the data's
    assert not any("Author" in s.text for s in ran.statements)


def test_the_memory_graph_is_read_as_nodes_and_relationships_and_diffed(toolbox):
    from shuttle.session import graphview

    empty = live.memory_graph(toolbox.memory_conn)
    assert empty["nodes"] == [] and empty["edges"] == []
    ran = toolbox.call("run", {"query": FILES_QUERY, "question": FILES}, "agent-a")
    one = live.memory_graph(toolbox.memory_conn)
    labels = sorted(n["label"] for n in one["nodes"])
    assert labels == ["Agent", "Answer", "Query", "Question"]
    answer = next(n for n in one["nodes"] if n["label"] == "Answer")
    assert answer["id"] == ran.data["answer_id"] and answer["path"] == "agent"
    assert answer["row_count"] == 2 and answer["status"] == "answered"
    types = {(e["type"]) for e in one["edges"]}
    assert types == {"GOT", "ASKED_BY", "FROM_QUERY"}  # COMPILED_TO is left out
    assert {"start": answer["id"], "type": "ASKED_BY", "end": "agent:agent-a"} in one["edges"]

    first = graphview.memory_diff(empty, one)
    assert len(first["add_nodes"]) == 4 and len(first["add_edges"]) == 3 and not first["change"]
    taught = toolbox.call("remember", {"answer_id": ran.data["answer_id"]}, "agent-a")
    two = live.memory_graph(toolbox.memory_conn)
    second = graphview.memory_diff(one, two)
    added = {n["label"] for n in second["add_nodes"]}
    assert added == {"Template", "Evidence"} and not second["change"]
    template = next(n for n in two["nodes"] if n["label"] == "Template")
    assert template["id"] == taught.data["template_id"] and template["served"] is True
    assert template["text"].startswith("MATCH (a:Author") and "File.path" in template["uses"]
    # what is not drawn is counted: the data's schema, held in the memory as a graph
    assert two["folded"].get("SchemaElement", 0) > 0 and "Answer" not in two["folded"]
    assert {e["type"] for e in second["add_edges"]} >= {"ABOUT", "APPROVED_FROM"}
    assert graphview.memory_diff(two, two) == {
        "add_nodes": [], "add_edges": [], "change": [], "folded": two["folded"]
    }  # fmt: skip

    # what a step read: ids in its result or its statements' parameters, and who called
    ids = [n["id"] for n in two["nodes"]]
    read = graphview.read_ids(taught, "agent-a", ids, added=[template["id"]])
    assert answer["id"] in read and "agent:agent-a" in read and template["id"] not in read
    assert graphview.used_ids(taught, read) == []  # teaching rests on nothing stored
    served = toolbox.call("ask", {"question": PARAPHRASE}, "agent-b")
    three = live.memory_graph(toolbox.memory_conn)
    read = graphview.read_ids(served, "agent-b", [n["id"] for n in three["nodes"]])
    assert graphview.used_ids(served, read) == [template["id"]] and template["id"] in read
    # a node that is still there with other properties is a change, not an addition
    older = {"nodes": [dict(template, served=False)], "edges": [], "folded": {}}
    assert graphview.memory_diff(older, two)["change"] == [template]


def test_the_page_gets_the_data_as_a_schema_and_each_statement_as_what_it_names(toolbox):
    from shuttle.graph.trace import Statement
    from shuttle.session import graphview, web

    schema = toolbox.graph.schema
    view = graphview.schema_view(schema)
    labels = {label["name"]: label for label in view["labels"]}
    assert labels["Commit"]["count"] > 0 and "path" in labels["File"]["fields"]
    assert {"type": "AUTHORED", "start": "Author", "end": "Commit"}.items() <= (
        next(link for link in view["links"] if link["type"] == "AUTHORED").items()
    )
    event = graphview.data_event(Statement(FILES_QUERY, 1.26), "run", schema)
    assert event["t"] == "data" and event["tool"] == "run" and event["kind"] == "query"
    assert [(t["kind"], t["name"]) for t in event["touched"]] == [
        ("label", "Author"),
        ("relationship", "AUTHORED"),
        ("label", "Commit"),
        ("relationship", "TOUCHED"),
        ("label", "File"),
    ]
    assert event["touched"][1] | {"kind": ""} == {
        "kind": "", "name": "AUTHORED", "start": "Author", "end": "Commit"
    }  # fmt: skip
    assert event["ms"] == 1.3 and event["written"] == []
    lookup = Statement(
        "MATCH (x:$($owner)) WHERE x[$property] IS NOT NULL RETURN DISTINCT x[$property]",
        0.5,
        ("owner", "property"),
        (("owner", "File"), ("property", "path")),
    )
    event = graphview.data_event(lookup, "ask", schema)
    assert event["kind"] == "lookup" and event["params"] == {"owner": "File", "property": "path"}
    assert event["touched"] == [{"kind": "label", "name": "File"}]
    write = Statement("MATCH (f:File {path: $p}) SET f.path = $q RETURN f.path", 2.0)
    event = graphview.data_event(write, "change", schema)
    assert event["kind"] == "write" and event["written"] == ["File"]
    # questions to offer: the tour's own first, then counts read off the schema
    assert web.examples(None, schema, limit=2)[0].startswith("How many ")
    tour = Tour("commits", "a test", (), more=("How many commits?",))
    offered = web.examples(tour, schema, limit=3)
    assert offered[0] == "How many commits?" and len(offered) == 3


def test_the_page_session_sends_what_each_step_did_to_the_two_graphs(commits_path, tmp_path):
    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", shows="First"),
            TourStep("ask", PARAPHRASE, "agent-b", shows="Again"),
            TourStep("why", shows="Again"),
        ),
        watch=(("First", "The data lights up."),),
    )
    agent = Agent(
        [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
        [say("Two files.")],
        *teach_files(),
        [use("ask", question=PARAPHRASE), use("find", question=PARAPHRASE)],
        [say("Two files.")],
    )
    session = web_session(commits_path, tmp_path, agent, tour)
    try:
        start = session.state()
        assert start["watch"] == {"First": "The data lights up."} and start["done"] == []
        assert start["schema"]["labels"] and start["examples"]
        assert [e["t"] for e in start["events"]] == ["memory"]
        assert start["events"][0]["start"] and start["events"][0]["add_nodes"] == []

        # any suggested step can be run, not only the next one
        assert session.do("step", "", "9") == "there is no suggested step '9'"
        assert session.do("step", "", "2") == ""
        out_of_order = wait(session)
        assert out_of_order["done"] == [1] and out_of_order["next_step"] == 0
        events = out_of_order["events"]
        assert next(e for e in events if e["t"] == "intro")["n"] == 2
        assert len([e for e in events if e["t"] == "closing"]) == 1

        assert session.do("next") == ""
        first = wait(session)
        assert first["done"] == [0, 1] and first["next_step"] == 2
        events = session.state(after=out_of_order["next"])["events"]
        order = [
            (e["t"], e.get("tool", "")) for e in events if e["t"] in ("data", "step", "memory")
        ]
        # a statement on the data is sent as it runs, before the step that ran it; every step
        # is followed by what it did to the memory graph
        assert order.index(("data", "run")) < order.index(("step", "run"))
        assert order.index(("step", "run")) + 1 == order.index(("memory", "run"))
        assert [kind for kind, _ in order if kind != "data"] == ["step", "memory"] * 4
        ran = next(e for e in events if e["t"] == "data" and e["tool"] == "run")
        assert ran["kind"] == "query" and [t["name"] for t in ran["touched"]] == [
            "Author", "AUTHORED", "Commit", "TOUCHED", "File"
        ]  # fmt: skip
        memory = {e["tool"]: e for e in events if e["t"] == "memory"}
        assert {n["label"] for n in memory["run"]["add_nodes"]} == {"Query", "Answer"}
        assert {n["label"] for n in memory["remember"]["add_nodes"]} == {"Template", "Evidence"}
        assert memory["remember"]["used"] == [] and memory["run"]["flagged"] == []
        taught = next(n for n in memory["remember"]["add_nodes"] if n["label"] == "Template")
        step = next(e for e in events if e["t"] == "step" and e["tool"] == "run")
        assert step["answer_id"] in {n["id"] for n in memory["run"]["add_nodes"]}

        session.do("step", "", "2")  # again: now it comes from memory
        second = wait(session)
        events = session.state(after=first["next"])["events"]
        served = next(e for e in events if e["t"] == "memory" and e["tool"] == "ask")
        assert served["used"] == [taught["id"]] and taught["id"] in served["read"]
        assert "agent:agent-b" in served["read"]
        assert "Answer" in {n["label"] for n in served["add_nodes"]}
        rerun = [e for e in events if e["t"] == "data" and e["kind"] == "query"]
        assert len(rerun) == 1 and rerun[0]["tool"] == "ask"  # the one stored query, run again
        assert events[-1]["source"] == FROM_MEMORY

        session.do("next")
        wait(session)
        events = session.state(after=second["next"])["events"]
        assert [e["t"] for e in events] == ["intro", "doing", "memory", "why"]
        assert events[1] == {"t": "doing", "tool": "why", "stage": "memory"}
        events = [e for e in events if e["t"] != "doing"]
        assert taught["id"] in events[1]["used"] and events[1]["add_nodes"] == []
        # the path `why` walked includes the query between the answer and its stored query
        drawn = [n for e in session.state()["events"] for n in e.get("add_nodes", [])]
        on_path = {n["label"] for n in drawn if n["id"] in events[1]["used"]}
        assert on_path >= {"Answer", "Query", "Template", "Question"}
    finally:
        session.close()


def test_the_retail_tour_runs_on_the_page_with_its_own_labels(retail, tmp_path):
    """The retail tour's command steps carry their own labels to the page, and the change,
    run as a suggested step, sends the data's schema as it is after the change."""
    from shuttle.session import web

    tour = Tour(
        "retail",
        "a test",
        tuple(s for s in RETAIL.steps if s.kind == "change"),
        RETAIL.change,
        watch=RETAIL.watch,
    )
    retail.close()  # the page opens its own toolbox on the same files
    session = web.WebSession(facts={"model": "scripted"})
    session.open(
        lambda emit: web.WebShell(
            Toolbox(retail.store, tmp_path / "web.rl", lambda ledger: FakeProvider(decide)),
            Agent(),
            tour=tour,
            emit=emit,
            working_copy=True,
        )
    )
    try:
        start = session.state()
        assert start["steps"][0]["label"] == "The top customer cancels an order"
        counts = lambda state: {l["name"]: l["count"] for l in state["schema"]["labels"]}  # noqa: E731,E741
        assert counts(start)["Invoice"] == 4
        session.do("next")
        after = wait(session)
        assert counts(after)["Invoice"] == 5  # the cancellation invoice is in the picture
        said = next(e for e in after["events"] if e["t"] == "change")
        assert any("customer 101 cancelled order 500001" in line for line in said["lines"])
    finally:
        session.close()


def test_a_change_to_the_data_and_a_flagged_conclusion_reach_the_page(tmp_path):
    from shuttle.session import web

    path = tmp_path / "billing.rl"
    conn = relate.connect(database=str(path))
    for statement in BILLING:
        conn.execute(statement)
    conn.close()
    q = "Who owes the most?"
    agent = Agent(
        [use("run", query=OVERDUE, question=q)],
        lambda m: [
            use(
                "note",
                text="Acme owes the most: 500.",
                title="Largest overdue balance",
                question=q,
                answer_ids=[result_of(m)["answer_id"]],
            )
        ],
        [say("Acme, 500.")],
        [use("find", question=q)],
        [say("It changed.")],
    )
    tour = Tour("billing", "a test", (), Change("pay_largest_overdue", "the largest debtor pays"))
    session = web.WebSession(facts={"model": "scripted"})
    session.open(
        lambda emit: web.WebShell(
            Toolbox(path, tmp_path / "web.rl", lambda ledger: FakeProvider(decide)),
            agent,
            tour=tour,
            emit=emit,
            working_copy=True,
        )
    )
    try:
        session.do("ask", "agent-a", q)
        asked = wait(session)
        noted = next(e for e in asked["events"] if e["t"] == "memory" and e.get("tool") == "note")
        finding = next(n for n in noted["add_nodes"] if n["label"] == "Finding")
        assert finding["title"] == "Largest overdue balance" and finding["superseded"] == 0

        session.do("change")
        changed = wait(session)
        events = session.state(after=asked["next"])["events"]
        write = next(e for e in events if e["t"] == "data")
        assert write["kind"] == "write" and write["tool"] == "change"
        assert write["written"] == ["Invoice"]
        assert [t["name"] for t in write["touched"] if t["kind"] == "label"] == [
            "Customer", "Subscription", "Invoice"
        ]  # fmt: skip
        said = events[-1]
        assert said["t"] == "change" and said["applied"]
        assert any("Acme paid its 2 overdue invoices (500.00)" in line for line in said["lines"])
        assert changed["schema"]["labels"]  # read again from the changed data

        session.do("ask", "agent-b", q)
        wait(session)
        events = session.state(after=changed["next"])["events"]
        found = next(e for e in events if e["t"] == "memory" and e.get("tool") == "find")
        assert found["flagged"] == [finding["id"]] and found["used"] == [finding["id"]]
        checked = [e for e in events if e["t"] == "data" and e["tool"] == "find"]
        assert checked and checked[0]["kind"] == "query"  # the conclusion's query, run again
    finally:
        session.close()


def test_a_correction_under_a_stored_conclusion_reaches_the_page(tmp_path):
    """A stored conclusion rests on an answer of the stored query being corrected: `recall`
    lists it with its freshness as a bare status, and the page is told, not a traceback."""
    from shuttle.session import graphview, web

    path = tmp_path / "billing.rl"
    conn = relate.connect(database=str(path))
    for statement in BILLING:
        conn.execute(statement)
    conn.close()
    segment = OVERDUE.replace("RETURN", "WHERE c.segment IS NOT NULL RETURN")
    q, again = "What do enterprise accounts owe?", "How much do enterprise accounts owe us?"
    agent = Agent(
        [use("ask", question=q)],
        [use("run", query=OVERDUE, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("600 in all.")],
        # another agent is served the stored query and keeps a conclusion that rests on it
        [use("ask", question=again)],
        lambda m: [
            use(
                "note",
                text="Enterprise accounts owe 267761.00000000006 in all.",
                title="Enterprise balance",
                question=again,
                answer_ids=[result_of(m)["answer_id"]],
            )
        ],
        [say("They owe 267761.00000000006, by version 1.2.3 of the query, id 0.12345678.9.")],
        # the correction
        [use("run", query=segment, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        lambda m: [
            use(
                "recall",
                template_id=session.shell.exchanges[1].template_id,
                correct_with=result_of(m)["template_id"],
                recompute=True,
                note="enterprise is a segment",
            )
        ],
        [say("Corrected.")],
    )
    session = web.WebSession(facts={"model": "scripted"})
    session.open(
        lambda emit: web.WebShell(
            Toolbox(path, tmp_path / "web.rl", lambda ledger: FakeProvider(decide)),
            agent,
            emit=emit,
        )
    )
    try:
        session.do("ask", "finance-agent", q)
        wait(session)
        session.do("ask", "ops-agent", again)
        served = wait(session)
        events = served["events"]
        noted = next(e for e in events if e["t"] == "memory" and e.get("tool") == "note")
        finding = next(n for n in noted["add_nodes"] if n["label"] == "Finding")
        # the answer's own text, with the binary tail of a float taken off; the rest untouched
        said = [e["text"] for e in events if e["t"] == "answer"][-1]
        assert said == "They owe 267761, by version 1.2.3 of the query, id 0.12345678.9."

        assert session.do("correct", "", "enterprise means the customer segment") == ""
        wait(session)
        events = session.state(after=served["next"])["events"]
        assert not [e for e in events if e["t"] == "error"]
        recalled = next(e for e in events if e["t"] == "step" and e["tool"] == "recall")
        assert recalled["status"] != "failed"
        assert recalled["outcome"] == "2 answers marked, 2 recomputed, none deleted"
        assert any(
            'a stored conclusion rests on it: "Enterprise balance"' in line
            for line in recalled["lines"]
        )
        memory = next(e for e in events if e["t"] == "memory" and e.get("tool") == "recall")
        assert finding["id"] in memory["read"]  # the conclusion pulses on the memory graph
        assert events[-1]["t"] == "closing" and not events[-1]["failure"]
    finally:
        session.close()
    # a conclusion `recall` reports as changed is flagged, whichever shape its freshness has
    for fresh in ("rows_changed", {"status": "rows_changed"}):
        step = Step("recall", {}, {"findings": [{"finding_id": "f1", "freshness": fresh}]})
        assert graphview.changed_findings(step) == ["f1"]
    held = Step("recall", {}, {"findings": [{"finding_id": "f1", "freshness": "supported"}]})
    assert graphview.changed_findings(held) == []
    assert narrate.tidy("5446.8 and 10698.800000000001 of 3 (v2.1.250)") == (
        "5,446.80 and 10,698.80 of 3 (v2.1.250)"
    )


def test_tidy_leaves_ids_and_markup_out_of_shown_prose():
    tidy = narrate.tidy
    assert tidy("stored as a finding (f5dc0838a79e4d1b8cfbed3f1b60b66a) by finance-agent.") == (
        "stored as a finding by finance-agent."
    )
    assert tidy("written by agent:support-agent; it corrected query a7ea7fd03078d3739e2df345.") == (
        "written by support-agent; it corrected query."
    )
    assert tidy("the conclusion (id `0123456789abcdef`) holds") == "the conclusion holds"
    assert tidy("owes **8624.0** (id 3f2a1b9c-1d2e-4f50-8a6b-0c1d2e3f4a5b)") == "owes 8,624.00"
    # data values stay: codes, digits-only ids, years, versions, small decimals
    kept = "CUS-00007 owes 2011; invoice 536365, event 20220103104439, ERA22LA087, 2.55, v2.1.250"
    assert tidy(kept) == kept


def test_the_page_is_told_each_stage_of_a_question_as_it_runs(commits_path, tmp_path):
    """What any design of the page needs: a `doing` event when a tool call starts, a `stage`
    with whole nodes on every memory event, and in the state the current question's trace
    and the shelf of what the memory keeps, with who taught and who reused each item."""
    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE)],
        [say("Two files.")],
    )
    session = web_session(commits_path, tmp_path, agent)
    try:
        assert session.state()["trace"] == {} and session.state()["shelf"] == []
        session.do("ask", "agent-a", FILES)
        first = wait(session)
        events = first["events"]
        # a tool call is announced before anything it does: its statements on the data, its
        # step and what it did to the memory follow, in that order
        told = [(e["t"], e.get("tool", "")) for e in events if e["t"] in ("doing", "data", "step")]
        assert (
            told.index(("doing", "run")) < told.index(("data", "run")) < told.index(("step", "run"))
        )
        assert [e["stage"] for e in events if e["t"] == "doing"] == [
            "memory", "memory", "data", "stored"
        ]  # fmt: skip
        stages = [e["stage"] for e in events if e["t"] == "memory" and "stage" in e]
        assert [(s["tool"], s["stage"], s["hit"]) for s in stages] == [
            ("ask", "memory", False),
            ("find", "memory", False),
            ("run", "data", None),
            ("remember", "stored", None),
        ]
        assert all(s["who"] == "agent-a" for s in stages)
        asked, _, ran, kept = stages
        # a stage carries whole nodes, never agents or evidence
        assert {n["label"] for n in asked["added"]} == {"Question", "Answer"}
        assert asked["added"][0]["text"] == FILES or asked["added"][1].get("text") == FILES
        assert {n["label"] for n in ran["added"]} == {"Query", "Answer"}
        assert ran["rows"] == 2 and ran["statements_on_data"] == 1
        assert [n["label"] for n in kept["added"]] == ["Template"] and kept["evidence"] >= 1
        trace = first["trace"]
        assert trace["who"] == "agent-a" and trace["question"] == FILES and trace["closed"]
        assert trace["source"] == "worked out now" and trace["stages"] == stages
        ids = {n["id"] for s in stages for part in ("used", "added") for n in s[part]}
        assert trace["edges"] and all(e["start"] in ids and e["end"] in ids for e in trace["edges"])
        assert {"GOT", "FROM_QUERY"} <= {e["type"] for e in trace["edges"]}
        assert "ASKED_BY" not in {e["type"] for e in trace["edges"]}
        (item,) = first["shelf"]
        template = kept["added"][0]
        assert item == {
            "id": template["id"],
            "kind": "query",
            "title": template["question"],
            "state": "verified",
            "taught_by": "agent-a",
            "reused_by": [],
            "reused": 0,
            "reran": 0,
            "at": str(template["at"]),
            "alternative_to": "",
            "replaces": "",
        }

        session.do("ask", "agent-b", PARAPHRASE)
        second = wait(session)
        events = session.state(after=first["next"])["events"]
        served = next(e["stage"] for e in events if e["t"] == "memory" and e.get("tool") == "ask")
        assert served["hit"] and [n["id"] for n in served["used"]] == [template["id"]]
        assert served["statements_on_data"] == 1 and served["rows"] == 2
        assert second["trace"]["who"] == "agent-b" and len(second["trace"]["stages"]) == 1
        assert second["trace"]["source"] == FROM_MEMORY
        asked_again = next(n for n in served["added"] if n["label"] == "Question")
        assert served["asked"] == asked_again and asked["asked"]["text"] == FILES
        # the served answer's query is an instance of the stored query it used
        assert {
            "start": next(n["id"] for n in served["added"] if n["label"] == "Query"),
            "type": "INSTANCE_OF",
            "end": template["id"],
        } in second["trace"]["edges"]
        (item,) = second["shelf"]
        assert item["reused_by"] == ["agent-b"] and item["reused"] == 1
        # every memory event carries the shelf as it is then
        assert [e["shelf"] for e in events if e["t"] == "memory"][-1] == second["shelf"]
    finally:
        session.close()


def test_the_shelf_says_what_is_kept_who_taught_it_and_who_reused_it():
    from shuttle.session import graphview

    graph = {
        "nodes": [
            {"label": "Agent", "id": "agent:a", "name": "a"},
            {"label": "Template", "id": "t1", "question": "Q1", "served": True, "corrected": 1,
             "written_by": "agent:a", "at": "2"},
            {"label": "Template", "id": "t2", "question": "Q2", "served": False, "corrected": 0,
             "written_by": "agent:b", "at": "3"},
            {"label": "Query", "id": "q1"},
            {"label": "Answer", "id": "a1", "path": "registry"},
            {"label": "Answer", "id": "a2", "path": "registry"},
            {"label": "Answer", "id": "a3", "path": "agent"},
            {"label": "Finding", "id": "f1", "title": "F1", "superseded": 0, "at": "1"},
            {"label": "Finding", "id": "f2", "title": "F2", "superseded": 1, "at": "4"},
        ],
        "edges": [
            {"start": "q1", "type": "INSTANCE_OF", "end": "t1"},
            {"start": "a1", "type": "FROM_QUERY", "end": "q1"},
            {"start": "a2", "type": "FROM_QUERY", "end": "q1"},
            {"start": "a3", "type": "FROM_QUERY", "end": "q1"},  # the answer it was taught from
            {"start": "a1", "type": "ASKED_BY", "end": "agent:b"},
            {"start": "a2", "type": "ASKED_BY", "end": "agent:c"},
            {"start": "a3", "type": "ASKED_BY", "end": "agent:a"},
            {"start": "f1", "type": "WRITTEN_BY", "end": "agent:c"},
        ],
    }  # fmt: skip
    kept = graphview.shelf(graph, flagged=["f1"], found={"f1": ["d", "d", "e"]})
    assert [(i["id"], i["kind"], i["state"]) for i in kept] == [
        ("f1", "conclusion", "changed"),
        ("t1", "query", "corrected"),
        ("t2", "query", "unverified"),
        ("f2", "conclusion", "replaced"),
    ]
    by_id = {i["id"]: i for i in kept}
    assert by_id["t1"]["taught_by"] == "a" and by_id["t1"]["reused_by"] == ["b", "c"]
    assert by_id["t1"]["reused"] == 2 and by_id["t2"]["reused_by"] == []
    assert by_id["f1"]["taught_by"] == "c" and by_id["f1"]["reused_by"] == ["d", "e"]
    assert by_id["f1"]["reused"] == 3 and by_id["f2"]["taught_by"] == ""
    assert graphview.shelf(graph)[0]["state"] == "current"


def test_the_page_starts_from_an_empty_memory_unless_told_to_keep_one(tmp_path):
    def args(*argv):
        return cli_try_args(["try", *argv])

    assert cli_try.starts_empty(args("--web"))
    assert not cli_try.starts_empty(args("--web", "--keep"))
    assert not cli_try.starts_empty(args("--web", "--memory", "mine.rl"))
    assert cli_try.starts_empty(args("--web", "--keep", "--fresh"))
    assert not cli_try.starts_empty(args()) and cli_try.starts_empty(args("--fresh"))
    # the memory that was there is moved aside, not deleted; --fresh deletes it
    store, memory = tmp_path / "data.rl", tmp_path / "m.rl"
    memory.write_text("earlier")
    cli_try._prepare(store, memory, None, fresh=True, aside=True)
    assert not memory.exists() and (tmp_path / "m.previous.rl").read_text() == "earlier"
    memory.write_text("again")
    cli_try._prepare(store, memory, None, fresh=False, aside=True)
    assert memory.read_text() == "again"
    cli_try._prepare(store, memory, None, fresh=True)
    assert not memory.exists() and (tmp_path / "m.previous.rl").read_text() == "earlier"


def test_the_page_uses_the_colours_and_words_of_design_md():
    """docs/page-design.md (DESIGN.md format) is the page's design document: its colour tokens are
    the page's CSS variables, and the page says the fixed words it lists."""
    import re
    from pathlib import Path

    from shuttle.session import web

    design = (Path(__file__).parent.parent / "docs" / "page-design.md").read_text()
    front = design.split("---")[1]
    colours = set(re.findall(r'"(#[0-9A-Fa-f]{6})"', front))
    page = web.page().decode()
    assert len(colours) >= 30 and not {c for c in colours if c not in page}
    for heading in (
        "## Overview",
        "## Colors",
        "## Typography",
        "## Layout",
        "## Elevation & Depth",
        "## Shapes",
        "## Motion & Micro-interaction",
        "## Voice & Content Strategy",
        "## Components",
        "## Do's and Don'ts",
    ):
        assert design.count(f"\n{heading}\n") == 1  # the format's sections, each once
    for words in ("Worked out now", "From memory", "From a stored conclusion", "Corrected"):
        assert f'"{words}"' in design and f'"{words}"' in page
    assert '"Changed"' in design and '"Changed"' in page
    # the page shows; it does not explain: no paragraph, and no sentence over eight words
    body = page.split("<body>")[1].split("<script>")[0]
    assert "<p" not in body and "<p>" not in page
    said = re.findall(
        r'(?:el\(\s*"[a-z0-9]+",\s*"[^"]*",\s*|createTextNode\(|placeholder=)"([^"]+)"', page
    )
    sentences = [part for text in said for part in re.split(r"(?<=[.:])\s", text)]
    assert len(sentences) > 20 and max(len(part.split()) for part in sentences) <= 8
    assert "innerHTML" not in page and "insertAdjacentHTML" not in page  # text is set as text
    assert "http://" not in page.replace("http://www.w3.org/2000/svg", "")  # works offline
    assert "https://" not in page and "prefers-color-scheme" not in page  # light by default


def test_unwrapped_narration_is_one_line_per_paragraph_and_ends_with_the_block() -> None:
    long = "word " * 80
    assert len(narrate.wrap(long.strip())) > 1
    with narrate.unwrapped():
        assert len(narrate.wrap(long.strip())) == 1
    assert len(narrate.wrap(long.strip())) > 1


# ------------------------------------------------------------------------------- QA fixes


def test_a_line_of_spaces_runs_nothing_and_a_step_says_nothing_false_about_the_memory(toolbox):
    """D5: only an empty line runs the next step; a step written for an empty memory says the
    memory is empty only when it is."""
    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", "The memory is empty, so the agent works it out."),
            TourStep("ask", FILES, "agent-c", "The memory is empty. The agent has to find it."),
        ),
    )
    agent = Agent(*teach_files(), [use("ask", question=FILES)], [say("Two files.")])
    shell, printed = shell_for(toolbox, agent, tour=tour)
    shell.handle("/as k-6")
    assert shell.handle("   ") and shell.handle(" \t \n")
    assert printed[-1].startswith("A line of only spaces does nothing. Enter on an empty line")
    assert shell.next_step == 0 and agent.seen == [] and shell.who == "k-6"
    assert not any(line.startswith("step ") for line in printed)

    shell.handle("\n")  # a piped empty line is Enter
    assert "step 1 of 2: The memory is empty, so the agent works it out." in printed
    del printed[:]
    shell.handle("")
    text = "\n".join(printed)
    assert "memory is empty" not in text.lower()
    assert "step 2 of 2: This step was written for an empty memory, but this one already holds" in (
        " ".join(text.split())
    )
    assert "1 stored query and 0 conclusions" in " ".join(text.split())
    # the shipped tours' claims about an empty memory are all of the form the session checks
    from shuttle.session.shell import EMPTY_CLAIM

    claims = [s.look_for for tour in TOURS.values() for s in tour.steps if "empty" in s.look_for]
    assert claims and all(EMPTY_CLAIM.search(claim) for claim in claims)


INVOICES = "How many overdue invoices does each customer have?"
INVOICES_QUERY = (
    "MATCH (c:Customer)-[:HAS_SUBSCRIPTION]->(:Subscription)-[:HAS_INVOICE]->"
    "(i:Invoice {status: 'overdue'}) RETURN c.name AS customer, count(i) AS overdue_invoices "
    "ORDER BY customer"
)
PAID = "How many paid invoices does each customer have?"


def pick_paid(state, question):
    """`decide`, except that a value to fill is 'paid' when that is offered."""
    if question.id.startswith("param-"):
        for option in question.options:
            if option.id == "paid":
                return option.id
    return decide(state, question)


def test_a_stored_query_run_with_another_value_quotes_its_question_and_relabels_columns(tmp_path):
    """D6: served with $p1 = paid, a query taught for overdue invoices is named by the question
    it was taught for, with the value it ran with, and its columns are not shown under the
    taught value's name; the page gets the same."""
    from shuttle.session import web

    path = tmp_path / "billing.rl"
    conn = relate.connect(database=str(path))
    for statement in BILLING:
        conn.execute(statement)
    conn.close()
    box = Toolbox(path, tmp_path / "memory.rl", lambda ledger: FakeProvider(pick_paid))
    try:
        agent = Agent(
            [use("ask", question=INVOICES)],
            [use("run", query=INVOICES_QUERY, question=INVOICES)],
            lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
            [say("Acme 2, Birch 1.")],
            [use("ask", question=PAID)],
            [say("Birch 1.")],
        )
        shell, printed = shell_for(box, agent)
        shell.handle(INVOICES)
        shell.handle("/as agent-b")
        del printed[:]
        shell.handle(PAID)
        served = shell.exchanges[1].steps[0]
        assert served.data["params"] == {"p1": "paid"} and shell.exchanges[1].source == FROM_MEMORY
        text = " ".join(" ".join(printed).split())
        assert f'The stored query for "{INVOICES}", run with $p1 = paid' in text
        assert f'"{PAID}"' not in text  # the taught question is never rewritten
        header = next(line.strip() for line in printed if line.strip().startswith("customer"))
        assert header.split() == ["customer", "paid_invoices"]
        assert "paid_invoices is overdue_invoices in the stored query" in text
        assert "taught with $p1 = overdue" in text
        assert "AS overdue_invoices" in text  # the stored query itself is shown as stored
        # /correct names the question the stored query was taught for
        assert shell._stored_query(shell.exchanges[1])[1] == INVOICES

        event = web.step_event(1, served)
        assert event["columns"] == ["customer", "paid_invoices"]
        assert event["rows"] == [["Birch", "1"]]
        lines = " ".join(event["lines"])
        assert f'The stored query for "{INVOICES}", run with $p1 = paid' in lines
        assert "paid_invoices is overdue_invoices" in lines
    finally:
        box.close()

    # the same values as taught: the line and the columns are as they were
    same = {"stored_for": "Q?", "taught_with": {"p1": 2022}, "params": {"p1": 2022.0}}
    assert narrate.stored_line(same | {"reading": 'The stored query for "Q?"'}) == [
        'The stored query for "Q?"'
    ]
    assert narrate.served_columns(same | {"columns": ["n"]}) == (["n"], [])
    # a changed value no column names: the names stay, and the note says whose they are
    other = {"stored_for": "Q?", "taught_with": {"p": "high"}, "params": {"p": "low"}}
    columns, note = narrate.served_columns(other | {"columns": ["avg_minutes"]})
    assert columns == ["avg_minutes"]
    assert " ".join(note) == (
        "the column names are the stored query's own, from when it was taught with $p = high"
    )


def test_memory_counts_only_answers_served_to_agents_not_recomputed_ones(billing):
    """D9: answers recorded by a recompute after a correction are not 'answered from memory'."""
    from shuttle.graph import teach as memory

    segment = OVERDUE.replace("RETURN", "WHERE c.segment IS NOT NULL RETURN")
    q = "What do enterprise accounts owe?"
    agent = Agent(
        [use("ask", question=q)],
        [use("run", query=OVERDUE, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("600 in all.")],
        [use("ask", question="How much do enterprise accounts owe us?")],
        [say("600.")],
        [use("run", query=segment, question=q)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        lambda m: [
            use(
                "recall",
                template_id=shell.exchanges[1].template_id,
                correct_with=result_of(m)["template_id"],
                recompute=True,
            )
        ],
        [say("Corrected; two answers recomputed.")],
    )
    shell, printed = shell_for(billing, agent)
    shell.handle(q)
    shell.handle("/as ops-agent")
    shell.handle("How much do enterprise accounts owe us?")
    shell.handle("/correct enterprise means the customer segment")
    assert any("2 recomputed" in line for line in printed)
    held = {query["corrected_by"] and "old" or "new": query for query in live.summary(
        billing.ledger.conn
    )["queries"]}  # fmt: skip
    assert held["old"]["answers"] == 1 and held["old"]["agents"] == ["ops-agent"]
    assert held["new"]["answers"] == 0 and held["new"]["agents"] == []
    del printed[:]
    shell.handle("/memory")
    text = " ".join(" ".join(printed).split())
    assert "served; answered 0 times from memory" in text
    assert "corrected, no longer served; answered 1 time from memory to ops-agent" in text
    served = {row["id"]: row["served"] for row in memory.taught(billing.ledger.conn, "billing")}
    assert served[held["new"]["id"]] == 0 and served[held["old"]["id"]] == 1


def test_cost_then_end_of_input_says_the_spend_once(commits_path, tmp_path, monkeypatch):
    """D11a: /cost, then the end of piped input, prints the spend line once; spend after the
    last /cost is still said at the end."""
    monkeypatch.setenv("SHUTTLE_ENV_FILE", "/dev/null")
    parsed = cli_try_args(args_for(tmp_path))

    def session(lines, agent):
        printed, typed = [], iter(lines)

        def read(prompt):
            line = next(typed, None)
            if line is None:
                raise EOFError
            return line

        cli_try._try(
            parsed,
            client=agent,
            provider_for=lambda ledger: FakeProvider(decide),
            read=read,
            out=printed.append,
        )
        return [line for line in printed if " questions: $" in line or " question: $" in line]

    assert len(session(["/cost"], Agent())) == 1
    assert len(session(["/cost", "/quit"], Agent())) == 1
    spent = session(["/cost", FILES], Agent(*teach_files()))
    assert [line.split(":")[0] for line in spent] == ["0 questions", "1 question"]


def test_a_small_budget_is_shown_as_it_is_and_no_call_starts_once_it_is_spent(toolbox):
    """D11b and c: a budget of $0.004 is not shown as $0.00; once a model turn has spent the
    budget, the tool calls it asked for are not started and no further turn is."""
    from shuttle.session.shell import usd

    assert [usd(x) for x in (0.004, 1.0, 0.5, 0.25, 0.0001, 12.3456)] == [
        "0.004", "1.00", "0.50", "0.25", "0.0001", "12.3456"
    ]  # fmt: skip
    agent = Agent(
        [use("ask", question=FILES), use("find", question=FILES)],
        [say("never reached")],
        cost=0.006,
    )
    shell, printed = shell_for(toolbox, agent, budget_usd=0.004)
    shell.handle("/cost")
    assert printed[-1].endswith("the session stops at $0.004")
    shell.handle(FILES)
    exchange = shell.exchanges[0]
    assert len(agent.seen) == 1  # no second turn
    assert [s.error for s in exchange.steps] == [True, True]
    assert all("spending limit is reached" in s.text for s in exchange.steps)
    assert exchange.judgment_usd == 0 and shell.spent_usd == pytest.approx(0.006)
    assert exchange.failure == "the session's spending limit is reached"
    shell.handle("/cost")
    assert printed[-1].endswith("the budget is $0.004, passed by $0.0020 by the call that was "
                                "running when it was reached")  # fmt: skip
    shell.handle(PARAPHRASE)
    assert printed[-1].startswith("This session has spent $0.0060 of its $0.004 budget")
    assert len(shell.exchanges) == 1


def test_try_dry_run_shows_a_small_budget_as_it_is(commits_path, tmp_path, capsys):
    assert main(args_for(tmp_path, "--dry-run", "--budget", "0.004")) == 0
    assert "the session stops at $0.004." in capsys.readouterr().out


# ------------------------------------------------------------------------------ records on the page


def test_figures_count_what_one_question_took():
    from shuttle.session import web
    from shuttle.session.model import Exchange

    lookup = Statement("MATCH (n:$($label)) WHERE n[$field] = $v RETURN n", 1.0)
    query = Statement("MATCH (f:File) RETURN f.path", 2.0)
    write = Statement("CREATE (:Question {text: $t})", 1.0)
    exchange = Exchange(
        "agent-a",
        FILES,
        steps=[
            Step("ask", {}, {}, data_statements=(lookup, lookup), statements=(write,), judgments=2),
            Step("run", {}, {}, data_statements=(query,), statements=(write, write)),
            Step("run", {}, {}, data_statements=(query,), judgments=1),
            Step("remember", {}, {}),
        ],
        seconds=3.14159,
        turns=4,
    )
    assert web.figures(exchange) == {
        "statements": 4,
        "lookups": 2,
        "queries": 2,
        "tools": {"ask": 1, "run": 2, "remember": 1},
        "turns": 4,
        "judgments": 3,
        "memory_statements": 3,
        "seconds": pytest.approx(3.1),
    }
    empty = web.figures(Exchange("agent-a", FILES))
    assert empty["statements"] == 0 and empty["tools"] == {} and empty["turns"] == 0


def test_rows_changed_says_which_rows_differ_by_their_first_value():
    from shuttle.session import web

    columns = ["customer", "owed"]
    was = [["Acme", 500.0], ["Birch", 100.0], ["Cedar", 7]]
    assert web.rows_changed(columns, was, [list(r) for r in was]) is None
    now = [["Birch", 100.0], ["Cedar", 9], ["Dune", 1.5]]
    differ = web.rows_changed(columns, was, now)
    assert differ["columns"] == columns and differ["count"] == 3
    assert differ["rows"] == [
        {"key": "Acme", "was": ["Acme", "500.00"], "now": None},
        {"key": "Cedar", "was": ["Cedar", "7"], "now": ["Cedar", "9"]},
        {"key": "Dune", "was": None, "now": ["Dune", "1.50"]},
    ]
    # at most CHANGED_SHOWN rows are sent; the count is all of them
    many = web.rows_changed(["n"], [], [[i] for i in range(web.CHANGED_SHOWN + 3)])
    assert many["count"] == web.CHANGED_SHOWN + 3 and len(many["rows"]) == web.CHANGED_SHOWN
    # a row order that changes is a change of the list, but no row differs
    assert web.rows_changed(columns, was, list(reversed(was))) == {
        "columns": columns, "count": 0, "rows": []
    }  # fmt: skip


def test_the_command_for_a_query_runs_it_as_written_in_a_shell(tmp_path):
    import shlex

    from shuttle.session import web

    store = tmp_path / "my data" / "it's.rl"
    query = "MATCH (a:Author {handle: 'ada'}) WHERE a.x <> \"y\" AND $n > 1 RETURN a.handle"
    params = {"n": 2, "who": "O'Brien $HOME", "on": dt.date(2024, 1, 5)}
    said = web.command(store, query, params)
    assert said.startswith("uv run shuttle store query ")
    words = shlex.split(said)
    assert words[:5] == ["uv", "run", "shuttle", "store", "query"]
    assert words[5:7] == [str(store), query] and words[7] == "--params"
    assert json.loads(words[8]) == {"n": 2, "who": "O'Brien $HOME", "on": "2024-01-05"}
    assert shlex.split(web.command(store, query, {})) == [*words[:5], str(store), query]


def test_a_look_at_records_is_not_a_statement_of_the_session(toolbox):
    from shuttle.graph import records

    seen = []
    toolbox.on_data = lambda statement, tool: seen.append((tool, statement.text))
    found = toolbox.read_data(lambda conn: records.sample(conn, "File"))
    assert found["count"] == 3 and seen == []
    step = toolbox.call("run", {"query": FILES_QUERY})
    assert step.data["rows"] == [["src/app.py"], ["src/db.py"]]
    assert [s.text for s in step.data_statements] == [FILES_QUERY]
    assert seen == [("run", FILES_QUERY)]
    # a read that fails is not reported either, and the next step is clean
    with pytest.raises(StoreError):
        toolbox.read_data(lambda conn: records.read(conn, "CREATE (:File)", {}))
    assert toolbox.call("run", {"query": FILES_QUERY}).data_statements[0].text == FILES_QUERY
    assert len(seen) == 2


def test_the_page_is_told_what_a_question_took_and_what_a_reuse_saved(
    commits_path, tmp_path, capsys
):
    """The closing of a question carries its figures and, when it was answered from the
    memory, the stored query with the figures of the question that taught it; a step with a
    query carries the command that runs it on the data file, not the raw query."""
    import shlex

    agent = Agent(
        *teach_files(),
        [use("ask", question=PARAPHRASE)],
        [say("Two files.")],
    )
    tour = Tour(
        "commits",
        "a test",
        (
            TourStep("ask", FILES, "agent-a", shows="A question worked out for the first time"),
            TourStep("why", shows="Some longer heading here"),
            TourStep("why"),
        ),
    )
    session = web_session(commits_path, tmp_path, agent, tour)
    try:
        assert [s["short"] for s in session.state()["steps"]] == [
            "First ask", "Some longer", ""
        ]  # fmt: skip
        session.do("ask", "agent-a", FILES)
        first = wait(session)
        steps = [e for e in first["events"] if e["t"] == "step"]
        assert all("raw" not in e for e in steps)
        ran = next(e for e in steps if e["tool"] == "run")
        assert shlex.split(ran["command"]) == [
            "uv", "run", "shuttle", "store", "query", str(commits_path), FILES_QUERY
        ]  # fmt: skip
        assert all("command" not in e for e in steps if "query" not in e)
        closing = first["events"][-1]
        assert closing["t"] == "closing" and closing["source"] == WORKED_OUT
        assert closing["match"] is None and closing["rows_changed"] is None
        assert closing["answer_id"] == ran["answer_id"]
        taught = closing["figures"]
        assert taught["tools"] == {"ask": 1, "find": 1, "run": 1, "remember": 1}
        assert taught["turns"] == 4 and taught["queries"] >= 1
        assert taught["statements"] == taught["lookups"] + taught["queries"]
        assert taught["memory_statements"] > 0 and taught["seconds"] >= 0

        session.do("ask", "agent-b", PARAPHRASE)
        second = wait(session)
        events = session.state(after=first["next"])["events"]
        served = next(e for e in events if e["t"] == "step" and e["tool"] == "ask")
        assert "raw" not in served and served["command"].startswith("uv run shuttle store query ")
        words = shlex.split(served["command"])
        assert words[5] == str(commits_path) and words[6].startswith("MATCH")
        # a stored query takes its values as parameters
        assert words[7] == "--params" and list(json.loads(words[8]).values()) == ["ada"]
        assert list(served["params"].values()) == ["ada"]
        closing = events[-1]
        assert closing["t"] == "closing" and closing["source"] == FROM_MEMORY
        (item,) = second["shelf"]
        match = closing["match"]
        assert match["id"] == item["id"] and match["kind"] == "query"
        assert match["taught"] == taught and match["now"] == closing["figures"]
        assert closing["figures"]["tools"] == {"ask": 1} and closing["figures"]["turns"] == 2
        assert closing["answer_id"] == served["answer_id"] != ran["answer_id"]
        assert closing["rows_changed"] is None  # the data did not change in between

        # the records of a label, and those behind a row of an answer
        files = session.look("label", label="File")
        assert files["label"] == "File" and files["count"] == 3 and files["edit"] is None
        assert {r["all"]["path"] for r in files["records"]} <= {
            "src/app.py", "src/db.py", "README.md"
        }  # fmt: skip
        assert session.look("label", label="Nope") == {"error": "no label 'Nope' in this data"}
        behind = session.look("row", answer=ran["answer_id"], row=0)
        assert behind["kind"] == "one" and behind["label"] == "File"
        assert behind["record"]["all"]["path"] == "src/app.py"
        assert behind["of"] == "Commit" and [r["all"]["sha"] for r in behind["records"]] == ["c1"]
        assert behind["row"] == [["path", "src/app.py"]] and behind["edit"] is None
        again = session.look("row", answer=served["answer_id"], row=1)
        assert again["kind"] == "one" and again["record"]["all"]["path"] == "src/db.py"
        kept = ran["answer_id"]
        for asked in (
            {"answer": "nope", "row": 0},
            {"answer": kept, "row": 2},
            {"answer": kept, "row": "0"},
            {"answer": kept},
        ):
            assert session.look("row", **asked) == {"error": "that row is not kept"}
        # the look reads nothing that the page is told about as a step of the session
        assert session.state(after=second["next"])["events"] == []

        # while a question runs, nothing is read
        with session._lock:
            session.busy = True
        try:
            assert session.look("label", label="File") == {"busy": True}
            assert session.look("row", answer=ran["answer_id"], row=0) == {"busy": True}
        finally:
            with session._lock:
                session.busy = False
        assert session.look("label", label="File")["count"] == 3
    finally:
        session.close()
    # the command a step carries runs on the data file once the session has let it go
    capsys.readouterr()
    for said in (ran["command"], served["command"]):
        assert main(shlex.split(said)[3:]) == 0
        assert capsys.readouterr().out.splitlines() == [
            "path", '"src/app.py"', '"src/db.py"', "(2 rows)"
        ]  # fmt: skip
    from shuttle.session.web import WebSession

    failed = WebSession(error="no key")
    assert failed.look("label", label="File") == {"error": "no key"}
    failed.close()


COMPANY_DATA = """
CREATE (a:Customer {name: 'Acme'})-[:HAS_SUBSCRIPTION]->(s:Subscription {plan: 'basic'}),
       (s)-[:HAS_INVOICE]->(:Invoice {id: 'INV-1', status: 'overdue', amount: 300.0}),
       (s)-[:HAS_INVOICE]->(:Invoice {id: 'INV-2', status: 'overdue', amount: 200.0}),
       (s)-[:HAS_INVOICE]->(:Invoice {id: 'INV-3', status: 'paid', amount: 900.0})
"""
UNPAID = "Which invoices are overdue?"
UNPAID_QUERY = (
    "MATCH (i:Invoice {status: 'overdue'}) RETURN i.id AS invoice, i.amount AS amount "
    "ORDER BY invoice"
)


def company_session(tmp_path, agent, working_copy=True, name="company.rl"):
    from shuttle.session import web
    from shuttle.session.model import Edit

    path = tmp_path / name
    conn = relate.connect(database=str(path))
    conn.execute(COMPANY_DATA)
    conn.close()
    tour = Tour(
        "company",
        "a test",
        (),
        edit=Edit("pay_invoice", "Invoice", "Mark paid", field="status", done="paid"),
    )
    session = web.WebSession(facts={"model": "scripted"})
    session.open(
        lambda emit: web.WebShell(
            Toolbox(path, tmp_path / f"memory-{name}", lambda ledger: FakeProvider(decide)),
            agent,
            tour=tour,
            emit=emit,
            working_copy=working_copy,
        )
    )
    return session


def test_an_edit_on_the_page_changes_one_record_of_the_working_copy(tmp_path):
    session = company_session(tmp_path, Agent())
    try:
        start = session.state()
        offered = {"label": "Invoice", "says": "Mark paid", "field": "status", "done": "paid",
                   "prefix": ""}  # fmt: skip
        invoices = session.look("label", label="Invoice")
        assert invoices["count"] == 3 and invoices["edit"] == offered
        assert session.do("edit", "", "INV-1") == ""
        done = wait(session)
        events = session.state(after=start["next"])["events"]
        assert events[0] == {"t": "intro", "n": 0, "of": 0, "kind": "edit"}
        writes = [e for e in events if e["t"] == "data"]
        assert writes and all(e["tool"] == "change" for e in writes)
        assert any(e["kind"] == "write" and e["written"] == ["Invoice"] for e in writes)
        said = [e for e in events if e["t"] == "change"]
        assert said == [
            {
                "t": "change",
                "lines": ["INV-1 marked paid (300.00)"],
                "applied": True,
                "edit": {"label": "Invoice", "key": "INV-1"},
            }
        ]
        paid = session.look("label", label="Invoice")
        status = {r["all"]["id"]: r["all"]["status"] for r in paid["records"]}
        assert status["INV-1"] == "paid" and status["INV-2"] == "overdue"
        assert paid["edit"] == offered

        # a second time there is nothing to change, and it says so
        session.do("edit", "", "INV-1")
        wait(session)
        again = session.state(after=done["next"])["events"]
        assert again[-1] == {
            "t": "change",
            "lines": ["Invoice INV-1: nothing to change"],
            "applied": False,
            "edit": {"label": "Invoice", "key": "INV-1"},
        }
        assert not [e for e in again if e["t"] == "error"]
    finally:
        session.close()


def test_an_edit_without_a_working_copy_changes_nothing(tmp_path):
    session = company_session(tmp_path, Agent(), working_copy=False)
    try:
        start = session.state()
        assert session.look("label", label="Invoice")["edit"] is None
        session.do("edit", "", "INV-1")
        wait(session)
        events = session.state(after=start["next"])["events"]
        assert [e["t"] for e in events] == ["intro", "change"]
        assert events[-1] == {"t": "change", "lines": ["This data is read-only here."],
                              "applied": False}  # fmt: skip
        status = {r["all"]["id"]: r["all"]["status"] for r in session.look(
            "label", label="Invoice")["records"]}  # fmt: skip
        assert status["INV-1"] == "overdue"
    finally:
        session.close()


def test_a_stored_query_served_after_an_edit_says_which_rows_changed_and_why(tmp_path):
    agent = Agent(
        [use("run", query=UNPAID_QUERY, question=UNPAID)],
        lambda m: [use("remember", answer_id=result_of(m)["answer_id"])],
        [say("INV-1 and INV-2.")],
        [use("ask", question=UNPAID)],
        [say("Still two.")],
        [use("ask", question=UNPAID)],
        [say("Now one.")],
    )
    session = company_session(tmp_path, agent)
    try:
        session.do("ask", "agent-a", UNPAID)
        taught = wait(session)
        assert taught["events"][-1]["rows_changed"] is None
        # served again with the data as it was: nothing to compare
        session.do("ask", "agent-b", UNPAID)
        served = wait(session)
        closing = session.state(after=taught["next"])["events"][-1]
        assert closing["source"] == FROM_MEMORY and closing["rows_changed"] is None
        session.do("edit", "", "INV-1")
        edited = wait(session)
        session.do("ask", "agent-c", UNPAID)
        wait(session)
        events = session.state(after=edited["next"])["events"]
        closing = events[-1]
        assert closing["t"] == "closing" and closing["source"] == FROM_MEMORY
        assert closing["rows_changed"] == {
            "columns": ["invoice", "amount"],
            "count": 1,
            "rows": [{"key": "INV-1", "was": ["INV-1", "300.00"], "now": None}],
            "because": ["INV-1 marked paid (300.00)"],
        }
        assert served["next"] < edited["next"]
    finally:
        session.close()


def test_a_follow_up_after_an_edit_tells_the_agent_what_a_person_changed(tmp_path):
    agent = Agent(
        [use("run", query=UNPAID_QUERY, question=UNPAID)],
        [say("INV-1 and INV-2.")],
        [say("Still two.")],
        [say("Now one.")],
    )
    session = company_session(tmp_path, agent)
    try:
        session.do("ask", "agent-a", UNPAID)
        wait(session)
        session.do("ask", "agent-a", UNPAID)  # no edit in between: nothing to tell
        wait(session)
        quiet = agent.seen[-1][0]["content"]
        assert "Earlier in this session" in quiet and "changed the data" not in quiet
        assert "\n\nNow: " in quiet  # the template as before
        session.do("edit", "", "INV-1")
        wait(session)
        session.do("ask", "agent-a", UNPAID)
        wait(session)
        told = agent.seen[-1][0]["content"]
        assert "Since then a person changed the data: INV-1 marked paid (300.00)." in told
        assert told.endswith("Now: " + UNPAID)
    finally:
        session.close()


def test_the_page_server_serves_records_and_the_records_behind_a_row(commits_path, tmp_path):
    import threading
    import urllib.error
    import urllib.parse
    import urllib.request

    from shuttle.session import web

    def call(server, path, body=None, headers=None):
        url = f"http://127.0.0.1:{server.server_address[1]}{path}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=5) as reply:
                return reply.status, json.loads(reply.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    session = web_session(commits_path, tmp_path, Agent(*teach_files()))
    server = web.make_server(session, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    json_type = {"Content-Type": "application/json"}
    try:
        status, files = call(server, "/api/records?label=File")
        assert status == 200 and files["label"] == "File" and files["count"] == 3
        status, said = call(server, "/api/records?label=" + urllib.parse.quote("No such"))
        assert status == 200 and said == {"error": "no label 'No such' in this data"}
        assert call(server, "/api/records?label=File", headers={"Host": "evil.example"})[0] == 403

        session.do("ask", "agent-a", FILES)
        state = wait(session)
        answer = state["events"][-1]["answer_id"]
        status, behind = call(server, "/api/behind", {"answer": answer, "row": 1}, json_type)
        assert status == 200 and behind["kind"] == "one"
        assert behind["record"]["all"]["path"] == "src/db.py"
        assert behind["row"] == [["path", "src/db.py"]]
        status, said = call(server, "/api/behind", {"answer": "nope", "row": 0}, json_type)
        assert status == 200 and said == {"error": "that row is not kept"}
        plain = {"Content-Type": "text/plain"}
        assert call(server, "/api/behind", {"answer": answer, "row": 0}, plain)[0] == 403
        assert call(server, "/api/behind", [1, 2], json_type)[0] == 400
    finally:
        server.shutdown()
        server.server_close()
        session.close()


def test_shipped_more_to_try_lists_are_well_formed():
    for tour in (*TOURS.values(), READINGS):
        items = tour.tries
        assert 8 <= len(items) <= 24, tour.data
        texts = [t.text for t in items]
        assert len(set(texts)) == len(texts)
        steps = {s.text: s.who for s in tour.steps if s.kind == "ask"}
        assert not set(texts) & (set(tour.more) | set(steps))  # the chips are not repeated
        known = {**steps, **dict.fromkeys(tour.more, "")}
        for i, item in enumerate(items):
            assert item.heading in TRY_HEADINGS and item.text.strip() and item.who, item
            if i:
                assert item.who != items[i - 1].who, item  # never a follow-up by accident
            if item.heading in ("Other words", "Other value"):
                assert item.after, item
            if item.after:
                earlier = {t.text: t.who for t in items[:i]}
                assert item.after in {**known, **earlier}, item  # names an existing original
                assert item.who != {**known, **earlier}[item.after], item  # another asker
                assert item.short and len(item.short.split()) <= 8, item
        for i, item in enumerate(items):  # a new question has its own rewording to follow
            if item.heading == "New":
                assert any(
                    t.heading == "Other words" and t.after == item.text for t in items[i + 1 :]
                ), item
    assert {t.heading for t in COMPANY.tries} >= set(TRY_HEADINGS[:4])
    assert READINGS.tries == COMPANY.tries  # the readings tour runs on the company data


def test_every_tour_caption_is_at_most_eight_words():
    # the page shows the caption under each question; page copy is labels, not paragraphs
    for tour in (*TOURS.values(), READINGS):
        for step in tour.steps:
            assert step.caption, step.text
            assert len(step.caption.split()) <= 8, step.caption


def test_a_contradicted_stored_query_says_it_was_served_now_and_stops_from_the_next():
    # retail, after a data change: the answer was served from memory, so the line must not
    # say the memory stops serving it as if it had not been
    data = {
        "status": "answered", "trust": "low", "columns": ["n"], "rows": [[3]],
        "query": "MATCH (o:Order) RETURN count(o) AS n", "params": {},
        "trust_reasons": ["an earlier answer (a1) to the same query returned something else"],
    }  # fmt: skip
    did, outcome, detail = narrate.step_lines(Step("ask", {}, data))
    text = " ".join(" ".join(detail).split())
    assert outcome == "found; run on the data now: 1 row"
    assert "The memory served it this once, with the rows below as they are now" in text
    assert "from the next question on, it does not serve it" in text
    assert "stops serving it until" not in text


def test_the_missing_key_line_names_the_env_file_override():
    from shuttle.cli_try import missing_keys_line

    assert "in .env in the repository root" in missing_keys_line(["ANTHROPIC_API_KEY"], "")
    line = missing_keys_line(["ANTHROPIC_API_KEY"], "/tmp/keys.env")
    assert "Put it in /tmp/keys.env" in line and "repository root" not in line
