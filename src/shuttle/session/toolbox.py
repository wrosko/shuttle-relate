"""shuttle's MCP tools, called in this process for the session's agent.

The server is the one `shuttle mcp` serves (teach mode, with the findings tools), built on a
memory connection and a data connection that keep every statement they run, so each `Step`
carries the Relate statements behind it: those on the memory graph and those on the data.
Everything runs on the calling thread: Relate connections are bound to the thread that
opened them.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from shuttle import matchlog
from shuttle.errors import ProviderError, ShuttleError
from shuttle.graph import Ledger, connect
from shuttle.graph.registry import TemplateStore
from shuttle.graph.trace import Statement, Traced, watch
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


QUIET = "records"  # the tool name of a read that is not reported

# Teach mode as the session runs it: the match search runs from the second stored query on
# (the library's default waits for more than `TeachSettings.shortlist_above`, 15), so the page
# can show the real search behind every match. At or below `shortlist_top` servable stored
# queries the search returns every one of them (the vector arm ranks every servable template,
# k=30), so the decision model is shown the same set as without it, in fused-score order
# (`tests/test_matchview.py`).
SESSION_TEACH = TeachSettings(shortlist_above=1)


class Toolbox:
    def __init__(
        self,
        store: str | Path,
        memory: str | Path,
        provider_for: Callable[[Ledger], Any],
        settings: AskSettings | None = None,
        tools: tuple[str, ...] = AGENT_TOOLS,
        teach: TeachSettings | None = None,
    ):
        self.store, self.memory = Path(store), Path(memory)
        self._settings = settings
        self._teach = teach or SESSION_TEACH
        self._names = tools
        self._traced = Traced(connect(self.memory, read_only=False, create=True))
        self.ledger = Ledger(self._traced)
        # called with (statement, the tool that ran it or "change") as each statement on the
        # data finishes
        self.on_data: Callable[[Statement, str], None] | None = None
        self.on_call: Callable[[str, dict[str, Any]], None] | None = None  # a tool call starts
        # arguments the session sets on a tool whatever the agent passes ({tool: {arg: value}}):
        # a correction for one asker pins `recall`'s scope
        self.pinned: dict[str, dict[str, Any]] = {}
        self._tool = ""
        try:
            self.provider = provider_for(self.ledger)
            self.graph: Graph = self._open_data()
            self._loop = asyncio.new_event_loop()
            self._build()
        except BaseException:
            self.ledger.close()
            raise

    def _open_data(self) -> Graph:
        """The data, read-only. Its schema is read first; what runs after that is traced."""
        graph = open_graph(self.store)
        self._data = watch(graph.conn, self._ran_on_data)
        return graph

    def _ran_on_data(self, statement: Statement) -> None:
        if self.on_data is not None and self._tool != QUIET:
            self.on_data(statement, self._tool)

    @property
    def memory_conn(self) -> Any:
        """The memory's connection without the trace, for reads that are not part of a step."""
        return self._traced._conn

    def _build(self) -> None:
        self._server = build_server(
            self.graph, self.ledger, self.provider, self._settings, teach=self._teach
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
        args.update(self.pinned.get(name, {}))
        before = self.spend()
        self._traced.take()
        self._data.take()
        self._tool = name
        if self.on_call is not None:
            self.on_call(name, args)
        started = time.perf_counter()
        data: dict[str, Any] | None = None
        with matchlog.recording() as observed:
            try:
                result = self._loop.run_until_complete(self._server.call_tool(name, args))
                text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
                error = bool(getattr(result, "is_error", False))
            except Exception as exc:  # the agent's to handle, not a crash
                text, error = f"Error: {' '.join(str(exc).split())}", True
            finally:
                self._tool = ""
        finished = time.perf_counter()
        # what the tool ran, before the session's own reads (`spend`) add to the trace
        statements = tuple(self._traced.take())
        data_statements = tuple(self._data.take())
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
        if name == "ask" and data and data.get("status") == "answered":
            data = self._stored_for(data)
        return Step(
            tool=name,
            args=args,
            data=data,
            text=text,
            error=error,
            seconds=finished - started,
            at=finished - since if since else 0.0,
            statements=statements,
            data_statements=data_statements,
            judgment_usd=after[0] - before[0],
            judgments=after[1] - before[1],
            observed=tuple(observed),
        )

    def _stored_for(self, data: dict[str, Any]) -> dict[str, Any]:
        """A served answer with what the session needs to show it plainly: the question its
        stored query was taught for (`stored_for`) and the values it was taught with
        (`taught_with`, by parameter). Read off the memory outside the step's trace; what the
        agent was sent is unchanged."""
        template_id = str(data.get("template_id") or "")
        if not template_id:
            return data
        try:
            record = TemplateStore(self.memory_conn, read_only=True).get(template_id)
        except ShuttleError:
            return data
        taught = {spec.name: spec.example for spec in record.parameters}
        return {**data, "stored_for": record.canonical_question, "taught_with": taught}

    def read_data(self, read: Callable[[Any], T]) -> T:
        """Run a read on the data that is no part of a step: a look at single records. It is
        not reported as a statement of the session."""
        self._tool = QUIET
        try:
            return read(self.graph.conn)
        finally:
            self._tool = ""
            self._data.take()

    def change_data(self, write: Callable[[Any], T]) -> T:
        """Apply a change to the data store: close the read-only connection, open the file for
        writing, run `write`, and open it read-only again. The memory is not told."""
        self.graph.conn.close()
        try:
            conn = connect(self.store, read_only=False)
            self._tool = "change"
            try:
                watch(conn, self._ran_on_data)
                return write(conn)
            finally:
                self._tool = ""
                conn.close()
        finally:
            self.graph = self._open_data()
            self._build()

    def close(self) -> None:
        self._loop.close()
        self.ledger.close()
        self.graph.conn.close()
