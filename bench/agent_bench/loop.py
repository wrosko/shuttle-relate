"""The agent loop: Anthropic Messages API, manual tool use, one question at a time.

An arm is a system prompt, a tool list and an executor. Everything else is shared by every
arm: model, effort, `max_tokens`, the turn cap, prompt caching (an explicit breakpoint on the
system block plus top-level automatic caching), and the final answer through a strict
`submit_answer` tool. A turn that ends without that tool gets one reminder. No sampling
parameters, no prefill, `tool_choice` auto. `refusal`, `max_tokens` and `pause_turn` stop
reasons count as failures.

The model client is anything with `create(**request) -> dict` (the response as a dict).
`AnthropicClient` is the real one; tests pass a scripted fake.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from agent_bench.prompts import SUBMIT

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}
# USD per million tokens (platform.claude.com pricing page, read 2026-12-09). Cache writes are
# the 5-minute TTL. Haiku 5.5 has a higher tier for prompts over 100k tokens.
PRICES = {
    "claude-sonnet-5-5": {"in": 2.00, "cw": 2.50, "cr": 0.10, "out": 10.00},
    "claude-haiku-5-5": {"in": 0.10, "cw": 0.125, "cr": 0.01, "out": 0.50},
    "claude-haiku-5-5@long": {"in": 0.50, "cw": 0.625, "cr": 0.05, "out": 2.50},
}
MAX_TURNS = 25
# The investigation sets need more steps; one cap for every arm and phase on those sets.
INVESTIGATION_MAX_TURNS = 40
MAX_TOKENS = 8000
NUDGE = "Call submit_answer with your final answer."
USAGE_KEYS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


class Client(Protocol):
    def create(self, **request: Any) -> dict: ...


@dataclass
class ToolResult:
    """What an executor returns for one tool call. `events` carries arm-specific facts
    (shuttle: status, path, model spend inside the tool) into the per-question record."""

    text: str
    is_error: bool = False
    seconds: float = 0.0
    events: dict = field(default_factory=dict)


@dataclass
class Arm:
    name: str
    system: str
    tools: list[dict]
    execute: Callable[[str, dict], ToolResult]
    # a tool that must have been called without error before `submit_answer` is taken: a
    # first submit without it is answered once with a reminder (counted in `Run.reminders`)
    require: str | None = None


@dataclass
class Run:
    turns: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    usage: dict = field(default_factory=lambda: dict.fromkeys(USAGE_KEYS, 0))
    agent_cost_usd: float = 0.0
    api_s: float = 0.0
    tool_s: float = 0.0
    final: dict | None = None
    failure: str | None = None
    nudges: int = 0
    reminders: int = 0
    stop_reasons: list = field(default_factory=list)
    per_turn_cache_read: list = field(default_factory=list)
    calls: list = field(default_factory=list)  # name, input, error, events, result (cut short)


def cost_of(model: str, usage: dict) -> float:
    inp, cw, cr, out = (usage.get(k) or 0 for k in USAGE_KEYS)
    key = model
    if model == "claude-haiku-5-5" and inp + cw + cr > 100_000:
        key = "claude-haiku-5-5@long"
    p = PRICES[key]
    return (inp * p["in"] + cw * p["cw"] + cr * p["cr"] + out * p["out"]) / 1e6


class AccountStop(RuntimeError):
    """An account-level API error (credit, usage limit, authentication): stop the run, do not
    record it as the agent's failure."""


def anthropic_key() -> str:
    """ANTHROPIC_API_KEY from the environment, else from the file `SHUTTLE_ENV_FILE` names.
    The value is never printed."""
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    env_file = os.environ.get("SHUTTLE_ENV_FILE", "").strip()
    if not key and env_file and Path(env_file).is_file():
        for line in Path(env_file).read_text().splitlines():
            if line.startswith("ANTHROPIC_API_KEY="):
                key = line.split("=", 1)[1].strip().strip("\"'")
    if not key:
        raise SystemExit(
            "ANTHROPIC_API_KEY is not set (in the environment or in the file SHUTTLE_ENV_FILE "
            "names); the agent needs it. Use --dry-run to check a run without a key."
        )
    return key


class AnthropicClient:
    def __init__(self) -> None:
        import anthropic  # imported here so the offline test needs no SDK and no key

        self._client = anthropic.Anthropic(api_key=anthropic_key(), max_retries=4)

    def create(self, **request: Any) -> dict:
        return self._client.messages.create(**request).to_dict(mode="json")


def run_question(
    client: Client,
    model: str,
    arm: Arm,
    question: str,
    effort: str = "medium",
    max_turns: int = MAX_TURNS,
) -> Run:
    run = Run()
    messages: list[dict] = [{"role": "user", "content": question}]
    tools = [*arm.tools, SUBMIT]
    nudged = False
    for _ in range(max_turns):
        request = {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "system": [
                {"type": "text", "text": arm.system, "cache_control": {"type": "ephemeral"}}
            ],
            "tools": tools,
            "messages": messages,
            "output_config": {"effort": effort},
            "cache_control": {"type": "ephemeral"},
        }
        t0 = time.perf_counter()
        try:
            response = client.create(**request)
        except Exception as error:  # an API error after the SDK's retries
            text = str(error).lower()
            if any(k in text for k in ("usage limit", "credit balance", "authentication")):
                raise AccountStop(f"{type(error).__name__}: {str(error)[:160]}") from error
            run.failure = f"api_error:{type(error).__name__}"
            return run
        run.api_s += time.perf_counter() - t0
        run.turns += 1
        usage = response.get("usage") or {}
        for k in USAGE_KEYS:
            run.usage[k] += usage.get(k) or 0
        run.per_turn_cache_read.append(usage.get("cache_read_input_tokens") or 0)
        run.agent_cost_usd += cost_of(model, usage)
        stop = response.get("stop_reason")
        run.stop_reasons.append(stop)
        content = response.get("content") or []
        if stop in ("refusal", "max_tokens", "pause_turn"):
            run.failure = stop
            return run
        uses = [b for b in content if b.get("type") == "tool_use"]
        submitted = [b for b in uses if b["name"] == SUBMIT["name"]]
        if submitted:
            done = any(c["tool"] == arm.require and not c["error"] for c in run.calls)
            if arm.require and not done and not run.reminders:
                run.reminders += 1
                messages.append({"role": "assistant", "content": content})
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": b["id"],
                                "content": f"Not submitted yet: call {arm.require} first, as "
                                "instructed, then submit the same answer again."
                                if b["name"] == SUBMIT["name"]
                                else "Not run: submit again after the missing step.",
                                "is_error": True,
                            }
                            for b in uses
                        ],
                    }
                )
                continue
            run.final = submitted[-1].get("input")
            return run
        if stop == "tool_use" and uses:
            messages.append({"role": "assistant", "content": content})
            results = []
            for block in uses:
                result = arm.execute(block["name"], block.get("input") or {})
                run.tool_calls += 1
                run.tool_errors += int(result.is_error)
                run.tool_s += result.seconds
                run.calls.append(
                    {
                        "tool": block["name"],
                        "input": block.get("input"),
                        "error": result.is_error,
                        "events": result.events,
                        "result": result.text[:600],
                    }
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": result.text,
                        "is_error": result.is_error,
                    }
                )
            messages.append({"role": "user", "content": results})
            continue
        texts = [b["text"] for b in content if b.get("type") == "text"]
        try:  # a final answer written as JSON text instead of the tool is accepted as measured
            final = json.loads(texts[0])
            if isinstance(final, dict):
                run.final = final
                return run
        except (IndexError, ValueError):
            pass
        if nudged:
            run.failure = "no_final"
            return run
        nudged = True
        run.nudges += 1
        messages.append({"role": "assistant", "content": content})
        messages.append({"role": "user", "content": NUDGE})
    run.failure = "turn_cap"
    return run
