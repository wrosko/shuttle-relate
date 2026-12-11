"""Scoped readings: the same words can be served as one stored query to one asker and as
another to everyone else.

A correction scoped to `me` (or to a `team`) keeps the stored query it corrects: the
correcting query is recorded as another reading of the same wording (`ALTERNATIVE_TO`) and the
asker (or team) as reading the wording that way (`READS_AS`). On `ask`, once the matcher has
chosen a stored query, `choose` walks the memory graph once (`shuttle.graph.readings.LOOKUP`)
and serves, in order: the asker's own reading, their team's, everyone's. The values the
question was matched with carry over to the reading served (`carry_values`); when they cannot,
the reading's parameters are filled from the question as for any match, under the same rules.

Orchestration and pure helpers only: the Cypher is in `shuttle.graph.readings`.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from shuttle import blindspot
from shuttle.contracts import CompiledQuery, QuerySource, SchemaSummary, TemplateRecord
from shuttle.graph import readings as held
from shuttle.graph import records as graph_records
from shuttle.graph.store import Connection
from shuttle.registry.match import (
    Matched,
    RegistrySettings,
    fill_parameters,
    hard_coded,
    template_trust,
)
from shuttle.trust import at_least

YOU = "you"
EVERYONE = "everyone"
SCOPES = ("everyone", "me", "team")
TEAM_PREFIX = "team:"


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


def _fields(record: TemplateRecord) -> dict[str, tuple[str, ...]]:
    """The fields a stored query compares with values, each with the fixed values it uses."""
    out = {f.element: f.constants for f in blindspot.value_filters(
        record.template.text, record.parameters)}  # fmt: skip
    for spec in record.parameters:
        if spec.owner and spec.property and spec.role == "compare":
            out.setdefault(f"{spec.owner}.{spec.property}", ())
    return out


def _plain_field(element: str) -> str:
    return element.rpartition(".")[2].replace("_", " ")


def _said(record: TemplateRecord) -> dict[str, str | None]:
    """How a stored query reads each field it compares, with its true operator."""
    return graph_records.readings_of(
        record.template.text, {p.name: p.example for p in record.parameters}
    )


def labels(records: Sequence[TemplateRecord], notes: Mapping[str, str]) -> dict[str, str]:
    """A short label for each reading of a family, from what sets it apart: the fields it
    compares with values that not every reading compares ("segment", "plan tier"), else how it
    reads the fields the readings share, where that differs, with the true operator
    ("segment = SMB", "status empty or status ≠ churned"), else the note left with it when it was
    made (without a leading "For finance-agent,"), else how it reads its fields ("no filter"
    for none). A reading that cannot be said simply is never given an equality. Pure."""
    fields = {r.id: _fields(r) for r in records}
    shared = set.intersection(*(set(f) for f in fields.values())) if fields else set()
    said = {r.id: _said(r) for r in records}
    every = sorted({f for one in said.values() for f in one})
    out = {}
    for record in records:
        others = [o for o in records if o.id != record.id]
        own = [  # fields the others do not compare at all (a comparison read only in words counts)
            e for e in sorted(set(fields[record.id]) - shared)
            if not (others and all(e in said[o.id] for o in others))
        ]  # fmt: skip
        if own:
            out[record.id] = ", ".join(_plain_field(e) for e in own)
            continue
        mine = said[record.id]
        differ = [
            f for f in every
            if any(said[o.id].get(f) != mine.get(f) for o in records if o.id != record.id)
        ]  # fmt: skip
        words = [mine[f] for f in differ if mine.get(f)]
        if words and all(mine.get(f, "") is not None for f in differ):
            out[record.id] = "; ".join(str(w) for w in words)
            continue
        note = short_note(without_whose(notes.get(record.id, "")))
        out[record.id] = (
            note or "; ".join(v for v in mine.values() if v) or ("" if mine else "no filter")
        )
    return out


def without_whose(note: str) -> str:
    """A reading's note without the "For finance-agent," it may start with: the label says
    whose it is already."""
    return re.sub(r"^\s*for\s+[\w:.-]+(?:\s+team)?\s*[,:]\s*", "", note, flags=re.IGNORECASE)


def short_note(note: str, limit: int = 60) -> str:
    text = " ".join(note.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def servable(
    record: TemplateRecord, schema: SchemaSummary | None, settings: RegistrySettings
) -> bool:
    return settings.serve_proposed or at_least(
        template_trust(record, schema, settings).level, settings.min_trust
    )


Ground = Callable[[str, str, str, str], tuple[Any, ...]]


def _present(record: TemplateRecord, schema: SchemaSummary, ground: Ground, question: str
             ) -> dict[str, tuple[Any, ...]]:  # fmt: skip
    """The values the data holds for each field a stored query compares with a parameter:
    every value when the schema lists them all, else those the question may mean."""
    out: dict[str, tuple[Any, ...]] = {}
    for spec in record.parameters:
        if not (spec.owner and spec.property):
            continue
        node = schema.node(spec.owner)
        holder = node or schema.relationship(spec.owner)
        info = holder.property(spec.property) if holder is not None else None
        if info is None:
            continue
        if info.values_complete and info.values:
            values = tuple(info.values)
        else:
            values = tuple(ground("node" if node else "relationship", spec.owner,
                                  spec.property, question))  # fmt: skip
        out[f"{spec.owner}.{spec.property}"] = values
    return out


def choose(
    conn: Connection,
    matched: Matched,
    asker: str,
    question: str,
    records: Mapping[str, TemplateRecord],
    schema: SchemaSummary,
    settings: RegistrySettings,
    decide: Any,
    ground: Ground,
) -> tuple[Matched, dict[str, Any] | None]:
    """Whose reading of the matched stored query to serve: the asker's own, then their
    team's, then everyone's (`LOOKUP`, one traversal). Returns the match to serve and what to
    say about it, or (matched, None) when the matched query has no other reading (then
    nothing differs from before). A reading that is not servable, or that the question's
    values do not fit, is passed over for the next; the note says so."""
    found = held.lookup(conn, matched.template.id, asker)
    family = found["family"]
    if not any(member["alternative"] for member in family):
        return matched, None
    order: list[tuple[str, str]] = []
    if asker and found["yours"]:
        order.append((YOU, found["yours"][0]))
    for team in found["teams"]:
        order.append((f"{TEAM_PREFIX}{team['team']}", team["id"]))
    everyone = list(found["everyone"])
    default = matched.template.id if matched.template.id in everyone else (
        max(everyone, key=lambda i: records[i].at if i in records else "") if everyone else ""
    )  # fmt: skip
    if default:
        order.append((EVERYONE, default))
    served, why, note = matched, EVERYONE, ""
    for scope, template_id in order:
        if template_id == matched.template.id:
            served, why = matched, scope
            break
        record = records.get(template_id)
        if record is None or not servable(record, schema, settings):
            note = note or f"the reading for {_whose(scope)} is not served now"
            continue
        if hard_coded(record, question):  # as the matcher: a literal for another question
            note = note or f"the reading for {_whose(scope)} does not fit this question"
            continue
        values, _ = carry_values(
            matched.template, record, matched.query.params,
            _present(record, schema, ground, question),
        )  # fmt: skip
        if values is None:
            filled = fill_parameters(question, record, schema, decide, ground, settings)
            if not isinstance(filled, dict):
                note = note or f"the reading for {_whose(scope)} does not fit this question"
                continue
            values = filled
        query = CompiledQuery(record.template.text, values, record.template.target,
                              QuerySource.REGISTRY, record.id)  # fmt: skip
        served = dataclasses.replace(
            matched, template=record, query=query, trust=template_trust(record, schema, settings)
        )
        why = scope
        break
    return served, describe(found, records, served.template.id, why, asker, note)


def _whose(scope: str) -> str:
    if scope == YOU:
        return "you"
    if scope.startswith(TEAM_PREFIX):
        return f"team {scope.removeprefix(TEAM_PREFIX)}"
    return "everyone"


def describe(
    found: Mapping[str, Any],
    records: Mapping[str, TemplateRecord],
    served_id: str,
    reading_for: str,
    asker: str,
    note: str = "",
) -> dict[str, Any]:
    """What an answer says about the readings of its wording: whose reading it was served
    (`reading_for`), its label (`reading_label`), every live reading of the family with who
    holds it, and the readings other askers hold that differ from the one served
    (`other_readings`)."""
    notes = {n["id"]: str(n.get("note") or "") for n in found["notes"]}
    live = [m["id"] for m in found["family"] if not m["retired"] and m["id"] in records]
    named = labels([records[i] for i in live], notes)
    latest: dict[tuple[bool, str], str] = {}  # (team?, holder) -> the reading it holds now
    for row in found["held"]:  # oldest first: the newest wins
        latest[(bool(row["team"]), row["holder"])] = row["id"]
    holders: dict[str, list[str]] = {}
    for (team, holder), template_id in sorted(latest.items()):
        holders.setdefault(template_id, []).append(f"{TEAM_PREFIX}{holder}" if team else holder)
    everyone = set(found["everyone"])
    readings = [
        {"template_id": i, "reading": named.get(i, ""), "held_by": holders.get(i, []),
         "everyone": i in everyone, "served": i == served_id}
        for i in live
    ]  # fmt: skip
    mine = {asker} if asker else set()
    others = [
        {"template_id": r["template_id"], "reading": r["reading"],
         "held_by": [h for h in r["held_by"] if h not in mine]}
        for r in readings
        if r["template_id"] != served_id and [h for h in r["held_by"] if h not in mine]
    ]  # fmt: skip
    out = {
        "reading_for": reading_for,
        "reading_label": named.get(served_id, ""),
        "readings": readings,
        "other_readings": others,
    }
    if note:
        out["reading_note"] = note
    return out


def said(served: Mapping[str, Any]) -> str:
    """One plain line on whose reading an answer was served."""
    label = served.get("reading_label") or ""
    scope = str(served.get("reading_for", EVERYONE))
    if scope == YOU:
        line = "your reading"
    elif scope.startswith(TEAM_PREFIX):
        line = f"team {scope.removeprefix(TEAM_PREFIX)}'s reading"
    else:
        line = "everyone's reading"
    line += f": {label}" if label else ""
    others = served.get("other_readings") or []
    if others:
        line += "; " + "; ".join(
            f"{_count(len(o['held_by']))} ({', '.join(o['held_by'])}) "
            + (
                f"{'reads' if len(o['held_by']) == 1 else 'read'} it as {o['reading']}"
                if o["reading"]
                else f"{'has' if len(o['held_by']) == 1 else 'have'} another reading"
            )
            for o in others
        )
    elif scope != EVERYONE:
        everyone = next((r for r in served.get("readings") or [] if r.get("everyone")), None)
        if everyone and not everyone.get("served"):
            line += f"; everyone else gets {everyone['reading'] or 'another reading'}"
    if served.get("reading_note"):
        line += f" ({served['reading_note']})"
    return line


def _count(n: int) -> str:
    return "1 other" if n == 1 else f"{n} others"


def scope_of(text: str) -> tuple[str, str, str]:
    """`--for me|team|everyone [--team NAME] TEXT` at the start of a correction, as (scope,
    team, the rest). No `--for`: everyone. Pure."""
    scope, team = EVERYONE, ""
    rest = text.strip()
    while True:
        m = re.match(r"--(for|team)(?:\s+|=)(\S+)\s*", rest)
        if not m:
            break
        if m.group(1) == "for":
            scope = m.group(2).lower()
        else:
            team = m.group(2)
        rest = rest[m.end() :]
    if scope not in SCOPES:
        raise ValueError(f"--for takes one of {', '.join(SCOPES)}, not {scope!r}")
    return scope, team, rest
