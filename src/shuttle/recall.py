"""Recall and repair of one stored query, as walks over the memory graph. No model is called.

    report      every answer that rested on a stored query, who received it and when, its
                blind-spot notes, what corrected it and the nearest second opinion
    opinions    other stored queries that read the same field differently, nearest first
    correct     one stored query replaces another: the old one gets "correction" evidence (so
                the existing trust rule stops serving it) and one `CORRECTS` relationship, which
                marks every answer served from it
    recompute   re-run the correcting query for those answers with the values each was asked
                with, when the stored values allow, and link each new answer to the old one

Orchestration only: the Cypher is in `shuttle.graph.weave` and `shuttle.graph.blindspots`.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import relate

from shuttle import blindspot
from shuttle.contracts import EVIDENCE_CORRECTION, Answer, TemplateRecord
from shuttle.errors import ShuttleError
from shuttle.graph import blindspots, weave
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import TemplateStore
from shuttle.graph.store import Connection
from shuttle.pipeline import AskSettings, Graph, serve_template
from shuttle.registry.match import RegistrySettings, template_trust
from shuttle.registry.register import register_template
from shuttle.trust import at_least

CORRECTED_NOTE = "replaced by stored query"


def find_template(conn: Connection, ref: str) -> TemplateRecord:
    """A stored query by its id or a unique start of it."""
    store = TemplateStore(conn, read_only=True)
    found = [t for t in store.list() if t.id == ref] or [
        t for t in store.list() if ref and t.id.startswith(ref)
    ]
    if len(found) != 1:
        raise ShuttleError(
            f"no stored query with id {ref!r}"
            if not found
            else f"{ref!r} is the start of {len(found)} stored query ids; give more of it"
        )
    return found[0]


def _params(text: str | None) -> dict[str, Any]:
    return json.loads(text) if text else {}


def opinions(conn: Connection, template_id: str) -> list[dict[str, Any]]:
    """Second opinions on a stored query that compares a field with fixed values: other stored
    queries that read that field differently (no fixed values at all, or other values), then
    ones that look for the same word on another field (see `_other_field`). Only ones about
    the same data count: they read at least half of what this one reads. Nearest first (most
    in common); each carries a path to it through the memory graph and `says`, what it does
    differently. Empty when this stored query compares no field with fixed values."""
    record = find_template(conn, template_id)
    filters = blindspots._run(conn, blindspots.FILTERS, id=record.id)
    described = blindspots.notes(filters, {p.name: p.example for p in record.parameters})
    asked_for = _unasked_fields(conn, record, filters)
    mine = {n["field"]: n for n in described if n["field"] in asked_for}
    out = []
    for row in weave.second_opinions(conn, template_id):
        note = mine.get(row["field"])
        if note is None or row["corrected"] or row["shared"] * 2 < row["mine"]:
            continue
        if not row["filtered"]:
            reads, covers = "every value", list(note["left_out"])
        else:
            owner, _, prop = row["field"].rpartition(".")
            other = blindspot.ValueFilter(
                owner, prop, tuple(row["constants"] or ()), tuple(row["params"] or ()),
                bool(row["negated"]),
            )  # fmt: skip
            used = blindspot.values_used(other, blindspots.example_params(row["parameters"]))
            if used is None or bool(row["negated"]) or set(used) == set(note["reads"]):
                continue
            reads = ", ".join(used)
            covers = sorted(set(used) & set(note["left_out"]))
            if not covers:  # it reads none of what this one leaves out: no second opinion
                continue
        out.append(
            {
                "kind": "values", "says": f"reads {reads} of {row['field']}",
                "field": row["field"], "key": row["key"], "id": row["id"],
                "question": row["question"], "written_by": row["written_by"] or "",
                "reads": reads, "covers": covers, "hops": row["hops"], "path": row["path"],
                "types": row["types"], "served": row["served"], "shared": row["shared"],
                "of": row["mine"],
            }
        )  # fmt: skip
    # most of what was left out first, then the query closest to this one (fields in common)
    out.sort(key=lambda o: (-len(o["covers"]), o["reads"] != "every value", -o["shared"],
                            o["hops"], o["id"]))  # fmt: skip
    return out + _other_field(conn, record)


def _unasked_fields(
    conn: Connection, record: TemplateRecord, filters: Sequence[Mapping[str, Any]]
) -> set[str]:
    """The fields this stored query compares with values that some question it answered (or
    its own) did not name: the ones a second opinion about values is worth having on."""
    examples = {p.name: p.example for p in record.parameters}
    found = {n["field"] for n in blindspots.notes(filters, examples, record.canonical_question)}
    for row in weave.recall(conn, record.id):
        params = _params(row["params"])
        if row["how"] != "served":
            params = {**examples, **params}
        found |= {n["field"] for n in blindspots.notes(filters, params, row["question"])}
    return found


def _other_field(conn: Connection, record: TemplateRecord) -> list[dict[str, Any]]:
    """Second opinions of the other kind: this stored query compares field A with a value
    that is also a value of field B, which it does not read, and another stored query about
    the same data compares B with fixed values. The word may belong on B. `carries` says
    whether that stored query could be run with the values this one's answers were asked
    with."""
    examples = {p.name: p.example for p in record.parameters}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in weave.other_fields(conn, record.id):
        if row["corrected"] or row["shared"] * 2 < row["mine"] or row["my_negated"]:
            continue
        owner, _, prop = row["field"].rpartition(".")
        mine = blindspot.ValueFilter(
            owner, prop, tuple(row["my_constants"] or ()), tuple(row["my_params"] or ())
        )
        used = blindspot.values_used(mine, examples) or ()
        there = {str(v).casefold(): v for v in row["present"] or ()}
        same = [(v, there[str(v).casefold()]) for v in used if str(v).casefold() in there]
        # of the equally short paths, the one through a field beside the contested one (a
        # property of the same record), then through any field, first by name: always the same
        rank = tuple(
            (str(n["name"]).rpartition(".")[0] != owner, "." not in str(n["name"]), str(n["name"]))
            for n in row["path"][1:-1]
        )
        seen = out.get((row["id"], row["other_field"]))
        if not same or (seen is not None and seen["_rank"] <= rank):
            continue
        word, as_there = same[0]
        out[(row["id"], row["other_field"])] = {
            "kind": "field",
            "says": f'reads "{as_there}" as {row["other_field"]}, not {row["field"]}',
            "note": f'reads "{word}" as {row["field"]}; it is also a value of '
                    f"{row['other_field']}, where another stored query looks for it",
            "field": row["field"], "other_field": row["other_field"], "key": row["key"],
            "id": row["id"], "question": row["question"],
            "written_by": row["written_by"] or "", "reads": f'"{as_there}"', "covers": [],
            "hops": row["hops"], "path": row["path"], "types": row["types"],
            "served": row["served"], "shared": row["shared"], "of": row["mine"],
            "_rank": rank,
        }  # fmt: skip
    for other in out.values():
        del other["_rank"]
    # one whose values the stored answers already hold comes first: it can recompute them
    store = TemplateStore(conn, read_only=True)
    for other in out.values():
        there = {
            row["name"]: row["present"] or ()
            for row in blindspots._run(conn, blindspots.FILTERS, id=other["id"])
        }
        new = store.get(other["id"])
        values, _ = carry_values(record, new, examples, there)
        other["carries"] = values is not None
        # it takes its values from each question: what it was first written with, and what it
        # would be run with for the question this stored query was written for
        other["written_for"] = by_field(new, {p.name: p.example for p in new.parameters})
        other["fills"] = by_field(new, values or {})
    return sorted(out.values(), key=lambda o: (not o["carries"], -o["shared"], o["hops"], o["id"]))


def by_field(record: TemplateRecord, values: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The values a stored query is run with, each under the field it is compared with (in
    the order of the query's parameters; one that is not a comparison with a field is left
    out). Pure."""
    return [
        {"field": f"{p.owner}.{p.property}", "value": values[p.name]}
        for p in record.parameters
        if p.owner and p.name in values
    ]


def _corrected_by(
    conn: Connection, links: Sequence[Mapping[str, Any]], served: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Each correction of a stored query, with what the correcting query was first written
    with (`written_for`) and the values it was really run with for the recomputed answers
    (`filled`, each different set once), read from the recorded runs."""
    redone = {answer for row in served for answer in row["recomputed_as"]}
    out = []
    for link in links:
        new = find_template(conn, link["id"])
        filled: list[list[dict[str, Any]]] = []
        for row in weave.recall(conn, new.id):
            values = by_field(new, _params(row["params"]))
            if row["answer"] in redone and values and values not in filled:
                filled.append(values)
        out.append(
            {
                **link,
                "written_by": new.proposed_by or "",
                "written_for": by_field(new, {p.name: p.example for p in new.parameters}),
                "filled": filled,
            }
        )
    return out


def filled_text(values: Sequence[Mapping[str, Any]]) -> str:
    """`Customer.segment = "Enterprise", Subscription.billing_cycle = "monthly"`."""
    return ", ".join(f"{v['field']} = {json.dumps(v['value'], ensure_ascii=False)}" for v in values)


def field_notes(opinions: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The notes that second opinions of the other-field kind put on the stored query itself
    (one per other field). They hold for every answer that rested on it."""
    seen: dict[str, dict[str, Any]] = {}
    for other in opinions:
        if other["kind"] == "field":
            seen.setdefault(
                other["other_field"],
                {"field": other["field"], "key": other["key"], "note": other["note"],
                 "reads": [], "left_out": [], "total": 0, "named": False, "kind": "field"},
            )  # fmt: skip
    return list(seen.values())


def noted(conn: Connection) -> dict[str, list[dict[str, Any]]]:
    """Per stored query that has them, its other-field notes."""
    out = {}
    for record in TemplateStore(conn, read_only=True).list():
        if blindspots._run(conn, blindspots.FILTERS, id=record.id):
            notes = field_notes(opinions(conn, record.id))
            if notes:
                out[record.id] = notes
    return out


def answer_notes(conn: Connection, answer_id: str) -> list[dict[str, Any]]:
    """Every note of one recorded answer: values its question did not name, and words its
    stored query reads on one field while another stored query reads them on another."""
    template_id = blindspots.answer_template(conn, answer_id)
    if not template_id:
        return []
    return blindspots.answer_notes(conn, answer_id) + field_notes(opinions(conn, template_id))


def _distinct(notes: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each different note once, in the order first seen."""
    seen: dict[str, dict[str, Any]] = {}
    for note in notes:
        seen.setdefault(note["note"], note)
    return list(seen.values())


def report(conn: Connection, template_id: str) -> dict[str, Any]:
    """Everything about one stored query that recall needs, from the memory store alone."""
    record = find_template(conn, template_id)
    filters = blindspots._run(conn, blindspots.FILTERS, id=record.id)
    served = []
    for row in weave.recall(conn, record.id):
        params = _params(row["params"])
        if row["how"] != "served":  # the first run used literals: the examples are its values
            params = {**{p.name: p.example for p in record.parameters}, **params}
        notes = blindspots.notes(filters, params, row["question"])
        served.append({**row, "params": _params(row["params"]), "notes": notes,
                       "unasked": any(not n["named"] for n in notes)})  # fmt: skip
    others = opinions(conn, record.id)
    wide = field_notes(others)
    links = weave.corrections(conn, record.id)
    agents = sorted({name for row in served for name in row["agents"]})
    plans = {p["plan"]: p["question"] for row in served for p in row["plans"]}
    return {
        "id": record.id,
        "question": record.canonical_question,
        "query": record.template.text,
        "written_by": record.proposed_by,
        "trust": record.trust,
        "status": record.status,
        "notes": _distinct(
            blindspots.notes(
                filters, {p.name: p.example for p in record.parameters}, record.canonical_question
            )
            + [n for row in served for n in row["notes"]]
            + wide
        ),  # fmt: skip
        "served": served,
        "answers": len(served),
        "unasked": sum(1 for row in served if row["unasked"]),
        # the answers a note is about: all of them when the query itself reads a word on one
        # field that another stored query reads on another
        "affected": len(served) if wide else sum(1 for row in served if row["unasked"]),
        "recomputed": sum(1 for row in served if row["recomputed_as"]),
        "agents": agents,
        "plans": [{"plan": k, "question": v} for k, v in plans.items()],
        "corrected_by": _corrected_by(conn, links["corrected_by"], served),
        "corrects": links["corrects"],
        "opinions": others,
        "cypher": weave.RECALL.strip(),
        "parameters": {"id": record.id},
    }


def correct(
    ledger: Ledger,
    graph: Graph,
    old_id: str,
    *,
    by: str,
    new_id: str = "",
    cypher: str = "",
    params: Mapping[str, Any] | None = None,
    question: str = "",
    note: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Correct a stored query: with another stored query (`new_id`, for example its second
    opinion) or with a query a person wrote (`cypher`, checked read-only and run once). `by`
    names who corrects; their name is the approval of the correcting query, as for any
    approval. The old query is kept, gets "correction" evidence and is no longer served.
    Dry run: says what would happen and writes nothing."""
    if not by:
        raise ShuttleError("a correction must say who makes it (--by)")
    if bool(new_id) == bool(cypher):
        raise ShuttleError("give the correcting stored query's id or a query text, not both")
    old = find_template(ledger.conn, old_id)
    store = TemplateStore(ledger.conn, read_only=dry_run)
    if new_id:
        new = find_template(ledger.conn, new_id)
        if new.id == old.id:
            raise ShuttleError("a stored query cannot correct itself")
        if new.template.graph != old.template.graph:
            raise ShuttleError("the two stored queries are about different graphs")
    else:
        new = register_template(
            store, graph.handle, graph.schema, question or old.canonical_question, cypher,
            params or {}, proposed_by=by, approved_by=by, dry_run=dry_run,
            reading=f'Corrects the stored query for "{old.canonical_question}"',
        )  # fmt: skip
    reach = weave.recall(ledger.conn, old.id)
    out = {"old": old.id, "new": new.id, "by": by, "answers": len(reach), "dry_run": dry_run,
           "agents": sorted({n for row in reach for n in row["agents"]})}  # fmt: skip
    if dry_run:
        return out
    if new_id and not any(e.kind == "approval" and e.by == by for e in new.evidence):
        store.approve(new.id, by=by, note=f"chosen to correct {old.id}")
    store.add_evidence(
        old.id, EVIDENCE_CORRECTION, by=by,
        note=f"{CORRECTED_NOTE} {new.id}" + (f": {note}" if note else ""),
    )  # fmt: skip
    weave.link_correction(ledger.conn, new.id, old.id, by=by, note=note)
    if graph.schema.target.kind == "relate":
        blindspots.record(ledger.conn, graph.handle, graph.name, template_id=new.id)
    settings = RegistrySettings()  # is the correcting query served now? (the narration says)
    trust = template_trust(store.get(new.id), graph.schema, settings)
    out["served"] = at_least(trust.level, settings.min_trust)
    return out


def carry_values(
    old: TemplateRecord,
    new: TemplateRecord,
    params: Mapping[str, Any],
    present: Mapping[str, Sequence[str]] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """The values for `new` from the values an answer of `old` was asked with: each parameter
    of `new` takes the value of the one parameter of `old` compared with the same field (the
    same name wins when several are); failing that, the one old value that is a value of the
    new parameter's field (`present`: field name to its values), for a correction that moves
    a word to another field. A fixed parameter keeps its own value. Returns (values,
    note): the note says where `new` compares with another operator than `old` did. (None,
    why) when a value is missing: then nothing is recomputed without asking again. Pure."""
    out: dict[str, Any] = {}
    notes = []
    for spec in new.parameters:
        if spec.fixed:
            out[spec.name] = spec.example
            continue
        twins = [
            p
            for p in old.parameters
            if spec.owner and (p.owner, p.property) == (spec.owner, spec.property)
        ]
        named = [p for p in twins if p.name == spec.name]
        twin = named[0] if named else twins[0] if len(twins) == 1 else None
        if twin is None and spec.owner:
            # the same word on another field: the one old value that is a value of this field
            there = {
                str(v).casefold(): v
                for v in (present or {}).get(f"{spec.owner}.{spec.property}", ())
            }
            moved = [
                p for p in old.parameters
                if p.name in params and str(params[p.name]).casefold() in there
                and not any((n.owner, n.property) == (p.owner, p.property)
                            for n in new.parameters)
            ]  # fmt: skip
            if len(moved) == 1:
                out[spec.name] = there[str(params[moved[0].name]).casefold()]
                notes.append(
                    f'"{params[moved[0].name]}" read as {spec.owner}.{spec.property}, not '
                    f"{moved[0].owner}.{moved[0].property}"
                )
                continue
        if twin is None or twin.name not in params:
            where = f"{spec.owner}.{spec.property}" if spec.owner else "not a comparison"
            return None, f"no stored value for ${spec.name} ({where})"
        out[spec.name] = params[twin.name]
        if twin.operator != spec.operator:
            notes.append(f"{spec.owner}.{spec.property} {twin.operator} became {spec.operator}")
    return out, "; ".join(notes)


def recompute(
    ledger: Ledger,
    graph: Graph,
    template_id: str,
    settings: AskSettings | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Re-run the correcting query for every answer that rested on a corrected stored query
    and has not been recomputed, with the values that answer was asked with. Each new answer
    is recorded and linked to the old one (`RECOMPILED_FROM`). No model call: an answer whose
    values cannot be carried over is listed as skipped, with why. Dry run writes nothing."""
    old = find_template(ledger.conn, template_id)
    links = weave.corrections(ledger.conn, old.id)["corrected_by"]
    if not links:
        raise ShuttleError(f"stored query {old.id} has not been corrected: nothing to recompute")
    new = find_template(ledger.conn, links[-1]["id"])
    done, skipped, already = [], [], 0
    present = {
        row["name"]: row["present"] or ()
        for row in blindspots._run(ledger.conn, blindspots.FILTERS, id=new.id)
    }
    for row in weave.recall(ledger.conn, old.id):
        if row["recomputed_as"]:
            already += 1
            continue
        if row["status"] != "answered":
            continue
        params = _params(row["params"])
        if row["how"] != "served":
            params = {**{p.name: p.example for p in old.parameters}, **params}
        values, why = carry_values(old, new, params, present)
        if values is None:
            skipped.append({"answer": row["answer"], "question": row["question"], "why": why})
            continue
        item = {"answer": row["answer"], "question": row["question"], "agents": row["agents"],
                "params": values, "filled": by_field(new, values), "note": why,
                "old_rows": row["row_count"]}  # fmt: skip
        if not dry_run:
            outcome = serve_template(
                row["question"], new, values, graph, ledger, settings,
                recompiled_from=row["answer"],
            )  # fmt: skip
            if not isinstance(outcome, Answer):
                why = f"the correcting query did not run: {outcome.detail}"
                skipped.append({"answer": row["answer"], "question": row["question"], "why": why})
                continue
            item.update(new_answer=outcome.answer_id, new_rows=len(outcome.rows.rows))
        done.append(item)
    return {"old": old.id, "new": new.id, "recomputed": done, "skipped": skipped,
            "already": already, "dry_run": dry_run}  # fmt: skip


def annotate(ledger: Ledger, graph: Graph | None, data: dict[str, Any]) -> dict[str, Any]:
    """An `ask` outcome with its blind-spot notes: `blind_spots` is added when the stored query
    behind an answered question compares a field with values the question did not name. The
    stored query is read for such comparisons the first time it answers (needs `graph`, a
    Relate store). Trust, the answer and everything else are unchanged; when anything about
    the notes fails, the outcome is returned as it was."""
    answer_id = data.get("answer_id")
    if not answer_id or data.get("status") != "answered":
        return data
    try:
        template_id = blindspots.answer_template(ledger.conn, answer_id)
        if not template_id:
            return data
        if graph is not None and graph.schema.target.kind == "relate":
            blindspots.record(ledger.conn, graph.handle, graph.name, template_id=template_id)
        notes = answer_notes(ledger.conn, answer_id)
    except (ShuttleError, relate.Error):
        return data
    if not notes:
        return data
    keep = ("field", "note", "reads", "left_out")
    return {**data, "blind_spots": [{k: n[k] for k in keep} for n in notes]}
