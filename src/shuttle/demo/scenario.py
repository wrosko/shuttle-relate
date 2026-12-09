"""The demo scenario: ten steps on the synthetic company graph, the same in every mode.

`run_scenario` executes the steps against a fresh memory store with whatever provider it is
given: real backends (live), real backends behind a recorder (record) or a recording with no
model behind it (replay). Each step returns the lines to print and an `expect` summary of
stable facts (statuses, readings, queries, rows); replay compares that summary with the one
stored when the run was recorded. A step whose model calls are unavailable ends as
"not_recorded" or "failed": nothing is made up, and the run goes on.

An orchestrator: it may import every layer. No Cypher here (see `shuttle.graph`).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shuttle.contracts import Ambiguous, Answer, Refusal
from shuttle.errors import ConfigError, NotRecordedError, QuotaError, ShuttleError
from shuttle.graph import Ledger, connect, demo_change, drift, provenance
from shuttle.graph import teach as memory
from shuttle.pipeline import (
    AskSettings,
    Graph,
    ask,
    correct,
    explain,
    open_graph,
    recompile,
    replay,
    resolve,
)
from shuttle.plan import CompoundSettings, ask_compound, replay_plans
from shuttle.providers.layered import Metered
from shuttle.teach import Miss
from shuttle.teach import flow as teaching

OK, NOT_RECORDED, DIVERGED, FAILED = "ok", "not_recorded", "diverged", "failed"
ROWS_SHOWN = 5
ROWS_KEPT = 25


@dataclass(frozen=True)
class Script:
    """What the scenario asks. Loaded from JSON (`data/demo/script.json`)."""

    graph: str
    first: str
    paraphrase: str
    ambiguous: str
    choose: str
    unanswerable: str
    compound: str
    why_step: int
    drift_label: str
    drift_from: str
    drift_to: str
    drift_rewrite: bool
    correct_step: int
    correct_slot: str
    correct_choice: str
    correct_by: str
    correct_note: str
    sha256: str = ""
    # schema notes for the graph (path relative to the script), or None for none. The
    # committed script uses the company's notes (data/company.schema-notes.toml); they change
    # the writer prompts, so changing this means recording again (`shuttle demo record`).
    schema_notes: Path | None = None
    # Two calling agents, so the run shows one reusing what the other worked out. The names
    # are recorded with each answer (`(:Answer)-[:ASKED_BY]->(:Agent)`); they change no call.
    agent_first: str = "support-bot"
    agent_second: str = "finance-bot"
    # The teach beat: a question the second agent answers with its own query (in a real
    # session the calling agent writes it; here it is scripted), and the first agent's later
    # wording of the same question. Empty: the step says so and does nothing.
    teach_question: str = ""
    teach_query: str = ""
    teach_params: tuple[tuple[str, Any], ...] = ()
    teach_again: str = ""


def load_script(path: Path) -> Script:
    if not path.is_file():
        raise ConfigError(f"demo script not found: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        raw = json.loads(text)
        return Script(
            graph=raw["graph"],
            first=raw["first"],
            paraphrase=raw["paraphrase"],
            ambiguous=raw["ambiguous"]["question"],
            choose=str(raw["ambiguous"]["choose"]),
            unanswerable=raw["unanswerable"],
            compound=raw["compound"]["question"],
            why_step=int(raw["compound"].get("why_step", 1)),
            drift_label=raw["drift"]["label"],
            drift_from=raw["drift"]["from"],
            drift_to=raw["drift"]["to"],
            drift_rewrite=bool(raw["drift"].get("rewrite", False)),
            correct_step=int(raw["correct"]["step"]),
            correct_slot=raw["correct"]["slot"],
            correct_choice=str(raw["correct"]["choice"]),
            correct_by=raw["correct"].get("by", "demo-user"),
            correct_note=raw["correct"].get("note", ""),
            sha256=hashlib.sha256(text.encode()).hexdigest(),
            schema_notes=(path.parent / raw["schema_notes"]) if raw.get("schema_notes") else None,
            agent_first=str((raw.get("agents") or {}).get("first", "support-bot")),
            agent_second=str((raw.get("agents") or {}).get("second", "finance-bot")),
            teach_question=(raw.get("teach") or {}).get("question", ""),
            teach_query=(raw.get("teach") or {}).get("query", ""),
            teach_params=tuple(sorted(((raw.get("teach") or {}).get("params") or {}).items())),
            teach_again=(raw.get("teach") or {}).get("again", ""),
        )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ConfigError(f"demo script {path} is not valid: {exc!r}") from None


@dataclass
class Step:
    key: str
    title: str
    status: str = OK
    detail: str = ""  # why it is not ok
    lines: list[str] = field(default_factory=list)
    expect: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "lines": self.lines,
            "expect": self.expect,
        }


class Unexpected(ShuttleError):
    """A step did not go the way the scenario needs (for example, a question meant to be
    ambiguous was answered). The step fails; nothing is presented as if it had worked."""


@dataclass
class Run:
    """Everything a scenario run holds while it goes."""

    script: Script
    graph: Graph
    graph_path: Path
    ledger: Ledger
    ledger_path: Path
    workdir: Path
    meter: Metered
    settings: AskSettings
    misses: Callable[[], int]  # recorded-run requests that found no recording so far
    kept: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, dict[str, Any]] = field(default_factory=dict)

    def measured(self, name: str, call: Callable[[], Any]) -> Any:
        """Run `call`, keeping the model calls, cost and model time it took under `name`."""
        self.meter.take()
        started = time.perf_counter()
        try:
            return call()
        finally:
            used = self.meter.take()
            used["wall_s"] = time.perf_counter() - started
            self.usage[name] = used

    def need(self, key: str, step: str) -> Any:
        if key not in self.kept:
            raise Unexpected(f"needs the result of the step '{step}', which did not complete")
        return self.kept[key]


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _usage_text(used: dict[str, Any]) -> str:
    return (
        f"{used['decide']} decision + {used['generate']} writer calls, "
        f"${used['cost_usd']:.5f}, model time {used['model_s']:.2f} s"
    )


def _rows(columns: Any, rows: Any, indent: str = "    ") -> list[str]:
    out = [indent + " | ".join(str(c) for c in columns)]
    for row in list(rows)[:ROWS_SHOWN]:
        out.append(indent + " | ".join(json.dumps(v, ensure_ascii=False, default=str) for v in row))
    if len(rows) > ROWS_SHOWN:
        out.append(f"{indent}... {len(rows)} rows in all")
    return out


def _asked_by(run: Run, answer_id: str, agent: str) -> None:
    """Record which agent got this answer. Attribution only."""
    memory.link_asker(run.ledger.conn, answer_id, agent)


def _answer_lines(answer: Answer) -> list[str]:
    how = "a stored query (memory)" if answer.reused else "two query writers (new query)"
    reading = "reading" if not answer.reused else "stored query's reading (as first written)"
    lines = [
        f"  answered by {how}; trust: {answer.trust} ({'; '.join(answer.trust_reasons)})",
        f"  {reading}: {answer.reading}",
        f"  query:   {answer.query.text}",
        f"  params:  {json.dumps(dict(answer.query.params), ensure_ascii=False, default=str)}",
    ]
    return lines + _rows(answer.rows.columns, answer.rows.rows)


def _answer_expect(answer: Answer) -> dict[str, Any]:
    return {
        "status": "answered",
        "path": answer.path,
        "reused": answer.reused,
        "trust": answer.trust,
        "reading": answer.reading,
        "query": answer.query.text,
        "params": dict(answer.query.params),
        "columns": list(answer.rows.columns),
        "rows": [list(row) for row in answer.rows.rows[:ROWS_KEPT]],
    }


def _outcome_word(outcome: Any) -> str:
    if isinstance(outcome, Answer):
        return f"answered via {outcome.path}"
    if isinstance(outcome, Ambiguous):
        return "ambiguous"
    return f"refused ({outcome.reason}): {outcome.detail}"


def _answered(outcome: Any, path: str, what: str) -> Answer:
    if not isinstance(outcome, Answer) or outcome.path != path:
        raise Unexpected(f"{what} was expected to be answered via {path}; it was "
                         f"{_outcome_word(outcome)}")  # fmt: skip
    return outcome


# --------------------------------------------------------------------------- the steps


def _setup(run: Run, step: Step) -> None:
    report = drift.check_drift(run.graph.conn, run.ledger.conn, run.graph.name)
    schema = run.graph.schema
    step.lines += [
        f"  graph: {run.graph.name} ({len(schema.labels)} node labels, "
        f"{len(schema.relationship_types)} relationship types; synthetic data)",
        f"  memory store: new and empty; schema snapshot taken ({report.elements} elements)",
        "  registry: 0 query templates. Everything below is learned by being asked.",
    ]
    step.expect = {"elements": report.elements, "fingerprint": schema.fingerprint}


def _first(run: Run, step: Step) -> None:
    question = run.script.first
    step.lines.append(f'  {run.script.agent_first} asks: "{question}"')
    outcome = run.measured(
        "first", lambda: ask(question, run.graph, run.ledger, run.meter, run.settings)
    )
    answer = _answered(outcome, "writer", "the first-time question")
    _asked_by(run, answer.answer_id, run.script.agent_first)
    run.kept["first"] = answer
    step.lines += _answer_lines(answer)
    step.lines.append(f"  cost: {_usage_text(run.usage['first'])}")
    stored = "kept in memory" if answer.template_id else "NOT kept in memory"
    step.lines.append(f"  the query is now {stored}, its literals turned into parameters")
    step.expect = {**_answer_expect(answer), "template": bool(answer.template_id)}


def _paraphrase(run: Run, step: Step) -> None:
    question = run.script.paraphrase
    step.lines.append(f'  {run.script.agent_second} asks: "{question}"')
    outcome = run.measured(
        "paraphrase", lambda: ask(question, run.graph, run.ledger, run.meter, run.settings)
    )
    answer = _answered(outcome, "registry", "the paraphrase")
    _asked_by(run, answer.answer_id, run.script.agent_second)
    run.kept["paraphrase"] = answer
    step.lines += _answer_lines(answer)
    step.lines.append("  side by side:")
    pairs = (
        (f"first ask ({run.script.agent_first})", "first"),
        (f"from memory ({run.script.agent_second})", "paraphrase"),
    )
    for label, name in pairs:
        if name in run.usage:
            step.lines.append(f"    {label:28s}{_usage_text(run.usage[name])}")
    step.expect = _answer_expect(answer)


def _ambiguous(run: Run, step: Step) -> None:
    question = run.script.ambiguous
    who = run.script.agent_first
    step.lines.append(f'  {who} asks: "{question}"')
    outcome = run.measured(
        "ambiguous", lambda: ask(question, run.graph, run.ledger, run.meter, run.settings)
    )
    if not isinstance(outcome, Ambiguous):
        raise Unexpected(f"the question was expected to be ambiguous; it was "
                         f"{_outcome_word(outcome)}")  # fmt: skip
    step.lines.append("  ambiguous: the two writers read it differently; both readings returned")
    candidates = []
    for c in outcome.candidates:
        step.lines.append(f"  [{c.choice}] {c.reading}")
        step.lines.append(f"      {c.query.text}")
        step.lines.append(f"      {c.row_count} rows")
        candidates.append({"choice": c.choice, "reading": c.reading, "query": c.query.text,
                           "row_count": c.row_count})  # fmt: skip
    step.lines.append(f"  cost: {_usage_text(run.usage['ambiguous'])}")
    choice = run.script.choose
    _asked_by(run, outcome.answer_id, who)
    step.lines.append(f"  resolve: {who} picks reading {choice}")
    resolved = resolve(outcome.answer_id, choice, run.graph, run.ledger, by=who)
    if not isinstance(resolved, Answer):
        raise Unexpected(f"resolve was expected to answer; it was {_outcome_word(resolved)}")
    step.lines.append(f"  answered; trust: {resolved.trust} ({'; '.join(resolved.trust_reasons)})")
    step.lines += _rows(resolved.rows.columns, resolved.rows.rows)
    _asked_by(run, resolved.answer_id, who)
    step.lines.append(f"  {run.script.agent_second} asks the same question:")
    again = run.measured(
        "ambiguous again", lambda: ask(question, run.graph, run.ledger, run.meter, run.settings)
    )
    again = _answered(again, "registry", "the question asked again after resolve")
    _asked_by(run, again.answer_id, run.script.agent_second)
    step.lines.append(
        f"  answered by the stored query; trust: {again.trust}; "
        f"{len(again.rows.rows)} rows; {_usage_text(run.usage['ambiguous again'])}"
    )
    step.lines += _rows(again.rows.columns, again.rows.rows)
    step.lines.append(
        f"  the choice is remembered with who made it ({who}): every agent gets this reading"
    )
    step.expect = {
        "candidates": candidates,
        "resolved": _answer_expect(resolved),
        "again": _answer_expect(again),
    }


def _teach(run: Run, step: Step) -> None:
    """Teach mode, as the MCP server runs it by default: on a miss no writer model is called;
    the calling agent writes the query, shuttle runs it read-only, checks the result once and
    keeps it. The agent's query is scripted here (`teach.query` in the script)."""
    script = run.script
    if not (script.teach_question and script.teach_query):
        step.lines.append("  this script has no teach beat")
        return
    teacher, learner = script.agent_second, script.agent_first
    question = script.teach_question
    step.lines.append(f'  {teacher} asks (teach mode, no writer model): "{question}"')
    miss = run.measured(
        "teach",
        lambda: teaching.ask(question, run.graph, run.ledger, run.meter, run.settings),
    )
    if not isinstance(miss, Miss):
        raise Unexpected(f"the question was expected to be handed back; it was "
                         f"{_outcome_word(miss)}")  # fmt: skip
    _asked_by(run, miss.answer_id, teacher)
    brief = miss.brief
    step.lines.append(
        "  not in memory yet: handed back with a brief ("
        + (f"{len(brief.labels)} labels in full: {', '.join(brief.labels)}"
           if brief.labels else "the whole schema")
        + f"; {len(brief.join_paths)} join routes; {len(brief.examples)} nearby stored queries)"
    )  # fmt: skip
    for route in brief.join_paths[:2]:
        step.lines.append(f"    join route: {route.pattern}")
    step.lines.append(f"  run: {teacher} writes a query (scripted here)")
    step.lines.append(f"      {script.teach_query}")
    ran = teaching.run(
        script.teach_query, dict(script.teach_params), question, run.graph, run.ledger,
        run.settings, caller=teacher,
    )  # fmt: skip
    if not isinstance(ran, Answer):
        raise Unexpected(f"the scripted query did not run: {ran.detail}")
    step.lines += _rows(ran.rows.columns, ran.rows.rows)
    kept = run.measured(
        "teach check",
        lambda: teaching.remember(
            ran.answer_id, run.graph, run.ledger, run.meter, run.settings, caller=teacher
        ),
    )
    step.lines.append(f"  remember: {kept.detail}; trust: {kept.trust}")
    if not kept.served:
        raise Unexpected(f"the taught query was expected to pass its result check: {kept.detail}")
    again_question = script.teach_again or question
    step.lines.append(f'  {learner} asks, in its own words: "{again_question}"')
    again = run.measured(
        "teach again",
        lambda: teaching.ask(again_question, run.graph, run.ledger, run.meter, run.settings),
    )
    if not isinstance(again, Answer) or not again.reused:
        was = "not in memory" if isinstance(again, Miss) else _outcome_word(again)
        raise Unexpected(f"the reworded question was expected to come from memory; it was {was}")
    _asked_by(run, again.answer_id, learner)
    step.lines.append(
        f"  answered from memory with the query {teacher} taught; trust: {again.trust} "
        f"({'; '.join(again.trust_reasons)})"
    )
    step.lines += _rows(again.rows.columns, again.rows.rows)
    for label, names in ((f"taught ({teacher})", ("teach", "teach check")),
                         (f"from memory ({learner})", ("teach again",))):  # fmt: skip
        used = {key: sum(run.usage[n][key] for n in names)
                for key in ("decide", "generate", "cost_usd", "model_s")}  # fmt: skip
        step.lines.append(f"    {label:28s}{_usage_text(used)}")
    step.expect = {
        "handed_back": True,
        "ran": {"columns": list(ran.rows.columns),
                "rows": [list(row) for row in ran.rows.rows[:ROWS_KEPT]]},
        "remembered": {"served": kept.served, "trust": kept.trust},
        "writer_calls": sum(run.usage[n]["generate"]
                            for n in ("teach", "teach check", "teach again")),
        "again": _answer_expect(again),
    }  # fmt: skip


def _unanswerable(run: Run, step: Step) -> None:
    question = run.script.unanswerable
    step.lines.append(f'  ask: "{question}"')
    outcome = run.measured(
        "unanswerable", lambda: ask(question, run.graph, run.ledger, run.meter, run.settings)
    )
    if not isinstance(outcome, Refusal):
        raise Unexpected(f"the question was expected to be refused; it was "
                         f"{_outcome_word(outcome)}")  # fmt: skip
    step.lines.append(f"  refused ({outcome.reason})")
    for part in outcome.detail.split("; "):
        step.lines.append(f"    {part}")
    if outcome.missing:
        step.lines.append("  missing: " + ", ".join(outcome.missing))
    step.lines.append(f"  cost: {_usage_text(run.usage['unanswerable'])}")
    step.expect = {
        "status": "refused",
        "reason": str(outcome.reason),
        "detail": outcome.detail,
        "missing": list(outcome.missing),
        "writer_calls": run.usage["unanswerable"]["generate"],
    }


def _compound(run: Run, step: Step) -> None:
    question = run.script.compound
    settings = CompoundSettings(ask=run.settings)
    step.lines.append(f'  ask_compound: "{question}"')
    out = run.measured(
        "compound", lambda: ask_compound(question, run.graph, run.ledger, run.meter, settings)
    )
    bundle = out.bundle
    step.lines.append(
        f"  plan {'complete' if out.complete else 'INCOMPLETE'}: {len(out.steps)} steps "
        f"({_METHODS.get(out.method, out.method)}); lowest trust: {out.trust or '-'}"
    )
    steps = []
    for item in bundle["steps"]:
        step.lines.append(f"  [{item['step']}] {item['question']}")
        if item["status"] == "answered":
            how = "reused a stored template" if item["reused"] else "a new query"
            step.lines.append(f"      answered via {item['path']} ({how}); trust: {item['trust']}")
            step.lines += _rows(item["columns"], item["rows"], "      ")
        else:
            step.lines.append(f"      {item['status']}: {item.get('detail', '')}")
        steps.append({k: item.get(k) for k in ("question", "status", "path", "reused", "trust",
                                               "columns", "rows")})  # fmt: skip
    if not out.complete:
        raise Unexpected("the compound question was expected to be answered in every step")
    reused = sum(1 for item in bundle["steps"] if item["reused"])
    step.lines.append(f"  {reused} of {len(out.steps)} steps reused a stored template")
    step.lines.append(f"  cost: {_usage_text(run.usage['compound'])}")
    run.kept["compound"] = out
    step.lines.append("  ask the same compound question again:")
    again = run.measured(
        "compound again",
        lambda: ask_compound(question, run.graph, run.ledger, run.meter, settings),
    )
    run.kept["compound again"] = again
    step.lines.append(
        f"  {len(again.steps)} steps, complete: {'yes' if again.complete else 'no'}; "
        f"{_usage_text(run.usage['compound again'])}"
    )
    dag = provenance.plan_dag(run.ledger.conn, out.plan_id)
    step.lines.append(
        f"  the plan is a graph in the memory store: {len(dag)} Step nodes, "
        f"{sum(row['decisions'] for row in dag)} decisions behind their answers"
    )
    step.expect = {
        "kind": out.kind,
        "method": out.method,
        "steps": steps,
        "again_calls": [run.usage["compound again"][v] for v in ("decide", "generate")],
        "again_complete": again.complete,
    }


_METHODS = {
    "routed": "each routed to a stored template",
    "proposed": "sub-questions written by a model",
    "single": "one lookup",
}


def _why(run: Run, step: Step) -> None:
    out = run.need("compound", "compound question")
    target = next((s for s in out.steps if s.ord == run.script.why_step), None)
    if target is None or not isinstance(target.outcome, Answer):
        raise Unexpected(f"step {run.script.why_step} of the compound question has no answer")
    trail = provenance.why(run.ledger.conn, target.outcome.answer_id)
    step.lines.append(f'  why: "{trail["question"]}" ({trail["status"]} via {trail["path"]}, '
                      f"trust {trail['trust']})")  # fmt: skip
    step.lines.append("  decisions it rests on:")
    for d in trail["decisions"]:
        step.lines.append(f"    {d['slot']} = {d['choice']}  (p={d['probability']:.2f}, "
                          f"{d['method']} {d['model']})")  # fmt: skip
    step.lines.append(f'  template: "{trail["template_question"]}" written by '
                      f"{trail['template_written_by']}; {trail['template_answers']} answers "
                      "served from it")  # fmt: skip
    step.lines.append("  evidence about the template:")
    for e in trail["evidence"]:
        step.lines.append(f"    {e['kind']} by {e['by']}")
    names = [e["name"] for e in trail["schema_elements"]]
    step.lines.append("  schema elements the template uses: " + ", ".join(names))
    step.lines.append(f"  used by {len(trail['plans'])} plan step(s)")
    element = next((n for n in names if "." in n), names[0] if names else "")
    path = None
    if element:
        path = provenance.why_path(
            run.ledger.conn, target.outcome.answer_id, run.graph.name, element
        )
    if path:
        chain = path["path"][0]
        for kind, node in zip(path["types"], path["path"][1:], strict=False):
            chain += f" -[{kind}]-> {node}"
        step.lines.append(f"  shortest path to {element}: {chain}")
    step.expect = {
        "question": trail["question"],
        "decisions": [[d["slot"], d["choice"]] for d in trail["decisions"]],
        "template": trail["template_question"],
        "evidence": [[e["kind"], e["by"]] for e in trail["evidence"]],
        "schema_elements": names,
        "plans": len(trail["plans"]),
        "path_types": path["types"] if path else [],
    }


def _drift(run: Run, step: Step) -> None:
    script = run.script
    element = f"{script.drift_label}.{script.drift_from}"
    reach = provenance.impact(run.ledger.conn, run.graph.name, element)
    step.lines.append(
        f"  impact of {element} before the change: {len(reach['templates'])} templates, "
        f"{len(reach['answers'])} past answers, {len(reach['plans'])} plans"
    )
    # the change happens on copies: the demo graph and this run's memory store stay as they are
    copies = run.workdir / "drift"
    copies.mkdir(parents=True, exist_ok=True)
    graph_copy = copies / run.graph_path.name
    ledger_copy = copies / run.ledger_path.name
    run.ledger.close()
    try:
        shutil.copyfile(run.graph_path, graph_copy)
        shutil.copyfile(run.ledger_path, ledger_copy)
    finally:
        run.ledger = Ledger.open(run.ledger_path)
    conn = connect(graph_copy, read_only=False)
    try:
        changed = demo_change.rename_property(
            conn, script.drift_label, script.drift_from, script.drift_to
        )
    finally:
        conn.close()
    step.lines.append(
        f"  on a copy of the graph: {element} renamed to {script.drift_to} ({changed} nodes)"
    )
    graph = open_graph(graph_copy, run.graph.name, run.script.schema_notes or False)
    ledger = Ledger.open(ledger_copy)
    try:
        report = drift.check_drift(graph.conn, ledger.conn, graph.name)
        step.lines.append("  drift: added " + (", ".join(report.added) or "-")
                          + "; removed " + (", ".join(report.removed) or "-"))  # fmt: skip
        for old, new, overlap in report.renames:
            step.lines.append(
                f"  inferred rename: {old} -> {new} (sampled values overlap {overlap:.0%})"
            )
        for item in report.demoted:
            step.lines.append(f'  demoted, no longer served: "{item.question}" '
                              f"({item.answers} past answers)")  # fmt: skip
        question = script.paraphrase
        step.lines.append(f'  ask again, registry only: "{question}"')
        registry_only = AskSettings(
            order=("registry",),
            registry=run.settings.registry,
            statement_timeout_s=run.settings.statement_timeout_s,
            row_cap=run.settings.row_cap,
        )
        outcome = run.measured(
            "after drift", lambda: ask(question, graph, ledger, run.meter, registry_only)
        )
        if not isinstance(outcome, Refusal):
            raise Unexpected(f"the question was expected to be refused after the change; it was "
                             f"{_outcome_word(outcome)}")  # fmt: skip
        step.lines.append(f"  refused: {outcome.detail}")
        step.lines.append(f"  cost: {_usage_text(run.usage['after drift'])}")
        step.expect = {
            "impact": [len(reach["templates"]), len(reach["answers"]), len(reach["plans"])],
            "changed": changed,
            "added": list(report.added),
            "removed": list(report.removed),
            "renames": [[old, new, round(overlap, 3)] for old, new, overlap in report.renames],
            "demoted": [[item.question, list(item.gone)] for item in report.demoted],
            "after": {"status": "refused", "reason": str(outcome.reason)},
        }
        if script.drift_rewrite:
            step.lines.append("  ask again with the writers:")
            rewritten = run.measured(
                "rewrite", lambda: ask(question, graph, ledger, run.meter, run.settings)
            )
            answer = _answered(rewritten, "writer", "the question asked again with the writers")
            step.lines += _answer_lines(answer)
            step.lines.append(f"  cost: {_usage_text(run.usage['rewrite'])}")
            step.expect["rewrite"] = _answer_expect(answer)
    finally:
        ledger.close()
        graph.conn.close()


def _correct(run: Run, step: Step) -> None:
    script = run.script
    out = run.need("compound", "compound question")
    target = next((s for s in out.steps if s.ord == script.correct_step), None)
    if target is None or not isinstance(target.outcome, Answer):
        raise Unexpected(f"step {script.correct_step} of the compound question has no answer")
    trail = explain(run.ledger, target.outcome.answer_id)
    decision = next(
        (d for d in trail.decisions if d.slot == script.correct_slot and d.effective), None
    )
    if decision is None:
        raise Unexpected(f"the answer rests on no decision named {script.correct_slot}")
    step.lines.append(f'  the answer to "{target.question}" rests on the decision')
    step.lines.append(f"    {decision.slot} = {decision.choice}  (p={decision.probability:.2f})")
    step.lines.append(f"  correct: {script.correct_by} says it should be "
                      f"{script.correct_choice}" + (f" ({script.correct_note})"
                                                    if script.correct_note else ""))  # fmt: skip
    correction = correct(
        run.ledger, decision.id, script.correct_choice, by=script.correct_by,
        note=script.correct_note,
    )  # fmt: skip
    reach = provenance.recompute(run.ledger.conn, correction.decision.id)
    step.lines.append(
        f"  affected: {len(reach['direct'])} past answers in {len(reach['plans'])} plans "
        "(found by one path query over the memory store)"
    )
    if len(reach["direct"]) > 1:
        step.lines.append("  (the compound question was asked twice, so the step has two answers)")
    results = run.measured(
        "recompile",
        lambda: recompile(correction.decision.id, run.graph, run.ledger, run.meter, run.settings),
    )
    recomputed = []
    for result in results:
        step.lines.append(f"  recomputed: {_outcome_word(result.new)}")
        if isinstance(result.new, Answer):
            params = json.dumps(dict(result.new.query.params), ensure_ascii=False, default=str)
            step.lines.append(f"      params: {params}")
            step.lines += _rows(result.new.rows.columns, result.new.rows.rows, "      ")
            recomputed.append(_answer_expect(result.new))
        else:
            recomputed.append({"status": _outcome_word(result.new)})
    step.lines.append(f"  cost of recomputing: {_usage_text(run.usage['recompile'])}")
    step.lines.append("  nothing was deleted: the old decision and answers stay, superseded")
    if not results:
        raise Unexpected("the correction was expected to recompute at least one answer")
    step.expect = {
        "slot": decision.slot,
        "old": decision.choice,
        "new": correction.decision.choice,
        "affected": len(reach["direct"]),
        "plans": len(reach["plans"]),
        "recomputed": recomputed,
    }


def _totals(run: Run, step: Step) -> None:
    pairs = (
        ("single question", "first", "paraphrase"),
        ("ambiguous question", "ambiguous", "ambiguous again"),
        ("compound question", "compound", "compound again"),
    )
    step.lines.append(f"  {'':22s}{'first ask':>34s}   {'asked again':>34s}")
    first_total = {"decide": 0, "generate": 0, "cost_usd": 0.0, "model_s": 0.0}
    again_total = dict(first_total)

    def cell(used: dict[str, Any]) -> str:
        calls = f"{used['decide'] + used['generate']} calls"
        return f"{calls:>9s} ${used['cost_usd']:.5f} {used['model_s']:6.2f} s"

    for label, first, again in pairs:
        if first not in run.usage or again not in run.usage:
            step.lines.append(f"  {label:22s}{'(step did not complete)':>34s}")
            continue
        for total, name in ((first_total, first), (again_total, again)):
            for key in total:
                total[key] += run.usage[name][key]
        step.lines.append(
            f"  {label:22s}{cell(run.usage[first]):>34s}   {cell(run.usage[again]):>34s}"
        )
    step.lines.append(f"  {'total':22s}{cell(first_total):>34s}   {cell(again_total):>34s}")
    step.lines.append("  (calls = model calls; time = time spent in model calls)")
    whole = {key: sum(used[key] for used in run.usage.values()) for key in first_total}
    step.lines.append(
        f"  the whole run, every step: {whole['decide'] + whole['generate']} model calls, "
        f"${whole['cost_usd']:.4f}"
    )
    counts = demo_change.label_counts(run.ledger.conn)
    step.lines.append("  the memory store now holds: "
                      + ", ".join(f"{n} {label}" for label, n in counts))  # fmt: skip
    answers = replay(run.graph, run.ledger)
    plans = replay_plans(run.graph, run.ledger)
    diverged = len(answers.diverged) + len(plans.diverged)
    step.lines.append(
        f"  replay check: {len(answers.items)} answers and {len(plans.items)} plans re-derived "
        f"from the memory store alone, {answers.model_calls + plans.model_calls} model calls, "
        f"{diverged} diverged"
    )
    step.expect = {
        "labels": [label for label, _ in counts],
        "replayed": [len(answers.items), len(plans.items)],
        "diverged": diverged,
    }
    if diverged:
        raise Unexpected(f"replay from the memory store diverged on {diverged} items")


STEPS: tuple[tuple[str, str, Callable[[Run, Step], None]], ...] = (
    ("setup", "0. A new memory store", _setup),
    ("first", "1. One agent asks something new: two writers agree, the query is kept", _first),
    ("paraphrase", "2. Another agent asks something similar: answered from memory", _paraphrase),
    ("ambiguous", "3. A question with two meanings: both readings, the agent chooses", _ambiguous),
    ("teach", "4. Teach mode: an agent writes the query, memory keeps it", _teach),
    ("unanswerable", "5. A question the graph cannot answer: refused", _unanswerable),
    ("compound", "6. A compound question: a plan whose steps reuse what is stored", _compound),
    ("why", "7. Why: the path from one answer to what it rests on", _why),
    ("drift", "8. A field is renamed: what breaks is known, stale queries are not served", _drift),
    ("correct", "9. A correction: one decision fixed, dependent answers recomputed", _correct),
    ("totals", "10. Totals: first asks against repeats", _totals),
)


def run_scenario(
    script: Script,
    graph_path: Path,
    workdir: Path,
    provider: Any,
    settings: AskSettings,
    *,
    misses: Callable[[], int] = lambda: 0,
    on_step: Callable[[Step], None] | None = None,
) -> list[Step]:
    """Run every step against `graph_path` with a new memory store in `workdir`.

    A step that raises is recorded as not ok and the run continues; `misses` reports how many
    requests a recorded run could not serve, so a miss a lower layer turned into a refusal is
    still seen. Returns the steps in order.
    """
    workdir.mkdir(parents=True, exist_ok=True)
    ledger_path = workdir / "memory.rl"
    if ledger_path.exists():
        raise ConfigError(f"{ledger_path} exists: give an empty --workdir")
    graph = open_graph(graph_path, script.graph, script.schema_notes or False)
    meter = Metered(provider)
    run = Run(
        script, graph, graph_path, Ledger.open(ledger_path), ledger_path, workdir, meter,
        settings, misses,
    )  # fmt: skip
    steps = []
    try:
        for key, title, function in STEPS:
            step = Step(key, title)
            before = misses()
            try:
                function(run, step)
            except NotRecordedError as exc:
                step.status, step.detail = NOT_RECORDED, str(exc)
            except QuotaError as exc:
                step.status, step.detail = FAILED, str(exc)
            except ShuttleError as exc:
                step.status, step.detail = FAILED, " ".join(str(exc).split())
            if step.status == OK and misses() > before:
                step.status = NOT_RECORDED
                step.detail = "a model call this step needs is not in the recording"
            if step.status == FAILED and misses() > before:
                step.status = NOT_RECORDED
            step.expect = _plain(step.expect)
            steps.append(step)
            if on_step is not None:
                on_step(step)
    finally:
        run.ledger.close()
        graph.conn.close()
    return steps
