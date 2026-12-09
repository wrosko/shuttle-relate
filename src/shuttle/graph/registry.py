"""The template registry: approved question -> query templates as nodes in the ledger store.

    (:Template {id, canonical, description, text, parameters, graph, schema_fingerprint,
                source, proposed_by, at, ...})
    (:Template)-[:USES]->(:SchemaElement {key, graph, kind, name})   label | relationship |
                                                                     property ("Owner.prop")
    (:SchemaElement {kind:'property'})-[:PROPERTY_OF]->(:SchemaElement)   its label or type
    (:Evidence {id, kind, by, note, at})-[:ABOUT]->(:Template)   approval | agreement | caller |
                                                                 contradiction | correction
    (:Evidence)-[:FROM_ANSWER]->(:Answer)      the answers a piece of evidence came from
    (:Template)-[:APPROVED_FROM]->(:Answer)    (:Template)-[:RESTS_ON]->(:Decision)
    (:Query)-[:INSTANCE_OF]->(:Template)       written by the ledger; gives usage counts

Nothing is updated in place: evidence is a new node each time, usage is counted from queries,
and a template's trust level and its proposed/approved status are computed from them on every
read (`shuttle.trust`).
"What breaks if X is renamed" is a path query from the schema element (`impact`).
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from typing import Any

import relate

from shuttle.contracts import (
    APPROVED,
    EVIDENCE_AGREEMENT,
    EVIDENCE_APPROVAL,
    EVIDENCE_CALLER,
    MEDIUM,
    NEGATIVE_EVIDENCE,
    PROPOSED,
    Evidence,
    ParameterSpec,
    QuerySource,
    QueryTarget,
    QueryTemplate,
    TemplateImpact,
    TemplateRecord,
)
from shuttle.errors import RegistryError
from shuttle.graph.store import Connection
from shuttle.trust import assess, at_least, checked_reuses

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
_ADD_EVIDENCE = """
MATCH (t:Template {id: $id})
CREATE (e:Evidence {id: $evidence_id, kind: $kind, by: $by, note: $note, at: $at})-[:ABOUT]->(t)
"""
# Negative evidence (a contradiction, a correction) ends serving at once, as a schema drift or a
# corrected meaning does: the derived `:Servable` label goes with it, so the search and the
# related-queries walk (which read the label) agree with the trust rule before the next refresh.
_UNSERVE = "MATCH (t:Template {id: $id}) REMOVE t:Servable"
_LINK_EVIDENCE_ANSWERS = """
MATCH (e:Evidence {id: $evidence_id}), (a:Answer)
WHERE a.id IN $answer_ids
CREATE (e)-[:FROM_ANSWER]->(a)
"""
_RESTING_ON = """
MATCH (t:Template)-[:RESTS_ON]->(d:Decision)
WHERE d.id IN $decision_ids
RETURN DISTINCT t.id AS id
ORDER BY id
"""
_TEMPLATES = """
MATCH (t:Template)
WHERE ($graph IS NULL OR t.graph = $graph) AND ($id IS NULL OR t.id = $id)
OPTIONAL MATCH (x:Query)-[:INSTANCE_OF]->(t)
RETURN properties(t) AS t, collect(x.at) AS used_at
ORDER BY t.at, t.id
"""
_EVIDENCE = """
MATCH (e:Evidence)-[:ABOUT]->(t:Template)
WHERE $id IS NULL OR t.id = $id
RETURN t.id AS id, properties(e) AS e
ORDER BY e.at, e.id
"""
# Templates that use the element itself, or a property of it when it is a label or type.
_IMPACT = """
MATCH (e:SchemaElement {graph: $graph, name: $name})
WHERE $kind IS NULL OR e.kind = $kind
MATCH (e)<-[:PROPERTY_OF*0..1]-(used:SchemaElement)<-[:USES]-(t:Template)
OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(answer:Answer)
RETURN t.id AS id, t.canonical AS canonical, collect(DISTINCT used.name) AS via,
       count(DISTINCT answer) AS answers
ORDER BY id
"""


def element_key(graph: str, kind: str, name: str) -> str:
    return f"{graph}|{kind}|{name}"


ANONYMOUS = "anonymous"  # the caller id recorded when a caller gave none


def caller_approver(caller: str) -> str:
    """The approver name for a calling agent's choice: "caller:<id>" ("caller:anonymous" when
    it gave no id). The bare "caller" (older ledgers, the demo) stays as it was."""
    return caller if caller == "caller" else f"caller:{caller or ANONYMOUS}"


def approval_kind(by: str) -> str:
    """The evidence kind an approver name stands for: "agreement:<model>+<model>" is writer
    agreement, "caller" and "caller:<id>" are the calling agent's choice, anything else a
    person or named approver."""
    if by.startswith("agreement:"):
        return EVIDENCE_AGREEMENT
    return EVIDENCE_CALLER if by == "caller" or by.startswith("caller:") else EVIDENCE_APPROVAL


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
        stored one. A record with status "approved" is stored with positive evidence by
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
                "reading": record.reading,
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
        """Record positive evidence (a new node). `by` names the person or automatic approver;
        its form decides the evidence kind (see `approval_kind`)."""
        if not by:
            raise RegistryError("an approval must say who or what approved the template")
        return self.add_evidence(template_id, approval_kind(by), by=by, note=note)

    def add_evidence(
        self,
        template_id: str,
        kind: str,
        *,
        by: str = "",
        note: str = "",
        answer_ids: tuple[str, ...] = (),
    ) -> TemplateRecord:
        """Record one piece of evidence about a template, linked to the answers it came from."""
        self.get(template_id)
        evidence_id = uuid.uuid4().hex
        self._run(
            _ADD_EVIDENCE, id=template_id, evidence_id=evidence_id, kind=kind, by=by, note=note,
            at=_now(),
        )  # fmt: skip
        if answer_ids:
            self._run(_LINK_EVIDENCE_ANSWERS, evidence_id=evidence_id, answer_ids=list(answer_ids))
        if kind in NEGATIVE_EVIDENCE:
            self._run(_UNSERVE, id=template_id)
        return self.get(template_id)

    def get(self, template_id: str) -> TemplateRecord:
        rows = self._run(_TEMPLATES, graph=None, id=template_id)
        if not rows:
            raise RegistryError(f"no template with id {template_id!r}")
        return _record(rows[0], self._evidence(template_id).get(template_id, ()), "")

    def _evidence(self, template_id: str | None) -> dict[str, tuple[Evidence, ...]]:
        out: dict[str, list[Evidence]] = {}
        for row in self._run(_EVIDENCE, id=template_id):
            e = row["e"]
            out.setdefault(row["id"], []).append(
                Evidence(e["kind"], e.get("by") or "", e.get("note") or "", e["at"], e["id"])
            )
        return {key: tuple(value) for key, value in out.items()}

    def list(
        self, graph: str | None = None, *, include_proposed: bool = True, as_of: str = ""
    ) -> tuple[TemplateRecord, ...]:
        """Templates for one graph (or all), oldest first.

        `include_proposed=False` keeps only approved ones. `as_of` (an ISO time) keeps only
        templates that existed then, with the evidence and usage they had then, so a recorded
        question can be replayed against the registry as it was.
        """
        out = []
        evidence = self._evidence(None)
        for row in self._run(_TEMPLATES, graph=graph, id=None):
            record = _record(row, evidence.get(row["t"]["id"], ()), as_of)
            if as_of and record.at > as_of:
                continue
            if include_proposed or record.status == APPROVED:
                out.append(record)
        return tuple(out)

    def resting_on(self, decision_ids: tuple[str, ...]) -> tuple[str, ...]:
        """Ids of the templates registered from any of these decisions (e.g. a generation)."""
        if not decision_ids:
            return ()
        rows = self._run(_RESTING_ON, decision_ids=list(decision_ids))
        return tuple(row["id"] for row in rows)

    def impact(self, graph: str, name: str, kind: str | None = None) -> tuple[TemplateImpact, ...]:
        """Templates that depend on a schema element: a label, a relationship type or a
        property written "Owner.prop". A label or type also finds templates that use any of
        its properties."""
        out = []
        for row in self._run(_IMPACT, graph=graph, name=name, kind=kind):
            record = self.get(row["id"])
            out.append(
                TemplateImpact(
                    template_id=row["id"],
                    canonical_question=row["canonical"],
                    status=record.status,
                    via=tuple(sorted(row["via"])),
                    answers=row["answers"],
                    trust=record.trust,
                )
            )
        return tuple(out)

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
        "fixed": spec.fixed,
    }


def _record(row: dict[str, Any], evidence: tuple[Evidence, ...], as_of: str) -> TemplateRecord:
    t = row["t"]
    specs = tuple(ParameterSpec(**p) for p in json.loads(t["parameters"]))
    used_at = [at for at in row["used_at"] if at is not None]
    if as_of:
        evidence = tuple(e for e in evidence if e.at <= as_of)
        used_at = [at for at in used_at if at <= as_of]
    reuse = checked_reuses(evidence)
    trust = assess(evidence, reuse)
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
        status=APPROVED if at_least(trust.level, MEDIUM) else PROPOSED,
        proposed_by=t.get("proposed_by") or "",
        approved_by=trust.approved_by,
        approved_at=trust.approved_at,
        source_answer_id=t.get("source_answer_id"),
        source_decision_ids=tuple(t.get("source_decision_ids") or ()),
        at=t["at"],
        usage_count=len(used_at),
        reuse_count=reuse,
        evidence=evidence,
        trust=trust.level,
        trust_reasons=trust.reasons,
        reading=t.get("reading") or "",
    )
