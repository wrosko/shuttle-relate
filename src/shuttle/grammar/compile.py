"""The compiler: a pure function from a Plan (plus the schema it was made against) to Cypher.

Labels, relationship types and property names come from the schema and are checked against it;
every value is a parameter. Temporal values are passed as ISO strings and converted in the
query with `date($v)`, `localdatetime($v)` or `datetime($v)` to match the property's type.
"""

from __future__ import annotations

import re
from typing import Any

from shuttle.contracts import CompiledQuery, PropertyInfo, QuerySource, SchemaSummary
from shuttle.errors import GrammarError
from shuttle.grammar.plan import (
    AGGREGATES,
    ANY,
    IN,
    NUMERIC_TYPES,
    OPERATORS,
    OUT,
    TEMPORAL_CAST,
    Plan,
    Step,
)

_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def steps_from(schema: SchemaSummary, label: str) -> tuple[Step, ...]:
    """Every hop the schema allows from a node with this label, in a stable order."""
    out: list[Step] = []
    for rel in schema.relationships:
        for start, end in rel.endpoints:
            if start == label:
                out.append(Step(rel.type, OUT, end))
            if end == label:
                out.append(Step(rel.type, IN, start))
            if start == end == label:
                out.append(Step(rel.type, ANY, end))
    return tuple(dict.fromkeys(out))


def path_variables(plan: Plan) -> tuple[tuple[tuple[str, str], ...], tuple[tuple[str, str], ...]]:
    """((node variable, label), ...), ((relationship variable, type), ...) for a plan."""
    nodes = [("n0", plan.start)] + [(f"n{i}", s.to_label) for i, s in enumerate(plan.steps, 1)]
    rels = [(f"r{i}", s.rel_type) for i, s in enumerate(plan.steps, 1)]
    return tuple(nodes), tuple(rels)


def properties_on_path(schema: SchemaSummary, plan: Plan) -> dict[str, tuple[str, PropertyInfo]]:
    """Property ref ("n0.name") -> (owner label or type, property), nodes first."""
    nodes, rels = path_variables(plan)
    out: dict[str, tuple[str, PropertyInfo]] = {}
    for variable, label in nodes:
        node = schema.node(label)
        for prop in node.properties if node else ():
            out[f"{variable}.{prop.name}"] = (label, prop)
    for variable, rel_type in rels:
        rel = schema.relationship(rel_type)
        for prop in rel.properties if rel else ():
            out[f"{variable}.{prop.name}"] = (rel_type, prop)
    return out


def path_text(plan: Plan) -> str:
    """The MATCH pattern, e.g. (n0:Person)-[r1:ACTED_IN]->(n1:Movie)."""
    text = f"(n0:{_name(plan.start)})"
    for index, step in enumerate(plan.steps, 1):
        rel = f"[r{index}:{_name(step.rel_type)}]"
        arrow = {OUT: f"-{rel}->", IN: f"<-{rel}-", ANY: f"-{rel}-"}[step.direction]
        text += f"{arrow}(n{index}:{_name(step.to_label)})"
    return text


def compile_plan(plan: Plan, schema: SchemaSummary) -> CompiledQuery:
    """Cypher for a plan. Raises GrammarError when the plan does not fit the schema."""
    _check_path(plan, schema)
    props = properties_on_path(schema, plan)
    nodes, _ = path_variables(plan)
    params: dict[str, Any] = {}

    conditions = []
    for index, flt in enumerate(plan.filters, 1):
        if flt.ref not in props:
            raise GrammarError(f"filter property {flt.ref} is not on the path")
        if flt.operator not in OPERATORS:
            raise GrammarError(f"unknown operator {flt.operator!r}")
        prop = props[flt.ref][1]
        name = f"v{index}"
        params[name] = flt.value
        left = _ref(flt.ref)
        if flt.operator == "contains":
            if prop.type != "STRING":
                raise GrammarError(f"contains needs a text property, {flt.ref} is {prop.type}")
            conditions.append(f"toLower({left}) CONTAINS toLower(${name})")
            continue
        cast = TEMPORAL_CAST.get(prop.type)
        right = f"{cast}(${name})" if cast else f"${name}"
        conditions.append(f"{left} {OPERATORS[flt.operator]} {right}")
    where = f" WHERE {' AND '.join(conditions)}" if conditions else ""

    if plan.aggregate not in AGGREGATES:
        raise GrammarError(f"unknown aggregate {plan.aggregate!r}")
    if plan.order not in ("none", "asc", "desc"):
        raise GrammarError(f"unknown order {plan.order!r}")
    if plan.answer is not None and plan.answer not in props:
        raise GrammarError(f"answer property {plan.answer} is not on the path")
    direction = "DESC" if plan.order == "desc" else "ASC"
    limit = ""
    if plan.limit is not None:
        if plan.limit <= 0:
            raise GrammarError("limit must be positive")
        params["limit"] = int(plan.limit)
        limit = " LIMIT $limit"

    text = f"MATCH {path_text(plan)}{where}"
    if plan.aggregate == "none":
        if plan.answer is None:
            raise GrammarError("a plan without an aggregate needs an answer property")
        answer = _ref(plan.answer)
        if plan.order == "none":
            text += f" RETURN DISTINCT {answer} AS answer{limit}"
        elif plan.order_by in (None, plan.answer):
            text += f" RETURN DISTINCT {answer} AS answer ORDER BY answer {direction}{limit}"
        else:
            if plan.order_by not in props:
                raise GrammarError(f"order property {plan.order_by} is not on the path")
            text += (
                f" WITH DISTINCT {answer} AS answer, {_ref(plan.order_by)} AS sort_key"
                f" ORDER BY sort_key {direction}, answer{limit} RETURN answer"
            )
    else:
        value = _aggregate(plan, props, {variable for variable, _ in nodes})
        if plan.answer is None:
            text += f" RETURN {value} AS value"
        else:
            text += f" RETURN {_ref(plan.answer)} AS answer, {value} AS value"
            if plan.order != "none":
                if plan.order_by in (None, "aggregate"):
                    text += f" ORDER BY value {direction}, answer"
                elif plan.order_by == plan.answer:
                    text += f" ORDER BY answer {direction}"
                else:
                    raise GrammarError("a grouped aggregate orders by the aggregate or the group")
            text += limit
    return CompiledQuery(text=text, params=params, source=QuerySource.GRAMMAR)


def _aggregate(plan: Plan, props: dict[str, tuple[str, PropertyInfo]], node_vars: set[str]) -> str:
    target = plan.aggregate_target
    if plan.aggregate == "count":
        if target not in node_vars:
            raise GrammarError(f"count needs a node on the path, got {target!r}")
        return f"count(DISTINCT {target})"
    if target not in props:
        raise GrammarError(f"{plan.aggregate} needs a property on the path, got {target!r}")
    prop = props[target][1]
    orderable = NUMERIC_TYPES | set(TEMPORAL_CAST)
    allowed = NUMERIC_TYPES if plan.aggregate in ("avg", "sum") else orderable
    if prop.type not in allowed:
        raise GrammarError(f"{plan.aggregate} cannot be applied to {target} ({prop.type})")
    return f"{plan.aggregate}({_ref(target)})"


def _check_path(plan: Plan, schema: SchemaSummary) -> None:
    if schema.node(plan.start) is None:
        raise GrammarError(f"the graph has no label {plan.start!r}")
    current = plan.start
    for step in plan.steps:
        if step not in steps_from(schema, current):
            raise GrammarError(f"the schema has no step {step.key} from {current}")
        current = step.to_label


def _name(identifier: str) -> str:
    """A schema identifier as Cypher: plain when possible, backtick-quoted otherwise."""
    return identifier if _PLAIN.match(identifier) else "`" + identifier.replace("`", "``") + "`"


def _ref(ref: str) -> str:
    variable, _, prop = ref.partition(".")
    return f"{variable}.{_name(prop)}"
