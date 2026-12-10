"""shuttle's MCP tools, called in this process for the session's agent.

The server is the one `shuttle mcp` serves (teach mode, with the findings tools), built on a
memory connection that keeps every statement it runs, so each `Step` carries the Relate
statements behind it. Everything runs on the calling thread: Relate connections are bound to
the thread that opened them.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from shuttle.errors import ProviderError
from shuttle.graph import Ledger, connect
from shuttle.graph.trace import Traced
from shuttle.mcp_server import build_server
from shuttle.pipeline import AskSettings, Graph, open_graph
from shuttle.session.model import Step
from shuttle.teach import TeachSettings

# The tools the session's agent gets, of the 21 the server offers.
AGENT_TOOLS = ("ask", "find", "run", "remember", "note", "recall", "why", "schema")

# A tool error that says the decision backend refused the key or has no credit: nothing the
# agent can do about it, so the session stops with that line.
_ACCOUNT = re.compile(
    r"rejected the key|_API_KEY is not set|not accepting calls|HTTP 40[123]\b|no credit left"
    r"|spending limit"
)
T = TypeVar("T")


def account_problem(text: str) -> bool:
    return bool(_ACCOUNT.search(text or ""))


class Toolbox:
    def __init__(
        self,
        store: str | Path,
        memory: str | Path,
        provider_for: Callable[[Ledger], Any],
        settings: AskSettings | None = None,
        tools: tuple[str, ...] = AGENT_TOOLS,
    ):
        self.store, self.memory = Path(store), Path(memory)
        self._settings = settings
        self._names = tools
        self._traced = Traced(connect(self.memory, read_only=False, create=True))
        self.ledger = Ledger(self._traced)
        try:
            self.provider = provider_for(self.ledger)
            self.graph: Graph = open_graph(self.store)
            self._loop = asyncio.new_event_loop()
            self._build()
        except BaseException:
            self.ledger.close()
            raise

    def _build(self) -> None:
        self._server = build_server(
            self.graph, self.ledger, self.provider, self._settings, teach=TeachSettings()
        )
        listed = {t.name: t for t in self._loop.run_until_complete(self._server.list_tools())}
        self.tools = [
            {
                "name": name,
                "description": listed[name].description,
                "input_schema": listed[name].input_schema,
            }
            for name in self._names
        ]
        self._takes_caller = {
            name
            for name in self._names
            if "caller" in (listed[name].input_schema.get("properties") or {})
        }

    def spend(self) -> tuple[float, int]:
        """What shuttle's own model calls have cost so far, and how many there were, from the
        decisions recorded in the memory."""
        cost, calls = 0.0, 0
        for record in self.ledger.iter_decisions():
            cost += record.cost_usd
            calls += 1
        return cost, calls

    def call(self, name: str, args: dict[str, Any], who: str = "", since: float = 0.0) -> Step:
        """Call one tool as `who`. A tool that fails comes back as an error step; an account
        problem (key rejected, no credit) is raised, because no later step can work."""
        args = dict(args)
        if who and name in self._takes_caller:
            args["caller"] = who
        before = self.spend()
        self._traced.take()
        started = time.perf_counter()
        data: dict[str, Any] | None = None
        try:
            result = self._loop.run_until_complete(self._server.call_tool(name, args))
            text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
            error = bool(getattr(result, "is_error", False))
        except Exception as exc:  # the agent's to handle, not a crash
            text, error = f"Error: {' '.join(str(exc).split())}", True
        finished = time.perf_counter()
        if error and account_problem(text):
            line = text.removeprefix("Error: ").removeprefix(f"Error executing tool {name}: ")
            raise ProviderError(line)
        if not error:
            try:
                parsed = json.loads(text)
                data = parsed if isinstance(parsed, dict) else None
            except ValueError:
                data = None
        detail = " ".join(str((data or {}).get("detail") or "").split())
        if account_problem(detail):
            # The memory's decision model refused the key or has no credit. The tool still
            # returned something (a miss, a refusal), but nothing the agent does next can be
            # judged: the session stops with that line.
            raise ProviderError(detail.removeprefix("provider: "))
        after = self.spend()
        return Step(
            tool=name,
            args=args,
            data=data,
            text=text,
            error=error,
            seconds=finished - started,
            at=finished - since if since else 0.0,
            statements=tuple(self._traced.take()),
            judgment_usd=after[0] - before[0],
            judgments=after[1] - before[1],
        )

    def change_data(self, write: Callable[[Any], T]) -> T:
        """Apply a change to the data store: close the read-only connection, open the file for
        writing, run `write`, and open it read-only again. The memory is not told."""
        self.graph.conn.close()
        try:
            conn = connect(self.store, read_only=False)
            try:
                return write(conn)
            finally:
                conn.close()
        finally:
            self.graph = open_graph(self.store)
            self._build()

    def close(self) -> None:
        self._loop.close()
        self.ledger.close()
        self.graph.conn.close()
