"""Draft a meaning for every label, relationship type, property and coded value of a store,
from evidence in its data, and keep the drafts in the memory graph.

    profile   sample each label's nodes (and each type's relationships) and compute the
              evidence (`shuttle.meanings.profile`)
    draft     a few describer calls, some labels per call, the stable instructions and schema
              first so the calls after the first read them from the prompt cache
    store     each meaning with its confidence, the describer's reason and the profile text
              as evidence, attached to the element's node (`shuttle.graph.meanings`)

Every call is recorded in the memory store like any other generation, so running it again on
an unchanged store costs nothing. A meaning recorded by a person or by the calling agent is
never replaced by a draft. Dry run profiles and prints the plan: no model call, no write.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from shuttle.contracts import Question, SchemaSummary
from shuttle.errors import ShuttleError
from shuttle.graph.drift import check_drift, latest_snapshot, live_elements
from shuttle.graph.ledger import Ledger
from shuttle.graph.meanings import MeaningStore, relationship_shape, sample_rows
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP
from shuttle.meanings.model import MeaningDraft, fingerprint
from shuttle.meanings.profile import property_profile, relationship_line
from shuttle.meanings.prompt import OUT_SCHEMA, describer_prompt, parse_output
from shuttle.providers.base import Provider

DESCRIBE_QUESTION = "describe what the schema's elements mean"
RETRIES = 2  # further calls for elements a call returned nothing for


@dataclass(frozen=True)
class Batch:
    """The evidence for some labels with their properties and the relationship types that
    start at them. `wanted`: element name -> (kind, evidence text, value fingerprint);
    `values`: property name -> the coded values the evidence listed."""

    evidence: str
    wanted: dict[str, tuple[str, str, str]]
    values: dict[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class DescribeResult:
    graph: str
    elements: int  # elements asked about
    drafted: int = 0  # meanings returned for them (coded values included)
    stored: int = 0
    skipped: int = 0  # drafts that met a meaning a person or caller recorded
    missing: tuple[str, ...] = ()  # elements the describer returned nothing for
    calls: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0
    cache_read_tokens: int = 0
    model: str = ""
    problems: tuple[str, ...] = ()
    dry_run: bool = False


def _rows(graph: Any, kind: str, name: str, sample: int) -> list[dict[str, Any]]:
    if graph.conn is None:  # a SQL store: its tables are sampled by the target
        return graph.target.sample(name, sample) if kind == LABEL else []
    return sample_rows(graph.conn, kind, name, sample)


def batches(graph: Any, *, per_call: int = 4, sample: int = 2000) -> list[Batch]:
    """Profile the store and pack the evidence, `per_call` labels at a time."""
    schema: SchemaSummary = graph.schema
    counts = {n.label: n.count for n in schema.nodes}
    sections: list[tuple[str, dict[str, tuple[str, str, str]], dict[str, frozenset[str]]]] = []
    for node in schema.nodes:
        wanted: dict[str, tuple[str, str, str]] = {}
        values: dict[str, frozenset[str]] = {}
        rows = _rows(graph, LABEL, node.label, sample)
        word = "Table" if schema.target.dialect == "sql" else "Label"
        lines = [f"## {word} {node.label} ({node.count} in all, {len(rows)} sampled)"]
        inbound = [
            f"(:{start})-[:{r.type}]->" for r in schema.relationships
            for start, end in r.endpoints if end == node.label
        ]  # fmt: skip
        if inbound:
            lines.append("Pointed at by: " + ", ".join(inbound))
        names = [p.name for p in node.properties]
        lines.append("Fields:")
        for prop in node.properties:
            profile = property_profile(prop.name, prop.type, rows, names)
            lines.append(f"- {profile.text}")
            name = f"{node.label}.{prop.name}"
            column = [row[prop.name] for row in rows if row.get(prop.name) is not None]
            wanted[name] = (PROPERTY, profile.text, fingerprint(_flat(column)))
            if profile.values:
                values[name] = frozenset(str(v) for v in profile.values)
        outgoing = [r for r in schema.relationships if any(s == node.label for s, _ in r.endpoints)]
        if outgoing:
            lines.append("Relationships that start here:")
        for rel in outgoing:
            if rel.type in {name for _, w, _ in sections for name in w}:
                continue  # described with the first label it starts at
            shapes = []
            for start, end in rel.endpoints:
                if graph.conn is None:
                    shapes.append(f"{rel.type.replace('->', ' -> ')} (a foreign key)")
                    continue
                shape = relationship_shape(graph.conn, rel.type, start, end)
                shapes.append(relationship_line(rel.type, start, end, shape, counts.get(start, 0),
                                                counts.get(end, 0)))  # fmt: skip
            text = " | ".join(shapes)
            lines.append(f"- {text}")
            wanted[rel.type] = (RELATIONSHIP, text, "")
            rel_rows = _rows(graph, RELATIONSHIP, rel.type, sample) if rel.properties else []
            rel_names = [p.name for p in rel.properties]
            for prop in rel.properties:
                profile = property_profile(prop.name, prop.type, rel_rows, rel_names)
                lines.append(f"  - on the relationship: {profile.text}")
                name = f"{rel.type}.{prop.name}"
                column = [row[prop.name] for row in rel_rows if row.get(prop.name) is not None]
                wanted[name] = (PROPERTY, profile.text, fingerprint(_flat(column)))
                if profile.values:
                    values[name] = frozenset(str(v) for v in profile.values)
        own = ", ".join(n for n, (kind, _, _) in wanted.items() if kind == PROPERTY)
        wanted = {node.label: (LABEL, f"{lines[0][3:]}; fields: {own}"[:600], ""), **wanted}
        sections.append(("\n".join(lines), wanted, values))
    out = []
    for at in range(0, len(sections), max(1, per_call)):
        chunk = sections[at : at + max(1, per_call)]
        out.append(
            Batch(
                "\n\n".join(text for text, _, _ in chunk),
                {name: item for _, wanted, _ in chunk for name, item in wanted.items()},
                {name: item for _, _, values in chunk for name, item in values.items()},
            )
        )
    return out


def _flat(values: list[Any]) -> list[Any]:
    return [x for v in values for x in (v if isinstance(v, list) else [v])]


def describe(
    graph: Any,
    ledger: Ledger | None,
    provider: Provider | None,
    *,
    model: str = "",
    per_call: int = 4,
    sample: int = 2000,
    dry_run: bool = False,
) -> DescribeResult:
    """Draft and store meanings for `graph` (a `shuttle.pipeline.Graph`). See the module
    docstring. `model` names the describer (empty: the provider's configured one)."""
    from shuttle.pipeline import Recorder  # the recorder writes each call to the ledger

    plan = batches(graph, per_call=per_call, sample=sample)
    elements = sum(len(b.wanted) for b in plan)
    if dry_run:
        return DescribeResult(graph.name, elements, calls=len(plan), model=model, dry_run=True)
    if ledger is None or provider is None:
        raise ShuttleError("describe needs a memory store and a provider")
    # The value fingerprint a meaning is later checked against is taken from the same sampled
    # values schema drift reads, so the two can be compared exactly.
    live = (
        graph.target.live_elements() if graph.conn is None
        else live_elements(graph.conn, graph.name)
    )  # fmt: skip
    profiles = {e["name"]: fingerprint(e["values"]) for e in live if e["kind"] == PROPERTY}
    if latest_snapshot(ledger.conn, graph.name) is None:  # the elements meanings attach to
        check_drift(graph.conn, ledger.conn, graph.name, elements=live)
    recorder = Recorder(ledger, provider, Question(DESCRIBE_QUESTION, graph.name))
    store = MeaningStore(ledger.conn)
    drafted = stored = cache_read = 0
    latency = 0.0
    problems: list[str] = []
    missing: list[str] = []
    used_model = model
    calls = 0
    for batch in plan:
        owed = list(batch.wanted)
        for attempt in range(1 + RETRIES):  # ask again for what an answer left out
            if not owed:
                break
            prompt = describer_prompt(graph.schema, batch.evidence, owed, model, retry=attempt > 0)
            before = len(recorder.decision_ids)
            result = recorder.generate(prompt, OUT_SCHEMA)
            calls += 1
            used_model = model or result.model or used_model
            latency += result.latency_s
            cache_read += result.usage.cache_read_input_tokens if result.usage else 0
            if result.data is None:
                problems.append(f"call {calls} returned no usable output ({result.stop_reason})")
                continue
            drafts = [
                replace(d, profile=profiles.get(d.name, ""))
                for d in parse_output(result.data, {name: batch.wanted[name] for name in owed})
                if not d.value or d.value in batch.values.get(d.name, ())
            ]  # fmt: skip
            got = {d.name for d in drafts}
            owed = [name for name in owed if name not in got]
            drafted += len(drafts)
            decision = recorder.decision_ids[-1] if len(recorder.decision_ids) > before else ""
            stored += store.draft(
                graph.name, _dedupe(drafts), model=used_model, decision_id=decision
            )
        missing.extend(owed)
    return DescribeResult(
        graph.name, elements, drafted, stored, drafted - stored, tuple(missing), calls,
        recorder.cost_usd, latency, cache_read, used_model, tuple(problems),
    )  # fmt: skip


def _dedupe(drafts: list[MeaningDraft]) -> list[MeaningDraft]:
    seen: set[tuple[str, str]] = set()
    out = []
    for draft in drafts:
        if (draft.name, draft.value) not in seen:
            seen.add((draft.name, draft.value))
            out.append(draft)
    return out
