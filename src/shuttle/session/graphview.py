"""What the live page draws, as data: the data's schema as a graph, a statement on the data
as the labels and relationships it names, and the memory graph as what a step added to it,
changed in it and read from it.

Pure functions over plain data. Nothing here runs a statement or draws anything; `web.py`
calls these with what the session traced and sends the results to the page as events.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from shuttle.graph.touched import touched, written
from shuttle.graph.trace import Statement, is_write
from shuttle.session.model import Step
from shuttle.session.narrate import close_finding

FIELDS_SHOWN = 12
PARAM_CHARS = 60


def schema_view(schema: Any) -> dict[str, Any]:
    """The data at schema level: one node per label with its count and fields, one link per
    relationship type and pair of labels with its count."""
    return {
        "labels": [
            {
                "name": n.label,
                "count": n.count,
                "fields": [p.name for p in n.properties][:FIELDS_SHOWN],
                "more_fields": max(len(n.properties) - FIELDS_SHOWN, 0),
            }
            for n in sorted(schema.nodes, key=lambda n: (-n.count, n.label))
        ],
        "links": [
            {"type": r.type, "start": start, "end": end, "count": r.count}
            for r in sorted(schema.relationships, key=lambda r: r.type)
            for start, end in r.endpoints
        ],
    }


def data_event(statement: Statement, tool: str, schema: Any) -> dict[str, Any]:
    """One statement that ran on the data: its text, what kind it is and the labels and
    relationships of the schema it names, in the order it names them.

    `kind` is "write" for a statement that changes the data, "lookup" for one whose label is
    a parameter (shuttle sampling the values of one field) and "query" for the rest."""
    params = dict(statement.values)
    endpoints = {r.type: r.endpoints for r in schema.relationships}
    names = touched(statement.text, schema.labels, endpoints, params)
    if is_write(statement.text):
        kind = "write"
    elif "$($" in statement.text:
        kind = "lookup"
    else:
        kind = "query"
    return {
        "t": "data",
        "tool": tool,
        "kind": kind,
        "text": " ".join(statement.text.split()),
        "params": {k: v[:PARAM_CHARS] for k, v in params.items() if k != "question"},
        "ms": round(statement.ms, 1),
        "written": list(written(statement.text, schema.labels)) if kind == "write" else [],
        "touched": [
            {"kind": t.kind, "name": t.name}
            | ({"start": t.start, "end": t.end} if t.kind == "relationship" else {})
            for t in names
        ],
    }


def _edge_key(edge: Mapping[str, Any]) -> tuple[str, str, str]:
    return (str(edge["start"]), str(edge["type"]), str(edge["end"]))


def memory_diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What a step did to the memory graph, from the graph before it and after it: the nodes
    and relationships that are new, and the nodes that are still there with other properties
    (a stored query that is now served, or corrected; a conclusion that was replaced)."""
    old = {n["id"]: n for n in before.get("nodes", ())}
    had = {_edge_key(e) for e in before.get("edges", ())}
    return {
        "add_nodes": [n for n in after.get("nodes", ()) if n["id"] not in old],
        "add_edges": [e for e in after.get("edges", ()) if _edge_key(e) not in had],
        "change": [n for n in after.get("nodes", ()) if n["id"] in old and old[n["id"]] != n],
        "folded": dict(after.get("folded", {})),
    }


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def read_ids(step: Step, who: str, ids: Iterable[str], added: Iterable[str] = ()) -> list[str]:
    """The nodes of the memory graph a step read: the ones whose id came back in the tool's
    result or went into one of its statements as a parameter, and the agent that called.
    Nodes the step itself added are left out."""
    known, new = set(ids), set(added)
    seen = set(_strings(step.data)) | set(_strings(step.args))
    for statement in step.statements:
        seen.update(value for _, value in statement.values)
    if who:
        seen.add(f"agent:{who}")
    return sorted((seen & known) - new)


def used_ids(step: Step, read: Iterable[str], edges: Iterable[Mapping[str, Any]] = ()) -> list[str]:
    """Of the nodes a step read, the ones its result rests on: the stored query an `ask` was
    answered from, the stored conclusions a `find` returned, and everything `why` and
    `recall` walked. The rest were looked at (candidates for a match) and nothing more.

    `why` returns the ends of a path (the answer, the stored query, its evidence) and not
    the nodes in between; given the graph's `edges`, a node joined to two of them (the query
    between an answer and its stored query, the question that got the answer) is on the path
    too."""
    data = step.data or {}
    if step.error:
        return []
    if step.tool == "ask":
        served = str(data.get("template_id") or "") if step.status == "answered" else ""
        return [served] if served else []
    if step.tool == "find":
        found = data.get("findings") or []
        close = [f for f in found if close_finding(f)]
        return sorted({_finding_id(f) for f in close or found} & set(read))
    if step.tool in ("why", "recall"):
        walked = {i for i in read if not i.startswith("agent:")}
        if step.tool == "why":
            beside: dict[str, set[str]] = {}
            for edge in edges:
                for one, other in ((edge["start"], edge["end"]), (edge["end"], edge["start"])):
                    if other in walked and not str(one).startswith("agent:"):
                        beside.setdefault(str(one), set()).add(str(other))
            walked |= {node for node, ends in beside.items() if len(ends) > 1}
        return sorted(walked)
    return []


def changed_findings(step: Step) -> list[str]:
    """The stored conclusions a step reported as no longer matching the data: those a `find`
    returned, and those resting on a stored query that a `recall` corrected. `find` gives a
    conclusion's freshness as a mapping with a `status`; `recall` gives the bare status."""
    if step.tool not in ("find", "recall") or step.error:
        return []
    out = []
    for finding in (step.data or {}).get("findings") or []:
        fresh = finding.get("freshness") or ""
        if isinstance(fresh, Mapping):
            fresh = fresh.get("status", "")
        if _finding_id(finding) and fresh == "rows_changed":
            out.append(_finding_id(finding))
    return out


def _finding_id(finding: Mapping[str, Any]) -> str:
    return str(finding.get("finding_id") or "")
