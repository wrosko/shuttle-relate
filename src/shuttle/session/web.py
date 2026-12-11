"""`shuttle try --web`: the live session as a local page.

The same session as the terminal one (`shell.Shell`): the same agent loop, toolbox, suggested
steps and commands. What the terminal prints as lines is sent to the page as events, and the
page polls for them. The page draws two graphs from three kinds of event: every statement
that runs on the data, as the labels and relationships it names (`data`); what each step
added to, changed in and read from the memory graph (`memory`); and the tool call itself
(`step`). One worker thread owns the toolbox, because a Relate connection belongs
to the thread that opened it and a file admits one connection; HTTP threads only read the
event log and queue work.

Bound to 127.0.0.1 only. POSTs must be JSON from a local page. The page can ask questions and
run the session's prepared commands; it cannot send Cypher.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any
from urllib.parse import parse_qs, urlparse

from shuttle import readings
from shuttle.errors import ShuttleError
from shuttle.graph import Ledger, TemplateStore, live, records
from shuttle.session import graphview, matchview, narrate
from shuttle.session.model import (
    FROM_FINDING,
    FROM_MEMORY,
    TRY_HEADINGS,
    WORKED_OUT,
    Exchange,
    Step,
    TourStep,
)
from shuttle.session.shell import Shell
from shuttle.session.tours import EDITS

HOST = "127.0.0.1"
PORT = 8766
PAGE = "page.html"
ROWS_SHOWN = 50  # rows sent to the page; it shows what fits and opens the rest in place
NESTED_SHOWN = 12  # rows of a list held in one cell
SAID = {"why": "why this answer", "correct": "a correction", "change": "a change to the data"}
ACTIONS = ("next", "step", "ask", "why", "correct", "change", "edit", "batch", "stop")
# A batch ("Run the rest" of the tour, "Run all" of More to try) runs one item after another on
# the worker thread, with this pause between items so each result can be read.
BATCH_PAUSE = 1.5
# What one item costs, for the estimate on the batch button, from measured runs: a tour step is
# $0.0016 (all ten company steps cost $0.012 to $0.014, the five NTSB steps $0.007 to $0.009:
# docs/session.md, docs/live-demo.md); a question worked out is $0.0018 and one served from
# memory $0.0006 (docs/measurements.md, agent in the loop, `teach`). A step that is a command
# ("why", a correction, a change) makes few or no model calls.
STEP_USD = 0.0016
COMMAND_USD = 0.0002
WORKED_USD = 0.0018
MEMORY_USD = 0.0006
FROM_MEMORY_HEADINGS = ("Other words", "Other value")
CHANGED_SHOWN = 5  # rows of an answer that differ from last time, as sent to the page
RECORDS_WAIT = 20  # seconds a look at records may take
EXAMPLES = 3
# the page's two-word name for each group of suggested steps
SHORT = {
    "A question worked out for the first time": "First ask",
    "The same question in other words, by another agent": "Other words",
    "A word with two readings, and one correction": "Correction",
    "An investigation kept as a conclusion": "Investigation",
    "The data changes under a stored conclusion": "Data changes",
    "A word with two readings": "Two readings",
    "A reading for one asker": "Your reading",
    "Same words, two answers": "Same words",
}
LOCAL = ("127.0.0.1", "localhost")


def headline(answer: Mapping[str, Any] | None) -> str:
    """An answer's rows in a word or two: the last number of a single row; of several rows,
    the name of the top one and its last number ("top: RABBIT NIGHT LIGHT · 18,669"), or how
    many rows."""
    if not answer:
        return ""
    rows = answer.get("rows") or []
    if len(rows) != 1:
        top = _top_name(rows[0]) if rows else ""
        if not top:
            return f"{len(rows)} rows"
        last = _numbers(rows[0])
        return f"top: {top} · {narrate.value(last[-1])}" if last else f"top: {top}"
    numbers = _numbers(rows[0])
    return narrate.value(numbers[-1]) if numbers else narrate.value(rows[0][-1])


def changed_headlines(
    was: Sequence[Sequence[Any]], now: Sequence[Sequence[Any]], same: str
) -> tuple[str, str]:
    """Two answers whose headlines read the same: the first row that differs, by the name of
    the row ("EMEA · 30" -> "EMEA · 27"), else how many rows changed; `same` when none did."""
    if [list(r) for r in was] == [list(r) for r in now]:
        return same, same
    key = lambda row: _top_name(row) or narrate.value(row[0] if row else "")  # noqa: E731
    before = {key(r): r for r in was}
    for row in now:
        old = before.get(key(row))
        if old is not None and list(old) != list(row):
            return _row_said(old), _row_said(row)
    after = {key(r) for r in now}
    changed = sum(1 for r in now if key(r) not in before) + sum(1 for k in before if k not in after)
    changed = changed or sum(1 for a, b in zip(was, now, strict=False) if list(a) != list(b))
    return f"{len(was)} rows", f"{changed} rows changed" if changed != 1 else "1 row changed"


def _row_said(row: Sequence[Any]) -> str:
    """One row in a few words: its name and its last number ("EMEA · 27")."""
    name = _top_name(row) or narrate.value(row[0] if row else "")
    last = _numbers(row)
    return f"{name} · {narrate.value(last[-1])}" if last else name


def _numbers(row: Sequence[Any]) -> list[Any]:
    """The numbers in a row, in order (booleans are not numbers)."""
    return [v for v in row if isinstance(v, int | float) and not isinstance(v, bool)]


def _step_label(step: TourStep) -> str:
    """How a tour step is named while it runs: who asks what, or what it does."""
    return f"{step.who}: {step.text}" if step.kind == "ask" else SAID[step.kind]


def _top_name(row: Sequence[Any]) -> str:
    """The cell that names a row: the text with the most letters (a description before a
    code), cut to 28 characters; empty when the row holds no text."""
    texts = [v for v in row if isinstance(v, str) and re.search(r"[A-Za-z]", v)]
    if not texts:
        return ""
    best = max(texts, key=lambda v: sum(c.isalpha() for c in v)).strip()
    return best if len(best) <= 28 else best[:27] + "…"


def _ranked_by(query: str) -> str:
    """What a query ranks its rows by, from its first ORDER BY key: "units sold"."""
    found = re.search(r"\bORDER\s+BY\s+([A-Za-z_][\w.]*)", query or "", re.IGNORECASE)
    if not found:
        return ""
    name = found.group(1).split(".")[-1]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").lower()


def correction(step: Step, answers: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """A correction, for the page: how the stored query read the question and how it reads
    it now, and the earlier answers that were run again.

    The readings are the equality filters only one of the two queries has (`segment =
    Enterprise` against `plan tier = enterprise`). When the two differ in something else,
    they are the two fields the memory's own note names, and failing that the reading `now`
    is the text the person gave. A figure is given for an answer whose rows this session
    holds: the earlier one by its id, the new one from the correcting query's run with the
    same parameters."""
    data = step.data or {}
    done = (data.get("recompute") or {}).get("recomputed") or []
    made = data.get("corrected") or {}
    by = next(iter(data.get("corrected_by") or []), {})
    served = data.get("served") or []
    old = records.readings_of(
        str(data.get("query") or ""), (served[0].get("params") if served else None) or {}
    )
    new_params = dict((done[0].get("params") if done else None) or {})
    if by.get("query"):
        new = records.readings_of(str(by["query"]), new_params)
    else:  # the values it was run with, each under the field and operator it compares
        filled = (done[0].get("filled") if done else None) or by.get("written_for") or []
        new = {
            str(f.get("field")): records.compared(
                str(f.get("field")), str(f.get("operator") or "="), f.get("value")
            )
            for f in filled
        }
    differ = [f for f in dict.fromkeys([*old, *new]) if old.get(f) != new.get(f)]
    opinion = next(iter(data.get("opinions") or []), {})
    note = str(step.args.get("note") or by.get("note") or "")
    simple = differ and all(
        old.get(f, "") is not None and new.get(f, "") is not None for f in differ
    )
    if simple and any(new.get(f) for f in differ):
        read_as = "; ".join(str(old[f]) for f in differ if old.get(f))
        read_now = "; ".join(str(new[f]) for f in differ if new.get(f))
    elif opinion.get("field") and opinion.get("other_field"):
        read_as, read_now = str(opinion["field"]), str(opinion["other_field"])
    else:  # not simply said: the corrector's own note, never an equality it is not
        read_as = "; ".join(str(old[f]) for f in differ if old.get(f))
        read_now = readings.short_note(readings.without_whose(note))
    rerun, queries = [], []
    for item in done:
        fresh = next(
            (a for a in reversed(list(answers.values())) if a.get("params") == item.get("params")),
            None,
        )
        count = int(item.get("new_rows") or 0)
        whole = fresh is not None
        if item.get("new_head") and len(item["new_head"]) >= count:  # its rows, all of them
            fresh, whole = {"rows": item["new_head"], "query": ""}, True
        elif item.get("new_first") is not None:  # the recomputed answer's own top row
            fresh, whole = {"rows": [item["new_first"]] * max(count, 1), "query": ""}, False
        if fresh is not None and fresh.get("query"):
            queries.append(str(fresh.get("query") or ""))
        before = answers.get(str(item.get("answer")))
        was_said, now_said = headline(before), headline(fresh)
        if was_said == now_said and whole and before and fresh:
            was_said, now_said = changed_headlines(
                before.get("rows") or [], fresh["rows"], was_said
            )
        rerun.append(
            {
                "who": ", ".join(item.get("agents") or []),
                "question": str(item.get("question") or ""),
                "was": was_said,
                "now": now_said,
                "old_rows": int(item.get("old_rows") or 0),
                "new_rows": int(item.get("new_rows") or 0),
            }
        )
    if not read_as:  # the filters agree: what the rows are ranked by, when that changed
        new_query = str(by.get("query") or "") or next(iter(q for q in queries if q), "")
        old_rank, new_rank = _ranked_by(str(data.get("query") or "")), _ranked_by(new_query)
        if old_rank and new_rank and old_rank != new_rank:
            read_as, read_now = f"ranked by {old_rank}", f"ranked by {new_rank}"
    return {
        "phrase": str(opinion.get("reads") or "").strip('"'),
        "was": read_as,
        "now": read_now,
        "note": note,
        "by": str(made.get("by") or by.get("by") or ""),
        "served": bool(made.get("served")),
        "rerun": rerun,
        "skipped": len((data.get("recompute") or {}).get("skipped") or []),
    }


def _flat(v: Any) -> str:
    """A value inside a cell as text: never JSON."""
    if isinstance(v, dict):
        return ", ".join(f"{k} {_flat(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return ", ".join(_flat(x) for x in v)
    return narrate.value(v)


def cell(v: Any) -> str | dict[str, Any]:
    """One cell of an answer row for the page. A scalar is its text; a list of scalars is
    joined with commas; a map, or a list holding maps, is a small table of its own
    (`columns`, `rows` of text, `count`), which the page draws under the row."""
    if isinstance(v, dict):
        v = [v]
    if isinstance(v, (list, tuple)):
        if not any(isinstance(item, dict) for item in v):
            return ", ".join(_flat(item) for item in v)
        maps = [item if isinstance(item, dict) else {"value": item} for item in v]
        columns = list(dict.fromkeys(str(k) for item in maps for k in item))
        rows = [[_flat(item.get(c)) for c in columns] for item in maps[:NESTED_SHOWN]]
        return {"columns": columns, "rows": rows, "count": len(maps)}
    return narrate.value(v)


def step_event(n: int, step: Step) -> dict[str, Any]:
    """One tool call of the agent, for the page: what it did, the outcome, the query and rows
    as data, the rest of the terminal's lines as they are, and the Relate statement behind it."""
    did, outcome, detail = narrate.step_lines(step)
    data = step.data or {}
    query, params = "", None
    if step.tool == "run":
        query, params = str(step.args.get("query", "")), step.args.get("params")
    elif step.tool == "ask" and data.get("status") == "answered":
        query, params = str(data.get("query", "")), data.get("params")
    event: dict[str, Any] = {"t": "step", "n": n, "at": round(step.at, 1), "tool": step.tool}
    event |= {"did": did, "outcome": outcome, "status": step.status}
    if query:
        detail = _without(detail, narrate.query_lines(query, params))
        event["query"] = " ".join(query.split())
        event["raw"] = {"query": query, "params": params or {}}
        event["params"] = {k: narrate.value(v) for k, v in (params or {}).items()}
        # how the query read the question: each field it compares, with the true operator
        event["filters"] = [v for v in records.readings_of(query, params or {}).values() if v]
    if data.get("columns") and data.get("rows") is not None:
        columns, _ = narrate.served_columns(data)  # the note on them stays in the lines
        detail = _without(detail, narrate.table(columns, data["rows"]))
        event["columns"] = columns
        event["rows"] = [[cell(v) for v in row] for row in data["rows"][:ROWS_SHOWN]]
        event["row_count"] = int(data.get("row_count", len(data["rows"])))
    event["lines"] = detail
    event["relate"] = relate_event(step)
    # whether a search statement ran on the memory in this step, and what for
    searched = matchview.relate_search(step)
    event["relate_search"] = searched["ran"]
    event["relate_search_for"] = searched["for"]
    if step.tool == "ask" and data.get("reading_for"):  # the words have several readings
        event["readings"] = reading_event(data)
    if data.get("answer_id"):
        event["answer_id"] = str(data["answer_id"])
    return event


def reading_event(data: dict[str, Any]) -> dict[str, Any]:
    """Whose reading of the words an answer was served, for the page: `reading_for` ("you",
    "team:NAME" or "everyone"), `reading_label` (its short label), `said` (the line the terminal
    shows), `readings` (every live reading: template_id, reading, held_by, everyone, served)
    and `other_readings` (reading, template_id, held_by: other askers' readings)."""
    keys = ("reading_for", "reading_label", "readings", "other_readings", "reading_note")
    return {k: data[k] for k in keys if k in data} | {"said": readings.said(data)}


def figures(exchange: Exchange) -> dict[str, Any]:
    """What one question took, counted off its steps: statements on the data (queries and
    value lookups apart), tool calls by name, model turns, statements on the memory graph."""
    on_data = [s for step in exchange.steps for s in step.data_statements]
    lookups = sum(1 for s in on_data if graphview.is_lookup(s))
    tools: dict[str, int] = {}
    for step in exchange.steps:
        tools[step.tool] = tools.get(step.tool, 0) + 1
    return {
        "statements": len(on_data),
        "lookups": lookups,
        "queries": len(on_data) - lookups,
        "tools": tools,
        "turns": exchange.turns,
        "judgments": sum(step.judgments for step in exchange.steps),
        "memory_statements": sum(len(step.statements) for step in exchange.steps),
        "seconds": round(exchange.seconds, 1),
    }


def rows_changed(
    columns: list[str], was: list[list[Any]], now: list[list[Any]]
) -> dict[str, Any] | None:
    """How an answer's rows differ from the rows the same stored query gave last time, keyed
    by each row's first value: rows whose values changed, rows that are gone, rows that are
    new. None when they are the same."""
    if was == now:
        return None
    before = {str(row[0]): row for row in was if row}
    after = {str(row[0]): row for row in now if row}
    told = lambda row: [narrate.value(v) for v in row]  # noqa: E731
    changed = [
        {"key": key, "was": told(row), "now": told(after[key]) if key in after else None}
        for key, row in before.items()
        if after.get(key) != row
    ]
    changed += [
        {"key": key, "was": None, "now": told(row)}
        for key, row in after.items()
        if key not in before
    ]
    return {"columns": columns, "count": len(changed), "rows": changed[:CHANGED_SHOWN]}


def command(store: Any, query: str, params: dict[str, Any]) -> str:
    """The terminal command that runs one query on the session's data file as it is."""
    import shlex

    said = f"uv run shuttle store query {shlex.quote(str(store))} {shlex.quote(query)}"
    if params:
        said += f" --params {shlex.quote(json.dumps(params, ensure_ascii=False, default=str))}"
    return said


def relate_event(step: Step) -> dict[str, Any]:
    return {
        "note": narrate.relate_note(step.statements),
        "count": len(step.statements),
        "ms": round(sum(s.ms for s in step.statements)),
        "lines": narrate.relate_lines(step.statements, limit=2),
    }


def _without(lines: list[str], part: list[str]) -> list[str]:
    """`lines` with the first run of `part` taken out."""
    if not part:
        return lines
    for i in range(len(lines) - len(part) + 1):
        if lines[i : i + len(part)] == part:
            return lines[:i] + lines[i + len(part) :]
    return lines


def path_event(data: dict[str, Any]) -> dict[str, Any]:
    """`why` as the nodes of a path in the memory graph, in the order the path runs."""
    elements = data.get("schema_elements") or []
    checks = []
    for decision in data.get("decisions") or []:
        slot = str(decision.get("slot", ""))
        p = decision.get("probability")
        chance = f" (p={p:.2f})" if isinstance(p, (int, float)) else ""
        if slot == "template":
            checks.append(f"judged to fit this question{chance}")
        elif slot.startswith("param-"):
            picked = f"${slot.removeprefix('param-')} = {narrate.value(decision.get('choice'))}"
            checks.append(f"value {picked}{chance}")
    evidence = [
        f"{e.get('kind', '')}, by {str(e.get('by', '')).replace('agent:', '')}"
        for e in data.get("evidence") or []
    ]
    return {
        "question": data.get("question", ""),
        "rows": int(data.get("row_count") or 0),
        "stored": data.get("path") == "registry",
        "query": " ".join(str(data.get("query", "")).split()),
        "written_for": data.get("template_question", "") if data.get("template") else "",
        "written_by": str(data.get("template_written_by", "")).removeprefix("agent:"),
        "judgments": checks,
        "evidence": evidence,
        "fields": [e["name"] for e in elements if e.get("kind") == "property"],
        "relationships": [e["name"] for e in elements if e.get("kind") == "relationship"],
        "findings": [f.get("title", "") for f in data.get("findings") or []],
    }


def _served_reading(exchange: Exchange) -> dict[str, Any] | None:
    """`reading_event` of the answer an exchange was served from memory, or None."""
    served = exchange.last("ask", "answered")
    data = (served.data or {}) if served else {}
    return reading_event(data) if data.get("reading_for") else None


class WebShell(Shell):
    """The session, sending events to `emit` where the terminal session prints lines."""

    def __init__(self, *args: Any, emit: Callable[[dict[str, Any]], None], **kwargs: Any):
        self.emit = emit
        self._lines: list[str] = []
        kwargs["out"] = self._lines.append
        super().__init__(*args, **kwargs)
        self.done: list[int] = []  # the suggested steps that were run, by index
        self._asking = ""
        self._graph: dict[str, Any] = {}  # the memory graph as the page has it
        self.trace: dict[str, Any] = {}  # the current question, stage by stage
        self.shelf: list[dict[str, Any]] = []  # what the memory keeps
        self._flagged: set[str] = set()
        self._found: dict[str, list[str]] = {}  # conclusion id -> who was answered from it
        self._taught: dict[str, dict[str, Any]] = {}  # stored id -> what teaching it took
        self._answers: dict[str, dict[str, Any]] = {}  # answer id -> its rows and query
        self._last: dict[str, dict[str, Any]] = {}  # stored query id -> its rows last time
        self.changed: set[int] = set()  # id() of each exchange whose rows changed since last time
        self.changes: list[str] = []  # what was changed in the data, in order
        self._changes_at: dict[int, int] = {}  # id() of each exchange -> len(changes) at close
        self._matches: dict[str, list[dict[str, Any]]] = {}  # answer id -> how it was matched
        self._reader: Ledger | None = None  # the memory read outside the steps' trace
        self.toolbox.on_data = self._ran_on_data
        self.toolbox.on_call = self._calls
        self.memory_event(start=True)

    def _ran_on_data(self, statement: Any, tool: str) -> None:
        """A statement finished on the data: the page lights up what it names."""
        self.emit(graphview.data_event(statement, tool, self.toolbox.graph.schema))

    def _calls(self, tool: str, args: dict[str, Any]) -> None:
        """A tool call starts: the page marks its stage as the one in progress."""
        self.emit({"t": "doing", "tool": tool, "stage": graphview.STAGE_OF.get(tool, "memory")})

    def _begin_trace(self, who: str, question: str, kind: str = "ask") -> None:
        self.trace = {"kind": kind, "who": who, "question": question, "stages": [], "edges": []}

    def memory_event(self, step: Step | None = None, *, who: str = "", start: bool = False) -> None:
        """Read the memory graph and send what changed since the last time, with what `step`
        read from it. One event per step, also when the step left the graph as it was."""
        graph = graphview.tidied(live.memory_graph(self.toolbox.memory_conn))
        event = graphview.memory_diff(self._graph, graph)
        self._graph = graph
        added = [n["id"] for n in event["add_nodes"]]
        read: list[str] = []
        if step is not None:
            read = graphview.read_ids(step, who, (n["id"] for n in graph["nodes"]), added)
            used = graphview.used_ids(step, read, graph["edges"])
            flagged = graphview.changed_findings(step)
            self._flagged |= set(flagged)
            if not self.trace or self.trace.get("closed"):
                self._begin_trace(who, "", "why" if step.tool == "why" else "ask")
            asked = self.trace["question"] if self.trace["kind"] == "ask" else ""
            stage = graphview.stage(step, who, graph, event, used, asked)
            self.trace["stages"].append(stage)
            self.trace["edges"] = graphview.trace_edges(self.trace["stages"], graph)
            event |= {
                "tool": step.tool,
                "used": used,
                "flagged": flagged,
                "stage": stage,
                "trace_edges": self.trace["edges"],
            }
        self.shelf = graphview.shelf(graph, self._flagged, self._found)
        if start or step is not None:
            self.emit({"t": "memory", "start": start, "read": read, "shelf": self.shelf} | event)

    def flush(self) -> None:
        """Send what the session printed as plain lines since the last event."""
        lines = self._lines[:]
        del self._lines[:]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if lines:
            self.emit({"t": "text", "lines": lines})

    def advance(self) -> bool:
        steps = self.tour.steps if self.tour else ()
        if self.next_step >= len(steps):
            self.emit({"t": "text", "lines": ["No suggested step left."]})
            return True
        self.run_index(self.next_step)
        return True

    def run_index(self, index: int) -> None:
        """Run one suggested step, the next one or any other. The next step is then the
        first one that has not been run."""
        steps = self.tour.steps if self.tour else ()
        step = steps[index]
        if index not in self.done:
            self.done.append(index)
        self.next_step = next((i for i in range(len(steps)) if i not in self.done), len(steps))
        self.emit({"t": "intro", "n": index + 1, "of": len(steps), "kind": step.kind})
        self.run_step(step)

    def show_question(self, who: str, question: str) -> None:
        self.flush()
        self._asking = who
        self._begin_trace(who, question)
        self.emit({"t": "question", "who": who, "text": question})

    def do_change(self, statement: str = "") -> None:
        """The terminal's lines about the change, sent as one event."""
        self.flush()
        super().do_change(statement)
        lines = [line.strip() for line in self._lines if line.strip()]
        del self._lines[:]
        if self.working_copy and len(lines) > 1:
            self.changes.append(lines[1].split(";")[0])
        self.emit({"t": "change", "lines": lines, "applied": self.working_copy})

    def _show(self, event: tuple[str, Any]) -> None:
        kind, payload = event
        if kind == "step":
            self.steps.append(payload)
            event = step_event(len(self.steps), payload)
            raw = event.pop("raw", None)
            if raw:
                event["command"] = command(self.toolbox.store, raw["query"], raw["params"])
            self._keep_answer(payload, raw)
            if payload.tool == "recall" and payload.args.get("correct_with"):
                event["correction"] = correction(payload, self._answers)
            if payload.tool == "ask" and not payload.error:
                event["match"] = self._match_stages(payload)
                if event.get("answer_id"):
                    self._matches[event["answer_id"]] = event["match"]
            if payload.tool == "find" and not payload.error:
                found = self._conclusion_stages(payload)
                if found:
                    event["match"] = found
            self.emit(event)
            self.memory_event(payload, who=self._asking)
        elif kind == "says":
            self.emit({"t": "says", "text": narrate.tidy(payload)})
        elif kind == "reminded":
            what = narrate.reminded_to(payload)
            self.emit({"t": "reminded", "text": f"the session reminded the agent to {what}"})
        elif kind == "answer":
            self.emit({"t": "answer", "text": narrate.tidy(payload)})

    def _read_ledger(self) -> Ledger:
        """The memory, opened read-only the first time it is needed."""
        if self._reader is None:
            self._reader = Ledger(self.toolbox.memory_conn, read_only=True)
        return self._reader

    def _match_stages(self, step: Step) -> list[dict[str, Any]]:
        """How an `ask` step found its stored query (`matchview`). The decisions and the stored
        questions are read off the memory outside the step's trace: the step's statements and
        what the agent was sent are unchanged."""
        try:
            reader = self._read_ledger()
            decisions = {}
            for decision_id in matchview.decision_ids(step):
                record = reader.get_decision(decision_id)
                decisions[decision_id] = {
                    "choice": record.choice,
                    "probability": record.probability,
                    "probabilities": [list(pair) for pair in record.probabilities],
                    "model": record.model,
                    "method": str(record.method),
                }
            stored = TemplateStore(self.toolbox.memory_conn, read_only=True)
            questions = {t.id: t.canonical_question for t in stored.list(None)}
        except ShuttleError:
            decisions, questions = {}, {}
        embedder = str(getattr(self.toolbox.provider, "embedding_model", "") or "")
        return matchview.match_stages(step, decisions, questions, embedder)

    def _conclusion_stages(self, step: Step) -> list[dict[str, Any]]:
        """How a `find` step found its stored conclusion (`matchview.conclusion_stages`), with
        the decisions and the conclusions' titles read off the memory outside the trace."""
        titles = {
            str(n["id"]): str(n.get("title") or "")
            for n in (self._graph or {}).get("nodes") or []
            if n.get("label") == "Finding"
        }
        data = step.data or {}
        for f in [*(data.get("findings") or []), *(data.get("nearby") or [])]:
            titles[str(f.get("finding_id"))] = str(f.get("title") or "")
        try:
            reader = self._read_ledger()
            decisions = {}
            for decision_id in matchview.decision_ids(step):
                record = reader.get_decision(decision_id)
                decisions[decision_id] = {"model": record.model, "method": str(record.method)}
        except ShuttleError:
            decisions = {}
        return matchview.conclusion_stages(step, decisions, titles)

    def _keep_answer(self, step: Step, raw: dict[str, Any] | None) -> None:
        """Keep a step's rows as they came, with the labels and relationships its query names,
        so a row can be opened to the records behind it."""
        data = step.data or {}
        if not data.get("answer_id") or data.get("rows") is None:
            return
        schema = self.toolbox.graph.schema
        reads = graphview.answer_reads(step)
        names = graphview.data_event(reads[-1], step.tool, schema)["touched"] if reads else []
        self._answers[str(data["answer_id"])] = {
            "columns": list(data.get("columns") or []),
            "rows": [list(row) for row in data["rows"]],
            "labels": [t["name"] for t in names if t["kind"] == "label"],
            "types": [t["name"] for t in names if t["kind"] == "relationship"],
            "values": records.literals(raw["query"], raw["params"]) if raw else [],
            "query": raw["query"] if raw else "",
            "params": dict(raw["params"] or {}) if raw else None,
        }

    def _match(self, exchange: Exchange, now: dict[str, Any]) -> dict[str, Any] | None:
        """The stored query or conclusion this question was answered from, with what teaching
        it took (when it was taught in this session) beside what this question took."""
        if exchange.source not in (FROM_MEMORY, FROM_FINDING):
            return None
        want = "Template" if exchange.source == FROM_MEMORY else "Finding"
        tool = "ask" if exchange.source == FROM_MEMORY else "find"
        used = [
            node
            for stage in self.trace.get("stages", [])
            if stage["tool"] == tool and stage["hit"]
            for node in stage["used"]
            if node["label"] == want
        ]
        if not used:
            return None
        kept = next((item for item in self.shelf if item["id"] == used[-1]["id"]), None)
        if kept is None:
            return None
        if want == "Finding":  # the memory stores no relationship for this reuse: count it here
            self._found.setdefault(kept["id"], []).append(exchange.who)
            self.shelf = graphview.shelf(self._graph, self._flagged, self._found)
            kept = next(item for item in self.shelf if item["id"] == kept["id"])
        return kept | {"taught": self._taught.get(kept["id"]), "now": now}

    def _rows_changed(self, exchange: Exchange) -> dict[str, Any] | None:
        """How this answer's rows differ from the rows of the same stored query last time,
        when the data was changed in between; the rows are then the ones to compare with."""
        answer = self._answers.get(exchange.answer_id)
        stored = exchange.template_id
        if answer is None or not stored:
            return None
        last = self._last.get(stored)
        self._last[stored] = {"rows": answer["rows"], "changes": len(self.changes)}
        if last is None or last["changes"] == len(self.changes):
            return None
        differ = rows_changed(answer["columns"], last["rows"], answer["rows"])
        if differ is not None:
            differ["because"] = self.changes[last["changes"] :]
        return differ

    def show_closing(self, exchange: Exchange, before: float | None) -> None:
        statements = [s for step in exchange.steps for s in step.statements]
        loose = self.loose_finding(exchange)
        now = figures(exchange)
        differ = self._rows_changed(exchange)
        self._changes_at[id(exchange)] = len(self.changes)
        if differ is not None and not exchange.failure:
            self.changed.add(id(exchange))
        if self.trace:
            self.trace |= {"closed": True, "source": exchange.source}
            for stage in self.trace.get("stages", []):
                for node in stage["added"]:
                    if node["label"] in graphview.STORED:
                        self._taught[node["id"]] = now
        self.emit(
            {
                "t": "closing",
                "who": exchange.who,
                "question": exchange.question,
                "source": exchange.source,
                "seconds": round(exchange.seconds, 1),
                "before": None if before is None else round(before, 1),
                "agent_usd": exchange.agent_usd,
                "judgment_usd": exchange.judgment_usd,
                "statements": len(statements),
                "ms": round(sum(s.ms for s in statements)),
                "failure": exchange.failure,
                "can_why": bool(exchange.answer_id),
                "can_correct": bool(exchange.template_id) and exchange.who != "you",
                "conclusion": narrate.finding_lines(loose) if loose else [],
                "figures": now,
                "match": self._match(exchange, now),
                "shelf": self.shelf,
                "rows_changed": differ,
                "answer_id": exchange.answer_id,
                "readings": _served_reading(exchange),
            }
        )

    def changes_since(self, exchange: Exchange) -> list[str]:
        at = self._changes_at.get(id(exchange))
        return [] if at is None else self.changes[at:]

    def do_edit(self, key: str) -> None:
        """One record of the working copy is changed, as the data set's edit says."""
        self.flush()
        self.emit({"t": "intro", "n": 0, "of": 0, "kind": "edit"})
        edit = self.tour.edit if self.tour else None
        if not self.working_copy or edit is None or edit.name not in EDITS:
            self.emit({"t": "change", "lines": ["This data is read-only here."], "applied": False})
            return
        said = self.toolbox.change_data(lambda conn: EDITS[edit.name](conn, key))
        if said:
            self.changes.append(said)
        self.emit(
            {
                "t": "change",
                "lines": [said or f"{edit.label} {key}: nothing to change"],
                "applied": bool(said),
                "edit": {"label": edit.label, "key": key},
            }
        )

    def show_why(self, step: Step) -> None:
        self._begin_trace("", str((step.data or {}).get("question", "")), "why")
        self.memory_event(step)  # the path it read, before the event that closes the command
        self.trace["closed"] = True
        answer_id = str(step.args.get("answer_id") or (step.data or {}).get("answer_id") or "")
        # how the answer it explains was matched, as recorded then, and the path `why` walked
        match = list(self._matches.get(answer_id, []))
        walked = matchview.path_stage(step)
        if walked is not None:
            match.append(walked)
        self.emit(
            {
                "t": "why",
                "path": path_event(step.data or {}),
                "lines": narrate.why_lines(step.data or {}),
                "relate": relate_event(step),
                "answer_id": answer_id,
                "match": match,
            }
        )


class WebSession:
    """One live session behind the page: an event log, and one worker thread that owns the
    toolbox. `error` is set when the session could not start; the page then shows only that."""

    def __init__(self, *, error: str = "", facts: dict[str, Any] | None = None):
        self.error = error
        self.facts = facts or {}  # what the page shows about the setup: models, data, paths
        self.shell: WebShell | None = None
        self.events: list[dict[str, Any]] = []
        self.busy = False
        self.memory: dict[str, Any] = {}
        # the batch under way, or the last one: kind ("tour" or "more"), total, done, running,
        # stopping, now (the item running: {"step": index} or {"text": question}), ended
        # ("" while it runs; then "done", "stopped", "error", "budget" or "blocked")
        self.batch: dict[str, Any] = {}
        self.pause = BATCH_PAUSE
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shuttle-try")

    def open(self, build: Callable[[Callable[[dict[str, Any]], None]], WebShell]) -> None:
        """Build the session on the worker thread. `build(emit)` returns its `WebShell`."""

        def job() -> None:
            self.shell = build(self.emit)
            schema = self.shell.toolbox.graph.schema
            self.facts["shape"] = shape(schema)
            self.facts["schema"] = graphview.schema_view(schema)
            self.facts["examples"] = examples(self.shell.tour, schema)
            self._snapshot("")

        try:
            self._pool.submit(job).result()
        except ShuttleError as error:
            self.error = str(error)

    def emit(self, event: dict[str, Any]) -> None:
        with self._lock:
            self.events.append(event)

    def do(self, action: str, who: str = "", text: str = "") -> str:
        """Queue one action. Returns "" when queued, or why not."""
        if self.error or self.shell is None:
            return self.error or "the session is not running"
        if action not in ACTIONS:
            return f"unknown action {action!r}"
        if action == "stop":
            with self._lock:
                if not self.batch.get("running"):
                    return "no batch is running"
                self.batch["stopping"] = True
            self._stop.set()
            return ""
        if action == "batch":
            return self._start_batch(text.strip())
        if action == "ask" and not text.strip():
            return "type a question first"
        if action == "step":
            steps = self.shell.tour.steps if self.shell.tour else ()
            if not text.strip().isdigit() or not 1 <= int(text) <= len(steps):
                return f"there is no suggested step {text.strip()!r}"
        with self._lock:
            if self.busy:
                return "the agent is still working on the last request"
            self.busy = True
        self._pool.submit(self._run, action, who.strip(), text.strip())
        return ""

    def look(self, what: str, **asked: Any) -> dict[str, Any]:
        """Read single records now, on the worker thread: `what` is "label" (a few records
        of `label`) or "row" (the records behind row `row` of answer `answer`). While a
        question runs it says so and reads nothing."""
        shell = self.shell
        if self.error or shell is None:
            return {"error": self.error or "the session is not running"}
        with self._lock:
            if self.busy:
                return {"busy": True}

        def job() -> dict[str, Any]:
            edit = shell.tour.edit if shell.tour else None
            offered = (
                {"label": edit.label, "says": edit.says, "field": edit.field,
                 "done": edit.done, "prefix": edit.prefix}
                if edit and shell.working_copy
                else None
            )  # fmt: skip
            if what == "label":
                label = str(asked.get("label", ""))
                if label not in shell.toolbox.graph.schema.labels:
                    return {"error": f"no label {label!r} in this data"}
                found = shell.toolbox.read_data(lambda conn: records.sample(conn, label))
                return found | {"edit": offered}
            answer = shell._answers.get(str(asked.get("answer", "")))
            index = asked.get("row", -1)
            if answer is None or not isinstance(index, int) or not 0 <= index < len(answer["rows"]):
                return {"error": "that row is not kept"}
            row = answer["rows"][index]
            kept = asked.get("keep")
            keep = (
                (str(kept[0]), kept[1])
                if isinstance(kept, list)
                and len(kept) == 2
                and isinstance(kept[1], str | int | float)
                else None
            )
            found = shell.toolbox.read_data(
                lambda conn: records.behind(
                    conn,
                    row,
                    answer["labels"],
                    answer["types"],
                    answer["values"],
                    prefer=edit.label if edit else "",
                    keep=keep,
                )
            )
            told = [[c, narrate.value(v)] for c, v in zip(answer["columns"], row, strict=False)]
            return found | {"row": told, "edit": offered}

        try:
            return self._pool.submit(job).result(timeout=RECORDS_WAIT)
        except ShuttleError as error:
            return {"error": str(error)}
        except TimeoutError:
            return {"busy": True}

    # ------------------------------------------------------------------ batches

    def _items(self, kind: str) -> list[dict[str, Any]]:
        """What a batch of `kind` would run now, in order, each with its estimated cost: the
        tour steps not run yet ({"step": index}), or the More to try questions not asked yet
        ({"text", "who"}: the asker the page would show for it now)."""
        shell = self.shell
        if shell is None or shell.tour is None:
            return []
        if kind == "tour":
            return [
                {"step": i, "usd": STEP_USD if s.kind == "ask" else COMMAND_USD}
                for i, s in enumerate(shell.tour.steps)
                if i not in shell.done
            ]
        stored = [q["question"] for q in self.memory.get("stored", [])]
        listed = tries(shell.tour, shell.exchanges, stored, frozenset(shell.changed))["items"]
        # a row that depends on one of the example questions under "Ask your own" gets that
        # question asked first, as its chip would, by an asker other than the last one and the
        # row's own: otherwise "Other words" of a question never asked is worked out
        pool = [t["who"] for t in listed] + [s.who for s in shell.tour.steps if s.who]
        pool = [name for name in dict.fromkeys(pool) if name != "you"] or ["another-agent"]
        last = shell.exchanges[-1].who if shell.exchanges else ""
        out: list[dict[str, Any]] = []
        for t in listed:
            if t["result"] is not None:
                continue
            chip = t["after"] if t["after"] in shell.tour.more else ""
            if chip and not t["ready"] and not any(i["text"] == chip for i in out):
                who = next((n for n in pool if n not in (last, t["who"])), "another-agent")
                out.append({"text": chip, "who": who, "usd": WORKED_USD, "first": True})
            usd = MEMORY_USD if t["heading"] in FROM_MEMORY_HEADINGS else WORKED_USD
            out.append({"text": t["text"], "who": t["who"], "usd": usd})
        return out

    def offer(self, kind: str) -> dict[str, Any]:
        """A batch of `kind` as its button says it: how many items are left, their estimated
        cost, and how many of them fit in what the budget has left."""
        shell = self.shell
        items = self._items(kind)
        left = (shell.budget_usd - shell.spent_usd) if shell is not None else 0.0
        # `count` and `fits` count the rows of the list (or the steps); an example question
        # asked first ("first") adds to the cost only
        fits, total = 0, 0.0
        for item in items:
            if total + item["usd"] > left:
                break
            total += item["usd"]
            fits += not item.get("first")
        count = sum(1 for item in items if not item.get("first"))
        usd = sum(item["usd"] for item in items)
        return {"count": count, "usd": round(usd, 4), "fits": fits, "left": round(left, 4)}

    def _start_batch(self, kind: str) -> str:
        if kind not in ("tour", "more"):
            return f"there is no batch {kind!r}"
        with self._lock:
            if self.busy:
                return "the agent is still working on the last request"
            offer = self.offer(kind)
            if not offer["count"]:
                return "nothing left to run"
            if not offer["fits"]:
                return "the budget is spent"
            self.busy = True
            self._stop.clear()
            self.batch = {"kind": kind, "total": offer["fits"], "done": 0, "running": True}
            self.batch |= {"stopping": False, "now": None, "ended": ""}
        self._pool.submit(self._run_batch, kind, offer["fits"])
        return ""

    def _cannot(self, item: dict[str, Any]) -> str:
        """Why a tour step cannot run now, as the page disables its button; "" when it can."""
        shell = self.shell
        assert shell is not None and shell.tour is not None
        if "step" not in item:
            return ""
        kind = shell.tour.steps[item["step"]].kind
        if kind == "why" and shell._last_answered() is None:
            return "no answer to explain"
        if kind == "correct" and shell._last_answered(stored=True) is None:
            return "no stored query to correct"
        if kind == "change" and not (shell.working_copy and shell.tour.change):
            return "this data cannot change here"
        return ""

    def _run_batch(self, kind: str, count: int) -> None:
        """Run up to `count` items of `kind`, one after another, each as one click would run it.
        Stops on Stop (after the item under way), on an error, on the budget, or on an item
        that cannot run."""
        shell = self.shell
        assert shell is not None
        ended = "done"
        try:
            with narrate.unwrapped():
                n = 0  # rows done; an example question asked first is not one
                for _ in range(2 * count):
                    if n >= count:
                        break
                    if self._stop.is_set():
                        ended = "stopped"
                        break
                    items = self._items(kind)
                    if not items:
                        break
                    item = items[0]
                    if self._cannot(item):
                        self.emit({"t": "error", "text": f"Run stopped: {self._cannot(item)}"})
                        ended = "blocked"
                        break
                    now = {k: v for k, v in item.items() if k in ("step", "text", "who")}
                    with self._lock:
                        self.batch["now"] = now
                        errors = sum(1 for e in self.events if e.get("t") == "error")
                    if "step" in item:
                        self._work("step", "", str(item["step"] + 1))
                    else:
                        self._work("ask", item["who"], item["text"])
                    n += not item.get("first")
                    with self._lock:
                        self.batch |= {"done": n, "now": None}
                        failed = sum(1 for e in self.events if e.get("t") == "error") > errors
                    if failed:
                        ended = "error"
                        break
                    if shell.spent_usd >= shell.budget_usd:
                        ended = "budget"
                        break
                    if n < count and self._stop.wait(self.pause):
                        ended = "stopped"
                        break
        finally:
            with self._lock:
                self.batch |= {"running": False, "stopping": False, "now": None, "ended": ended}
                self.busy = False

    def _run(self, action: str, who: str, text: str) -> None:
        try:
            with narrate.unwrapped():  # the page wraps text itself
                self._work(action, who, text)
        finally:
            with self._lock:
                self.busy = False

    def _work(self, action: str, who: str, text: str) -> None:
        shell = self.shell
        assert shell is not None
        label = text
        try:
            if action == "next":
                steps = shell.tour.steps if shell.tour else ()
                if shell.next_step < len(steps):
                    step = steps[shell.next_step]
                    label = _step_label(step)
                shell.advance()
            elif action == "step":
                step = shell.tour.steps[int(text) - 1]
                label = _step_label(step)
                shell.run_index(int(text) - 1)
            elif action == "ask":
                shell.who = who.split()[0] if who else shell.who
                label = f"{shell.who}: {text}"
                shell.ask(shell.who, text, follow_up=True)
            elif action == "why":
                label = SAID["why"]
                shell.do_why()
            elif action == "correct":
                label = SAID["correct"]
                if who and who != "you":  # a reading for one asker is the asker's
                    shell.who = who.split()[0]
                shell.do_correct(text)
            elif action == "change":
                label = SAID["change"]
                shell.do_change("")
            elif action == "edit":
                label = SAID["change"]
                shell.do_edit(text)
        except ShuttleError as error:
            self.emit({"t": "error", "text": str(error)})
        except Exception as error:  # the page must hear about it; the server goes on
            self.emit({"t": "error", "text": f"the session failed: {' '.join(str(error).split())}"})
        finally:
            shell.flush()
            # the data's schema as it is now: a change, as a command or a suggested step, can
            # add nodes
            self.facts["schema"] = graphview.schema_view(shell.toolbox.graph.schema)
            try:
                self._snapshot(label)
            except ShuttleError as error:
                self.emit({"t": "error", "text": str(error)})

    def _snapshot(self, label: str) -> None:
        """What the memory holds now, kept so the page can show how it grew."""
        assert self.shell is not None
        held = live.summary(self.shell.toolbox.ledger.conn)
        queries = [
            {
                "question": q.get("question", ""),
                "by": str(q.get("written_by", "")).removeprefix("agent:"),
                "state": "corrected"
                if q.get("corrected_by")
                else "served"
                if q.get("served")
                else "rows differed"
                if q.get("contradictions")
                else "unverified",
                "answers": int(q.get("answers") or 0),
                "agents": list(q.get("agents") or []),
            }
            for q in held["queries"]
        ]
        findings = [
            {
                "title": f.get("title", ""),
                "by": ", ".join(f.get("by") or []),
                "rests_on": int(f.get("rests_on") or 0),
                "state": "replaced" if f.get("superseded_by") else "current",
            }
            for f in held["findings"]
        ]
        point = {
            "label": label,
            "nodes": held["nodes"],
            "relationships": held["relationships"],
            "queries": len(queries),
            "findings": len(findings),
        }
        with self._lock:
            grown = list(self.memory.get("grown", []))
            if label or not grown:
                grown.append(point)
            self.memory = point | {"stored": queries, "conclusions": findings, "grown": grown}

    def state(self, after: int = 0) -> dict[str, Any]:
        shell = self.shell
        with self._lock:
            events = self.events[max(after, 0) :]
            state: dict[str, Any] = {
                "error": self.error,
                "busy": self.busy,
                "events": events,
                "next": max(after, 0) + len(events),
                "memory": self.memory,
                "batch": dict(self.batch),
            }
        state |= self.facts
        if shell is not None:
            steps = shell.tour.steps if shell.tour else ()
            last = shell._last_answered()
            state |= {
                "who": shell.who,
                "spent": shell.spent_usd,
                "budget": shell.budget_usd,
                "questions": len(shell.exchanges),
                "next_step": shell.next_step,
                "done": sorted(shell.done),
                "steps": [
                    {
                        "kind": s.kind,
                        "who": s.who,
                        "text": s.text,
                        "look_for": s.look_for,
                        "caption": s.caption,
                        "shows": s.shows,
                        "short": SHORT.get(s.shows, " ".join(s.shows.split()[:2])),
                        "label": s.label,
                    }
                    for s in steps
                ],
                "watch": dict(shell.tour.watch) if shell.tour else {},
                "trace": shell.trace,
                "shelf": shell.shelf,
                "more": list(shell.tour.more) if shell.tour else [],
                "tries": tries(
                    shell.tour,
                    shell.exchanges,
                    [q["question"] for q in state["memory"].get("stored", [])],
                    frozenset(shell.changed),
                ),
                "offers": {"tour": self.offer("tour"), "more": self.offer("more")},
                "can_why": last is not None,
                "can_correct": shell._last_answered(stored=True) is not None,
                "can_change": shell.working_copy and bool(shell.tour and shell.tour.change),
            }
        return state

    def close(self) -> None:
        def job() -> None:
            if self.shell is not None:
                self.shell.toolbox.close()

        self._pool.submit(job).result()
        self._pool.shutdown()


# Opening a data set for the page: its facts (what the page shows about it), and the
# `build` that `WebSession.open` runs on the session's own worker thread.
Opener = Callable[
    [str], tuple[dict[str, Any], Callable[[Callable[[dict[str, Any]], None]], WebShell]]
]


class DataSets:
    """The page's sessions, one per data set, behind one server: the one on show (`active`)
    takes the page's requests. A data set is opened the first time it is chosen and then kept
    open for the life of the process, with its own memory, working copy, event log and
    worker thread (a Relate connection belongs to the thread that opened it, and each data
    set has its own files). The budget is one for all of them: the active session may spend
    what the others left.

    `names` are the data sets that can be chosen, in the order the page lists them; with
    none, there is no switch. `titles` maps each to the page's word for it."""

    def __init__(
        self,
        first: WebSession,
        name: str,
        *,
        names: tuple[str, ...] = (),
        titles: Mapping[str, str] | None = None,
        opener: Opener | None = None,
        budget: float = 1.0,
    ):
        self.sessions: dict[str, WebSession] = {name: first}
        self.active = name
        self.names = names if opener else ()
        self.titles = dict(titles or {})
        self.opener = opener
        self.budget = budget
        self.loading = ""  # the data set being opened
        self.failed = ""  # why the last data set chosen could not be opened
        self._lock = threading.Lock()
        self._opening: threading.Thread | None = None

    @property
    def current(self) -> WebSession:
        return self.sessions[self.active]

    @property
    def error(self) -> str:
        return self.current.error

    def spent(self) -> float:
        return sum(s.shell.spent_usd for s in self.sessions.values() if s.shell is not None)

    def _share_budget(self) -> None:
        """The active session may spend what the budget has left after the others."""
        shell = self.current.shell
        if shell is not None:
            shell.budget_usd = self.budget - (self.spent() - shell.spent_usd)

    def do(self, action: str, who: str = "", text: str = "") -> str:
        if action == "switch":
            return self.switch(text.strip())
        with self._lock:
            if self.loading:
                return f"{self.titles.get(self.loading, self.loading)} is still loading"
        self._share_budget()
        return self.current.do(action, who, text)

    def switch(self, name: str) -> str:
        """Show data set `name`: at once when it was opened before; otherwise it is opened in
        the background (the page says it is loading) and shown when it is ready. Returns ""
        when done or started, or why not."""
        if self.error:
            return self.error
        if name not in self.names:
            return f"there is no data set {name!r} to switch to"
        with self._lock:
            if self.loading:
                return f"{self.titles.get(self.loading, self.loading)} is still loading"
            if any(s.busy for s in self.sessions.values()):
                return "the agent is still working on the last request"
            self.failed = ""
            if name in self.sessions:
                self.active = name
                opened = True
            else:
                self.loading = name
                opened = False
        if opened:
            self._share_budget()
            return ""
        assert self.opener is not None
        opener = self.opener

        def job() -> None:
            session: WebSession | None = None
            try:
                facts, build = opener(name)
                session = WebSession(facts=facts)
                session.open(build)
            except Exception as error:  # the page must hear about it; the server goes on
                said = str(error) if isinstance(error, ShuttleError) else f"{name} failed: {error}"
                if session is None:
                    session = WebSession(error=said)
                else:
                    session.error = session.error or said
            with self._lock:
                self.loading = ""
                if session.error:  # say why on the page, and stay where it was
                    self.failed = session.error
                    session.close()
                    return
                self.sessions[name] = session
                self.active = name
            self._share_budget()

        self._opening = threading.Thread(target=job, name=f"shuttle-open-{name}", daemon=True)
        self._opening.start()
        return ""

    def look(self, what: str, **asked: Any) -> dict[str, Any]:
        if self.loading:
            return {"busy": True}
        return self.current.look(what, **asked)

    def state(self, after: int = 0) -> dict[str, Any]:
        with self._lock:
            active, loading, failed = self.active, self.loading, self.failed
            session = self.sessions[active]
        if not loading:
            self._share_budget()  # the batch offers count what the budget has left
        state = session.state(after)
        state |= {
            "data": active,
            "data_sets": [
                {"name": n, "title": self.titles.get(n, n), "open": n in self.sessions}
                for n in self.names
            ],
            "loading": loading,
            "switch_error": failed,
        }
        if self.names and session.shell is not None:  # one budget for all data sets
            state |= {"spent": self.spent(), "budget": self.budget}
        return state

    def close(self) -> None:
        """Close every data set's files, each on its own worker thread."""
        if self._opening is not None:
            self._opening.join()
        for session in list(self.sessions.values()):
            session.close()


def shape(schema: Any, limit: int = 14) -> dict[str, Any]:
    """The data in plain terms, from the schema read off the graph: the kinds of things with
    how many there are and a few of their fields, and how they connect."""
    things = sorted(schema.nodes, key=lambda n: -n.count)
    links = sorted(schema.relationships, key=lambda r: -r.count)
    return {
        "things": [
            {"name": n.label, "count": n.count, "fields": [p.name for p in n.properties][:6]}
            for n in things[:limit]
        ],
        "links": [
            {"from": a, "type": r.type, "to": b, "count": r.count}
            for r in links
            for a, b in r.endpoints[:1]
        ][:limit],
        "more_things": max(len(things) - limit, 0),
        "more_links": max(len(links) - limit, 0),
    }


def examples(tour: Any, schema: Any, limit: int = EXAMPLES) -> list[str]:
    """A few questions this data can answer, for the page to offer: the tour's own, then
    counts read off the schema (a label, and a label split by a field with few values)."""
    out = list(tour.more) if tour else []
    for node in sorted(schema.nodes, key=lambda n: (-n.count, n.label)):
        if len(out) >= limit:
            break
        split = next((p.name for p in node.properties if p.values_complete and p.values), "")
        out.append(
            f"How many {node.label} nodes are there for each {split}?"
            if split
            else f"How many {node.label} nodes are there?"
        )
    return out[:limit]


# the verdict word of an exchange, as the page's verdict chip says it (docs/page-design.md)
VERDICT = {FROM_MEMORY: "From memory", FROM_FINDING: "From a stored conclusion"}
VERDICT[WORKED_OUT] = "Worked out now"


def _said(text: str) -> str:
    return " ".join(text.lower().split())


# a verdict counted as served from memory in the "N of M from memory" tally: "Changed" is a
# stored query re-run on changed data
SERVED = ("From memory", "From a stored conclusion", "Changed")


def tries(
    tour: Any, exchanges: list[Exchange], stored: list[str], changed: frozenset[int] = frozenset()
) -> dict[str, Any]:
    """The tour's "More to try" list for the page, with what happened so far: per item, who
    asks it, whether what it depends on was asked (in this session) or is stored (in a kept
    memory), the "after: ..." hint when it is not, and the verdict and seconds of its last run
    (`changed`: the `id()` of each exchange whose rows changed since last time; its verdict is
    "Changed", as the page's answer says). The asker is the item's own unless that one asked
    the question it depends on, or would ask right after itself (its question would be a
    follow-up); then the next free asker. Rows not run yet are taken in order, as Run all
    runs them, so each lists the asker it will run as."""
    items_of = tour.tries if tour else ()
    steps = tour.steps if tour else ()
    asked: dict[str, list[Exchange]] = {}
    for exchange in exchanges:
        asked.setdefault(_said(exchange.question), []).append(exchange)
    kept = {_said(q) for q in stored}
    pool = list(dict.fromkeys([t.who for t in items_of] + [s.who for s in steps if s.who]))
    pool = [name for name in pool if name != "you"]
    last = exchanges[-1].who if exchanges else ""
    items, ran, hits = [], 0, 0
    for i, item in enumerate(items_of):
        ready, hint, avoid = True, "", {last}
        if item.after:
            before = asked.get(_said(item.after), [])
            step = next(
                (
                    i
                    for i, s in enumerate(steps)
                    if s.kind == "ask" and _said(s.text) == _said(item.after)
                ),
                None,
            )
            ready = any(e.answer for e in before) or _said(item.after) in kept
            hint = f"after: step {step + 1}" if step is not None else f"after: {item.short}"
            avoid |= {e.who for e in before} | ({steps[step].who} if step is not None else set())
        who = item.who
        if who in avoid:
            turn = pool[i % len(pool) :] + pool[: i % len(pool)]  # not always the same one
            who = next((name for name in turn if name not in avoid), "another-agent")
        result = None
        if _said(item.text) in asked:
            done = asked[_said(item.text)][-1]
            word = "No answer" if done.failure else VERDICT.get(done.source, "No answer")
            if not done.failure and id(done) in changed:
                word = "Changed"
            result = {"verdict": word, "seconds": round(done.seconds, 1), "who": done.who}
            ran += 1
            hits += word in SERVED
        else:
            last = who  # Run all asks it next: the row after it avoids this asker
        items.append(
            {"heading": item.heading, "text": item.text, "who": who, "after": item.after}
            | {"ready": ready, "hint": "" if ready else hint, "result": result}
        )
    return {"headings": list(TRY_HEADINGS), "items": items, "ran": ran, "from_memory": hits}


def page() -> bytes:
    return resources.files("shuttle.session").joinpath(PAGE).read_bytes()


def _handler(session: WebSession | DataSets) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "shuttle-try"

        def log_message(self, *args: Any) -> None:  # the terminal stays quiet
            return

        def _send(self, code: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: Any) -> None:
            self._send(code, json.dumps(data, default=str).encode())

        def _local(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in LOCAL

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if not self._local():
                self._json(403, {"error": "this page is served to this machine only"})
            elif url.path in ("/", "/index.html"):
                self._send(200, page(), "text/html")
            elif url.path == "/api/records":
                label = parse_qs(url.query).get("label", [""])[0]
                self._json(200, session.look("label", label=label))
            elif url.path == "/api/state":
                after = parse_qs(url.query).get("after", ["0"])[0]
                self._json(200, session.state(int(after) if after.isdigit() else 0))
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            kind = (self.headers.get("Content-Type") or "").split(";")[0].strip()
            if not self._local() or kind != "application/json":
                self._json(403, {"error": "JSON from the local page only"})
                return
            path = urlparse(self.path).path
            if path not in ("/api/do", "/api/behind"):
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(length, 20_000)) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                self._json(400, {"error": "the body must be a JSON object"})
                return
            if path == "/api/behind":
                asked = {
                    "answer": body.get("answer"),
                    "row": body.get("row"),
                    "keep": body.get("keep"),
                }
                self._json(200, session.look("row", **asked))
                return
            refused = session.do(
                str(body.get("action", "")), str(body.get("who", "")), str(body.get("text", ""))
            )
            self._json(409 if refused else 202, {"error": refused})

    return Handler


def make_server(session: WebSession | DataSets, port: int = PORT) -> ThreadingHTTPServer:
    try:
        return ThreadingHTTPServer((HOST, port), _handler(session))
    except OSError as error:
        raise ShuttleError(
            f"port {port} on {HOST} is in use ({error.strerror}). Stop what is using it, or "
            "pass --port."
        ) from None
