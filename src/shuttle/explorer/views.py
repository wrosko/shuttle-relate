"""Shapes for the explorer: pure functions from what `shuttle.graph.explore` reads to the
JSON the page draws. No I/O, no Cypher.

Node ids on the wire are "<Label>:<id>" (a schema element's id is its key). Everything text
taken from the store is passed through as data; the page never treats it as markup.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

MAX_NODES = 1200  # above this many drawn nodes the graph is grouped per template
MAX_SCHEMA = 600  # above this many schema elements only the ones in use stay individual
KEEP_TEMPLATES = 40  # templates kept as their own node in a grouped graph (most used first)
SAMPLE = 25  # members listed for a group
WRITTEN, MEMORY, REFUSED = "written", "memory", "refused"
NO_TEMPLATE = "-"


def ref(label: str, node_id: str) -> str:
    return f"{label}:{node_id}"


def split_ref(text: str) -> tuple[str, str]:
    label, _, node_id = text.partition(":")
    return label, node_id


def _short(text: Any, limit: int = 96) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= limit else words[: limit - 1] + "…"


def _writer(by: Any) -> str:
    return str(by or "").removeprefix("writer:")


def summary(label: str, p: Mapping[str, Any]) -> dict[str, Any]:
    """The few fields of a node the graph view needs: a display name and what styles it."""
    if label == "Question":
        return {"name": _short(p.get("text")), "at": p.get("at")}
    if label == "Answer":
        status = p.get("status") or ""
        name = f"{status} · {p['trust']}" if p.get("trust") else status
        return {"name": name, "at": p.get("at"), "status": status, "trust": p.get("trust") or "",
                "path": p.get("path") or "", "reused": bool(p.get("reused")),
                "rows": p.get("row_count") or 0}  # fmt: skip
    if label == "Decision":
        generated = p.get("kind") == "generate"
        choice = "query written" if generated else _short(p.get("choice"), 28)
        who = _writer(p.get("model")) if generated else p.get("slot")
        return {"name": f"{who}: {choice}", "at": p.get("at"), "kind": p.get("kind") or "",
                "method": p.get("method") or "", "model": p.get("model") or "",
                "probability": p.get("probability")}  # fmt: skip
    if label == "Query":
        return {"name": _short(p.get("text"), 60), "at": p.get("at"),
                "source": p.get("source") or ""}  # fmt: skip
    if label == "Template":
        return {"name": _short(p.get("canonical")), "at": p.get("at"),
                "written_by": _writer(p.get("proposed_by"))}  # fmt: skip
    if label == "Evidence":
        return {"name": _short(f"{p.get('kind')} by {p.get('by') or '?'}", 60), "at": p.get("at"),
                "kind": p.get("kind") or ""}  # fmt: skip
    if label == "SchemaElement":
        return {"name": p.get("name") or "", "at": p.get("seen_at") or "",
                "kind": p.get("kind") or "", "present": p.get("present") is not False}  # fmt: skip
    if label == "Plan":
        return {"name": f"{p.get('kind') or ''} plan · {p.get('status') or ''}",
                "at": p.get("at"), "status": p.get("status") or ""}  # fmt: skip
    if label == "Step":
        return {"name": _short(f"{p.get('ord')}. {p.get('text')}"), "at": "",
                "status": p.get("status") or "", "ord": p.get("ord")}  # fmt: skip
    return {"name": label, "at": p.get("at") or ""}


def _drawn(
    nodes: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    trust: Mapping[str, str] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    drawn: dict[str, dict[str, Any]] = {}
    for row in nodes:
        key = ref(row["label"], row["id"])
        drawn[key] = {"id": key, "label": row["label"], **summary(row["label"], row["p"])}
        if row["label"] == "Template" and trust:
            drawn[key]["trust"] = trust.get(row["id"], "")
    edges = [
        {"s": ref(r["from_label"], r["from_id"]), "t": ref(r["to_label"], r["to_id"]),
         "type": r["type"], **({"reused": True} if r["p"].get("reused") else {})}
        for r in relationships
    ]  # fmt: skip
    edges = [e for e in edges if e["s"] in drawn and e["t"] in drawn]
    _derive(drawn, edges)
    return drawn, edges


def subgraph(
    nodes: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    ids: Sequence[str],
    trust: Mapping[str, str] | None = None,
    *,
    limit: int = 400,
) -> dict[str, Any]:
    """The nodes named by `ids` (at most `limit`), the queries and steps that join two of
    them, and the relationships among those: what a selection touches, for a store too large
    to draw whole."""
    drawn, edges = _drawn(nodes, relationships, trust)
    wanted = [key for key in dict.fromkeys(ids) if key in drawn]
    keep = set(wanted[:limit])
    near: dict[str, set[str]] = defaultdict(set)
    for e in edges:
        near[e["s"]].add(e["t"])
        near[e["t"]].add(e["s"])
    for key, node in drawn.items():
        if key in keep or node["label"] not in ("Query", "Step"):
            continue
        labels = {drawn[other]["label"] for other in near[key] if other in keep}
        if "Answer" in labels and labels & {"Template", "Plan"}:
            keep.add(key)
    return {
        "nodes": sorted((drawn[k] for k in keep), key=lambda n: (n.get("at") or "", n["id"])),
        "edges": [e for e in edges if e["s"] in keep and e["t"] in keep],
        "truncated": len(wanted) > limit,
    }


def graph(
    counts: Mapping[str, int],
    nodes: Sequence[Mapping[str, Any]],
    relationships: Sequence[Mapping[str, Any]],
    trust: Mapping[str, str] | None = None,
    *,
    max_nodes: int = MAX_NODES,
) -> dict[str, Any]:
    """The memory store as drawable nodes and edges; grouped per template when it is large.

    `trust` maps template ids to their computed trust level."""
    drawn, edges = _drawn(nodes, relationships, trust)
    out: dict[str, Any] = {
        "counts": dict(counts),
        "total": sum(counts.values()),
        "drawn": len(drawn),
        "aggregated": False,
        "note": "",
    }
    if len(drawn) > max_nodes:
        shown, edges = aggregate(drawn, edges)
        out["aggregated"] = True
        out["note"] = (
            f"This store has {len(drawn):,} nodes, more than the {max_nodes:,} drawn one by one. "
            "Questions, answers, queries, decisions and steps are grouped by the stored query "
            "(template) they lead to. Select a group to list its members, or search to open one."
        )
        drawn = shown
    out["nodes"] = sorted(drawn.values(), key=lambda n: (n.get("at") or "", n["id"]))
    out["edges"] = edges
    return out


def _derive(drawn: dict[str, dict[str, Any]], edges: Sequence[Mapping[str, Any]]) -> None:
    """Fields that come from relationships: a property's owner, whether a schema element is in
    use, when a step happened and how often a template was used."""
    plan_of: dict[str, str] = {}
    for e in edges:
        source, target = drawn[e["s"]], drawn[e["t"]]
        if e["type"] == "PROPERTY_OF":
            source["owner"] = e["t"]
        elif e["type"] == "USES":
            target["used"] = True
        elif e["type"] == "INSTANCE_OF":
            target["uses"] = target.get("uses", 0) + 1
        elif e["type"] == "HAS_STEP":
            plan_of[e["t"]] = e["s"]
        elif e["type"] == "ANSWERED_BY":
            source["at"] = max(source.get("at") or "", target.get("at") or "")
    for step, plan in plan_of.items():
        drawn[step]["at"] = drawn[step].get("at") or drawn[plan].get("at") or ""
    for node in list(drawn.values()):
        if node.get("used") and node.get("owner") in drawn:
            drawn[node["owner"]]["used_inside"] = True


def _anchors(drawn: Mapping[str, Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]) -> dict:
    """For every node that is not a template or schema element, the template it leads to."""
    out: dict[str, str] = {}
    by_type: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for e in edges:
        by_type[e["type"]].append((e["s"], e["t"]))
    for source, target in by_type["INSTANCE_OF"] + by_type["ABOUT"] + by_type["ROUTED_TO"]:
        out[source] = target
    for kind, forward in (
        ("FROM_QUERY", True),  # answer -> its query's template
        ("GOT", True),  # question -> its answer's template
        ("USED", False),  # decision <- the answer that used it
        ("PRODUCED", True),  # decision -> the query it produced
        ("HAS_DECISION", False),  # decision <- its question
        ("ANSWERED_BY", True),  # step -> its answer
        ("COMPILED_TO", False),  # query <- its question
    ):
        for source, target in by_type[kind]:
            known, unknown = (target, source) if forward else (source, target)
            if unknown not in out and known in out:
                out[unknown] = out[known]
    return out


def aggregate(
    drawn: Mapping[str, dict[str, Any]], edges: Sequence[Mapping[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Group a large graph: templates and schema elements stay, everything else becomes one
    node per (kind, template it leads to) with a member count and a sample of members."""
    templates = sorted(
        (n for n in drawn.values() if n["label"] == "Template"),
        key=lambda n: (-n.get("uses", 0), n["id"]),
    )
    kept = {n["id"] for n in templates[:KEEP_TEMPLATES]}
    schema = [n for n in drawn.values() if n["label"] == "SchemaElement"]
    if len(schema) > MAX_SCHEMA:
        kept |= {n["id"] for n in schema if n.get("used") or n.get("used_inside")}
    else:
        kept |= {n["id"] for n in schema}
    anchors = _anchors(drawn, edges)
    place: dict[str, str] = {}
    groups: dict[str, dict[str, Any]] = {}
    for key, node in drawn.items():
        if key in kept:
            place[key] = key
            continue
        if node["label"] in ("Template", "SchemaElement"):
            anchor = "other"
        else:
            anchor = anchors.get(key, NO_TEMPLATE)
            anchor = anchor if anchor in kept else NO_TEMPLATE
        group_id = f"group:{node['label']}:{anchor}"
        group = groups.setdefault(
            group_id,
            {"id": group_id, "label": node["label"], "at": node.get("at") or "",
             "group": {"count": 0, "sample": [], "template": anchor}},
        )  # fmt: skip
        group["group"]["count"] += 1
        group["at"] = min(group["at"], node.get("at") or "") if group["at"] else node.get("at")
        if len(group["group"]["sample"]) < SAMPLE:
            group["group"]["sample"].append({"id": key, "name": node["name"]})
        place[key] = group_id
    for group in groups.values():
        word = group["label"].lower() + ("s" if group["group"]["count"] != 1 else "")
        group["name"] = f"{group['group']['count']:,} {word}"
    shown = {key: dict(node) for key, node in drawn.items() if key in kept}
    for node in shown.values():
        if node.get("owner") not in shown:
            node.pop("owner", None)
    shown.update(groups)
    bundled: Counter[tuple[str, str, str]] = Counter()
    for e in edges:
        source, target = place[e["s"]], place[e["t"]]
        if source != target:
            bundled[(source, target, e["type"])] += 1
    return shown, [{"s": s, "t": t, "type": kind, "n": n} for (s, t, kind), n in bundled.items()]


# ---------------------------------------------------------------------------- ask timeline


# judgments that were a call to a provider backend (the scripted test backend included)
PROVIDER_CALLS = ("model", "fake")


def _calls(judgments: Sequence[Mapping[str, Any]], start: str, end: str) -> dict[str, Any]:
    """Model calls recorded between two ledger times. One decision call may answer several
    questions; its Decision nodes share the call's latency, so they count as one call."""
    decide: set[tuple[Any, Any]] = set()
    writers = 0
    seconds = 0.0
    for j in judgments:
        if j["method"] not in PROVIDER_CALLS or not start <= (j["at"] or "") <= end:
            continue
        if j["kind"] == "generate":
            writers += 1
            seconds += j["latency_s"] or 0.0
        elif (j["model"], j["latency_s"]) not in decide:
            decide.add((j["model"], j["latency_s"]))
            seconds += j["latency_s"] or 0.0
    return {"decide_calls": len(decide), "writer_calls": writers, "model_s": seconds}


def _path(answer: Mapping[str, Any]) -> tuple[str, str]:
    """(path shown, cost group) of one answer."""
    if answer["status"] == "refused":
        return "refused", REFUSED
    if answer["status"] == "ambiguous":
        return "ambiguous", WRITTEN
    if answer["recompiled_status"] == "ambiguous":
        return "resolved", MEMORY
    if answer["recompiled_from"]:
        return "recomputed", MEMORY
    if answer["path"] == "registry" or answer["reused"]:
        return "registry", MEMORY
    return "writers", WRITTEN


def timeline(history: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, Any]:
    """Every ask in order with the path it took and what it cost, with running totals.

    A compound question is one event holding its steps. Cost is the stored `cost_usd`; calls
    and model time are counted from the Decision nodes written while the ask ran."""
    judgments = history["judgments"]
    steps: dict[str, list[dict[str, Any]]] = defaultdict(list)
    events: list[dict[str, Any]] = []
    for a in history["answers"]:
        path, group = _path(a)
        event = {
            "id": ref("Answer", a["id"]), "kind": "ask", "question": a["question"],
            "at": a["at"], "path": path, "group": group, "status": a["status"],
            "trust": a["trust"] or "", "rows": a["row_count"] or 0,
            "refusal_reason": a["refusal_reason"] or "", "cost_usd": a["cost_usd"] or 0.0,
            "template": ref("Template", a["template"]) if a["template"] else "",
            **_calls(judgments, a["asked_at"] or a["at"], a["at"]),
        }  # fmt: skip
        if a["plan"]:
            steps[a["plan"]].append({**event, "step": a["step"]})
        else:
            events.append(event)
    for p in history["plans"]:
        inside = sorted(steps.get(p["id"], []), key=lambda s: (s["step"], s["at"]))
        end = max([p["at"], *(s["at"] for s in inside)])
        all_reused = bool(inside) and p["reused_steps"] == p["steps"]
        writers = p["generate_calls"] or 0
        levels = [s["trust"] for s in inside if s["trust"]]
        events.append({
            "id": ref("Plan", p["id"]), "kind": "compound", "question": p["question"],
            "at": p["at"], "path": "compound", "status": p["status"] or "",
            "group": MEMORY if all_reused and not writers else WRITTEN,
            "trust": min(levels, key=("low", "medium", "high").index) if levels else "",
            "rows": sum(s["rows"] for s in inside), "refusal_reason": "",
            "cost_usd": p["cost_usd"] or 0.0, "template": "",
            "decide_calls": p["decide_calls"] or 0, "writer_calls": writers,
            "model_s": _calls(judgments, p["at"], end)["model_s"],
            "steps": inside, "reused_steps": p["reused_steps"], "step_count": p["steps"],
        })  # fmt: skip
    events.sort(key=lambda e: (e["at"], e["id"]))
    seen: set[str] = set()
    totals = {g: _empty() for g in (WRITTEN, MEMORY, REFUSED)}
    first, again = _empty(), _empty()
    running = 0.0
    for event in events:
        text = " ".join(event["question"].lower().split())
        event["repeat"] = text in seen
        seen.add(text)
        running += event["cost_usd"]
        event["running_cost_usd"] = running
        _add(totals[event["group"]], event)
        if event["path"] not in ("resolved", "recomputed"):
            _add(again if event["repeat"] else first, event)
    return {"events": events, "by_group": totals, "first": first, "again": again,
            "all": _sum(totals.values())}  # fmt: skip


def _empty() -> dict[str, Any]:
    return {"asks": 0, "decide_calls": 0, "writer_calls": 0, "cost_usd": 0.0, "model_s": 0.0}


def _add(total: dict[str, Any], event: Mapping[str, Any]) -> None:
    total["asks"] += 1
    for key in ("decide_calls", "writer_calls", "cost_usd", "model_s"):
        total[key] += event[key]


def _sum(parts: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    out = _empty()
    for part in parts:
        for key in out:
            out[key] += part[key]
    return out


# ---------------------------------------------------------------------------- why and impact


def _models(by: str) -> str:
    return " and ".join(by.removeprefix("agreement:").split("+"))


def evidence_sentence(kind: str, by: str, note: str = "") -> str:
    """One piece of evidence about a stored query, in plain language."""
    if kind == "agreement":
        return (f"Approved because two independently written queries returned the same result "
                f"({_models(by)}).")  # fmt: skip
    if kind == "caller":
        return "The calling agent chose this reading when the question was ambiguous."
    if kind == "approval":
        return f"Approved by {by or 'a named approver'}."
    if kind == "checked":
        return "A later reuse passed the result check."
    if kind == "check_failed":
        return "A later reuse failed the result check."
    if kind == "contradiction" and by == "schema-drift":
        return f"Demoted after a schema change: {note or 'an element it uses is gone'}."
    if kind == "contradiction":
        return f"Contradicted: the same query and values returned a different result. {note}"
    if kind == "correction":
        return f"A decision it rests on was corrected{f' by {by}' if by else ''}. {note}".strip()
    return f"{kind}{f' by {by}' if by else ''}. {note}".strip()


def why(found: Mapping[str, Any], answer_id: str) -> dict[str, Any]:
    """`explore.why` as the why panel: the record, sentences, and the node ids to highlight."""
    record, context = found["record"], found["context"]
    says: list[str] = []
    status = record["status"]
    decisions = record["decisions"]
    judged = sum(1 for d in decisions if d["method"] == "model" and d["kind"] != "generate")
    written = [d for d in decisions if d["kind"] == "generate"]
    if status == "refused":
        says.append("Refused: no query was run, so no guessed answer was returned.")
    elif status == "ambiguous":
        says.append(
            "The two writers read this question differently, so both readings were returned "
            "and the caller was asked to choose. Nothing was approved."
        )
    elif record["path"] == "registry":
        says.append(
            "Served from a stored query"
            + (f" written by {_writer(record['template_written_by'])}"
               if record["template_written_by"] else "")
            + (f" for the question “{record['template_question']}”"
               if record["template_question"] else "")
            + ". No writer was called."
        )  # fmt: skip
    else:
        models = " and ".join(_writer(d["model"]) for d in written)
        says.append(
            "Answered by a newly written query"
            + (f" ({models} each wrote one)" if len(written) > 1 else "")
            + (". It is now stored as a template." if record["template"] else ".")
        )
    says += [evidence_sentence(e["kind"], e["by"] or "", e["note"] or "")
             for e in record["evidence"]]  # fmt: skip
    if record["template"]:
        says.append(f"The stored query has answered {record['template_answers']} question(s).")
    if judged:
        says.append(f"{judged} model judgment(s) chose the stored query or filled its values.")
    for d in decisions:
        if d["method"] == "human":
            says.append(f"A person set {d['slot']} to “{d['choice']}”; that outranks the model.")
        elif d["method"] == "caller":
            says.append(f"The caller chose reading {d['choice']}.")
        if d.get("corrected_to") is not None:
            says.append(
                f"The decision {d['slot']} was later corrected to “{d['corrected_to']}” by "
                f"{d['corrected_by'] or 'a person'}; this answer predates that."
            )
    if record["replaced_by"]:
        says.append("This answer was later recomputed; a newer answer replaces it.")
    if record["replaces"]:
        says.append("It replaces an earlier answer, which is kept.")
    for plan in record["plans"]:
        says.append(f"Step {plan['step']} of the compound question “{plan['question']}”.")
    gone = [e["name"] for e in record["schema_elements"] if not e["present"]]
    if gone:
        says.append(f"The graph no longer has {', '.join(gone)}: this query is not served now.")
    ids = [ref("Answer", answer_id), ref("Question", context["question"])]
    ids += [ref("Query", context["query"])] if context["query"] else []
    ids += [ref("Template", context["template"])] if context["template"] else []
    for label, key in (("Decision", "decisions"), ("Evidence", "evidence"), ("Step", "steps"),
                       ("SchemaElement", "elements"), ("SchemaElement", "owners"),
                       ("Plan", "plans")):  # fmt: skip
        ids += [ref(label, value) for value in context[key]]
    params = record["params"]
    return {
        "record": {**record, "params": json.loads(params) if params else {}},
        "sentences": says,
        "ids": {key: value for key, value in context.items()},
        "highlight": list(dict.fromkeys(ids)),
    }


def impact(found: Mapping[str, Any]) -> dict[str, Any]:
    """`explore.element` as the impact panel."""
    element, reach = found["element"], found["impact"]
    templates = [t for t in dict.fromkeys(reach["templates"]) if t]
    answers = [a for a in dict.fromkeys(reach["answers"]) if a]
    plans = [p for p in dict.fromkeys(reach["plans"]) if p]
    ids = [ref("SchemaElement", element["key"])]
    ids += [ref("SchemaElement", key) for key in element["used"]]
    ids += [ref("Template", t) for t in templates]
    ids += [ref("Answer", a) for a in answers]
    ids += [ref("Plan", p) for p in plans]
    return {
        "element": element,
        "templates": templates,
        "answers": answers,
        "plans": plans,
        "via": sorted(reach["via"]),
        "detail": reach["detail"],
        "highlight": list(dict.fromkeys(ids)),
    }


def plan(found: Mapping[str, Any], plan_id: str) -> dict[str, Any]:
    """`explore.plan` as the plan panel: one record for the plan and one per step."""
    rows, context = found["rows"], found["context"]
    stored = context["plan"]
    steps = [
        {key: row[key] for key in ("ord", "sub_question", "origin", "status", "detail", "needs",
                                   "answer", "row_count", "trust", "path", "reused", "template",
                                   "template_older_than_plan", "dependents", "decisions",
                                   "routed")}
        for row in rows
    ]  # fmt: skip
    ids = [ref("Plan", plan_id), ref("Question", context["question"])]
    ids += [ref("Step", s) for s in context["steps"]]
    ids += [ref("Answer", a) for a in context["answers"]]
    ids += [ref("Template", t) for t in context["templates"]]
    return {
        "id": plan_id,
        "question": rows[0]["question"],
        "kind": rows[0]["kind"],
        "method": rows[0]["method"],
        "at": rows[0]["at"],
        "status": stored.get("status") or "",
        "cost_usd": stored.get("cost_usd") or 0.0,
        "decide_calls": stored.get("decide_calls") or 0,
        "generate_calls": stored.get("generate_calls") or 0,
        "decisions": context["decisions"],
        "steps": steps,
        "reused_steps": sum(1 for s in steps if s["reused"]),
        "highlight": list(dict.fromkeys(ids)),
    }


def properties(p: Mapping[str, Any], limit: int = 1500) -> dict[str, Any]:
    """A node's properties for display: long text cut, with its full length kept."""
    out: dict[str, Any] = {}
    for key in sorted(p):
        value = p[key]
        if isinstance(value, str) and len(value) > limit:
            value = value[:limit] + f"… ({len(p[key]):,} characters in all)"
        out[key] = value
    return out
