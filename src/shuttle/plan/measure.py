"""Score compound answers against gold sub-lookups and key facts. Pure.

A gold item names the lookups a compound question needs (`subs`: shape id, parameters and
rows) and the key facts an answer must contain (`facts`: label, type, value). Scoring is
automatic only:

    exact set          the set of templates used equals the set of gold shapes
    exact instances    the same (shape, parameters) pairs, counted
    sub-lookup recall  gold lookups whose rows some answered step returned (as values)
    fact completeness  gold facts found in the bundle: as a cell of some step's rows
                       ("direct"), or also as a row count or a column sum ("derived")
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from shuttle.compare import lenient_rows, same_rows
from shuttle.contracts import Answer, QueryRows
from shuttle.plan.model import CompoundAnswer


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.01, 1e-6 * max(abs(a), abs(b)))


def _text(value: Any) -> str:
    return " ".join(str(value).lower().split())


def fact_found(fact: Mapping[str, Any], answer: CompoundAnswer) -> str:
    """ "direct" when the fact's value is a cell of an answered step, "derived" when it is a
    step's row count or the sum of one of its columns, "" when it is absent."""
    wanted_number = _number(fact["value"]) if fact.get("type") == "number" else None
    wanted_text = _text(fact["value"])
    derived = False
    for step in answer.steps:
        if not isinstance(step.outcome, Answer):
            continue
        rows = step.outcome.rows.rows
        for row in rows:
            for cell in row:
                if wanted_number is not None:
                    number = _number(cell)
                    if number is not None and _close(number, wanted_number):
                        return "direct"
                elif _text(cell) == wanted_text:
                    return "direct"
        if wanted_number is not None:
            if _close(float(len(rows)), wanted_number):
                derived = True
            for index in range(len(step.outcome.rows.columns)):
                numbers = [_number(row[index]) for row in rows]
                if (
                    numbers
                    and all(n is not None for n in numbers)
                    and _close(sum(numbers), wanted_number)
                ):
                    derived = True
    return "derived" if derived else ""


def _gold_rows(rows: Sequence[Mapping[str, Any]]) -> QueryRows:
    columns = tuple(rows[0]) if rows else ()
    return QueryRows(columns, tuple(tuple(row.get(c) for c in columns) for row in rows))


def _key(shape: str, params: Mapping[str, Any]) -> str:
    return json.dumps([shape, sorted((k, str(v)) for k, v in params.items())])


def score(
    item: Mapping[str, Any], answer: CompoundAnswer, shape_of: Mapping[str, str]
) -> dict[str, Any]:
    """One gold item against one answer. `shape_of` maps a template id to its gold shape id."""
    gold_subs = item.get("subs") or []
    gold_shapes = {sub["shape_id"] for sub in gold_subs}
    used: list[tuple[str, Mapping[str, Any]]] = []
    for step in answer.steps:
        outcome = step.outcome
        template = ""
        params: Mapping[str, Any] = {}
        if isinstance(outcome, Answer):
            template = outcome.template_id or outcome.query.template_id or ""
            params = outcome.query.params
        shape = shape_of.get(template or step.template_id, "")
        used.append((shape or f"?{step.ord}", params))
    answered = [s for s in answer.steps if isinstance(s.outcome, Answer)]
    matched = 0
    for sub in gold_subs:
        gold = _gold_rows(sub["rows"])
        for step in answered:
            got = step.outcome.rows
            if not gold.rows and not got.rows:
                same = shape_of.get(step.outcome.template_id, "") == sub["shape_id"] and _key(
                    "", step.outcome.query.params
                ) == _key("", sub["params"])
            else:
                same = same_rows(gold, got, ordered=False) or lenient_rows(gold, got)
            if same:
                matched += 1
                break
    facts = [fact_found(fact, answer) for fact in item.get("facts") or []]
    return {
        "id": item.get("id", ""),
        "kind": answer.kind,
        "method": answer.method,
        "gold_subs": len(gold_subs),
        "steps": len(answer.steps),
        "steps_answered": len(answered),
        "steps_from_registry": sum(1 for s in answered if s.reused),
        "exact_set": {shape for shape, _ in used} == gold_shapes,
        "exact_instances": Counter(_key(s, p) for s, p in used)
        == Counter(_key(sub["shape_id"], sub["params"]) for sub in gold_subs),
        "subs_matched": matched,
        "facts": len(facts),
        "facts_direct": sum(1 for f in facts if f == "direct"),
        "facts_found": sum(1 for f in facts if f),
        "complete": answer.complete,
        "cost_usd": answer.cost_usd,
        "decide_calls": dict(answer.model_calls).get("decide", 0),
        "generate_calls": dict(answer.model_calls).get("generate", 0),
        "notes": list(answer.notes),
    }


def summarise(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(results)
    if not n:
        return {"n": 0}

    def total(key: str) -> float:
        return sum(r[key] for r in results)

    latencies = sorted(r.get("latency_s", 0.0) for r in results)
    return {
        "n": n,
        "exact_set": total("exact_set") / n,
        "exact_instances": total("exact_instances") / n,
        "gold_subs": total("gold_subs"),
        "subs_matched": total("subs_matched") / max(1, total("gold_subs")),
        "steps": total("steps"),
        "steps_from_registry": total("steps_from_registry") / max(1, total("steps")),
        "gold_subs_from_registry": total("steps_from_registry") / max(1, total("gold_subs")),
        "facts": total("facts"),
        "facts_direct": total("facts_direct") / max(1, total("facts")),
        "facts_found": total("facts_found") / max(1, total("facts")),
        "all_facts_found": sum(1 for r in results if r["facts_found"] == r["facts"]) / n,
        "complete": total("complete") / n,
        "cost_per_question": total("cost_usd") / n,
        "decide_calls_per_question": total("decide_calls") / n,
        "generate_calls_per_question": total("generate_calls") / n,
        "latency_median_s": latencies[n // 2],
        "latency_p95_s": latencies[min(n - 1, int(0.95 * n))],
        "by_method": dict(Counter(f"{r['kind']}/{r['method']}" for r in results)),
    }
