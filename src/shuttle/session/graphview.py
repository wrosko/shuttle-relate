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
from shuttle.session.narrate import close_finding, tidy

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


def is_lookup(statement: Statement) -> bool:
    """Whether a statement is a value lookup: its label is a parameter (`$($label)`)."""
    return "$($" in statement.text


def answer_reads(step: Step) -> list[Statement]:
    """The statements a step read the data with, lookups apart."""
    return [s for s in step.data_statements if not is_lookup(s) and not s.writes]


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
    elif is_lookup(statement):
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


def tidied(graph: Mapping[str, Any]) -> dict[str, Any]:
    """The memory graph with the binary tails taken off the numbers in a stored conclusion's
    text and steps (`narrate.tidy`), as the page shows answers."""
    nodes = [
        n
        | {
            "text": tidy(str(n.get("text") or "")),
            "steps": [tidy(str(t)) for t in n.get("steps") or []],
        }
        if n.get("label") == "Finding"
        else n
        for n in graph.get("nodes", ())
    ]
    return dict(graph) | {"nodes": nodes}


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
        found = [*(data.get("findings") or []), *(data.get("nearby") or [])]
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


# Which stage of a question's trace a tool call belongs to.
STAGE_OF = {
    "ask": "memory", "find": "memory", "why": "memory", "schema": "memory",
    "run": "data",
    "remember": "stored", "note": "stored", "recall": "stored",
}  # fmt: skip
TRACED = ("Question", "Answer", "Query", "Template", "Finding")  # agents and evidence are told
STORED = ("Template", "Finding")


def _agent(value: Any) -> str:
    return str(value or "").removeprefix("agent:")


def stage(
    step: Step,
    who: str,
    graph: Mapping[str, Any],
    diff: Mapping[str, Any],
    used: Iterable[str],
    question: str = "",
) -> dict[str, Any]:
    """One tool call as a stage of the current question's trace: the nodes of the memory
    graph it used and the ones it added or changed, with the relationships among them and
    to what earlier stages put in the trace. Agents and evidence are not nodes of a trace:
    the asker is `who`, and evidence is a count.

    `diff` is `memory_diff` of the graph before and after the step, `used` is `used_ids`.
    `asked` is the node of `question` as the memory holds it (the same words asked twice are
    one node), or None before the memory has it.
    A stage holds whole nodes, so a page can draw it without holding the memory graph."""
    by_id = {n["id"]: n for n in graph["nodes"]}
    used_nodes = [by_id[i] for i in used if i in by_id and by_id[i]["label"] in TRACED]
    added = [n for n in diff.get("add_nodes", []) if n["label"] in TRACED]
    changed = [n for n in diff.get("change", []) if n["label"] in TRACED]
    data = step.data or {}
    asked = [n for n in graph["nodes"] if n["label"] == "Question" and n.get("text") == question]
    return {
        "stage": STAGE_OF.get(step.tool, "memory"),
        "asked": asked[0] if asked and question else None,
        "tool": step.tool,
        "who": who,
        "hit": bool(used_nodes) if step.tool in ("ask", "find") else None,
        "used": used_nodes,
        "added": added,
        "changed": changed,
        "evidence": sum(1 for n in diff.get("add_nodes", []) if n["label"] == "Evidence"),
        "flagged": changed_findings(step),
        "statements_on_data": sum(1 for s in step.data_statements if not is_lookup(s)),
        "rows": data.get("row_count") if data.get("answer_id") else None,
        "seconds": round(step.seconds, 2),
        "failed": bool(step.error),
    }


def trace_edges(stages: Iterable[Mapping[str, Any]], graph: Mapping[str, Any]) -> list[dict]:
    """The relationships of the memory graph among the nodes of a trace, by their real
    names, in the graph's order."""
    ids = {n["id"] for s in stages for part in ("used", "added", "changed") for n in s[part]}
    ids |= {s["asked"]["id"] for s in stages if s.get("asked")}
    return [e for e in graph["edges"] if e["start"] in ids and e["end"] in ids]


def shelf(
    graph: Mapping[str, Any],
    flagged: Iterable[str] = (),
    found: Mapping[str, Iterable[str]] | None = None,
) -> list[dict[str, Any]]:
    """What the memory keeps, one entry per stored query and per stored conclusion, oldest
    first: its title, its state, who taught it and who reused it.

    A stored query is reused by every agent that got an answer served from it; that is in
    the graph. A stored conclusion a `find` returned leaves no relationship, so `found`
    carries who was answered from one in this session (finding id -> agent names) and
    `flagged` the conclusions a check reported as changed."""
    out_of: dict[tuple[str, str], list[str]] = {}
    for edge in graph["edges"]:
        out_of.setdefault((edge["start"], edge["type"]), []).append(edge["end"])
    template_of = {
        start: ends[0] for (start, kind), ends in out_of.items() if kind == "INSTANCE_OF"
    }
    reused: dict[str, list[str]] = {}
    reran: dict[str, int] = {}  # stored query -> earlier answers run again with it
    for node in graph["nodes"]:
        if node["label"] == "Answer" and out_of.get((node["id"], "RECOMPILED_FROM")):
            for query in out_of.get((node["id"], "FROM_QUERY"), []):
                if template_of.get(query):
                    reran[template_of[query]] = reran.get(template_of[query], 0) + 1
        if node["label"] != "Answer" or node.get("path") != "registry":
            continue
        for query in out_of.get((node["id"], "FROM_QUERY"), []):
            template = template_of.get(query)
            for agent in out_of.get((node["id"], "ASKED_BY"), []):
                if template:
                    reused.setdefault(template, []).append(_agent(agent))
    changed = set(flagged)
    items = []
    for node in graph["nodes"]:
        if node["label"] == "Template":
            state = (
                "corrected" if int(node.get("corrected") or 0)
                else "verified" if node.get("served")
                else "unverified"
            )  # fmt: skip
            by = [_agent(node.get("written_by"))]
            again = reused.get(node["id"], [])
            title = node.get("question", "")
        elif node["label"] == "Finding":
            state = (
                "replaced" if int(node.get("superseded") or 0)
                else "changed" if node["id"] in changed
                else "current"
            )  # fmt: skip
            by = [_agent(a) for a in out_of.get((node["id"], "WRITTEN_BY"), [])]
            again = list((found or {}).get(node["id"], []))
            title = node.get("title", "")
        else:
            continue
        items.append(
            {
                "id": node["id"],
                "kind": "query" if node["label"] == "Template" else "conclusion",
                "title": title,
                "state": state,
                "taught_by": ", ".join(a for a in by if a),
                "reused_by": sorted(set(again)),
                "reused": len(again),
                "reran": reran.get(node["id"], 0),
                "at": str(node.get("at") or ""),
                # a reading of another stored query, for some askers (a correction for them)
                "alternative_to": (out_of.get((node["id"], "ALTERNATIVE_TO")) or [""])[0],
                # the stored query this one corrects, or the conclusion this one replaced
                "replaces": (
                    out_of.get((node["id"], "CORRECTS"))
                    or out_of.get((node["id"], "SUPERSEDES"))
                    or [""]
                )[0],
            }
        )
    order = {n["id"]: i for i, n in enumerate(graph["nodes"])}
    return sorted(items, key=lambda item: (item["at"], order[item["id"]]))
