"""Schema snapshot and drift: keep a picture of the data graph's schema in the ledger store
and find what changed since.

    (:SchemaSnapshot {id, graph, at, size})-[:HAS]->(:SchemaElement)
    (:SchemaSnapshot)-[:PREVIOUS]->(:SchemaSnapshot)
    (:SchemaElement {key, graph, kind, name, type, description, values, present, seen_at})
    (:SchemaElement {kind:'property'})-[:PROPERTY_OF]->(:SchemaElement)
    (:SchemaElement)-[:RENAMED_TO {overlap, at}]->(:SchemaElement)

Element keys are the registry's (`graph|kind|name`), so a template's `USES` relationships land
on the same nodes. `check_drift` reads the live schema (with sampled values) from the data
store in one statement per element kind, diffs it against the latest snapshot in the ledger
store, proposes renames (a removed and an added property of the same owner whose sampled values
overlap), records "contradiction" evidence by "schema-drift" on every template that uses a
removed element (so the registry stops serving it), marks the elements as gone and takes a new
snapshot. With `dry_run` it only reads. Values are always parameters.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass
from typing import Any

import relate

from shuttle.contracts import EVIDENCE_CONTRADICTION
from shuttle.errors import StoreError
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, element_key
from shuttle.graph.store import Connection

DRIFT_BY = "schema-drift"
SCAN = 2000  # entities read per property when sampling values
KEEP = 20  # distinct sampled values kept per property

# Live schema of the data graph with sampled values, one row per (owner, property).
_LIVE_NODES = """
CALL db.schema.nodeTypeProperties() YIELD nodeLabels, propertyName, propertyTypes
UNWIND nodeLabels AS owner
WITH owner, propertyName AS property, propertyTypes AS types
WHERE NOT owner IN $exclude
CALL (owner, property) {
  MATCH (x:$(owner)) WHERE property IS NOT NULL AND x[property] IS NOT NULL
  WITH x[property] AS v LIMIT $scan
  RETURN collect(DISTINCT toString(v))[..$keep] AS values
}
RETURN owner, property, types, values
"""
_LIVE_RELATIONSHIPS = """
CALL db.schema.relTypeProperties() YIELD relType, propertyName, propertyTypes
WITH replace(replace(replace(relType, '[:', ''), ']', ''), '`', '') AS owner,
     propertyName AS property, propertyTypes AS types
WHERE NOT owner IN $exclude
CALL (owner, property) {
  MATCH ()-[x:$(owner)]->() WHERE property IS NOT NULL AND x[property] IS NOT NULL
  WITH x[property] AS v LIMIT $scan
  RETURN collect(DISTINCT toString(v))[..$keep] AS values
}
RETURN owner, property, types, values
"""
_LABELS = "CALL db.labels() YIELD label WHERE NOT label IN $exclude RETURN label AS owner"
_REL_TYPES = (
    "CALL db.relationshipTypes() YIELD relationshipType "
    "WHERE NOT relationshipType IN $exclude RETURN relationshipType AS owner"
)

_LATEST = """
MATCH (s:SchemaSnapshot {graph: $graph})
RETURN s.id AS id, s.at AS at, s.size AS size
ORDER BY s.at DESC LIMIT 1
"""
_SNAPSHOT = """
CREATE (s:SchemaSnapshot {id: $id, graph: $graph, at: $at, size: size($elements)})
WITH s
CALL (s) {
  OPTIONAL MATCH (previous:SchemaSnapshot {id: $previous})
  FOREACH (_ IN CASE WHEN previous IS NULL THEN [] ELSE [1] END |
    CREATE (s)-[:PREVIOUS]->(previous))
  RETURN count(*) AS linked
}
UNWIND $elements AS el
MERGE (e:SchemaElement {key: el.key})
ON CREATE SET e.graph = $graph, e.kind = el.kind, e.name = el.name
SET e.type = el.type, e.description = el.description, e.values = el.values,
    e.present = true, e.seen_at = $at
CREATE (s)-[:HAS]->(e)
WITH e, el WHERE el.owner_key IS NOT NULL
MATCH (owner:SchemaElement {key: el.owner_key})
MERGE (e)-[:PROPERTY_OF]->(owner)
RETURN count(e) AS properties
"""
# Added and removed elements, and renames: a removed and an added property of the same owner
# whose sampled values overlap by at least $min_overlap.
_DIFF = """
MATCH (s:SchemaSnapshot {id: $snapshot})
WITH COLLECT { MATCH (s)-[:HAS]->(e:SchemaElement) RETURN e.key } AS old
WITH [k IN $live WHERE NOT k IN old] AS added, [k IN old WHERE NOT k IN $live] AS removed
CALL (added, removed) {
  UNWIND removed AS r
  MATCH (gone:SchemaElement {key: r, kind: 'property'})
  UNWIND [c IN $properties WHERE c.key IN added AND c.owner = split(gone.name, '.')[0]] AS cand
  WITH gone, cand, coalesce(gone.values, []) AS before
  WITH gone, cand,
       toFloat(size([v IN cand.values WHERE v IN before])) /
       CASE WHEN size(before) = 0 THEN 1 ELSE size(before) END AS overlap
  WHERE overlap >= $min_overlap
  RETURN collect({from: gone.name, to: cand.name, from_key: gone.key, to_key: cand.key,
                  overlap: overlap}) AS renames
}
RETURN added, removed, renames,
       COLLECT { MATCH (e:SchemaElement) WHERE e.key IN removed RETURN e.name ORDER BY e.name }
         AS removed_names
"""
# Templates that use a removed element, or a property of a removed label or type.
_AFFECTED = """
MATCH (:SchemaSnapshot {id: $snapshot})-[:HAS]->(e:SchemaElement)
WHERE NOT e.key IN $live
MATCH (e)<-[:PROPERTY_OF]-{0,1}(:SchemaElement)<-[:USES]-(t:Template)
WITH t, collect(DISTINCT e.name) AS gone
RETURN t.id AS template, t.canonical AS question, gone,
       EXISTS { (ev:Evidence {by: $by})-[:ABOUT]->(t) } AS flagged_before,
       COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) } AS answers
ORDER BY template
"""
_FLAG = """
MATCH (:SchemaSnapshot {id: $snapshot})-[:HAS]->(e:SchemaElement)
WHERE NOT e.key IN $live
MATCH (e)<-[:PROPERTY_OF]-{0,1}(:SchemaElement)<-[:USES]-(t:Template)
WITH t, collect(DISTINCT e.name) AS gone
CREATE (:Evidence {id: randomUUID(), kind: $kind, by: $by, at: $at,
                   note: 'the graph schema no longer has ' +
                         reduce(s = '', g IN gone | s + CASE s WHEN '' THEN '' ELSE ', ' END + g)
                  })-[:ABOUT]->(t)
REMOVE t:Servable
RETURN t.id AS template, gone
ORDER BY template
"""
_RETIRE = """
MATCH (e:SchemaElement) WHERE e.key IN $removed
SET e.present = false, e.retired_at = $at
RETURN count(e) AS retired
"""
_RENAMED = """
UNWIND $renames AS r
MATCH (old:SchemaElement {key: r.from_key}), (new:SchemaElement {key: r.to_key})
MERGE (old)-[x:RENAMED_TO]->(new)
ON CREATE SET x.overlap = r.overlap, x.at = $at
"""
_ELEMENTS = """
MATCH (e:SchemaElement {graph: $graph})
RETURN e.name AS name, e.kind AS kind, e.type AS type, e.description AS description,
       e.values AS values, coalesce(e.present, true) AS present,
       COUNT { (e)<-[:USES]-(:Template) } AS templates,
       COLLECT { MATCH (e)-[:RENAMED_TO]->(n:SchemaElement) RETURN n.name } AS renamed_to
ORDER BY kind, name
"""


@dataclass(frozen=True)
class Demoted:
    template_id: str
    question: str
    gone: tuple[str, ...]
    answers: int = 0


@dataclass(frozen=True)
class DriftReport:
    """What changed between the latest snapshot and the live schema.

    `baseline` is true when there was no snapshot to compare with (the first run only takes
    one). `demoted` lists the templates that use a removed element; unless `dry_run`, each got
    contradiction evidence and is no longer served. `snapshot_id` is the new snapshot ("" on a
    dry run or when nothing changed).
    """

    graph: str
    baseline: bool = False
    dry_run: bool = False
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    renames: tuple[tuple[str, str, float], ...] = ()
    demoted: tuple[Demoted, ...] = ()
    snapshot_id: str = ""
    compared_with: str = ""
    elements: int = 0
    # recorded meanings whose property now holds other values than those they were read from
    # (marked stale unless `dry_run`); not a schema change, so `changed` ignores it
    stale_meanings: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.added or self.removed)


def _run(conn: Connection, statement: str, **params: Any) -> list[dict[str, Any]]:
    try:
        return conn.execute(statement, params).data()
    except relate.Error as exc:
        raise StoreError(f"schema drift statement failed: {exc}") from None


def _type(types: list[str] | None) -> str:
    names = sorted({t.replace(" NOT NULL", "").strip() for t in types or ()})
    return " | ".join("LIST" if n.startswith("LIST") else n for n in names)


def live_elements(
    conn: Connection, graph: str, *, exclude: tuple[str, ...] = (), scan: int = SCAN
) -> list[dict[str, Any]]:
    """The data graph's schema as element records (owners first), with sampled values and a
    one-line description for each. Works on a read-only connection."""
    out: dict[str, dict[str, Any]] = {}

    def owner(name: str, kind: str) -> str:
        key = element_key(graph, kind, name)
        word = "node label" if kind == LABEL else "relationship type"
        out.setdefault(
            key,
            {"key": key, "kind": kind, "name": name, "type": "", "values": [],
             "description": f"{word} {name}", "owner_key": None, "owner": None},
        )  # fmt: skip
        return key

    params = {"exclude": list(exclude), "scan": scan, "keep": KEEP}
    for kind, names, properties in (
        (LABEL, _LABELS, _LIVE_NODES),
        (RELATIONSHIP, _REL_TYPES, _LIVE_RELATIONSHIPS),
    ):
        for row in _run(conn, names, exclude=list(exclude)):
            owner(row["owner"], kind)
        for row in _run(conn, properties, **params):
            owner_key = owner(row["owner"], kind)
            if row["property"] is None:
                continue
            name = f"{row['owner']}.{row['property']}"
            key = element_key(graph, PROPERTY, name)
            type_name = _type(row["types"])
            values = [v for v in row["values"] if len(v) <= 80]
            example = f", e.g. {', '.join(values[:3])}" if values else ""
            known = out.get(key)
            if known is not None:  # the same property seen on another label combination
                known["values"] = list(dict.fromkeys([*known["values"], *values]))[:KEEP]
                continue
            out[key] = {
                "key": key, "kind": PROPERTY, "name": name, "type": type_name, "values": values,
                "description": f"property {row['property']} ({type_name}) of {row['owner']}"
                               f"{example}",
                "owner_key": owner_key, "owner": row["owner"],
            }  # fmt: skip
    return sorted(out.values(), key=lambda e: (e["kind"] == PROPERTY, e["key"]))


def latest_snapshot(conn: Connection, graph: str) -> dict[str, Any] | None:
    rows = _run(conn, _LATEST, graph=graph)
    return rows[0] if rows else None


def take_snapshot(
    conn: Connection, graph: str, elements: list[dict[str, Any]], *, previous: str = ""
) -> str:
    """Write a snapshot of `elements` (from `live_elements`); returns its id."""
    snapshot_id = uuid.uuid4().hex
    _run(conn, _SNAPSHOT, id=snapshot_id, graph=graph, at=_now(), previous=previous,
         elements=elements)  # fmt: skip
    return snapshot_id


def schema_elements(conn: Connection, graph: str) -> list[dict[str, Any]]:
    """The stored schema elements of a graph with how many templates use each."""
    return _run(conn, _ELEMENTS, graph=graph)


def check_drift(
    data: Connection | None,
    ledger: Connection,
    graph: str,
    *,
    dry_run: bool = False,
    min_overlap: float = 0.8,
    exclude: tuple[str, ...] = (),
    elements: list[dict[str, Any]] | None = None,
) -> DriftReport:
    """Diff the live schema of `data` against the latest snapshot in `ledger`; see the module
    docstring. `ledger` may be read-only when `dry_run` is set.

    `elements`, when given, is the live schema already read as element records (a store that
    is not a Relate graph reads its own: `shuttle.targets`); `data` is then not used. The
    snapshot, the diff, the renames and the demotions are the same statements either way."""
    if elements is None:
        elements = live_elements(data, graph, exclude=exclude)
    latest = latest_snapshot(ledger, graph)
    if latest is None:
        snapshot_id = "" if dry_run else take_snapshot(ledger, graph, elements)
        return DriftReport(graph, baseline=True, dry_run=dry_run, snapshot_id=snapshot_id,
                           elements=len(elements))  # fmt: skip
    live = [e["key"] for e in elements]
    properties = [
        {"key": e["key"], "name": e["name"], "owner": e["owner"], "values": e["values"]}
        for e in elements
        if e["kind"] == PROPERTY
    ]
    diff = _run(ledger, _DIFF, snapshot=latest["id"], live=live, properties=properties,
                min_overlap=min_overlap)[0]  # fmt: skip
    names = {e["key"]: e["name"] for e in elements}
    affected = _run(ledger, _AFFECTED, snapshot=latest["id"], live=live, by=DRIFT_BY)
    report = DriftReport(
        graph,
        dry_run=dry_run,
        added=tuple(sorted(names[k] for k in diff["added"])),
        removed=tuple(diff["removed_names"]),
        renames=tuple((r["from"], r["to"], r["overlap"]) for r in diff["renames"]),
        demoted=tuple(
            Demoted(r["template"], r["question"], tuple(sorted(r["gone"])), r["answers"])
            for r in affected
        ),
        compared_with=latest["id"],
        elements=len(elements),
    )
    from shuttle.graph.meanings import MeaningStore  # meanings sit on the same elements

    stale = MeaningStore(ledger, read_only=True).mark_stale(graph, elements, dry_run=dry_run)
    if stale:
        report = DriftReport(**{**report.__dict__, "stale_meanings": tuple(stale)})
    if dry_run or not report.changed:
        return report
    at = _now()
    _run(ledger, _FLAG, snapshot=latest["id"], live=live, kind=EVIDENCE_CONTRADICTION,
         by=DRIFT_BY, at=at)  # fmt: skip
    _run(ledger, _RETIRE, removed=list(diff["removed"]), at=at)
    snapshot_id = take_snapshot(ledger, graph, elements, previous=latest["id"])
    if diff["renames"]:
        _run(ledger, _RENAMED, renames=list(diff["renames"]), at=at)
    return DriftReport(**{**report.__dict__, "snapshot_id": snapshot_id})


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")
