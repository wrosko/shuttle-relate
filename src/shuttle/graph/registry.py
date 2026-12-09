"""The template registry: approved question -> query templates as nodes in the ledger store.

    (:Template {id, canonical, description, text, parameters, graph, schema_fingerprint,
                source, proposed_by, at, ...})
    (:Template)-[:USES]->(:SchemaElement {key, graph, kind, name})   label | relationship |
                                                                     property ("Owner.prop")
    (:SchemaElement {kind:'property'})-[:PROPERTY_OF]->(:SchemaElement)   its label or type
    (:Approval {id, by, note, at})-[:APPROVES]->(:Template)   a template is approved once an
                                                              Approval points at it
    (:Template)-[:APPROVED_FROM]->(:Answer)    (:Template)-[:RESTS_ON]->(:Decision)
    (:Query)-[:INSTANCE_OF]->(:Template)       written by the ledger; gives usage counts

Nothing is updated in place: approval is a new node, and usage is counted from queries.
"What breaks if X is renamed" is a path query from the schema element (`impact`).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import uuid
from typing import Any

import relate

from shuttle.contracts import (
    APPROVED,
    PROPOSED,
    ParameterSpec,
    QuerySource,
    QueryTarget,
    QueryTemplate,
    TemplateImpact,
    TemplateRecord,
)
from shuttle.errors import RegistryError
from shuttle.graph.store import Connection

LABEL, RELATIONSHIP, PROPERTY = "label", "relationship", "property"

_INDEXES = (
    "CREATE INDEX registry_template_id IF NOT EXISTS FOR (n:Template) ON (n.id)",
    "CREATE INDEX registry_element_key IF NOT EXISTS FOR (n:SchemaElement) ON (n.key)",
)
_EXISTS = "MATCH (t:Template {id: $id}) RETURN count(t) AS n"
_CREATE = "CREATE (t:Template) SET t = $props"
_LINK_ELEMENTS = """
UNWIND $elements AS e
MERGE (el:SchemaElement {key: e.key})
ON CREATE SET el.graph = $graph, el.kind = e.kind, el.name = e.name
WITH el
MATCH (t:Template {id: $id})
MERGE (t)-[:USES]->(el)
"""
_LINK_OWNERS = """
UNWIND $pairs AS p
MATCH (property:SchemaElement {key: p.property})
MERGE (owner:SchemaElement {key: p.owner})
ON CREATE SET owner.graph = $graph, owner.kind = p.kind, owner.name = p.name
MERGE (property)-[:PROPERTY_OF]->(owner)
"""
_LINK_ANSWER = """
MATCH (t:Template {id: $id}), (a:Answer {id: $answer_id})
MERGE (t)-[:APPROVED_FROM]->(a)
"""
_LINK_DECISIONS = """
MATCH (t:Template {id: $id}), (d:Decision)
WHERE d.id IN $decision_ids
MERGE (t)-[:RESTS_ON]->(d)
"""
_APPROVE = """
MATCH (t:Template {id: $id})
CREATE (a:Approval {id: $approval_id, by: $by, note: $note, at: $at})-[:APPROVES]->(t)
"""
_TEMPLATES = """
MATCH (t:Template)
WHERE ($graph IS NULL OR t.graph = $graph) AND ($id IS NULL OR t.id = $id)
OPTIONAL MATCH (x:Query)-[:INSTANCE_OF]->(t)
OPTIONAL MATCH (a:Approval)-[:APPROVES]->(t)
RETURN properties(t) AS t, count(DISTINCT x) AS uses, min(a.at + '|' + a.by) AS approval
ORDER BY t.at, t.id
"""
# Templates that use the element itself, or a property of it when it is a label or type.
_IMPACT = """
MATCH (e:SchemaElement {graph: $graph, name: $name})
WHERE $kind IS NULL OR e.kind = $kind
MATCH (e)<-[:PROPERTY_OF*0..1]-(used:SchemaElement)<-[:USES]-(t:Template)
OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(answer:Answer)
OPTIONAL MATCH (a:Approval)-[:APPROVES]->(t)
RETURN t.id AS id, t.canonical AS canonical, collect(DISTINCT used.name) AS via,
       count(DISTINCT answer) AS answers, count(DISTINCT a) AS approvals
ORDER BY id
"""


def element_key(graph: str, kind: str, name: str) -> str:
    return f"{graph}|{kind}|{name}"


class TemplateStore:
    """Reads and writes templates on a ledger store's connection (`Ledger.conn`)."""

    def __init__(self, conn: Connection, *, read_only: bool = False):
        self.conn = conn
        self.read_only = read_only
        if not read_only:
            for statement in _INDEXES:
                self._run(statement)

    def add(self, record: TemplateRecord, element_kinds: dict[str, str]) -> TemplateRecord:
        """Store a template with its schema-element links. Returns the stored record.

        `element_kinds` maps each name in `record.template.uses` to label, relationship or
        property. Adding a template whose id already exists changes nothing and returns the
        stored one. A record with status "approved" is stored with an Approval by
        `approved_by`.
        """
        template = record.template
        if self._run(_EXISTS, id=template.id)[0]["n"]:
            return self.get(template.id)
        missing = [name for name in template.uses if name not in element_kinds]
        if missing:
            raise RegistryError(f"no element kind given for: {', '.join(missing)}")
        if record.status == APPROVED and not record.approved_by:
            raise RegistryError("an approved template must say who or what approved it")
        at = record.at or _now()
        self._run(
            _CREATE,
            props={
                "id": template.id,
                "canonical": record.canonical_question,
                "description": template.description,
                "text": template.text,
                "parameters": _json([_spec_dict(p) for p in record.parameters]),
                "target_kind": template.target.kind,
                "dialect": template.target.dialect,
                "graph": template.graph,
                "schema_fingerprint": template.schema_fingerprint,
                "source": str(template.source),
                "uses": list(template.uses),
                "proposed_by": record.proposed_by,
                "source_answer_id": record.source_answer_id,
                "source_decision_ids": list(record.source_decision_ids),
                "at": at,
            },
        )
        graph = template.graph
        elements = [
            {"key": element_key(graph, element_kinds[name], name), "kind": kind, "name": name}
            for name in template.uses
            for kind in (element_kinds[name],)
        ]
        if elements:
            self._run(_LINK_ELEMENTS, id=template.id, graph=graph, elements=elements)
        pairs = []
        for name in template.uses:
            if element_kinds[name] != PROPERTY:
                continue
            owner = name.rsplit(".", 1)[0]
            kind = element_kinds.get(owner, LABEL)
            pairs.append(
                {
                    "property": element_key(graph, PROPERTY, name),
                    "owner": element_key(graph, kind, owner),
                    "kind": kind,
                    "name": owner,
                }
            )
        if pairs:
            self._run(_LINK_OWNERS, graph=graph, pairs=pairs)
        if record.source_answer_id:
            self._run(_LINK_ANSWER, id=template.id, answer_id=record.source_answer_id)
        if record.source_decision_ids:
            self._run(
                _LINK_DECISIONS, id=template.id, decision_ids=list(record.source_decision_ids)
            )
        if record.status == APPROVED:
            self.approve(template.id, by=record.approved_by)
        return self.get(template.id)

    def approve(self, template_id: str, *, by: str, note: str = "") -> TemplateRecord:
        """Record an approval (a new node). `by` names the person or automatic approver."""
        if not by:
            raise RegistryError("an approval must say who or what approved the template")
        self.get(template_id)
        self._run(
            _APPROVE, id=template_id, approval_id=uuid.uuid4().hex, by=by, note=note, at=_now()
        )
        return self.get(template_id)

    def get(self, template_id: str) -> TemplateRecord:
        rows = self._run(_TEMPLATES, graph=None, id=template_id)
        if not rows:
            raise RegistryError(f"no template with id {template_id!r}")
        return _record(rows[0])

    def list(
        self, graph: str | None = None, *, include_proposed: bool = True, as_of: str = ""
    ) -> tuple[TemplateRecord, ...]:
        """Templates for one graph (or all), oldest first.

        `include_proposed=False` keeps only approved ones. `as_of` (an ISO time) keeps only
        templates that existed then, so a recorded question can be replayed against the
        registry as it was.
        """
        out = []
        for row in self._run(_TEMPLATES, graph=graph, id=None):
            record = _record(row)
            if as_of and record.at > as_of:
                continue
            if as_of and record.approved_at > as_of:  # approved later: proposed back then
                record = dataclasses.replace(
                    record, status=PROPOSED, approved_by="", approved_at=""
                )
            if include_proposed or record.status == APPROVED:
                out.append(record)
        return tuple(out)

    def impact(self, graph: str, name: str, kind: str | None = None) -> tuple[TemplateImpact, ...]:
        """Templates that depend on a schema element: a label, a relationship type or a
        property written "Owner.prop". A label or type also finds templates that use any of
        its properties."""
        rows = self._run(_IMPACT, graph=graph, name=name, kind=kind)
        return tuple(
            TemplateImpact(
                template_id=row["id"],
                canonical_question=row["canonical"],
                status=APPROVED if row["approvals"] else PROPOSED,
                via=tuple(sorted(row["via"])),
                answers=row["answers"],
            )
            for row in rows
        )

    def _run(self, statement: str, **params: Any) -> list[dict[str, Any]]:
        try:
            return self.conn.execute(statement, params).data()
        except relate.Error as exc:
            raise RegistryError(f"registry statement failed: {exc}") from None


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _spec_dict(spec: ParameterSpec) -> dict[str, Any]:
    return {
        "name": spec.name,
        "type": spec.type,
        "role": spec.role,
        "owner": spec.owner,
        "property": spec.property,
        "operator": spec.operator,
        "example": spec.example,
    }


def _record(row: dict[str, Any]) -> TemplateRecord:
    t = row["t"]
    specs = tuple(ParameterSpec(**p) for p in json.loads(t["parameters"]))
    approval = row["approval"]
    return TemplateRecord(
        template=QueryTemplate(
            id=t["id"],
            text=t["text"],
            parameters=tuple((p.name, p.type) for p in specs),
            target=QueryTarget(t["target_kind"], t["dialect"]),
            graph=t["graph"],
            schema_fingerprint=t["schema_fingerprint"],
            description=t["description"],
            source=QuerySource(t["source"]),
            uses=tuple(t.get("uses") or ()),
        ),
        canonical_question=t["canonical"],
        parameters=specs,
        status=APPROVED if approval else PROPOSED,
        proposed_by=t.get("proposed_by") or "",
        approved_by=approval.split("|", 1)[1] if approval else "",
        approved_at=approval.split("|", 1)[0] if approval else "",
        source_answer_id=t.get("source_answer_id"),
        source_decision_ids=tuple(t.get("source_decision_ids") or ()),
        at=t["at"],
        usage_count=row["uses"],
    )
