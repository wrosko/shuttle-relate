"""The agent loop of the live session: a model turn, its tool calls, the next turn.

One question is one conversation. The model gets the system prompt, shuttle's tools and the
question; each tool call goes to the toolbox and its result back to the model; the loop ends
when the model answers in text. If it is about to finish with recorded runs it never taught
the memory, it is reminded once (the benchmark's agents get the same kind of reminder).
`on_event` is called as things happen, so the session can print them.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from shuttle.providers.agent import AgentClient, System
from shuttle.session.model import Exchange, Step
from shuttle.session.prompts import NOTE_REMINDER, REMINDER, SYSTEM

MAX_TURNS = 14
STOPPED = {
    "refusal": "the model declined to answer",
    "max_tokens": "the model ran out of output tokens",
    "pause_turn": "the model paused the turn",
}
TEACHES = ("remember", "note")


class Tools(Protocol):
    tools: list[dict[str, Any]]

    def call(self, name: str, args: dict[str, Any], who: str = "", since: float = 0.0) -> Step: ...


# (kind, payload): "thinking" None, "says" str, "step" Step, "reminded" None, "answer" str
Event = tuple[str, Any]


def needs_reminder(exchange: Exchange) -> str:
    """The reminder the agent is owed before it finishes, or "": `REMINDER` when it recorded a
    run with rows and taught the memory nothing, `NOTE_REMINDER` when its answer rests on
    several different runs with rows and it stored no conclusion for them."""
    if exchange.reminded:
        return ""
    ran = {
        " ".join(str(s.args.get("query", "")).split())
        for s in exchange.steps
        if s.tool == "run" and s.status == "ran" and (s.data or {}).get("row_count")
    }
    used = {s.tool for s in exchange.steps if not s.error}
    if ran and not used & set(TEACHES):
        return REMINDER
    if len(ran) > 1 and not used & {"note", "recall"}:
        return NOTE_REMINDER
    return ""


def run_exchange(
    client: AgentClient,
    toolbox: Tools,
    who: str,
    question: str,
    *,
    message: str = "",
    on_event: Callable[[Event], None] = lambda event: None,
    budget_left: Callable[[Exchange], float] | None = None,
    max_turns: int = MAX_TURNS,
    remind: bool = True,
    system: System = SYSTEM,
) -> Exchange:
    """Put `question` to the agent `who` and run until it answers. `message` is what the model
    is sent when that is more than the question (a follow-up with context, a correction).
    `budget_left` returns the dollars still to spend given the exchange so far; at or below
    zero the loop stops before the next model turn. `system` is the system prompt (the live
    session passes `prompts.system(today)`)."""
    exchange = Exchange(who=who, question=question)
    started = time.perf_counter()
    messages: list[dict[str, Any]] = [{"role": "user", "content": message or question}]
    names = {tool["name"] for tool in toolbox.tools}
    try:
        for _ in range(max_turns):
            if budget_left is not None and budget_left(exchange) <= 0:
                exchange.failure = "the session's spending limit is reached"
                break
            on_event(("thinking", None))
            reply = client.reply(system, toolbox.tools, messages)
            exchange.turns += 1
            exchange.agent_usd += reply.cost_usd
            if reply.stop_reason in STOPPED:
                exchange.failure = STOPPED[reply.stop_reason]
                break
            content = [dict(block) for block in reply.content]
            texts = [b["text"].strip() for b in content if b.get("type") == "text" and b["text"]]
            uses = [b for b in content if b.get("type") == "tool_use"]
            if not uses:
                reminder = needs_reminder(exchange) if remind else ""
                if reminder:
                    exchange.reminded = True
                    on_event(("reminded", "note" if reminder == NOTE_REMINDER else "teach"))
                    messages.append({"role": "assistant", "content": content})
                    messages.append({"role": "user", "content": reminder})
                    continue
                exchange.answer = "\n".join(t for t in texts if t)
                if not exchange.answer:
                    exchange.failure = "the model gave no answer"
                break
            for text in texts:
                exchange.says.append(text)
                on_event(("says", text))
            messages.append({"role": "assistant", "content": content})
            results = []
            for block in uses:
                name, args = block["name"], block.get("input") or {}
                if name not in names:
                    step = Step(name, dict(args), None, f"Error: unknown tool {name}", True)
                else:
                    step = toolbox.call(name, dict(args), who, started)
                exchange.steps.append(step)
                exchange.judgment_usd += step.judgment_usd
                on_event(("step", step))
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": step.text,
                        "is_error": step.error,
                    }
                )
            messages.append({"role": "user", "content": results})
        else:
            exchange.failure = f"no answer after {max_turns} model turns"
    finally:
        exchange.seconds = time.perf_counter() - started
    if exchange.answer:
        on_event(("answer", exchange.answer))
    return exchange
