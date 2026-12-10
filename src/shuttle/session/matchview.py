"""How an `ask` step found its stored query, as stages for the page.

Pure functions over a `Step` and plain data. Every stage comes from what was recorded while
the step ran (`Step.observed`, `shuttle.matchlog`; the step's own statements) and from the
ledger's decision records the session reads outside the step's trace. A stage with nothing
recorded behind it is left out; nothing is re-run or reconstructed afterwards.

A stage is a dict: `key`, `label` (two to four words), `fact` (one line), optionally
`statement` (the Relate statement text that ran) and fields of its own:

    search  how ("search" | "repeat" | "all"), candidates [{id, question, rank, score, arms,
            via}], embedder, vector_kind, arms, purpose, repeat ("asked" | "canonical"),
            seen (stored queries the decision model was shown), ms
    judge   p, model, choice, method, seen, runner_up {id, question, p}
    values  values [{name, value, how ("from the question" | "kept as stored" | "repeat"),
            p, taught}]
    run     rows, ms, statement
    check   ran, p, passed, below, min, model, reason
    path    statement, features, ms (only with `why`)

A `find` step (a stored conclusion) has stages of its own, `target` "conclusions": search
(the conclusion search statement, its arms and candidates), judge (`finding_fits`: p, model,
or "same words" with no call), fresh (its queries run again: status, checks, changed) and
serve (the conclusion was returned as current). Judge, values, check and fresh carry
`recorded`: [name, value] pairs of the decision or check as recorded, for the page to open.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from shuttle.graph.trace import Statement, headline
from shuttle.matchlog import (
    CHECK,
    CONCLUSION_SEARCH,
    DECISION,
    FINDING_FIT,
    FRESHNESS,
    MATCH_SHORTLIST,
    REPEAT,
    SHORTLIST,
    Event,
    SearchRun,
)
from shuttle.session.model import Step

TOP = 3  # candidates shown
NONE = "none"  # the template decision's "none of the templates" option
PATH_FEATURES = ("shortest path", "variable-length path")


def _events(step: Step, kind: str) -> list[Event]:
    return [r for r in step.observed if isinstance(r, Event) and r.kind == kind]


def searches(step: Step, purpose: str = "") -> list[SearchRun]:
    """The search statements the step ran, as recorded (of one purpose when given)."""
    return [
        r
        for r in step.observed
        if isinstance(r, SearchRun) and (not purpose or r.purpose == purpose)
    ]


def vector_kind(embedder: str) -> str:
    """What the vector arm compares: the default install embeds with a hashed bag of words."""
    if not embedder:
        return ""
    return "word-overlap vector" if embedder.startswith("hash") else "learned vector"


def _p(value: Any) -> float | None:
    return round(float(value), 3) if isinstance(value, int | float) else None


def _template_decision(step: Step) -> Event | None:
    found = [e for e in _events(step, DECISION) if e.get("slot") == "template"]
    return found[-1] if found else None


def relate_search(step: Step) -> dict[str, Any]:
    """Whether a search statement ran on the memory graph in this step, from its trace, and
    what for, from what was recorded: "match shortlist", "brief examples", and "other" for a
    traced search no recording names (a conclusion search, the schema slice of a brief)."""
    traced = [s for s in step.statements if not s.writes and _searches(s)]
    runs = searches(step)
    purposes = list(dict.fromkeys(r.purpose or "other" for r in runs))
    known = {r.statement for r in runs}
    if any(s.text not in known for s in traced) and "other" not in purposes:
        purposes.append("other")
    return {"ran": bool(traced), "for": purposes if traced else []}


def _searches(statement: Statement) -> bool:
    return any(f in ("full-text search", "vector search") for f in statement.features)


def search_stage(step: Step, questions: Mapping[str, str], embedder: str) -> dict[str, Any] | None:
    """How the stored query was found: the shortlist search (top candidates, the arms that
    found each, the elements the schema route matched), or why no search ran."""
    runs = searches(step, MATCH_SHORTLIST)
    shortlist = _events(step, SHORTLIST)
    repeat = next(iter(_events(step, REPEAT)), None)
    judged = _template_decision(step)
    seen = max(int(judged.get("options") or 0) - 1, 0) if judged else None
    stage: dict[str, Any] = {"key": "search"}
    if repeat is not None:
        stage["repeat"] = repeat.get("of")
        said = (
            "these exact words were asked before and answered from this stored query"
            if repeat.get("of") == "asked"
            else "the question is this stored query's own question, word for word"
        )
    if runs:
        run = runs[-1]
        kind = vector_kind(embedder) if "vector" in run.arms else ""
        stage |= {
            "label": "Search memory",
            "how": "repeat" if repeat is not None else "search",
            "statement": run.statement.strip(),
            "purpose": run.purpose,
            "arms": list(run.arms),
            "ms": round(run.ms, 1),
            "ranked": len(run.hits),
            "candidates": [
                {
                    "id": hit.id,
                    "question": questions.get(hit.id, ""),
                    "rank": hit.rank,
                    "score": round(hit.score, 4),
                    "arms": list(hit.arms),
                    "via": list(hit.via),
                }
                for hit in run.hits[:TOP]
            ],
        }
        if kind:
            stage |= {"embedder": embedder, "vector_kind": kind}
        fact = (
            f"one statement fused {len(run.arms)} searches ({', '.join(run.arms)}) and ranked "
            f"{len(run.hits)} stored {_plural(len(run.hits), 'query', 'queries')}"
        )
        if repeat is not None:
            fact += f"; the match did not use it: {said}"
        elif seen is not None:
            fact += f"; the decision model was shown {seen} of them"
        stage["fact"] = fact
        if seen is not None and repeat is None:
            stage["seen"] = seen
        return stage
    if repeat is not None:
        return stage | {
            "label": "Exact repeat",
            "how": "repeat",
            "fact": f"no search and no model call: {said}",
        }
    if not shortlist:
        return None
    skipped = shortlist[-1]
    held = int(skipped.get("templates") or 0)
    if judged is None:
        return stage | {
            "label": "No stored query",
            "how": "all",
            "seen": 0,
            "fact": f"no index search ({_held(held)}); none of them could be served",
        }
    return stage | {
        "label": "All stored queries",
        "how": "all",
        "seen": seen,
        "fact": (
            f"no index search: the decision model was shown every servable stored query "
            f"({seen} of {_held(held)})"
        ),
    }


def _held(n: int) -> str:
    return f"{n} stored {_plural(n, 'query', 'queries')} held"


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def judge_stage(
    step: Step, decisions: Mapping[str, Mapping[str, Any]], questions: Mapping[str, str]
) -> dict[str, Any] | None:
    """The decision model's verdict on the stored question, from its recorded decision.
    Left out on an exact repeat: no decision was taken."""
    if _events(step, REPEAT):
        return None
    judged = _template_decision(step)
    record = decisions.get(str(judged.get("decision_id"))) if judged else None
    if judged is None or record is None:
        return None
    choice = str(record.get("choice") or "")
    p = _p(record.get("probability"))
    model = str(record.get("model") or "")
    seen = max(int(judged.get("options") or 0) - 1, 0)
    stage: dict[str, Any] = {
        "key": "judge",
        "label": "Judge the match",
        "choice": choice,
        "p": p,
        "model": model,
        "method": str(judged.get("method") or record.get("method") or ""),
        "seen": seen,
    }
    others = [(str(o), q) for o, q in record.get("probabilities") or () if str(o) != choice]
    if others:
        option, q = max(others, key=lambda pair: pair[1])
        stage["runner_up"] = {"id": option, "question": questions.get(option, ""), "p": _p(q)}
    stage["recorded"] = _decision_pairs(record, str(judged.get("decision_id")), questions)
    who = f"the decision model ({model})" if model else "the decision model"
    if choice == NONE or not choice:
        fact = f"{who} found none of the {seen} stored queries fits" + (
            f" (p={p:.2f})" if p is not None else ""
        )
    else:
        fact = f"{who} judged the stored question fits" + (f": p={p:.2f}" if p is not None else "")
    if "runner_up" in stage and stage["runner_up"]["p"] is not None:
        other = stage["runner_up"]
        name = "none of them" if other["id"] == NONE else "the next stored query"
        fact += f"; {name} p={other['p']:.2f}"
    if stage["method"] == "replay":
        fact += " (the same judgment, replayed from the memory)"
    return stage | {"fact": fact}


def values_stage(step: Step, decisions: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """How each parameter got its value: chosen from the question (a recorded `param-*`
    decision), kept as the stored query was taught, or as the repeat was served."""
    data = step.data or {}
    params = data.get("params") or {}
    if not params:
        return None
    taught = data.get("taught_with") or {}
    repeat = next(iter(_events(step, REPEAT)), None)
    slots: dict[str, list[Mapping[str, Any]]] = {}
    for event in _events(step, DECISION):
        slot = str(event.get("slot") or "")
        if not slot.startswith("param-"):
            continue
        name = slot.removeprefix("param-")
        if name not in params:  # a list item: "param-NAME-0"
            name = name.rsplit("-", 1)[0]
        record = decisions.get(str(event.get("decision_id")))
        if name in params and record is not None:
            slots.setdefault(name, []).append(record)
    out = []
    for name, value in params.items():
        item: dict[str, Any] = {"name": name, "value": value}
        if name in taught:
            item["taught"] = taught[name]
        if repeat is not None:
            item["how"] = "repeat"
        elif name in slots:
            item["how"] = "from the question"
            ps = [_p(r.get("probability")) for r in slots[name]]
            known = [x for x in ps if x is not None]
            if known:
                item["p"] = min(known)
        elif name in taught and taught[name] == value:
            item["how"] = "kept as stored"
        else:
            continue  # bound some other way this view has no record of
        out.append(item)
    if not out:
        return None
    if repeat is not None:
        fact = (
            "the values the earlier answer to these words used"
            if repeat.get("of") == "asked"
            else "the values the stored query was taught with"
        )
    else:
        parts = []
        for item in out:
            said = f"${item['name']} {item['how']}"
            if "p" in item:
                said += f" (p={item['p']:.2f})"
            parts.append(said)
        fact = "; ".join(parts)
    recorded = [
        [f"${item['name']}", f"{item['value']} · {item['how']}"
         + (f" · p {item['p']:.2f}" if "p" in item else "")
         + (f" · taught {item['taught']}" if "taught" in item and item["taught"] != item["value"]
            else "")]
        for item in out
    ]  # fmt: skip
    return {
        "key": "values",
        "label": "Bind the values",
        "values": out,
        "fact": fact,
        "recorded": recorded,
    }


def run_stage(step: Step) -> dict[str, Any] | None:
    """The stored query run on the data now: its statement, rows and time."""
    data = step.data or {}
    reads = [s for s in step.data_statements if "$($" not in s.text and not s.writes]
    if data.get("status") != "answered" or not reads:
        return None
    ran = reads[-1]
    rows = int(data.get("row_count", len(data.get("rows") or [])))
    return {
        "key": "run",
        "label": "Run on data",
        "rows": rows,
        "ms": round(ran.ms, 1),
        "statement": ran.text.strip(),
        "fact": f"the stored query ran on the data now: {rows} {_plural(rows, 'row', 'rows')} "
        f"in {ran.ms:.0f} ms",
    }


def check_stage(step: Step, decisions: Mapping[str, Mapping[str, Any]]) -> dict[str, Any] | None:
    """The result check: its verdict when it ran, or why the code skipped it."""
    found = _events(step, CHECK)
    if not found:
        return None
    check = found[-1]
    stage: dict[str, Any] = {"key": "check", "label": "Check the result", "ran": check.get("ran")}
    if check.get("ran"):
        p = _p(check.get("p"))
        verify = [e for e in _events(step, DECISION) if e.get("slot") == "verify"]
        record = decisions.get(str(verify[-1].get("decision_id"))) if verify else None
        model = str((record or {}).get("model") or "")
        stage |= {"p": p, "passed": bool(check.get("passed")), "min": check.get("min")}
        if model:
            stage["model"] = model
        verdict = "passed" if check.get("passed") else "failed"
        stage["recorded"] = [["decision", "rows answer the question?"]] + [
            pair
            for pair in (
                ["p", f"{p:.2f}"] if p is not None else None,
                ["needs", f"{float(check.get('min') or 0):.2f}"],
                ["verdict", verdict],
                ["model", model] if model else None,
                ["decision id", str(verify[-1].get("decision_id"))] if verify else None,
            )
            if pair
        ]
        stage["fact"] = (
            "the decision model judged the rows answer the question: "
            + (f"p={p:.2f}" if p is not None else "no answer")
            + f", {verdict} (needs {float(check.get('min') or 0):.2f})"
        )
        return stage
    reason = str(check.get("reason") or "")
    stage["reason"] = reason
    if reason == "repeat":
        stage["fact"] = "skipped: an exact repeat is served as it was before"
    elif reason == "certain":
        p, below = _p(check.get("p")), float(check.get("below") or 0)
        stage |= {"p": p, "below": below}
        stage["fact"] = f"skipped: match was certain (p={p:.2f}, checked only under {below:.2f})"
    elif reason == "no rows":
        stage["fact"] = "skipped: the query returned no rows to check"
    else:
        return None
    return stage


def path_stage(step: Step) -> dict[str, Any] | None:
    """The provenance path statement the `why` step ran (one using a path feature)."""
    for statement in headline(step.statements):
        used = [f for f in statement.features if f in PATH_FEATURES]
        if used:
            return {
                "key": "path",
                "label": "Provenance path",
                "statement": statement.text.strip(),
                "features": list(statement.features),
                "ms": round(statement.ms, 1),
                "fact": f"one statement walked the memory graph ({', '.join(used)}) "
                f"in {statement.ms:.0f} ms",
            }
    return None


def match_stages(
    step: Step,
    decisions: Mapping[str, Mapping[str, Any]],
    questions: Mapping[str, str],
    embedder: str,
) -> list[dict[str, Any]]:
    """The stages of one `ask` step. A hit: every stage recorded; a miss: how the search went
    and what the decision model said, and the result check when one ran and failed."""
    if step.tool != "ask" or step.error:
        return []
    hit = step.status == "answered"
    stages = [
        search_stage(step, questions, embedder),
        judge_stage(step, decisions, questions),
        values_stage(step, decisions) if hit else None,
        run_stage(step) if hit else None,
        check_stage(step, decisions) if hit or _ran_check(step) else None,
    ]
    return [s for s in stages if s is not None]


def _decision_pairs(
    record: Mapping[str, Any], decision_id: str, questions: Mapping[str, str]
) -> list[list[str]]:
    """A recorded decision as name/value pairs: its choice, p, the other options' p (best
    first, three at most), the model, whether it was asked now or replayed, its id."""
    said = lambda option: "none fits" if option == NONE else questions.get(option, option)  # noqa: E731
    pairs = [["choice", said(str(record.get("choice") or NONE))]]
    p = _p(record.get("probability"))
    if p is not None:
        pairs.append(["p", f"{p:.2f}"])
    chosen = str(record.get("choice") or "")
    others = sorted(
        ((str(o), q) for o, q in record.get("probabilities") or () if str(o) != chosen),
        key=lambda pair: -float(pair[1] or 0),
    )
    pairs += [[f"p {float(q or 0):.2f}", said(o)] for o, q in others[:3]]
    if record.get("model"):
        pairs.append(["model", str(record["model"])])
    if record.get("method"):
        pairs.append(["method", str(record["method"])])
    pairs.append(["decision id", decision_id])
    return pairs


def conclusion_stages(
    step: Step, decisions: Mapping[str, Mapping[str, Any]], titles: Mapping[str, str]
) -> list[dict[str, Any]]:
    """The stages of one `find` step, as recorded: the conclusion search, the judgment on the
    conclusion it found, the freshness check, and whether it was served as current. Empty when
    no conclusion search ran (a `find` by filters alone)."""
    if step.tool != "find" or step.error:
        return []
    runs = searches(step, CONCLUSION_SEARCH)
    if not runs:
        return []
    run = runs[-1]
    stages: list[dict[str, Any]] = [
        {
            "key": "search",
            "target": "conclusions",
            "label": "Search conclusions",
            "how": "search",
            "statement": run.statement.strip(),
            "purpose": run.purpose,
            "arms": list(run.arms),
            "ms": round(run.ms, 1),
            "found": len(run.hits),
            "candidates": [
                {
                    "id": hit.id,
                    "question": titles.get(hit.id, ""),
                    "rank": hit.rank,
                    "score": round(hit.score, 4),
                    "arms": list(hit.arms),
                }
                for hit in run.hits[:TOP]
            ],
            "fact": f"one statement fused {len(run.arms)} searches ({', '.join(run.arms)}) and "
            f"ranked {len(run.hits)} stored {_plural(len(run.hits), 'conclusion', 'conclusions')}",
        }
    ]
    # each judgment, with the decision recorded just before it
    fits: list[tuple[Event, Event | None]] = []
    last: Event | None = None
    for record in step.observed:
        if not isinstance(record, Event):
            continue
        if record.kind == DECISION and record.get("slot") == "finding_fits":
            last = record
        elif record.kind == FINDING_FIT:
            fits.append((record, last if record.get("how") == "judged" else None))
            last = None
    if not fits:
        return stages
    fit, decided = next(((f, d) for f, d in fits if f.get("accepted")), fits[-1])
    finding_id = str(fit.get("finding_id") or "")
    title = titles.get(finding_id, "")
    judge: dict[str, Any] = {
        "key": "judge",
        "target": "conclusions",
        "label": "Judge the conclusion",
        "finding_id": finding_id,
        "title": title,
        "how": fit.get("how"),
        "accepted": bool(fit.get("accepted")),
        "judged": len(fits),
    }
    if fit.get("how") == "same words":
        judge["fact"] = "written for these very words: accepted with no model call"
        judge["recorded"] = [["conclusion", title], ["how", "same words, no model call"]]
    elif fit.get("how") == "declined":
        judge["fact"] = "the decision model declined to judge it"
        judge["recorded"] = [["conclusion", title], ["how", "declined"]]
    else:
        record = decisions.get(str(decided.get("decision_id"))) if decided else None
        p = _p(fit.get("p"))
        floor = _p(fit.get("min"))
        model = str((record or {}).get("model") or "")
        judge |= {"p": p, "min": floor}
        if model:
            judge["model"] = model
        who = f"the decision model ({model})" if model else "the decision model"
        verdict = "answers the question" if judge["accepted"] else "does not answer it"
        judge["fact"] = f"{who} judged the stored conclusion {verdict}" + (
            f": p={p:.2f}" if p is not None else ""
        ) + (f" (needs {floor:.2f})" if floor is not None else "")  # fmt: skip
        judge["recorded"] = [
            pair
            for pair in (
                ["decision", "finding_fits: does the conclusion answer it?"],
                ["conclusion", title],
                ["p", f"{p:.2f}"] if p is not None else None,
                ["needs", f"{floor:.2f}"] if floor is not None else None,
                ["verdict", "fits" if judge["accepted"] else "does not fit"],
                ["model", model] if model else None,
                ["method", str(record.get("method"))] if record and record.get("method") else None,
                ["decision id", str(decided.get("decision_id"))] if decided else None,
            )
            if pair
        ]
    stages.append(judge)
    if not judge["accepted"]:
        return stages
    fresh = next(
        (e for e in _events(step, FRESHNESS) if str(e.get("finding_id")) == finding_id), None
    )
    if fresh is not None:
        status = str(fresh.get("status") or "")
        checks, changed = int(fresh.get("checks") or 0), int(fresh.get("changed") or 0)
        stages.append(
            {
                "key": "fresh",
                "target": "conclusions",
                "label": "Check freshness",
                "status": status,
                "checks": checks,
                "changed": changed,
                "fact": f"its {checks} {_plural(checks, 'query', 'queries')} ran again: "
                + (
                    "the same rows"
                    if status == "supported"
                    else f"{changed} returned other rows"
                    if status == "rows_changed"
                    else status.replace("_", " ")
                ),
                "recorded": [
                    ["queries run again", str(checks)],
                    ["rows changed", str(changed)],
                    ["status", status.replace("_", " ")],
                ],
            }
        )
    served = [
        f for f in (step.data or {}).get("findings") or [] if f.get("finding_id") == finding_id
    ]
    if served and (fresh is None or fresh.get("status") == "supported"):
        stages.append(
            {
                "key": "serve",
                "target": "conclusions",
                "label": "Serve",
                "finding_id": finding_id,
                "title": title,
                "fact": "returned to the agent as current",
            }
        )
    return stages


def _ran_check(step: Step) -> bool:
    return any(e.get("ran") for e in _events(step, CHECK))


def decision_ids(step: Step) -> list[str]:
    """The decisions this step's match recorded or replayed, for the caller to read."""
    return [str(e.get("decision_id")) for e in _events(step, DECISION) if e.get("decision_id")]
