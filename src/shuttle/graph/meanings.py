"""Definitions in the memory graph, and the samples a describer reads them from.

A definition says what something means: a schema element or one of its coded values (a field
meaning, kind label | relationship | property), a business term such as "active customer"
(kind "term", set by a named person or agent) or the reading a caller chose for a question
writers disagreed on (kind "reading"). All are `:Definition` nodes; field meanings also carry
`:Meaning`.

    (:Definition {id, graph, key, kind, name, value, text, confidence, source, model, by, at,
               current, stale, profile, uses, uses_shown, example, example_shown})
        -[:MEANING_OF]->(:SchemaElement)        the element a field meaning explains
        -[:READS]->(:SchemaElement)             the elements a term or reading is defined over
        -[:SET_BY {at}]->(:Caller {id})         who set it (a caller id, or the describer model)
        -[:SUPERSEDES]->(:Definition)           a re-draft or a correction; nothing is deleted
        -[:DRAFTED_BY]->(:Decision)             the recorded describer call
    (:Template)-[:RELIES_ON]->(:Definition)     an approved query that used it
    (:MeaningEvidence {id, kind, note, detail, by, at})-[:SUPPORTS]->(:Definition)
    (:MeaningEvidence)-[:FROM_TEMPLATE]->(:Template)   usage: the approved query that used it

"What rests on our definition of active customer, and who set it" is one statement
(`_RESTS_ON`).

`value` is "" for the element's own meaning and the stored value for a coded value's meaning.
A meaning that a person or the calling agent recorded (`source` other than "drafted") is never
replaced by a draft. Every value is a parameter; labels and types read from the data graph
travel as parameters too (`MATCH (x:$($label))`).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Sequence
from typing import Any

import relate

from shuttle.contracts import EVIDENCE_CORRECTION, SchemaNotes
from shuttle.errors import LedgerError, StoreError
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, element_key
from shuttle.graph.store import Connection, plain
from shuttle.meanings.model import (
    CORRECTED,
    DRAFTED,
    EVIDENCE_CORRECTED,
    EVIDENCE_PROFILE,
    EVIDENCE_PROFILE_CHANGED,
    EVIDENCE_SET,
    READING,
    TERM,
    MeaningDraft,
    MeaningEvidence,
    MeaningRecord,
    Use,
    fingerprint,
    one_line,
)

CORRECTION_BY = "meaning-correction"
USE_STEP, USE_CAP = 0.05, 0.95  # an approved use lifts a meaning's confidence, up to the cap
CHOSEN_STEP, NOT_CHOSEN_STEP = 0.1, -0.05

# ---- samples from the data graph (read-only)
_NODE_ROWS = "MATCH (x:$($label)) RETURN properties(x) AS p LIMIT $limit"
_REL_ROWS = "MATCH ()-[r:$($type)]->() RETURN properties(r) AS p LIMIT $limit"
_REL_SHAPE = """
MATCH (a:$($start))-[r:$($type)]->(b:$($end))
RETURN count(r) AS n, count(DISTINCT a) AS starts, count(DISTINCT b) AS ends
"""

# ---- the memory graph
_INDEXES = (
    "CREATE INDEX meaning_id IF NOT EXISTS FOR (m:Meaning) ON (m.id)",
    "CREATE INDEX meaning_key IF NOT EXISTS FOR (m:Meaning) ON (m.key)",
    "CREATE INDEX definition_key IF NOT EXISTS FOR (m:Definition) ON (m.key)",
    "CREATE INDEX definition_id IF NOT EXISTS FOR (m:Definition) ON (m.id)",
)
_ELEMENT = """
MERGE (e:SchemaElement {key: $key})
ON CREATE SET e.graph = $graph, e.kind = $kind, e.name = $name
"""
_STANDING = """
MATCH (m:Definition {key: $key, value: $value, current: true})
RETURN m.id AS id, m.source AS source, m.text AS text
"""
_RETIRE = "MATCH (m:Definition {id: $id}) SET m.current = false, m.retired_at = $at"
_CREATE = """
MATCH (e:SchemaElement {key: $key})
CREATE (m:Meaning:Definition)-[:MEANING_OF]->(e)
SET m = $props
"""
_CREATE_TERM = "CREATE (m:Definition) SET m = $props"
_READS = """
MATCH (m:Definition {id: $id})
MATCH (e:SchemaElement {graph: $graph}) WHERE e.name IN $names
CREATE (m)-[:READS]->(e)
RETURN e.name AS name
"""
_SET_BY = """
MATCH (m:Definition {id: $id})
MERGE (c:Caller {id: $by})
CREATE (m)-[:SET_BY {at: $at}]->(c)
"""
_RELIES_ON = """
MATCH (t:Template {id: $template}), (m:Definition {id: $id})
MERGE (t)-[:RELIES_ON]->(m)
"""
# Everything that rests on a definition, and who set it: the elements it reads, the stored
# templates that rely on it (recorded when they were approved, or because they use an element
# it is defined over), the answers served from those, the plans that used them, and every
# definition it replaced with who had set that.
_RESTS_ON = """
MATCH (d:Definition {graph: $graph, name: $name, value: $value, current: true})
OPTIONAL MATCH (d)-[s:SET_BY]->(who:Caller)
RETURN d.id AS id, d.kind AS kind, d.name AS name, d.value AS value, d.text AS text,
  d.source AS source, d.confidence AS confidence, who.id AS set_by, s.at AS set_at,
  COLLECT { MATCH (d)-[:MEANING_OF|READS]->(e:SchemaElement) RETURN e.name ORDER BY e.name }
    AS reads,
  COLLECT { MATCH (t:Template)
            WHERE EXISTS { (t)-[:RELIES_ON]->(d) }
               OR EXISTS { (t)-[:USES]->(:SchemaElement)<-[:READS]-(d) }
            RETURN {template: t.id, question: t.canonical,
                    answers: COUNT { (t)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(:Answer) }}
            ORDER BY t.id } AS templates,
  COLLECT { MATCH (t:Template)<-[:INSTANCE_OF]-(:Query)<-[:FROM_QUERY]-(a:Answer)
                  <-[:ANSWERED_BY]-(:Step)<-[:HAS_STEP]-(p:Plan)
            WHERE EXISTS { (t)-[:RELIES_ON]->(d) }
               OR EXISTS { (t)-[:USES]->(:SchemaElement)<-[:READS]-(d) }
            RETURN DISTINCT p.id } AS plans,
  COLLECT { MATCH path = (d)-[:SUPERSEDES]->+(old:Definition)
            OPTIONAL MATCH (old)-[:SET_BY]->(c:Caller)
            RETURN {text: old.text, set_by: c.id, at: old.at, source: old.source}
            ORDER BY length(path) } AS replaced
"""
_SUPERSEDE = """
MATCH (new:Definition {id: $new}), (old:Definition {id: $old})
CREATE (new)-[:SUPERSEDES]->(old)
"""
_DRAFTED_BY = """
MATCH (m:Meaning {id: $id}), (d:Decision {id: $decision})
CREATE (m)-[:DRAFTED_BY]->(d)
"""
_EVIDENCE = """
MATCH (m:Definition {id: $id})
CREATE (ev:MeaningEvidence {id: $evidence, kind: $kind, note: $note, detail: $detail, by: $by,
                            at: $at})-[:SUPPORTS]->(m)
"""
_EVIDENCE_TEMPLATE = """
MATCH (ev:MeaningEvidence {id: $evidence}), (t:Template {id: $template})
CREATE (ev)-[:FROM_TEMPLATE]->(t)
"""
_FIELDS = """m.id AS id, m.graph AS graph, m.kind AS kind, m.name AS name, m.value AS value,
       m.text AS text, m.confidence AS confidence, m.source AS source, m.model AS model,
       m.by AS by, m.at AS at, m.current AS current, m.stale AS stale, m.uses AS uses,
       m.uses_shown AS uses_shown, m.example_shown AS example_shown"""
_LIST = f"""
MATCH (m:Definition {{graph: $graph, current: true}})
RETURN {_FIELDS}
ORDER BY kind, name, value
"""
_ONE = f"""
MATCH (m:Definition {{graph: $graph, name: $name, value: $value, current: true}})
RETURN {_FIELDS},
  COLLECT {{ MATCH (ev:MeaningEvidence)-[:SUPPORTS]->(m)
            OPTIONAL MATCH (ev)-[:FROM_TEMPLATE]->(t:Template)
            RETURN {{kind: ev.kind, note: ev.note, by: ev.by, at: ev.at, template: t.id}}
            ORDER BY ev.at }} AS evidence,
  COLLECT {{ MATCH p = (m)-[:SUPERSEDES]->+(old:Meaning)
            RETURN old.text ORDER BY length(p) }} AS replaces
"""
_USED = """
MATCH (m:Meaning {id: $id})
SET m.uses = m.uses + $count,
    m.example = CASE m.example WHEN '' THEN $example ELSE m.example END,
    m.confidence = CASE
      WHEN m.source <> 'drafted' THEN m.confidence
      WHEN m.confidence + $step > $cap THEN (CASE WHEN m.confidence > $cap THEN m.confidence
                                              ELSE $cap END)
      WHEN m.confidence + $step < 0.05 THEN 0.05
      ELSE m.confidence + $step END
"""
_PENDING = """
MATCH (m:Meaning {graph: $graph, current: true}) WHERE m.uses <> m.uses_shown
RETURN count(m) AS meanings, sum(m.uses - m.uses_shown) AS uses
"""
_CONSOLIDATE = """
MATCH (m:Meaning {graph: $graph, current: true}) WHERE m.uses <> m.uses_shown
SET m.uses_shown = m.uses, m.example_shown = m.example
RETURN count(m) AS n
"""
_PROFILED = """
MATCH (m:Meaning {graph: $graph, current: true, stale: false}) WHERE m.profile <> ''
RETURN m.id AS id, m.key AS key, m.name AS name, m.value AS value, m.profile AS profile
"""
_STALE = "MATCH (m:Meaning {id: $id}) SET m.stale = true"
# A corrected meaning demotes the templates that used the element while the old meaning
# stood: the same reach as `impact` (a property, or any property of a label or type).
_RELIED = """
MATCH (e:SchemaElement {graph: $graph, name: $name})
MATCH (e)<-[:PROPERTY_OF]-{0,1}(:SchemaElement)<-[:USES]-(t:Template)
WHERE t.at >= $since
WITH DISTINCT t
CREATE (:Evidence {id: randomUUID(), kind: $kind, by: $by, at: $at, note: $note})-[:ABOUT]->(t)
REMOVE t:Servable
RETURN t.id AS template, t.canonical AS question
ORDER BY template
"""
# What `why` shows for an answer: how each schema element its template uses was read (the
# template it was served from, or the one registered from it when writers agreed).
_WHY = """
MATCH (t:Template)
WHERE t.source_answer_id = $answer_id
   OR EXISTS { (:Answer {id: $answer_id})-[:FROM_QUERY]->(:Query)-[:INSTANCE_OF]->(t) }
MATCH (t)-[:USES]->(e:SchemaElement)<-[:MEANING_OF]-(m:Meaning {current: true})
RETURN e.name AS name, m.value AS value, m.text AS text, m.confidence AS confidence,
       m.source AS source, m.stale AS stale,
       COLLECT { MATCH (ev:MeaningEvidence)-[:SUPPORTS]->(m)
                 RETURN ev.kind + ': ' + ev.note ORDER BY ev.at LIMIT 3 } AS because
ORDER BY name, value
"""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="microseconds")


def sample_rows(conn: Connection, kind: str, name: str, limit: int = 2000) -> list[dict[str, Any]]:
    """Property maps of up to `limit` nodes of a label, or relationships of a type."""
    statement = _NODE_ROWS if kind == LABEL else _REL_ROWS
    key = "label" if kind == LABEL else "type"
    try:
        rows = conn.execute(statement, {key: name, "limit": limit}).data()
    except relate.Error as exc:
        raise StoreError(f"could not sample {name}: {exc}") from None
    return [{k: plain(v) for k, v in row["p"].items()} for row in rows]


def relationship_shape(conn: Connection, rel_type: str, start: str, end: str) -> dict[str, int]:
    """How many relationships of the type join the two labels, from how many distinct start
    nodes and to how many distinct end nodes."""
    try:
        rows = conn.execute(_REL_SHAPE, {"type": rel_type, "start": start, "end": end}).data()
    except relate.Error as exc:
        raise StoreError(f"could not profile {rel_type}: {exc}") from None
    return dict(rows[0]) if rows else {"n": 0, "starts": 0, "ends": 0}


class MeaningStore:
    """Reads and writes meanings on a memory store's connection (`Ledger.conn`)."""

    def __init__(self, conn: Connection, *, read_only: bool = False):
        self.conn = conn
        self.read_only = read_only
        if not read_only:
            for statement in _INDEXES:
                self._run(statement)

    def _run(self, statement: str, **params: Any) -> list[dict[str, Any]]:
        try:
            return self.conn.execute(statement, params).data()
        except relate.Error as exc:
            raise LedgerError(f"meaning statement failed: {exc}") from None

    # ---------------------------------------------------------------- writing

    def _add(
        self, graph: str, draft: MeaningDraft, source: str, model: str, by: str, at: str,
        evidence_kind: str,
    ) -> tuple[str, dict[str, Any] | None] | None:  # fmt: skip
        """Store one meaning as the current one for its element (and value). Returns the new
        id and the meaning it superseded; None when a draft met a meaning that outranks it."""
        if draft.kind not in (LABEL, RELATIONSHIP, PROPERTY):
            raise LedgerError(f"unknown schema element kind {draft.kind!r}")
        key = element_key(graph, draft.kind, draft.name)
        self._run(_ELEMENT, key=key, graph=graph, kind=draft.kind, name=draft.name)
        standing = self._run(_STANDING, key=key, value=draft.value)
        if source == DRAFTED and any(old["source"] != DRAFTED for old in standing):
            return None
        new_id = uuid.uuid4().hex
        self._run(
            _CREATE,
            key=key,
            props={
                "id": new_id, "graph": graph, "key": key, "kind": draft.kind, "name": draft.name,
                "value": draft.value, "text": one_line(draft.text),
                "confidence": float(draft.confidence), "source": source, "model": model,
                "by": by, "at": at, "current": True, "stale": False, "profile": draft.profile,
                "uses": 0, "uses_shown": 0, "example": "", "example_shown": "",
            },
        )  # fmt: skip
        self._run(_SET_BY, id=new_id, by=by or model or "unknown", at=at)
        for old in standing:
            self._run(_RETIRE, id=old["id"], at=at)
            self._run(_SUPERSEDE, new=new_id, old=old["id"])
        self._run(_EVIDENCE, id=new_id, evidence=uuid.uuid4().hex, kind=evidence_kind,
                  note=one_line(draft.because, 400), detail=one_line(draft.evidence, 600),
                  by=by or model, at=at)  # fmt: skip
        return new_id, (standing[0] if standing else None)

    def draft(
        self, graph: str, drafts: Sequence[MeaningDraft], *, model: str, decision_id: str = ""
    ) -> int:
        """Store drafted meanings; each replaces an earlier draft for the same element (or
        coded value) and is skipped where a person or caller recorded one. Returns how many
        were stored."""
        at = _now()
        stored = 0
        for draft in drafts:
            added = self._add(graph, draft, DRAFTED, model, "", at, EVIDENCE_PROFILE)
            if added is None:
                continue
            stored += 1
            if decision_id:
                self._run(_DRAFTED_BY, id=added[0], decision=decision_id)
        return stored

    def correct(
        self, graph: str, kind: str, name: str, text: str, *, value: str = "",
        by: str = "caller", note: str = "", demote: bool = True,
    ) -> dict[str, Any]:  # fmt: skip
        """Replace an element's (or coded value's) meaning with the caller's. The old meaning
        is superseded, not deleted. With `demote`, every template that used the element since
        the old meaning was recorded gets correction evidence and stops being served, so the
        next ask is written again under the corrected meaning. Returns the old text and the
        demoted templates."""
        at = _now()
        draft = MeaningDraft(kind, name, text, 1.0, note or f"recorded by {by}", value)
        new_id, old = self._add(graph, draft, CORRECTED, "", by, at, EVIDENCE_CORRECTED)  # type: ignore[misc]
        demoted: list[dict[str, Any]] = []
        if demote and old is not None:
            since = self._run("MATCH (m:Meaning {id: $id}) RETURN m.at AS at", id=old["id"])
            demoted = self._run(
                _RELIED, graph=graph, name=name, since=since[0]["at"], kind=EVIDENCE_CORRECTION,
                by=CORRECTION_BY, at=at,
                note=f"the meaning of {name}{f' = {value}' if value else ''} was corrected",
            )  # fmt: skip
        return {"id": new_id, "replaced": old["text"] if old else None, "demoted": demoted}

    def define(
        self, graph: str, name: str, text: str, *, reads: Sequence[str] = (), by: str,
        kind: str = TERM, note: str = "", template_id: str = "",
    ) -> dict[str, Any]:  # fmt: skip
        """Set what a business term means ("active customer"), or record the reading a caller
        chose for a question (`kind` "reading"). `reads` are the schema elements it is defined
        over (unknown names are returned, not linked); `template_id` a stored query that
        relies on it. An earlier definition of the same name is superseded, not deleted."""
        if kind not in (TERM, READING):
            raise LedgerError(f"unknown definition kind {kind!r}")
        name = one_line(name, 200)
        if not name or not one_line(text):
            raise LedgerError("a definition needs a name and a text")
        at = _now()
        key = element_key(graph, kind, name.lower())
        standing = self._run(_STANDING, key=key, value="")
        new_id = uuid.uuid4().hex
        self._run(
            _CREATE_TERM,
            props={
                "id": new_id, "graph": graph, "key": key, "kind": kind, "name": name,
                "value": "", "text": one_line(text, 400), "confidence": 1.0, "source": "caller",
                "model": "", "by": by, "at": at, "current": True, "stale": False, "profile": "",
                "uses": 0, "uses_shown": 0, "example": "", "example_shown": "",
            },
        )  # fmt: skip
        linked = [r["name"] for r in self._run(_READS, id=new_id, graph=graph, names=list(reads))]
        self._run(_SET_BY, id=new_id, by=by, at=at)
        for old in standing:
            self._run(_RETIRE, id=old["id"], at=at)
            self._run(_SUPERSEDE, new=new_id, old=old["id"])
        self._run(_EVIDENCE, id=new_id, evidence=uuid.uuid4().hex, kind=EVIDENCE_SET,
                  note=one_line(note or f"set by {by}", 400), detail="", by=by, at=at)  # fmt: skip
        if template_id:
            self._run(_RELIES_ON, template=template_id, id=new_id)
        return {
            "id": new_id, "replaced": standing[0]["text"] if standing else None,
            "reads": linked, "unknown": sorted(set(reads) - set(linked)),
        }  # fmt: skip

    def rests_on(self, graph: str, name: str, value: str = "") -> dict[str, Any] | None:
        """What rests on a definition and who set it (one statement: `_RESTS_ON`). `name` is
        a term, a question whose reading was chosen, or a schema element."""
        rows = self._run(_RESTS_ON, graph=graph, name=name, value=value)
        return rows[0] if rows else None

    def record_uses(
        self, graph: str, uses: Sequence[Use], *, template_id: str, question: str, by: str,
        kind: str, step: float = USE_STEP,
    ) -> int:  # fmt: skip
        """An approved query used these elements: add usage evidence to each element's
        current meaning (and to a coded value's), count the use and move the confidence by
        `step`. Elements without a recorded meaning are skipped. Returns the evidence count."""
        at = _now()
        done = 0
        for use in uses:
            element = self._kind_of(graph, use.name)
            if element is None:
                continue
            key = element_key(graph, element, use.name)
            for value in dict.fromkeys(["", use.value]):
                for standing in self._run(_STANDING, key=key, value=value):
                    evidence_id = uuid.uuid4().hex
                    self._run(_EVIDENCE, id=standing["id"], evidence=evidence_id, kind=kind,
                              note=one_line(f"{use.note or 'used'}: {question}", 300),
                              detail="",
                              by=by, at=at)  # fmt: skip
                    if template_id:
                        self._run(_EVIDENCE_TEMPLATE, evidence=evidence_id, template=template_id)
                        if step > 0:
                            self._run(_RELIES_ON, template=template_id, id=standing["id"])
                    self._run(_USED, id=standing["id"], count=1 if step > 0 else 0,
                              example=one_line(question, 120), step=step, cap=USE_CAP)  # fmt: skip
                    done += 1
        return done

    def _kind_of(self, graph: str, name: str) -> str | None:
        rows = self._run(
            "MATCH (e:SchemaElement {graph: $graph, name: $name}) RETURN e.kind AS kind LIMIT 1",
            graph=graph, name=name,
        )  # fmt: skip
        return rows[0]["kind"] if rows else None

    def pending(self, graph: str) -> int:
        """Uses recorded since prompts last showed them."""
        rows = self._run(_PENDING, graph=graph)
        return int(rows[0]["uses"] or 0) if rows else 0

    def consolidate(self, graph: str) -> int:
        """Let prompts show the usage recorded so far (the count and one example question per
        element). Returns how many meanings changed what they show."""
        return int(self._run(_CONSOLIDATE, graph=graph)[0]["n"])

    def mark_stale(
        self, graph: str, elements: Sequence[dict[str, Any]], *, dry_run: bool = False
    ) -> list[str]:
        """Compare each profiled meaning with the live element's sampled values (`elements`
        from `graph.drift.live_elements` or a target's own); a meaning whose values changed
        is marked stale with evidence. Returns the names marked."""
        live = {e["key"]: fingerprint(e.get("values") or ()) for e in elements}
        at = _now()
        marked = []
        for row in self._run(_PROFILED, graph=graph):
            now = live.get(row["key"])
            if now is None or now == row["profile"]:
                continue
            marked.append(row["name"] + (f" = {row['value']}" if row["value"] else ""))
            if dry_run:
                continue
            self._run(_STALE, id=row["id"])
            self._run(_EVIDENCE, id=row["id"], evidence=uuid.uuid4().hex,
                      kind=EVIDENCE_PROFILE_CHANGED,
                      note="the property's stored values differ from those the meaning was "
                           "read from", detail="", by="schema-drift", at=at)  # fmt: skip
        return sorted(set(marked))

    # ---------------------------------------------------------------- reading

    def list(self, graph: str) -> tuple[MeaningRecord, ...]:
        return tuple(_record(row) for row in self._run(_LIST, graph=graph))

    def get(self, graph: str, name: str, value: str = "") -> MeaningRecord | None:
        rows = self._run(_ONE, graph=graph, name=name, value=value)
        return _record(rows[0]) if rows else None

    def why(self, answer_id: str) -> list[dict[str, Any]]:
        """How each schema element behind an answer was read, with up to three reasons."""
        return self._run(_WHY, answer_id=answer_id)

    def notes(self, graph: str) -> SchemaNotes:
        """Current meanings as schema notes: each element's description (with its coded
        values listed) and the value notes used when a parameter is filled."""
        tables: dict[str, dict[str, str]] = {LABEL: {}, RELATIONSHIP: {}, PROPERTY: {}}
        values: dict[str, dict[str, str]] = {}
        drafted = False
        records = self.list(graph)
        terms = {r.name: r.text for r in records if r.kind == TERM}
        for record in records:
            if record.value:
                values.setdefault(record.name, {})[record.value] = record.shown()
        for record in records:
            if record.value or record.kind not in tables:
                continue
            drafted = drafted or record.source == DRAFTED
            tables[record.kind][record.name] = record.shown()
        for name, codes in values.items():
            listed = ", ".join(f'"{value}" = {text}' for value, text in codes.items())
            base = tables[PROPERTY].get(name, "")
            tables[PROPERTY][name] = f"{base}; values: {listed}" if base else f"values: {listed}"
            drafted = True
        return SchemaNotes(
            tables[LABEL], tables[RELATIONSHIP], tables[PROPERTY], values, drafted, terms
        )


def _record(row: dict[str, Any]) -> MeaningRecord:
    return MeaningRecord(
        id=row["id"], graph=row["graph"], kind=row["kind"], name=row["name"], text=row["text"],
        value=row["value"] or "", confidence=float(row["confidence"]), source=row["source"],
        model=row["model"] or "", by=row["by"] or "", at=row["at"], current=bool(row["current"]),
        stale=bool(row["stale"]), uses=int(row["uses"] or 0),
        uses_shown=int(row["uses_shown"] or 0), example_shown=row["example_shown"] or "",
        evidence=tuple(
            MeaningEvidence(e["kind"], e["note"] or "", e["by"] or "", e["at"],
                            e.get("template") or "")
            for e in row.get("evidence") or ()
        ),
        replaces=tuple(row.get("replaces") or ()),
    )  # fmt: skip
