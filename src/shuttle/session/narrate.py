"""A step of the agent in plain words. Pure: data in, lines out.

Each tool call becomes a headline (what the agent did), an outcome (what came back) and a few
detail lines: the query, the rows, why the memory kept or served something. Ids are left out
unless a command needs them. Text taken from a store or a model is printed as data.
"""

from __future__ import annotations

import contextlib
import json
import re
import textwrap
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from shuttle import readings
from shuttle.graph.trace import Statement, headline
from shuttle.session.model import (
    FROM_FINDING,
    FROM_MEMORY,
    REFUSED,
    WORKED_OUT,
    Exchange,
    Step,
)

WIDTH = 96
INDENT = " " * 9
ROWS_SHOWN = 5

FRESHNESS = {
    "supported": "checked now: its queries still return the rows they returned then",
    "rows_changed": "CHANGED: the data is not what it was when this was written",
    "cannot_check": "could not be checked against the data",
    "not_checked": "not checked",
}


def value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:,.2f}"
    if v is None:
        return ""
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False, default=str)
    return str(v)


_FLOAT_NOISE = re.compile(r"(?<![\w.])-?\d+\.\d{7,}(?![\w.]*\d)")


# a stored id quoted in prose: hex of 12 or more characters with a digit and a letter, or a
# UUID; with the parentheses or backticks around it, and an "id" or "ID" before it
_HEX = (
    r"(?=[0-9a-f-]*\d)(?=[0-9a-f-]*[a-f])"
    r"(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{12,})"
)
_ID_QUOTED = re.compile(rf"\s*[(\[]\s*(?:(?:id|ID)[:\s]\s*)?`?{_HEX}`?\s*[)\]]")
_ID_BARE = re.compile(rf"(?:\s+(?:with\s+)?(?:id|ID)[:\s]?)?\s*`?(?<![\w-]){_HEX}(?![\w-])`?")
_AGENT = re.compile(r"\bagent:(?=[A-Za-z])")
_BOLD = re.compile(r"\*\*(\S(?:.*?\S)?)\*\*")
_FIGURE = re.compile(r"(?<![\w.,-])(\d{4,15})\.(\d{1,2})(?![\w]|[.,]\d)")


def tidy(text: str) -> str:
    """Prose as the page and the terminal show it. Binary tails come off numbers (an agent that
    copies a sum from its rows writes 267761.00000000006): seven or more decimals are rounded
    to four. A figure of 1,000 or more with one or two decimals gets thousands separators and
    two places (8624.0 reads 8,624.00). Stored ids (hex, UUIDs) are left out, with their
    brackets, and "agent:" before an asker's name; **bold** marks are dropped. Short numbers,
    codes and versions are left as written."""

    def short(match: re.Match[str]) -> str:
        return f"{round(float(match.group()), 4):.4f}".rstrip("0").rstrip(".")

    text = _FLOAT_NOISE.sub(short, text)
    text = _FIGURE.sub(lambda m: f"{float(m.group()):,.2f}", text)
    text = _ID_QUOTED.sub("", text)
    text = _ID_BARE.sub("", text)
    text = _AGENT.sub("", text)
    return _BOLD.sub(r"\1", text)


def table(columns: Sequence[str], rows: Sequence[Sequence[Any]], limit: int = ROWS_SHOWN) -> list:
    """Rows as an aligned text table, the first `limit` of them, cells cut at 40 characters."""
    if not columns:
        return []
    shown = [[value(v)[:40] for v in row] for row in rows[:limit]]
    widths = [
        max(len(str(c)), *(len(r[i]) for r in shown if i < len(r)), 1)
        for i, c in enumerate(columns)
    ]
    out = ["  ".join(str(c).ljust(w) for c, w in zip(columns, widths, strict=False)).rstrip()]
    out += ["  ".join(c.ljust(w) for c, w in zip(r, widths, strict=False)).rstrip() for r in shown]
    if len(rows) > limit:
        out.append(f"... {len(rows)} rows in all")
    return out


_UNWRAPPED = False
_NO_LIMIT = 1_000_000


@contextlib.contextmanager
def unwrapped() -> Iterator[None]:
    """Inside, text and queries are not broken into lines: the page wraps them itself."""
    global _UNWRAPPED
    before, _UNWRAPPED = _UNWRAPPED, True
    try:
        yield
    finally:
        _UNWRAPPED = before


def wrap(text: str, width: int = WIDTH - len(INDENT), hang: str = "") -> list[str]:
    """`text` in lines of at most `width`; lines after the first start with `hang`."""
    if _UNWRAPPED:
        width = _NO_LIMIT
    lines: list[str] = []
    for paragraph in str(text).splitlines() or [""]:
        lines += textwrap.wrap(
            paragraph, width, subsequent_indent=hang, break_on_hyphens=False
        ) or [""]
    return lines


_BREAK = "\x01"
_PATTERN_JOINT = re.compile(r"(?<=[)\]])(?=<?-)")


def wrap_query(query: str, width: int = WIDTH - len(INDENT)) -> list[str]:
    """A query in lines of at most `width`, broken at spaces and, inside a long path pattern,
    before the dash that follows a node or a relationship."""
    if _UNWRAPPED:
        return [" ".join(str(query).split())]
    text = _PATTERN_JOINT.sub(f" {_BREAK}", " ".join(str(query).split()))
    lines = textwrap.wrap(text, width, break_on_hyphens=False, break_long_words=False)
    return [line.replace(f" {_BREAK}", "").replace(_BREAK, "") for line in lines]


def query_lines(query: str, params: Mapping[str, Any] | None = None) -> list[str]:
    lines = wrap_query(query)
    if params:
        lines.append("with " + ", ".join(f"${k} = {value(v)}" for k, v in params.items()))
    return lines


def _rows(data: Mapping[str, Any]) -> list[str]:
    return table(data.get("columns") or [], data.get("rows") or [])


def _count(n: int, noun: str, plural: str = "") -> str:
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def relate_note(statements: Sequence[Statement]) -> str:
    """One line on the Relate statements behind a step, naming what the richest one does;
    empty when none of them searches an index or follows a path."""
    best = headline(statements)
    if not best:
        return ""
    ms = sum(s.ms for s in statements)
    return (
        f"Relate: {_count(len(statements), 'statement')} on the memory graph, {ms:.0f} ms; "
        f"one of them does {' + '.join(best[0].features)}"
    )


def reminded_to(payload: str) -> str:
    """What the session reminded the agent to do: store a conclusion ("note") or teach."""
    return (
        "store its conclusion, not only the single queries"
        if payload == "note"
        else "teach the memory what it worked out"
    )


def close_finding(finding: Mapping[str, Any]) -> bool:
    """Whether `find` matched a stored conclusion on the question itself. `find` says so
    (`on_question`, an absolute floor on the words the finding is stated in); a result recorded
    before it did is judged as it was then: through a question it was written for, or because
    it shares most of this question's words. Anything else came back through a field or a
    looser text match, and is shown in one line."""
    if isinstance(finding.get("on_question"), bool):
        return bool(finding["on_question"])
    overlap = finding.get("word_overlap")
    return "questions" in (finding.get("matched") or ()) or (
        isinstance(overlap, (int, float)) and overlap >= 0.5
    )


def finding_lines(finding: Mapping[str, Any], full: bool = True) -> list[str]:
    """A stored conclusion: whose, what it says, whether it still holds, its steps. Not `full`:
    its title and whether it still holds."""
    fresh = finding.get("freshness") or {}
    by = str(finding.get("by") or "an agent").removeprefix("agent:")
    out = wrap(f'"{finding.get("title", "")}", written by {by}')
    if full:
        out += wrap(tidy(str(finding.get("text", ""))))
        if isinstance(finding.get("judged"), (int, float)):
            out += wrap(
                f"the memory's judge put p={finding['judged']:.2f} on it answering this question"
            )
    status = str(fresh.get("status", ""))
    if status:
        detail = f" ({fresh['detail']})" if fresh.get("detail") else ""
        out += wrap(f"{FRESHNESS.get(status, status)}{detail}")
    if not full:
        return out
    for changed in finding.get("changed") or []:
        out += wrap(f"changed under it: {value(changed)}")
    steps = (finding.get("flow") or {}).get("steps") or []
    if steps:
        out.append("the steps that led to it:")
        for step in steps:
            what = step.get("purpose") or " ".join(str(step.get("query", "")).split())[:70]
            role = step.get("role", "")
            if role == "dead_end":
                how = "led nowhere" + (f": {step['detail']}" if step.get("detail") else "")
            elif step.get("row_count") is not None:
                how = _count(int(step["row_count"]), "row")
            else:
                how = str(step.get("outcome", ""))
            out += wrap(f"  {step.get('step', '')}. {what} ({how})")
    return out


def step_lines(step: Step) -> tuple[str, str, list[str]]:
    """(what the agent did, what came back, detail lines) for one tool call."""
    data = step.data or {}
    if step.error:
        if step.tool == "note":
            said = plain_error(step).removeprefix("Error: ").removeprefix("not kept: ")
            return ("tried to store its conclusion", "not kept", wrap(said))
        return (TOOL_DID.get(step.tool, f"called {step.tool}"), "failed", wrap(plain_error(step)))
    did = TOOL_DID.get(step.tool, f"called {step.tool}")
    detail: list[str] = []
    if step.tool == "ask":
        return _ask(data)
    if step.tool == "find":
        found = data.get("findings") or []
        close = [f for f in found if close_finding(f)]
        near = [f for f in found if not close_finding(f)] + list(data.get("nearby") or [])
        if not close and not near:
            return (did, "none stored on this", [])
        for finding in (close or near)[:2]:
            detail += finding_lines(finding, full=bool(close))
        if close:
            return (did, f"found {len(close)}", detail)
        return (did, f"nothing on this question; {len(near)} on a nearby subject", detail)
    if step.tool == "run":
        if data.get("status") != "ran":
            reason = f"{data.get('reason', '')}: {data.get('detail', '')}".strip(": ")
            detail = query_lines(step.args.get("query", ""), step.args.get("params"))
            return (did, "the query failed", detail + wrap(reason))
        detail = query_lines(step.args.get("query", ""), step.args.get("params"))
        return (did, _count(int(data.get("row_count", 0)), "row"), detail + _rows(data))
    if step.tool == "remember":
        verified = data.get("verified")
        check = (
            f"an independent check put p={verified:.2f} on these rows answering the question"
            if isinstance(verified, (int, float))
            else str(data.get("detail", ""))
        )
        if data.get("served"):
            return (did, "kept: the next agent that asks this gets it from memory", wrap(check))
        passed = isinstance(verified, (int, float)) and data.get("detail", "").startswith(
            "the result check passed"
        )
        if passed:  # the check passed, yet other evidence keeps it unserved: say which
            return (did, "kept, but it will not be served", wrap(str(data["detail"])))
        return (did, "kept as an unverified example; it will not be served", wrap(check))
    if step.tool == "note":
        steps = (data.get("flow") or {}).get("steps") or []
        dead = sum(1 for s in steps if s.get("role") == "dead_end")
        rests = len(data.get("rests_on") or [])
        line = f"it rests on {_count(rests, 'answer')}; {_count(len(steps), 'step')} kept"
        if dead:
            line += f", {dead} of them led nowhere"
        if step.args.get("supersedes"):
            line += "; it replaces the earlier conclusion"
        return (
            did,
            f'kept: "{data.get("title", "")}"',
            wrap(tidy(str(data.get("text", "")))) + [line],
        )
    if step.tool == "recall":
        return (*_recall(data, bool(step.args.get("correct_with"))),)
    if step.tool == "why":
        return (did, "done", [])
    if step.tool == "schema":
        return (did, f"{len(data.get('labels') or [])} labels", [])
    return (did, str(data.get("status", "done")), [])


_TOOL_ERROR = re.compile(r"Error executing tool \w+:\s*")
_ID_NOTE = re.compile(r"\s*\((?:answer|finding|template|plan|query)?\s*[0-9a-f]{6,}\)")
_ID = re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b")


def plain_error(step: Step) -> str:
    """What went wrong in a failed tool call, for the screen: the tool's message without the
    MCP wrapping and without internal ids (the agent's tool result keeps them)."""
    text = _TOOL_ERROR.sub("", " ".join(step.text.split()))
    text = _ID.sub("…", _ID_NOTE.sub("", text))
    return text or "the tool failed"


TOOL_DID = {
    "ask": "asked the memory for a stored query",
    "find": "asked the memory for a stored conclusion",
    "run": "wrote a query and ran it on the data",
    "remember": "taught the query to the memory",
    "note": "stored its conclusion with the steps behind it",
    "recall": "looked up every answer that used the stored query",
    "why": "looked up what an answer rests on",
    "schema": "read the whole schema",
}


def changed_values(data: Mapping[str, Any]) -> list[tuple[str, Any, Any]]:
    """(parameter, value it was taught with, value used now) for each parameter of a served
    stored query that ran with another value than the one it was taught with."""
    taught = data.get("taught_with") or {}
    out = []
    for name, now in (data.get("params") or {}).items():
        if name in taught and not (taught[name] == now or value(taught[name]) == value(now)):
            out.append((name, taught[name], now))
    return out


def stored_line(data: Mapping[str, Any]) -> list[str]:
    """Which stored query answered, by the question it was taught for, and the values it ran
    with now when they differ. The question is quoted as it was taught, never rewritten."""
    stored_for = data.get("stored_for")
    reading = str(data.get("reading") or "")
    if not stored_for:
        return wrap(reading)
    line = f'The stored query for "{stored_for}"'
    changed = changed_values(data)
    if changed:
        line += ", run with " + ", ".join(f"${name} = {value(now)}" for name, _, now in changed)
    out = wrap(line)
    if reading and 'stored query for "' not in reading:  # a writer's own sentence
        out += wrap(reading)
    return out


def _token(v: Any) -> str:
    return re.sub(r"\W+", "_", value(v)).strip("_")


def served_columns(data: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """The column names to show for a served answer, and a note on them. A stored query that
    ran with another value than it was taught with keeps the column names chosen for the
    taught one: a name that holds the taught value gets the value used now, and the note says
    the names are the stored query's own."""
    columns = [str(c) for c in data.get("columns") or []]
    changed = changed_values(data)
    if not changed:
        return columns, []
    shown, renamed = [], []
    for column in columns:
        new = column
        for _, old, now in changed:
            was, put = _token(old), _token(now)
            if isinstance(old, str) and isinstance(now, str) and was and put:
                pattern = rf"(?<![A-Za-z0-9]){re.escape(was)}(?![A-Za-z0-9])"
                new = re.sub(pattern, lambda _m, v=put: v, new, flags=re.I)
        shown.append(new)
        if new != column:
            renamed.append(f"{new} is {column}")
    taught = ", ".join(f"${name} = {value(old)}" for name, old, _ in changed)
    if renamed:
        note = (
            f"column names for the values used now ({'; '.join(renamed)} in the stored query, "
            f"which was taught with {taught})"
        )
    else:
        note = f"the column names are the stored query's own, from when it was taught with {taught}"
    return shown, wrap(note)


def _ask(data: Mapping[str, Any]) -> tuple[str, str, list[str]]:
    did = TOOL_DID["ask"]
    status = data.get("status")
    if status == "answered":
        reasons = data.get("trust_reasons") or []
        detail = stored_line(data)
        if reasons:
            why = str(reasons[0]).replace("agent:", "")
            if "to the same query returned something else" in why:
                # this answer was served (its rows are today's); the contradiction it found
                # is what stops the next one being served
                why = (
                    "this stored query returned other rows the last time it ran with the same "
                    "values, so the data changed under it or it is not stable. The memory "
                    "served it this once, with the rows below as they are now; from the next "
                    "question on, it does not serve it until an agent teaches it again"
                )
            detail += wrap(f"trust {data.get('trust', '')}: {why}")
        if data.get("reading_for"):  # the words have several readings: whose this is
            detail += wrap(readings.said(data))
        detail += query_lines(data.get("query", ""), data.get("params"))
        columns, notes = served_columns(data)
        detail += notes + table(columns, data.get("rows") or [])
        for note in data.get("blind_spots") or []:
            detail += wrap(f"note from the memory: {note.get('note', '')}")
        rows = len(data.get("rows") or [])
        return (did, f"found; run on the data now: {_count(rows, 'row')}", detail)
    if status == "not_in_memory":
        parts = []
        routes = data.get("join_paths") or []
        if routes:
            parts.append(
                f"{_count(len(routes), 'join route')} between its labels (shortest paths over "
                "the schema, which the memory holds as a graph)"
            )
        if data.get("examples"):
            parts.append(
                _count(len(data["examples"]), "nearby stored query", "nearby stored queries")
            )
        if data.get("findings"):
            parts.append(_count(len(data["findings"]), "stored conclusion") + " on the subject")
        detail = wrap(
            "the memory returned a brief to write one from: the part of the schema the "
            "question is about" + ("".join(f", {p}" for p in parts))
        )
        detail += [f"  {route}" for route in routes[:2]]
        return (did, "not in memory", detail)
    if status == "refused":
        return (did, "refused: the memory judges the data cannot answer this", wrap(
            str(data.get("detail", ""))
        ))  # fmt: skip
    return (did, str(status), [])


def _recall(data: Mapping[str, Any], corrected: bool) -> tuple[str, str, list[str]]:
    served = data.get("served") or []
    detail: list[str] = []
    if not corrected:
        for answer in served:
            who = ", ".join(answer.get("agents") or ["nobody recorded"])
            detail += wrap(f'{who}: "{answer.get("question", "")}"')
        return (TOOL_DID["recall"], _count(len(served), "answer"), detail)
    recompute = data.get("recompute") or {}
    done = recompute.get("recomputed") or []
    marked = (data.get("corrected") or {}).get("answers", len(served))
    outcome = f"{_count(int(marked), 'answer')} marked, {len(done)} recomputed, none deleted"
    correction = data.get("corrected") or {}
    scoped = (correction.get("scope") or "everyone") != "everyone"
    if correction.get("served") and scoped:
        whose = correction.get("by") if correction.get("scope") == "me" else "the team"
        detail += wrap(f"from now on these words are served to {whose} with this query")
    elif correction.get("served"):  # approved by whoever corrected, whatever a check said before
        detail += wrap(
            f"the correcting query is served from now on: {correction.get('by') or 'a person'} "
            "approved it by making the correction"
        )
    for answer in done:
        who = ", ".join(answer.get("agents") or ["nobody recorded"])
        filled = ", ".join(f"{f.get('field')} = {value(f.get('value'))}" for f in answer["filled"])
        detail += wrap(f'{who} asked "{answer.get("question", "")}"')
        detail += wrap(
            f"  run again on the corrected query{' with ' + filled if filled else ''}: "
            f"{_count(int(answer.get('old_rows', 0)), 'row')} then, "
            f"{_count(int(answer.get('new_rows', 0)), 'row')} now",
            hang="  ",
        )
    for skipped in recompute.get("skipped") or []:
        detail += wrap(
            f'not recomputed: "{skipped.get("question", "")}" ({skipped.get("why", "")})',
            hang="  ",
        )
    for finding in data.get("findings") or []:
        # `recall` gives freshness as the bare status (findings.flow.resting_on_template)
        fresh = finding.get("freshness") or ""
        if isinstance(fresh, Mapping):
            fresh = fresh.get("status", "")
        detail += wrap(
            f'a stored conclusion rests on it: "{finding.get("title", "")}"'
            + (f" ({FRESHNESS.get(fresh, fresh)})" if fresh else "")
        )
    scope = correction.get("scope") or "everyone"
    if scope != "everyone":
        whose = correction.get("by") if scope == "me" else f"team {correction.get('team')}"
        outcome = (
            f"{_count(int(marked), 'answer')} of {whose} marked, {len(done)} recomputed; "
            "the stored query stays everyone else's"
        )
        return (f"kept a reading of these words for {whose} only", outcome, detail)
    return ("corrected the stored query once, for every agent", outcome, detail)


def closing(exchange: Exchange, worked_out_s: float | None = None) -> str:
    """The line under an exchange, in the order docs/page-design.md gives the page's verdict
    line: where the answer came from, how long it took, what it cost."""
    source = exchange.source
    parts: list[str] = []
    if exchange.failure:
        parts.append(f"stopped: {exchange.failure}")
    elif source == FROM_MEMORY:
        parts.append(
            "answered from memory"
            + (f" (working it out took {worked_out_s:.1f} s)" if worked_out_s else "")
        )
        served = exchange.last("ask", "answered")
        if served and (served.data or {}).get("reading_for"):
            parts.append(_whose_reading(served.data or {}))
    elif source == FROM_FINDING:
        parts.append("answered from a stored conclusion")
    elif source == REFUSED:
        parts.append("not answered from the data: the memory judged it cannot answer this")
    elif source == WORKED_OUT:
        parts.append("worked out now")
    parts.append(f"{exchange.seconds:.1f} s")
    parts.append(f"agent ${exchange.agent_usd:.4f} + memory judgments ${exchange.judgment_usd:.4f}")
    return " · ".join(parts)


def _whose_reading(data: Mapping[str, Any]) -> str:
    """ "your reading: segment", "team ops's reading: ...", "everyone's reading: plan tier"."""
    return readings.said({k: v for k, v in data.items() if k != "other_readings"})


def why_lines(data: Mapping[str, Any]) -> list[str]:
    """`why` as a path: question, answer, stored query, what confirmed it, the fields it reads."""
    hang = " " * 20

    def row(label: str, text: str) -> list[str]:
        return wrap(f"  -> {label:<15}{text}", WIDTH - 4, hang)

    out = wrap(f'question            "{data.get("question", "")}"', WIDTH - 4, hang)
    how = "a stored query" if data.get("path") == "registry" else "a query written for it"
    out += row("answer", f"{_count(int(data.get('row_count') or 0), 'row')}, from {how}")
    if data.get("template"):
        by = str(data.get("template_written_by", "")).removeprefix("agent:")
        out += row(
            "stored query",
            f'first written for "{data.get("template_question", "")}"'
            + (f" by {by}" if by else ""),
        )
    out += [f"{hang}{line}" for line in wrap_query(str(data.get("query", "")), 72)]
    for decision in data.get("decisions") or []:
        slot = str(decision.get("slot", ""))
        p = decision.get("probability")
        chance = f", p={p:.2f}" if isinstance(p, (int, float)) else ""
        who = decision.get("model") or decision.get("method", "")
        if slot == "template":
            out += row("judged", f"to fit this question, by {who}{chance}")
        elif slot.startswith("param-"):
            picked = f"${slot.removeprefix('param-')} = {value(decision.get('choice'))}"
            out += row("value", f"{picked}, chosen by {who}{chance}")
        if decision.get("corrected_by"):
            out += row("", f"corrected to {value(decision.get('corrected_to'))}")
    for evidence in data.get("evidence") or []:
        by = str(evidence.get("by", "")).replace("agent:", "")
        note = f": {evidence['note']}" if evidence.get("note") else ""
        out += row("evidence", f"{evidence.get('kind', '')}, by {by}{note}")
    elements = data.get("schema_elements") or []
    fields = [e["name"] for e in elements if e.get("kind") == "property"]
    rels = [e["name"] for e in elements if e.get("kind") == "relationship"]
    gone = [e["name"] for e in elements if e.get("present") is False]
    if fields or rels:
        out += row("reads", ", ".join(fields) + (f" over {', '.join(rels)}" if rels else ""))
    if gone:
        out += row("", f"no longer in the data: {', '.join(gone)}")
    for finding in data.get("findings") or []:
        out += row("used by", f'the stored conclusion "{finding.get("title", "")}"')
    if data.get("replaced_by"):
        out += row("since", "recomputed after a correction of its stored query")
    return out


def memory_lines(summary: Mapping[str, Any], path: str = "") -> list[str]:
    queries, findings = summary.get("queries") or [], summary.get("findings") or []
    out = [
        f"{path or 'the memory'}: one Relate file, {summary.get('nodes', 0)} nodes, "
        f"{summary.get('relationships', 0)} relationships"
    ]
    out.append(_count(len(queries), "stored query", "stored queries") + ":")
    for q in queries:
        by = str(q.get("written_by") or "").removeprefix("agent:") or "unknown"
        state = (
            "corrected, no longer served"
            if q.get("corrected_by")
            else "served"
            if q.get("served")
            else "not served (its rows differed between two runs)"
            if q.get("contradictions")
            else "not served (unverified)"
        )
        to = f" to {', '.join(q['agents'])}" if q.get("agents") else ""
        out += wrap(
            f'  "{q.get("question", "")}" by {by}; {state}; '
            f"answered {_count(int(q.get('answers') or 0), 'time')} from memory{to}",
            hang="    ",
        )
    out.append(_count(len(findings), "stored conclusion") + ":")
    for f in findings:
        by = ", ".join(f.get("by") or []) or "unknown"
        state = "replaced by a newer one" if f.get("superseded_by") else "current"
        out += wrap(
            f'  "{f.get("title", "")}" by {by}; rests on '
            f"{_count(int(f.get('rests_on') or 0), 'answer')}; {state}",
            hang="    ",
        )
    return out


def relate_lines(statements: Sequence[Statement], limit: int = 3) -> list[str]:
    """The statements behind a step, the ones that use a named Relate feature first, in full."""
    if not statements:
        return ["no statement was run on the memory graph in this step"]
    reads = [s for s in statements if not s.writes]
    ms = sum(s.ms for s in statements)
    out = [
        f"{len(statements)} statements on the memory graph in {ms:.0f} ms "
        f"({len(reads)} reads, {len(statements) - len(reads)} writes that record the step)"
    ]
    best = headline(statements)
    for statement in best[:limit]:
        out.append("")
        out.append(f"-- {', '.join(statement.features)} ({statement.ms:.1f} ms)")
        if statement.params:
            out.append(f"-- parameters: {', '.join('$' + p for p in statement.params)}")
        out += [line.rstrip() for line in statement.text.strip().splitlines()]
    if len(best) > limit:
        out.append("")
        out.append(f"({len(best) - limit} more statements with path or search features not shown)")
    if not best and reads:
        largest = max(reads, key=lambda s: len(s.text))
        out.append("")
        out.append(
            f"-- no index search or path in this step; its largest read ({largest.ms:.1f} ms)"
        )
        if largest.params:
            out.append(f"-- parameters: {', '.join('$' + p for p in largest.params)}")
        out += [line.rstrip() for line in largest.text.strip().splitlines()]
    return out
