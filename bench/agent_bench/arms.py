"""The three tool sets the agent is given.

- `plain`: `get_schema` (complete, from Relate's schema procedures) and `read_cypher` (one
  read-only query, at most 50 rows back).
- `shuttle`: shuttle's own MCP server, built in process with `shuttle.mcp_server.build_server`
  and called through `call_tool`, so the tool names, descriptions and results are exactly what
  an MCP client gets. `writers` mode exposes `ask`, `resolve`, `ask_compound` and `schema`;
  `teach` mode adds `run` and `remember`. shuttle's own model spend is read from the decisions
  it records in the memory store.
- `relate-mcp`: Relate's stock MCP server (`relate serve --mcp stdio --read-only`), with the
  server's own tool names, descriptions and schemas. Needs `RELATE_BIN`.

A `.rl` store admits one open connection at a time: each arm opens its own and one process
runs one arm.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import inspect
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from agent_bench.loop import AccountStop, Arm, ToolResult
from agent_bench.prompts import (
    PLAIN_TOOL_BULLETS,
    PROMPTS,
    SYSTEM_FINDINGS_INVESTIGATOR,
    SYSTEM_FINDINGS_REUSE,
    SYSTEM_PLAIN,
)

MAX_ROWS = 50
TIMEOUT_S = 15.0


def jsonable(v: Any) -> Any:
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if hasattr(v, "relationships") and hasattr(v, "nodes"):  # a path
        return {
            "nodes": [jsonable(n) for n in v.nodes],
            "relationships": [jsonable(r) for r in v.relationships],
        }
    if hasattr(v, "labels") and hasattr(v, "properties"):  # a node
        return {"labels": list(v.labels), "properties": jsonable(dict(v.properties))}
    if hasattr(v, "type") and hasattr(v, "properties"):  # a relationship
        return {"type": v.type, "properties": jsonable(dict(v.properties))}
    if isinstance(v, (str, int, bool)) or v is None:
        return v
    return str(v)


# --------------------------------------------------------------------------------- plain


class PlainGraph:
    """One read-only Relate connection; untrusted queries run only if Relate classifies them
    read-only."""

    def __init__(self, path: str | Path, timeout_s: float = TIMEOUT_S) -> None:
        import relate

        self.conn = relate.connect(database=str(path), read_only=True)
        self.conn.statement_timeout = timeout_s
        self._schema: dict | None = None

    def close(self) -> None:
        if not self.conn.closed:
            self.conn.close()

    def run_gold(self, cypher: str, params: dict | None = None) -> list[dict]:
        assert self.conn.classify(cypher).query_type == "r", cypher
        return jsonable(self.conn.execute(cypher, params or {}).data())

    def schema(self) -> dict:
        """Labels, relationship types with endpoint patterns, and property types, from
        `db.schema.nodeTypeProperties`, `db.schema.relTypeProperties` and
        `db.schema.visualization` (complete, not sampled)."""
        if self._schema is not None:
            return self._schema
        nprops = self.conn.execute("CALL db.schema.nodeTypeProperties()").data()
        rprops = self.conn.execute("CALL db.schema.relTypeProperties()").data()
        vis = self.conn.execute("CALL db.schema.visualization()").data()[0]
        nodes: dict[str, dict] = {}
        for r in nprops:
            for label in r["nodeLabels"]:
                nodes.setdefault(label, {})
                if r["propertyName"]:
                    nodes[label][r["propertyName"]] = "|".join(r["propertyTypes"])
        rels: dict[str, dict] = {}
        for r in rprops:
            t = r["relType"].strip(":[]` ").lstrip(":")
            rels.setdefault(t, {"patterns": [], "properties": {}})
            if r["propertyName"]:
                rels[t]["properties"][r["propertyName"]] = "|".join(r["propertyTypes"])
        id2label = {n.id: next(iter(n.labels)) for n in vis["nodes"]}
        for rel in vis["relationships"]:
            pattern = f"(:{id2label[rel.start_node]})-[:{rel.type}]->(:{id2label[rel.end_node]})"
            rels.setdefault(rel.type, {"patterns": [], "properties": {}})["patterns"].append(
                pattern
            )
        self._schema = {
            "node_labels": {k: dict(sorted(v.items())) for k, v in sorted(nodes.items())},
            "relationship_types": dict(sorted(rels.items())),
        }
        return self._schema

    def read_cypher(self, query: Any, params: Any = None) -> ToolResult:
        t0 = time.perf_counter()
        if not isinstance(query, str) or not query.strip():
            return ToolResult("Error: query must be a non-empty string.", True)
        if params is not None and not isinstance(params, dict):
            return ToolResult("Error: params must be an object.", True)
        try:
            kind = self.conn.classify(query).query_type
        except Exception as error:  # syntax errors surface here
            return ToolResult(f"Error: {type(error).__name__}: {error}", True)
        if kind != "r":
            return ToolResult(
                f"Error: only read-only queries are allowed (query classified as '{kind}').", True
            )
        try:
            rows = jsonable(self.conn.execute(query, params or {}).data())
        except Exception as error:
            return ToolResult(f"Error: {type(error).__name__}: {error}", True)
        out: dict[str, Any] = {"rows": rows[:MAX_ROWS], "row_count": len(rows)}
        if len(rows) > MAX_ROWS:
            out["note"] = f"Result truncated: showing the first {MAX_ROWS} of {len(rows)} rows."
        return ToolResult(json.dumps(out, default=str), False, time.perf_counter() - t0)


READ_CYPHER = {
    "name": "read_cypher",
    "description": (
        "Run a read-only Cypher query against the graph and return the rows as JSON (at most 50 "
        "rows; a note says when the result was truncated). Write queries are rejected. Errors "
        "are returned as the tool result."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "A read-only Cypher query."},
            "params": {
                "type": "object",
                "description": "Query parameters, referenced as $name in the query.",
            },
        },
        "required": ["query"],
    },
}
GET_SCHEMA = {
    "name": "get_schema",
    "description": (
        "Return the graph schema: node labels with property names and types, and relationship "
        "types with their (start)-[:TYPE]->(end) patterns and properties."
    ),
    "input_schema": {"type": "object", "properties": {}},
}


def plain_arm(graph: PlainGraph) -> Arm:
    schema_json = json.dumps(graph.schema(), separators=(",", ":"))

    def execute(name: str, args: dict) -> ToolResult:
        if name == "get_schema":
            return ToolResult(schema_json)
        if name == "read_cypher":
            return graph.read_cypher(args.get("query"), args.get("params"))
        return ToolResult(f"Error: unknown tool {name}", True)

    return Arm("plain", SYSTEM_PLAIN, [GET_SCHEMA, READ_CYPHER], execute)


# ------------------------------------------------------------------------------- shuttle

WRITERS_TOOLS = ("ask", "resolve", "ask_compound", "schema")
TEACH_TOOLS = (*WRITERS_TOOLS, "run", "remember")
FINDINGS_TOOLS = ("note", "find", "rerun")
NO_FINDINGS = "findings tools not available in this shuttle build"
CALLER_A = "analyst-a"  # phase 1, the investigator
CALLER_B = "analyst-b"  # phase 2, the later agent


# What shuttle says when its decision backend will take no calls: the key was rejected (HTTP
# 401 or 403, which is also what a key at its own spending limit returns) or the account has no
# credit (402). A run that went on would measure shuttle without its decisions.
DECISION_STOP = re.compile(r"OpenRouter rejected the key|HTTP 40[123]\b|no credit left")


def decision_stop(text: str) -> str | None:
    """The reason to stop a run, when a tool error says the decision backend refused the key or
    is out of credit; None for any other text."""
    found = DECISION_STOP.search(text or "")
    if not found:
        return None
    return (
        f"shuttle's decision backend refused the call ({' '.join(text.split())[:200]}). "
        "Nothing after this would be measured with decisions: fix the key or its limit and "
        "rerun (finished records are kept)."
    )


class FindingsUnavailable(RuntimeError):
    """The shuttle server does not list `note`, `find` and `rerun`."""


def norm_query(query: Any) -> str:
    """A Cypher text with whitespace collapsed, for comparing a run with a recorded step."""
    return " ".join(str(query or "").split())


def query_shape(query: Any) -> str:
    """A Cypher text with its quoted strings and numbers masked, for telling a recorded step
    run again with other values from a query written from scratch."""
    import re

    text = re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", "?", norm_query(query))
    return re.sub(r"(?<![\w$.])\d+(?:\.\d+)?", "?", text)


def findings_events(name: str, args: dict, data: dict) -> dict:
    """What the findings analysis needs from one tool result (the record keeps result text
    cut to 600 characters). Read from `note`, `find`, `rerun` and `run` results."""
    if name == "note":
        flow = data.get("flow") or {}
        return {
            "finding_id": data.get("finding_id"),
            "note_status": data.get("status"),
            "plan_id": flow.get("plan_id"),
            "answer_ids": list(args.get("answer_ids") or []),
        }
    if name == "find":
        found = []
        for f in data.get("findings") or []:
            flow = f.get("flow") or {}
            fresh = f.get("freshness") or {}
            found.append(
                {
                    "finding_id": f.get("finding_id"),
                    "kind": f.get("kind"),
                    "score": f.get("score"),
                    "matched": list(f.get("matched") or []),
                    "freshness": fresh.get("status"),
                    "changed": bool(f.get("changed")),
                    "plan_id": flow.get("plan_id"),
                    "step_queries": [norm_query(st.get("query")) for st in flow.get("steps") or []],
                    "rests_on": [
                        {"answer_id": r.get("answer_id"), "query": norm_query(r.get("query"))}
                        for r in f.get("rests_on") or []
                    ],
                }
            )
        return {"find_status": data.get("status"), "findings": found}
    if name == "rerun":
        return {
            "rerun_status": data.get("status"),
            "rerun_id": args.get("id"),
            "derived_from": data.get("derived_from"),
            "overrides": sorted((args.get("overrides") or {}).keys()),
            "replace": dict(args.get("replace") or {}),
            "params": sorted((args.get("params") or {}).keys()),
            "dry_run": bool(args.get("dry_run")),
            "steps": [
                {
                    "step": st.get("step"),
                    "matches_recorded": st.get("matches_recorded"),
                    "overridden": st.get("overridden"),
                    "row_count": st.get("row_count"),
                }
                for st in data.get("steps") or []
            ],
        }
    if name == "run":
        return {"answer_id": data.get("answer_id"), "run_query": norm_query(args.get("query"))}
    return {}


class ShuttleServer:
    """shuttle's MCP server for one store and one memory store, in this process and thread
    (Relate connections are thread-affine; tools are awaited on a loop in this thread).

    `mode` is SHUTTLE_MISS: `writers` (two writers on a miss), `cheap` (writers with the cheap
    pair) or `teach` (a miss goes back to the agent with a brief). Schema notes are off unless
    SHUTTLE_SCHEMA_NOTES is set, as in every measured run."""

    def __init__(
        self,
        store: str | Path,
        memory: str | Path,
        mode: str,
        provider: Any = None,
        findings: bool = False,
    ) -> None:
        os.environ.setdefault("SHUTTLE_SCHEMA_NOTES", "off")
        os.environ["SHUTTLE_MISS"] = mode
        from shuttle.cli import _ask_settings
        from shuttle.config import load_settings
        from shuttle.graph import Ledger
        from shuttle.mcp_server import build_server
        from shuttle.pipeline import open_graph
        from shuttle.providers import build_provider
        from shuttle.teach import TeachSettings

        settings = load_settings()
        self.mode = settings.miss
        self.ledger = Ledger.open(memory)
        self.graph = open_graph(store)
        if provider is None:  # tests pass a FakeProvider
            provider = build_provider(settings, self.ledger.iter_decisions(), lazy_generate=True)
        kwargs: dict[str, Any] = {}
        if findings and "findings" in inspect.signature(build_server).parameters:
            kwargs["findings"] = True  # for a build that gates the tools behind a flag
        self.server = build_server(
            self.graph,
            self.ledger,
            provider,
            _ask_settings(argparse.Namespace(order=None), settings),
            teach=TeachSettings() if self.mode == "teach" else None,
            **kwargs,
        )
        self.loop = asyncio.new_event_loop()
        names = TEACH_TOOLS if self.mode == "teach" else WRITERS_TOOLS
        listed = {t.name: t for t in self.loop.run_until_complete(self.server.list_tools())}
        self.findings = findings
        self.findings_available = all(n in listed for n in FINDINGS_TOOLS)
        if findings:
            if not self.findings_available:
                self.close()
                raise FindingsUnavailable(NO_FINDINGS)
            names = (*names, *FINDINGS_TOOLS)
        self.tools = [
            {
                "name": n,
                "description": listed[n].description,
                "input_schema": listed[n].input_schema,
            }
            for n in names
        ]

    def spend(self) -> tuple[float, float, int, int]:
        """shuttle's model spend so far: (decision USD, writer USD, decision calls, writer
        calls), from the decisions recorded in the memory store."""
        decide = generate = 0.0
        n_decide = n_generate = 0
        for record in self.ledger.iter_decisions():
            if record.kind == "generate":
                generate += record.cost_usd
                n_generate += 1
            else:
                decide += record.cost_usd
                n_decide += 1
        return decide, generate, n_decide, n_generate

    def call(self, name: str, args: dict) -> ToolResult:
        before = self.spend()
        t0 = time.perf_counter()
        try:
            result = self.loop.run_until_complete(self.server.call_tool(name, args))
            text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
            is_error = bool(getattr(result, "is_error", False))
        except Exception as error:  # a tool error is the agent's to handle, not a crash
            text, is_error = f"Error: {' '.join(str(error).split())}", True
        stop = decision_stop(text) if is_error else None
        if stop:  # an account problem, not the agent's: stop the run loudly
            raise AccountStop(stop)
        seconds = time.perf_counter() - t0
        after = self.spend()
        events: dict[str, Any] = {
            "decide_usd": after[0] - before[0],
            "generate_usd": after[1] - before[1],
            "decide_calls": after[2] - before[2],
            "generate_calls": after[3] - before[3],
        }
        try:
            data = json.loads(text)
            events.update({k: data.get(k) for k in ("status", "path", "trust") if k in data})
            if isinstance(data, dict) and (
                name in FINDINGS_TOOLS or (name == "run" and self.findings)
            ):
                events.update(findings_events(name, args, data))
        except ValueError:
            pass
        return ToolResult(text, is_error, seconds, events)

    def close(self) -> None:
        self.loop.close()
        self.ledger.close()
        self.graph.conn.close()


def shuttle_arm(server: ShuttleServer, prompt: str) -> Arm:
    """`prompt`: v2 (default), v1, or teach (chosen automatically in teach mode)."""
    if server.mode == "teach":
        prompt = "teach"
    names = {t["name"] for t in server.tools}

    def execute(name: str, args: dict) -> ToolResult:
        if name not in names:
            return ToolResult(f"Error: unknown tool {name}", True)
        return server.call(name, args)

    return Arm(f"shuttle-{server.mode}", PROMPTS[prompt], server.tools, execute)


def findings_arm(server: ShuttleServer, phase: int, caller: str) -> Arm:
    """The teach-mode server plus `note`, `find` and `rerun`, for one phase.

    Phase 1 (the investigator) gets `note`; phase 2 (a later agent) does not, so the one
    memory only changes through the investigator's notes and recorded runs. Tool names,
    descriptions and schemas are the server's. `caller` is added to every call of a tool whose
    schema has a `caller` property, unless the agent set it."""
    tools = [t for t in server.tools if not (phase == 2 and t["name"] == "note")]
    names = {t["name"] for t in tools}
    takes_caller = {
        t["name"]
        for t in tools
        if "caller" in ((t.get("input_schema") or {}).get("properties") or {})
    }

    def execute(name: str, args: dict) -> ToolResult:
        if name not in names:
            return ToolResult(f"Error: unknown tool {name}", True)
        if name in takes_caller and not args.get("caller"):
            args = {**args, "caller": caller}
        return server.call(name, args)

    system = SYSTEM_FINDINGS_INVESTIGATOR if phase == 1 else SYSTEM_FINDINGS_REUSE
    return Arm(f"shuttle-findings-p{phase}", system, tools, execute, "note" if phase == 1 else None)


def findings_probe(store: str | Path) -> bool:
    """Whether this shuttle build lists `note`, `find` and `rerun`. Builds a throwaway
    server with a fake provider on a temporary copy of the store and an empty memory store
    (both deleted afterwards), so a dry run leaves the real files alone."""
    import shutil
    import tempfile

    from shuttle.providers import FakeProvider

    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "probe-store.rl"
        shutil.copyfile(store, copy)
        server = ShuttleServer(copy, Path(tmp) / "probe-memory.rl", "teach", FakeProvider())
        try:
            return server.findings_available
        finally:
            server.close()


def investigation_arm(arm: Arm) -> Arm:
    """The same arm with the investigation note appended to its system prompt (every arm on
    the investigation sets gets the identical note)."""
    from agent_bench.prompts import INVESTIGATION_NOTE

    return Arm(arm.name, arm.system + INVESTIGATION_NOTE, arm.tools, arm.execute, arm.require)


# ---------------------------------------------------------------------------- relate-mcp

PROTOCOL = "2025-06-18"


class RelateMcp:
    """A minimal MCP stdio client for `relate serve --mcp stdio --read-only` (newline-delimited
    JSON-RPC). The server is a child process with telemetry off; it exits when stdin closes."""

    def __init__(self, binary: str, store: str | Path) -> None:
        env = {**os.environ, "RELATE_TELEMETRY": "off", "DO_NOT_TRACK": "1"}
        env.pop("ANTHROPIC_API_KEY", None)
        argv = [binary, "serve", "--mcp", "stdio", "--database", str(store), "--read-only"]
        self.p = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._id = 0
        self.stderr: list[str] = []
        threading.Thread(target=self._drain, daemon=True).start()
        self.request(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "agent-bench", "version": "0.1"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _drain(self) -> None:
        assert self.p.stderr is not None
        for line in self.p.stderr:
            self.stderr.append(line.rstrip("\n"))

    def _send(self, message: dict) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        self._send({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        assert self.p.stdout is not None
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError(f"relate server closed stdout; stderr: {self.stderr[-5:]}")
            if not line.strip():
                continue
            response = json.loads(line)
            if response.get("id") != self._id:  # a notification or a log line
                continue
            if "error" in response:
                raise RuntimeError(json.dumps(response["error"]))
            return response["result"]

    def tools(self) -> list[dict]:
        return self.request("tools/list")["tools"]

    def call(self, name: str, args: dict) -> ToolResult:
        t0 = time.perf_counter()
        try:
            result = self.request("tools/call", {"name": name, "arguments": args})
        except RuntimeError as error:  # a protocol error reaches the model as a tool error
            return ToolResult(f"Error: {error}", True, time.perf_counter() - t0)
        parts = [
            c["text"] if c.get("type") == "text" else json.dumps(c)
            for c in result.get("content") or []
        ]
        if not parts and "structuredContent" in result:
            parts.append(json.dumps(result["structuredContent"]))
        return ToolResult("\n".join(parts), bool(result.get("isError")), time.perf_counter() - t0)

    def close(self) -> None:
        try:
            if self.p.stdin and not self.p.stdin.closed:
                self.p.stdin.close()
            self.p.wait(timeout=10)
        except Exception:
            self.p.kill()
            self.p.wait(timeout=10)


def relate_mcp_arm(server: RelateMcp) -> Arm:
    """The plain arm's prompt with its two tool bullets replaced by the server's own tools,
    passed with the server's names, descriptions and input schemas (MCP annotations dropped)."""
    listed = server.tools()
    bullets = "\n".join(f"- {t['name']}: {t['description']}" for t in listed)
    tools = [
        {"name": t["name"], "description": t["description"], "input_schema": t["inputSchema"]}
        for t in listed
    ]
    return Arm("relate-mcp", SYSTEM_PLAIN.replace(PLAIN_TOOL_BULLETS, bullets), tools, server.call)
