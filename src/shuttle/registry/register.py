"""Register templates: from an externally supplied query, or from a recorded answer.

A template enters the registry only after the automatic checks pass: every label, relationship
type and property it names exists in the live schema, the query is read-only, and it runs with
the values it was written with. `approved_by`, when given, records positive evidence by that
approver ("agreement:<model>+<model>", "caller", or a person's or tool's name); without it the
template has no evidence yet, so its trust is low and it is not served by default.
"""

from __future__ import annotations

import dataclasses
import hashlib
import re
from collections.abc import Mapping
from typing import Any

from shuttle.contracts import (
    APPROVED,
    PROPOSED,
    CompiledQuery,
    QuerySource,
    QueryTemplate,
    SchemaSummary,
    TemplateRecord,
)
from shuttle.errors import RegistryError, StoreError
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP, TemplateStore
from shuttle.graph.store import Connection
from shuttle.registry.parse import ParsedQuery, describe, parse
from shuttle.targets import check_read_only, run_query
from shuttle.text import dates_in, numbers_in


def mentioned(value: Any, question: str) -> bool:
    """Does the question state this value? Text case-insensitively as a whole phrase, numbers
    as numbers, ISO dates as any date the question names, a list only when every item is
    stated. A boolean or a missing value is never stated."""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, list | tuple):
        return bool(value) and all(mentioned(v, question) for v in value)
    if isinstance(value, int | float):
        return any(float(n) == float(value) for n in numbers_in(question))
    text = str(value).strip()
    if not text:
        return False
    if re.match(r"\d{4}-\d{2}-\d{2}", text) and any(
        text.startswith(c.iso) for c in dates_in(question)
    ):
        return True
    return re.search(rf"(?<!\w){re.escape(text)}(?!\w)", question, re.I) is not None


def build_template(
    question: str,
    text: str,
    params: Mapping[str, Any],
    schema: SchemaSummary,
    *,
    literals: bool = False,
    description: str = "",
    source: QuerySource = QuerySource.HUMAN,
    fix_unmentioned: bool = False,
) -> tuple[TemplateRecord, ParsedQuery]:
    """A proposed TemplateRecord for a query, without touching any store (pure).

    `params` are the values the query was written with. `literals=True` also turns inline
    literals in comparisons, pattern maps and LIMIT into parameters. `fix_unmentioned` keeps
    every parameter whose value the question does not state as a constant of the template
    (`ParameterSpec.fixed`). Raises RegistryError when the query names something the schema
    does not have.
    """
    parsed = parse(text, dict(params), schema, literals=literals)
    if fix_unmentioned:
        fixed = tuple(
            dataclasses.replace(p, fixed=not mentioned(parsed.params.get(p.name), question))
            for p in parsed.parameters
        )
        parsed = dataclasses.replace(parsed, parameters=fixed)
    if parsed.unknown:
        raise RegistryError("the query uses " + ", ".join(parsed.unknown) + ", not in the schema")
    missing = [p.name for p in parsed.parameters if p.name not in parsed.params]
    if missing:
        raise RegistryError("no example value given for $" + ", $".join(missing))
    digest = hashlib.sha256(f"{schema.graph}\n{parsed.text}".encode()).hexdigest()[:24]
    template = QueryTemplate(
        id=digest,
        text=parsed.text,
        parameters=tuple((p.name, p.type) for p in parsed.parameters),
        target=schema.target,
        graph=schema.graph,
        schema_fingerprint=schema.fingerprint,
        description=description or describe(parsed),
        source=source,
        uses=(*parsed.labels, *parsed.relationship_types, *parsed.properties),
    )
    record = TemplateRecord(
        template=template,
        canonical_question=" ".join(question.split()),
        parameters=parsed.parameters,
        status=PROPOSED,
    )
    return record, parsed


def register_template(
    templates: TemplateStore,
    conn: Connection | Any,
    schema: SchemaSummary,
    question: str,
    text: str,
    params: Mapping[str, Any] | None = None,
    *,
    proposed_by: str,
    approved_by: str = "",
    literals: bool = False,
    description: str = "",
    source: QuerySource = QuerySource.HUMAN,
    source_answer_id: str | None = None,
    source_decision_ids: tuple[str, ...] = (),
    reading: str = "",
    timeout_s: int = 10,
    dry_run: bool = False,
    fix_unmentioned: bool = False,
) -> TemplateRecord:
    """Check a query against the graph and store it as a template. `conn` is the Relate
    connection of the graph being questioned, or a `shuttle.targets.Target` for another store.

    `proposed_by` says who or what wrote it ("generator:<model>", "grammar", a person).
    `approved_by`, when given, stores it as approved by that person or named approver;
    otherwise it is proposed and is not served until `TemplateStore.approve`. With `dry_run`
    the checks run and the record is returned but nothing is written.
    """
    record, parsed = build_template(
        question,
        text,
        params or {},
        schema,
        literals=literals,
        description=description,
        source=source,
        fix_unmentioned=fix_unmentioned,
    )
    check = check_read_only(conn, parsed.text, parsed.params)
    if not check.ok:
        raise RegistryError(f"the query is not a read-only query: {check.error}")
    try:
        compiled = CompiledQuery(parsed.text, parsed.params, schema.target)
        run_query(conn, compiled, timeout_s=timeout_s, row_cap=1)
    except StoreError as exc:
        raise RegistryError(f"the query does not run with its example values: {exc}") from None
    record = TemplateRecord(
        template=record.template,
        canonical_question=record.canonical_question,
        parameters=record.parameters,
        status=APPROVED if approved_by else PROPOSED,
        proposed_by=proposed_by,
        approved_by=approved_by,
        source_answer_id=source_answer_id,
        source_decision_ids=source_decision_ids,
        reading=reading,
    )
    if dry_run:
        return record
    kinds = {name: LABEL for name in parsed.labels}
    kinds.update({name: RELATIONSHIP for name in parsed.relationship_types})
    kinds.update({name: PROPERTY for name in parsed.properties})
    for name in parsed.properties:  # a property's owner may be a relationship type
        owner = name.rsplit(".", 1)[0]
        kinds.setdefault(owner, LABEL if schema.node(owner) is not None else RELATIONSHIP)
    return templates.add(record, kinds)


def register_from_answer(
    ledger: Ledger,
    templates: TemplateStore,
    conn: Connection | Any,
    schema: SchemaSummary,
    answer_id: str,
    *,
    proposed_by: str = "",
    approved_by: str = "",
    literals: bool = False,
    description: str = "",
    reading: str = "",
    timeout_s: int = 10,
    dry_run: bool = False,
) -> TemplateRecord:
    """Turn a recorded answer's query into a template, keeping its provenance.

    The template points back at the answer and at the decisions (or generation) that produced
    the query. `proposed_by` defaults to the query's source ("grammar", "generated", ...).
    A value the answered question does not state stays a constant of the template.
    """
    answer = ledger.get_answer(answer_id)
    if answer.query_id is None:
        raise RegistryError(f"answer {answer_id} was a refusal: there is no query to register")
    query = ledger.get_query(answer.query_id)
    if query.template_id:
        raise RegistryError(f"answer {answer_id} already came from template {query.template_id}")
    return register_template(
        templates,
        conn,
        schema,
        answer.question_text,
        query.text,
        query.params,
        proposed_by=proposed_by or str(query.source),
        approved_by=approved_by,
        literals=literals,
        description=description,
        source=query.source,
        source_answer_id=answer.id,
        source_decision_ids=query.decision_ids,
        reading=reading or answer.reading,
        timeout_s=timeout_s,
        dry_run=dry_run,
        fix_unmentioned=True,
    )
