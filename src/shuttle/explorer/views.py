"""Shapes for the explorer: pure functions from what `shuttle.graph.explore` reads to the
JSON the page draws. No I/O, no Cypher.

Ids on the wire are "<Label>:<id>". All text taken from the store is passed through as data;
the page never treats it as markup.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

WRITTEN, MEMORY, REFUSED, TAUGHT = "written", "memory", "refused", "taught"
# how a teach-mode miss ends its refusal detail (`shuttle.pipeline.NOT_IN_MEMORY` starts so)
HANDED_BACK = "not in memory: the caller writes the query"


def ref(label: str, node_id: str) -> str:
    return f"{label}:{node_id}"


def split_ref(text: str) -> tuple[str, str]:
    label, _, node_id = text.partition(":")
    return label, node_id


def _writer(by: Any) -> str:
    return str(by or "").removeprefix("writer:")


# ---------------------------------------------------------------------------- ask timeline


# judgments that were a call to a provider backend (the scripted test backend included)
PROVIDER_CALLS = ("model", "fake")


def _calls(judgments: Sequence[Mapping[str, Any]], start: str, end: str) -> dict[str, Any]:
    """Model calls recorded between two ledger times. One decision call may answer several
    questions; its Decision nodes share the call's latency, so they count as one call."""
    decide: set[tuple[Any, Any]] = set()
    writers = 0
    seconds = 0.0
    one_off = 0.0
    for j in judgments:
        if j["method"] not in PROVIDER_CALLS or not start <= (j["at"] or "") <= end:
            continue
        if j["kind"] == "generate":
            writers += 1
            seconds += j["latency_s"] or 0.0
            # what a cold prompt cache added to this call (set by the server from the stored
            # token counts): paid once, not by the asks that follow
            one_off += j.get("one_off_usd") or 0.0
        elif (j["model"], j["latency_s"]) not in decide:
            decide.add((j["model"], j["latency_s"]))
            seconds += j["latency_s"] or 0.0
    return {"decide_calls": len(decide), "writer_calls": writers, "model_s": seconds,
            "one_off_usd": one_off}  # fmt: skip


def _path(answer: Mapping[str, Any]) -> tuple[str, str]:
    """(path shown, cost group) of one answer."""
    if answer["status"] == "refused":
        if HANDED_BACK in (answer.get("detail") or ""):
            return "handed_back", TAUGHT  # teach mode: the calling agent writes the query
        return "refused", REFUSED
    if answer["status"] == "answered" and answer["path"] == "agent":
        return "agent", TAUGHT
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
            "asked_by": (a.get("asked_by") or [""])[0],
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
            "cost_usd": p["cost_usd"] or 0.0, "template": "", "asked_by": "",
            "one_off_usd": sum(s["one_off_usd"] for s in inside),
            "decide_calls": p["decide_calls"] or 0, "writer_calls": writers,
            "model_s": _calls(judgments, p["at"], end)["model_s"],
            "steps": inside, "reused_steps": p["reused_steps"], "step_count": p["steps"],
        })  # fmt: skip
    events.sort(key=lambda e: (e["at"], e["id"]))
    seen: set[str] = set()
    totals = {g: _empty() for g in (WRITTEN, MEMORY, REFUSED, TAUGHT)}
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
        return (f"Kept because two independently written queries returned the same result "
                f"({_models(by)}).")  # fmt: skip
    if kind == "caller":
        who = by.removeprefix("caller").removeprefix(":")
        return (
            f"{who if who and who != 'anonymous' else 'The calling agent'} chose this reading "
            "when the question could be read two ways."
        )
    if kind == "taught":
        who = by.removeprefix("agent:") or "the calling agent"
        return f"Written by {who}, the agent that asked. On its own that confirms nothing."
    if kind == "verified":
        return "One independent check of its result passed, so it is served. " + (
            f"({note.split(' that ')[0]} that the result answers the question.)"
            if note.startswith("p=") else ""
        )  # fmt: skip
    if kind == "approval":
        return f"Confirmed by {by or 'a named person'}."
    if kind == "checked":
        return "A later reuse passed the result check."
    if kind == "check_failed":
        return "A result check on a question it was written or taught for failed."
    if kind == "reuse_failed":
        return (
            "A reuse for another wording failed the result check: that match or its values "
            f"were wrong, not this query. {note}"
        ).strip()
    if kind == "contradiction" and by == "schema-drift":
        return f"Demoted after a schema change: {note or 'an element it uses is gone'}."
    if kind == "contradiction":
        return f"Contradicted: the same query and values returned a different result. {note}"
    if kind == "correction" and note.startswith("replaced by stored query"):
        why = note.partition(": ")[2]
        return (
            f"Corrected by {by or 'a person'}: another stored query replaces it, so it is "
            f"no longer served.{f' {why}' if why else ''}"
        )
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
    asked_by = (context.get("asked_by") or [""])[0]
    taught_by = (record["template_written_by"] or "").startswith("agent:")
    if status == "refused" and HANDED_BACK in (context.get("detail") or ""):
        says.append(
            "Not in memory yet. No model was paid to write a query: the question went back to "
            "the agent that asked, with the part of the schema it needs, so it could write "
            "the query itself."
        )
    elif status == "refused":
        says.append("Refused: no query was run, so no guessed answer was returned.")
    elif record["path"] == "agent":
        says.append(
            f"Answered by a query that {asked_by or 'the calling agent'} wrote itself. shuttle "
            "ran it read-only and recorded it. Nothing had confirmed it yet, so trust was low."
        )
    elif status == "ambiguous":
        says.append(
            "The two writers read this question differently, so both readings were returned "
            "and the caller was asked to choose. Nothing was kept yet."
        )
    elif record["path"] == "registry":
        says.append(
            "Served from a stored query"
            + (f" taught by {record['template_written_by'].removeprefix('agent:')}"
               if taught_by else f" written by {_writer(record['template_written_by'])}"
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
        n = record["template_answers"]
        says.append(f"The stored query has answered {n} question{'' if n == 1 else 's'}.")
    if judged:
        says.append(
            f"{judged} judgment{'' if judged == 1 else 's'} by a small decision model "
            f"{'was' if judged == 1 else 'were'} recorded on the way."
        )
    for d in decisions:
        if d["method"] == "human":
            says.append(f"A person set {d['slot']} to “{d['choice']}”; that outranks the model.")
        elif d["method"] == "caller":
            says.append(f"{asked_by or 'The caller'} chose reading {d['choice']}.")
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
        says.append(f"Step {plan['step']} of the multi-step question “{plan['question']}”.")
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
        "asked_by": asked_by,
        "handed_back": status == "refused" and HANDED_BACK in (context.get("detail") or ""),
        "sentences": says,
        "readings": list(found.get("readings", [])),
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


def disagreement(events: Sequence[Mapping[str, Any]]) -> tuple[int | None, int | None]:
    """The first question the two writers read differently and that was later settled: its
    position and the position of the answer that settled it. (None, None) when there is none."""
    for i, event in enumerate(events):
        if event["path"] != "ambiguous":
            continue
        for j in range(i + 1, len(events)):
            if events[j]["path"] == "resolved" and events[j]["question"] == event["question"]:
                return i, j
    return None, None


def story(
    events: Sequence[Mapping[str, Any]],
    kept: Sequence[str],
    fields: Sequence[Mapping[str, Any]],
    change: Mapping[str, Any] | None,
    settled_as: Sequence[str] = (),
    taught_as: Sequence[str] = (),
) -> dict[str, Any]:
    """Which parts of this store tell the story, chosen by structure and never by text: the
    first question two writers answered (`first`, a position in `events`), the stored query it
    was kept as, the first later question served from that stored query (`again`), and a field
    that stored query reads (the one a recorded schema change removed, when there is one).
    Also the first settled disagreement (`disagreed`, `settled`) and, given the stored query
    the settled reading was kept as, the first later question it served (`same`)."""
    disagreed, settled = disagreement(events)
    same = None
    if settled is not None and settled_as:
        same = next(
            (i for i, e in enumerate(events)
             if i > settled and e["path"] == "registry"
             and e["template"] == ref("Template", settled_as[0])),
            None,
        )  # fmt: skip
    first = next(
        (i for i, e in enumerate(events) if e["path"] == "writers" and e["status"] == "answered"),
        None,
    )
    stored = kept[0] if kept and first is not None else ""
    again = None
    if stored:
        again = next(
            (i for i, e in enumerate(events)
             if i > first and e["path"] == "registry" and e["template"] == ref("Template", stored)),
            None,
        )  # fmt: skip
    read = [f for f in fields if stored in f["templates"]] or list(fields)
    gone = {r["from"] for r in (change or {}).get("renamed", [])}
    gone |= set((change or {}).get("removed", []))
    chosen = (
        [f for f in read if f["name"] in gone]
        or [f for f in read if f["kind"] == "property"]
        or read
    )
    field = chosen[0]["name"] if chosen else ""
    return {
        "taught": taught(events, taught_as),
        "first": first,
        "again": again,
        "disagreed": disagreed,
        "settled": settled,
        "same": same,
        "stored": stored,
        "field": field,
        "change": change if change and field in gone else None,
    }


def first_taught(events: Sequence[Mapping[str, Any]]) -> int | None:
    """The first answer that came from a query the calling agent wrote itself."""
    return next((i for i, e in enumerate(events) if e["path"] == "agent"), None)


def taught(events: Sequence[Mapping[str, Any]], kept: Sequence[str]) -> dict[str, Any] | None:
    """The teach beat, when the store holds one: the answer an agent's own query gave (`ran`),
    the miss before it (`miss`, the same question handed back), the stored query it was kept
    as and the first later question served from that (`again`). None when no agent-written
    query was kept and reused."""
    ran = first_taught(events)
    if ran is None or not kept:
        return None
    stored = ref("Template", kept[0])
    again = next(
        (i for i, e in enumerate(events)
         if i > ran and e["path"] == "registry" and e["template"] == stored),
        None,
    )  # fmt: skip
    if again is None:
        return None
    miss = next(
        (i for i in range(ran - 1, -1, -1)
         if events[i]["path"] == "handed_back"
         and events[i]["question"] == events[ran]["question"]),
        None,
    )  # fmt: skip
    return {"miss": miss, "ran": ran, "again": again, "stored": kept[0]}


def definitions_for(
    definitions: Sequence[Mapping[str, Any]], keys: Sequence[str]
) -> list[dict[str, Any]]:
    """The standing definitions about any of these schema elements: a field's own meaning
    first, then terms and chosen readings that read it. Pure."""
    wanted = set(keys)
    found = [d for d in definitions if wanted & set(d["elements"])]
    order = {"property": 0, "label": 0, "relationship": 0, "term": 1, "reading": 2}
    found.sort(key=lambda d: (order.get(d["kind"], 3), d["name"], d["value"] or ""))
    return [
        {"id": d["id"], "kind": d["kind"], "name": d["name"], "value": d["value"] or "",
         "text": d["text"], "source": d["source"] or "", "set_by": (d["set_by"] or [""])[0],
         "confidence": d["confidence"], "stale": bool(d["stale"]), "at": d["at"],
         "elements": list(d["elements"])}
        for d in found
    ]  # fmt: skip


def change(key: str, label: str, record: Mapping[str, Any]) -> dict[str, Any] | None:
    """A store's drift record as the story's "then the schema changed" beat; None when that
    store recorded no removed element."""
    if not record["retired"]:
        return None
    renamed = [
        {"from": e["name"], "to": new["name"], "overlap": new["overlap"]}
        for e in record["retired"]
        for new in e["renamed_to"]
    ]
    moved = {r["from"] for r in renamed}
    return {
        "store": key,
        "label": label,
        "renamed": renamed,
        "removed": [e["name"] for e in record["retired"] if e["name"] not in moved],
        "added": [e["name"] for e in record["added"]],
        "stopped": [
            {"template": e["template"], "question": e["question"], "answers": e["answers"],
             "note": e["note"] or ""}
            for e in record["demoted"]
        ],
    }  # fmt: skip


def memory_map(counts: Mapping[str, int], shape: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The memory store's own shape: nodes per label and relationships per (label, type,
    label)."""
    return {
        "kinds": [{"label": label, "count": n} for label, n in counts.items()],
        "links": [dict(row) for row in shape],
        "nodes": sum(counts.values()),
        "relationships": sum(row["n"] for row in shape),
    }


# ---------------------------------------------------------------------------- the weave


def weave(
    threads: Sequence[Mapping[str, Any]],
    queries: Sequence[Mapping[str, Any]],
    fields: Sequence[Mapping[str, Any]],
    trust: Mapping[str, str],
    notes: Mapping[str, Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    """The memory as three columns and the threads between them: asks (grouped by the agent
    that asked), stored queries and the fields they read. Pure: `threads`, `queries` and
    `fields` are the rows of `shuttle.graph.weave`; `trust` is each stored query's level now;
    `notes` the blind-spot notes of each answer (by answer id).

    An ask is one answer an agent received. A miss that was handed back and then answered by
    the agent's own query is one ask, not two; a recomputed answer is not an ask (it marks the
    ask it replaces)."""
    recomputed = {row["recomputed_from"] for row in threads if row["recomputed_from"]}
    later: dict[str, int] = defaultdict(int)
    for row in threads:
        if row["status"] != "refused":
            later[row["question_id"]] += 1
    corrected = {q["id"] for q in queries if q["corrected_by"]}
    plans = {plan for row in threads for plan in row["plans"] or ()}
    asks: list[dict[str, Any]] = []
    for row in threads:
        if row["recomputed_from"]:
            continue
        handed = row["status"] == "refused" and HANDED_BACK in (row["detail"] or "")
        if handed and later[row["question_id"]]:
            continue  # the agent then wrote the query: that answer is the ask
        own = notes.get(row["answer"], ())
        how = (
            "refused" if row["status"] == "refused" and not handed
            else "unanswered" if row["status"] != "answered" or not row["query"]
            else "taught" if row["kept_here"]
            else "memory"
        )  # fmt: skip
        asks.append(
            {
                "answer": row["answer"], "question": row["question"], "at": row["at"],
                "agent": (row["agents"] or [""])[0], "query": row["query"] or "", "how": how,
                "step": bool(row["plans"]),
                "notes": [n["note"] for n in own],
                "unasked": any(not n["named"] for n in own),
                "corrected": bool(row["query"]) and row["query"] in corrected,
                "recomputed": row["answer"] in recomputed,
            }
        )  # fmt: skip
    rested: dict[str, int] = defaultdict(int)
    unasked: dict[str, int] = defaultdict(int)
    askers: dict[str, set[str]] = defaultdict(set)
    for ask in asks:
        if ask["query"]:
            rested[ask["query"]] += 1
            unasked[ask["query"]] += int(ask["unasked"])
            askers[ask["query"]].add(ask["agent"])
    out_queries = [
        {
            "id": q["id"], "question": q["question"], "at": q["at"],
            "written_by": (q["written_by"] or "").removeprefix("agent:").removeprefix("writer:"),
            "taught": (q["written_by"] or "").startswith("agent:"),
            "reads": list(q["reads"]), "filters": [f["name"] for f in q["filters"]],
            "trust": trust.get(q["id"], ""), "served": q["served"], "asks": rested[q["id"]],
            "agents": sorted(a for a in askers[q["id"]] if a), "unasked": unasked[q["id"]],
            "corrects": list(q["corrects"]), "corrected_by": list(q["corrected_by"]),
        }
        for q in queries
    ]  # fmt: skip
    names: dict[str, int] = defaultdict(int)
    for ask in asks:
        names[ask["agent"]] += 1
    return {
        "agents": [
            {"name": name, "asks": n}
            for name, n in sorted(names.items(), key=lambda kv: (not kv[0], kv[0]))
        ],
        "asks": asks,
        "queries": out_queries,
        "fields": [dict(f) for f in fields],
        "counts": {
            "asks": len(asks), "queries": len(out_queries), "fields": len(fields),
            # what was put to the memory: an ask of its own, or a multi-step question once
            "questions": sum(1 for a in asks if not a["step"]) + len(plans),
            "agents": sum(1 for name in names if name),
            "from_memory": sum(1 for a in asks if a["how"] == "memory"),
            "blind": sum(1 for q in out_queries if q["unasked"]),
            "unasked": sum(1 for a in asks if a["unasked"]),
            "corrected": len(corrected),
        },
    }  # fmt: skip


def reading_notes(
    blind_spots: Sequence[Mapping[str, Any]], since_corrected: Sequence[Mapping[str, Any]]
) -> list[str]:
    """What is said with an answer beyond how it was produced: what its stored query leaves
    out, and that the stored query has since been corrected. Pure."""
    says = []
    for note in blind_spots:
        asked = "" if note.get("kind") == "field" else " The question did not name those values."
        says.append(f"The stored query {note['note']}.{asked}")
    for link in since_corrected:
        again = " It has been recomputed with the corrected query." if link["recomputed_as"] else ""
        says.append(
            f"Answered from a since-corrected query: {link['by']} corrected it with the "
            f'stored query first written for "{link["question"]}".{again}'
        )
    return says


def frontier(
    unread: Sequence[Mapping[str, Any]], read: int, refused: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """What the memory does not hold yet: parts of the data model no stored query reads
    (grouped by the kind of record or link they belong to) and questions that were asked and
    refused, most repeated first. Pure."""
    groups: dict[str, list[str]] = defaultdict(list)
    whole: list[str] = []
    for e in unread:
        if e["kind"] == "property":
            groups[e["owner"] or ""].append(e["name"])
        else:
            whole.append(e["name"])
    return {
        "read": read,
        "unread": len(unread),
        "untouched": sorted(whole),
        "groups": [{"owner": owner, "fields": sorted(names), "untouched": owner in whole}
                   for owner, names in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))],
        "refused": [dict(r) for r in refused],
        "refusals": sum(r["times"] for r in refused),
    }  # fmt: skip


def finding_row(f: Any) -> dict[str, Any]:
    """One stored finding (a `shuttle.findings.Finding`) as a row of the Findings list: the
    claim, who wrote it and when, and what it rests on. No freshness: that is a separate
    request, because it runs queries. Pure."""
    steps = f.flow.steps if f.flow else ()
    return {
        "finding_id": f.id,
        "title": f.title,
        "text": f.text,
        "kind": f.kind,
        "question": f.question,
        "by": f.by,
        "at": f.at,
        "status": f.status,
        "rests_on": [
            {"answer_id": s.answer_id, "question": s.question, "row_count": s.row_count,
             "template_id": s.template_id}
            for s in f.rests_on
        ],
        "fields": list(f.fields),
        "superseded_by": list(f.superseded_by),
        "steps": len(steps),
        "dead_ends": sum(1 for s in steps if s.role == "dead_end"),
        "reruns": len(f.flow.reworked) if f.flow else 0,
        "changed": bool(f.changed),
    }  # fmt: skip


def finding_lights(paths: Sequence[Mapping[str, Any]]) -> list[str]:
    """The nodes on a finding's paths (from `shuttle.findings.why`) as "<Label>:<id>", the
    finding itself left out: the answers it rests on, the queries they ran and the stored
    queries and fields behind them. The graph view lights these. Pure."""
    ids = []
    for path in paths:
        for node in path["nodes"]:
            if node["label"] != "Finding" and node["id"]:
                ids.append(ref(node["label"], str(node["id"])))
    return list(dict.fromkeys(ids))
