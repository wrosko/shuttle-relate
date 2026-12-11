"""The MCP server: fifteen tools over one graph and one ledger, for AI agents (six more in
teach mode: `run`, `remember`, `ask_deep`, and for findings `note`, `find`, `rerun`).

Thin on purpose: each tool calls a pipeline, present or graph function and returns a JSON
object. Errors the pipeline raises on purpose become one-line tool errors. stdout carries the
protocol only; diagnostics go to stderr.
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Callable, Sequence
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from shuttle import findings, recall
from shuttle import teach as teaching
from shuttle.contracts import DecisionRecord
from shuttle.errors import ShuttleError
from shuttle.graph import Ledger, TemplateStore, drift, provenance
from shuttle.graph import teach as memory
from shuttle.graph.meanings import MeaningStore
from shuttle.graph.plans import PlanStore
from shuttle.mcp_text import (
    ASK,
    ASK_COMPOUND,
    ASK_DEEP,
    ASK_TEACH,
    CORRECT,
    DEFINITIONS,
    DESCRIBE,
    DRIFT,
    EXPLAIN,
    FIND,
    IMPACT,
    INSTRUCTIONS,
    INSTRUCTIONS_SEVERAL,
    NOTE,
    PLAN,
    RECALL,
    REMEMBER,
    RERUN,
    RESOLVE,
    RUN,
    SCHEMA,
    SET_DEFINITION,
    TARGET,
    TEMPLATES,
    WHY,
)
from shuttle.meanings.describe import describe
from shuttle.pipeline import AskSettings, Graph, recompile
from shuttle.pipeline import ask as pipeline_ask
from shuttle.pipeline import correct as pipeline_correct
from shuttle.pipeline import explain as pipeline_explain
from shuttle.pipeline import resolve as pipeline_resolve
from shuttle.plan import CompoundSettings, ask_compound
from shuttle.plan.cross import CrossSettings, ask_cross
from shuttle.plan.model import CompoundAnswer
from shuttle.present import outcome_dict, template_dict
from shuttle.targets.router import SEVERAL, ask_routed, pick


def _plain(value: Any) -> Any:
    """`value` as plain JSON types: tuples to lists, dataclasses to dicts, keys to strings,
    anything else that is not a JSON scalar to its string."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _one_line(error: BaseException) -> str:
    return " ".join(str(error).split()) or type(error).__name__


ANONYMOUS = "anonymous"
SDK_CLIENT_NAME = "mcp"  # what the MCP SDK sends when a client sets no name: names nobody


def _client_name(ctx: Context | None) -> str:
    """The client's name from `initialize` (`client_info.name`); "" when not given, only
    the SDK's default, or when there is no session (a tool called in process through
    `call_tool`, as `bench/` does: the SDK raises ValueError there)."""
    try:
        name = ctx.session.client_params.client_info.name or ""  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        return ""
    return "" if name == SDK_CLIENT_NAME else name


def _answer_ids(result: dict[str, Any]) -> list[str]:
    """The answer ids in a tool result: its own (`ask`) and its steps' (`ask_compound`)."""
    steps = result.get("steps")
    ids = [result.get("answer_id", "")]
    ids += (
        [s.get("answer_id", "") for s in steps if isinstance(s, dict)]
        if isinstance(steps, list)
        else []
    )
    return [i for i in dict.fromkeys(ids) if isinstance(i, str) and i]


def _decision(record: DecisionRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "slot": record.slot,
        "kind": record.kind,
        "choice": record.choice,  # for kind "generate": the writer's JSON output text
        "probability": record.probability,
        "method": str(record.method),
        "model": record.model,
        "by": record.by,
        "superseded_by": record.superseded_by,
    }


@dataclasses.dataclass(frozen=True)
class _Shared:
    """What the tools of one server close over: its stores, ledger, provider and settings,
    and the helpers `build_server` defines once for all of them."""

    graph: Graph
    ledger: Ledger
    provider: Any
    settings: AskSettings
    others: Sequence[Graph]
    stores: tuple[Graph, ...]
    teach: teaching.TeachSettings | None
    describer: str
    store: Callable[[str], Graph]
    caller_of: Callable[[str, Context | None], str]
    asked_as: Callable[[str, Context | None, dict[str, Any]], None]
    guarded: Callable[[Any], dict[str, Any]]


def build_server(
    graph: Graph,
    ledger: Ledger,
    provider: Any,
    settings: AskSettings | None = None,
    others: Sequence[Graph] = (),
    teach: teaching.TeachSettings | None = None,
) -> MCPServer:
    """The server for one open graph and ledger. `provider` serves every model call.

    `others` are further stores (SQL targets) served beside the graph. With none, every tool
    behaves as it always has and `target` must be left empty. With some, `ask`, `ask_compound`
    and `schema` take a store name in `target`; left empty, `ask` lets one decision choose the
    store and `ask_compound` plans across all of them.

    `teach` turns teach mode on for the graph: `ask` hands a miss back to the caller with a
    brief instead of calling the writers, and `run`, `remember` and `ask_deep` are served."""
    settings = settings or AskSettings()
    stores = (graph, *others)
    describer = settings.writer.primary_model if settings.writer else ""
    several = INSTRUCTIONS_SEVERAL.format(names=", ".join(g.name for g in stores))
    server = MCPServer("shuttle", instructions=INSTRUCTIONS + (several if others else ""))

    def store(target: str) -> Graph:
        return pick(stores, target) if target else graph

    # The tools are `async def` on purpose: they then run on the event-loop thread, which is
    # where the graph and ledger connections were opened (Relate connections are thread-affine).
    # One call at a time is also what a single ledger wants.

    def caller_of(caller: str, ctx: Context | None) -> str:
        """Who a tool call is from: the `caller` argument, else the client's name given at
        initialize, else "" (every tool that records a caller uses this)."""
        return caller.strip() or _client_name(ctx).strip()

    def asked_as(caller: str, ctx: Context | None, result: dict[str, Any]) -> None:
        """Record who this answer went to, as `run` does: the `caller` argument, else the
        client's name given at initialize, else nothing. Attribution only; never fails an ask."""
        who = caller_of(caller, ctx)
        if not who:
            return
        for answer_id in _answer_ids(result):
            with contextlib.suppress(ShuttleError):
                memory.link_asker(ledger.conn, answer_id, who)

    def guarded(run: Any) -> dict[str, Any]:
        try:
            return run()
        except ShuttleError as error:
            raise ToolError(_one_line(error)) from None

    shared = _Shared(
        graph=graph,
        ledger=ledger,
        provider=provider,
        settings=settings,
        others=others,
        stores=stores,
        teach=teach,
        describer=describer,
        store=store,
        caller_of=caller_of,
        asked_as=asked_as,
        guarded=guarded,
    )
    _register_asking(server, shared)
    _register_inspection(server, shared)
    _register_meanings(server, shared)
    if teach is not None:
        _register_teach(server, shared)
    return server


def _register_asking(server: MCPServer, shared: _Shared) -> None:
    """`ask`, `resolve`, `explain` and `correct`."""
    graph, ledger, provider = shared.graph, shared.ledger, shared.provider
    settings, others, stores, teach = shared.settings, shared.others, shared.stores, shared.teach
    caller_of, asked_as, guarded = shared.caller_of, shared.asked_as, shared.guarded

    teaches = teach is not None
    ask_text = ASK + (ASK_TEACH if teaches else "") + (TARGET if others else "")

    @server.tool(name="ask", description=ask_text)
    async def ask(
        question: str, target: str = "", caller: str = "", ctx: Context | None = None
    ) -> dict[str, Any]:
        result = await _ask(question, target, caller_of(caller, ctx))
        asked_as(caller, ctx, result)
        if result.get("store", graph.name) == graph.name:
            result = recall.annotate(ledger, graph, result)
        return result

    async def _ask(question: str, target: str, asker: str = "") -> dict[str, Any]:
        if teaches and (target == graph.name or not (target or others)):

            def taught() -> dict[str, Any]:
                outcome = teaching.ask(
                    question, graph, ledger, provider, settings, teach, asker=asker
                )
                related = teaching.related(ledger, getattr(outcome, "template_id", ""), teach)
                data = teaching.ask_dict(outcome, related)
                if isinstance(outcome, teaching.Miss):  # conclusions stored on this subject
                    hits = findings.for_brief(question, graph, ledger, provider)
                    data = findings.with_findings(data, hits)
                elif data.get("status") == "refused":  # the data cannot; a conclusion may
                    hits = findings.for_brief(question, graph, ledger, provider, judge=True)
                    data = findings.with_findings(data, hits)
                return data

            return guarded(taught)
        if not others and not target:
            return guarded(
                lambda: outcome_dict(
                    pipeline_ask(question, graph, ledger, provider, settings, asker=asker)
                )
            )

        def run() -> dict[str, Any]:
            outcome = ask_routed(question, stores, ledger, provider, settings, target=target)
            if isinstance(outcome, CompoundAnswer):  # no one store answered: planned across
                return {"store": SEVERAL, "status": "planned", **_plain(outcome.bundle)}
            return {"store": outcome.question.graph, **outcome_dict(outcome)}

        return guarded(run)

    @server.tool(name="resolve", description=RESOLVE)
    async def resolve(
        answer_id: str, choice: str, note: str = "", caller: str = "", ctx: Context | None = None
    ) -> dict[str, Any]:
        return guarded(
            lambda: outcome_dict(
                pipeline_resolve(
                    answer_id,
                    choice,
                    graph,
                    ledger,
                    settings,
                    by=caller_of(caller, ctx) or ANONYMOUS,
                    note=note,
                )  # fmt: skip
            )
        )

    @server.tool(name="explain", description=EXPLAIN)
    async def explain(answer_id: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            trail = pipeline_explain(ledger, answer_id)
            answer, query = trail.answer, trail.query
            return {
                "answer_id": answer.id,
                "question": answer.question_text,
                "status": str(answer.status),
                "path": answer.path,
                "trust": answer.trust,
                "reading": answer.reading,
                "refusal_reason": answer.refusal_reason,
                "detail": answer.detail,
                "query": query.text if query else None,
                "params": dict(query.params) if query else None,
                "template": template_dict(trail.template) if trail.template else None,
                "decisions": [_decision(d) for d in trail.decisions],
            }

        return guarded(run)

    @server.tool(name="correct", description=CORRECT)
    async def correct(
        decision_id: str, choice: str, note: str = "", caller: str = "", ctx: Context | None = None
    ) -> dict[str, Any]:
        by = caller_of(caller, ctx) or ANONYMOUS

        def run() -> dict[str, Any]:
            correction = pipeline_correct(ledger, decision_id, choice or None, by=by, note=note)
            results = recompile(correction.decision.id, graph, ledger, provider, settings)
            return {
                "decision_id": correction.decision.id,
                "affected_answers": [a.id for a in correction.affected],
                "dependants": _plain(correction.dependants),
                "recompiled": [
                    {"old_answer_id": r.old.id, "new": outcome_dict(r.new)} for r in results
                ],
            }

        return guarded(run)


def _register_inspection(server: MCPServer, shared: _Shared) -> None:
    """`schema`, `templates`, `ask_compound`, and what answers rest on: `why`, `recall`,
    `impact` and `drift`."""
    graph, ledger, provider = shared.graph, shared.ledger, shared.provider
    settings, others, stores, store = shared.settings, shared.others, shared.stores, shared.store
    caller_of, asked_as, guarded = shared.caller_of, shared.asked_as, shared.guarded

    @server.tool(name="schema", description=SCHEMA + (TARGET if others else ""))
    async def schema(target: str = "") -> dict[str, Any]:
        def run() -> dict[str, Any]:
            chosen = store(target)
            out = {
                "graph": chosen.name,
                "text": chosen.schema.describe(),
                "labels": list(chosen.schema.labels),
                "relationship_types": list(chosen.schema.relationship_types),
            }
            if others:  # say what else there is, and what kind of store this one is
                out["kind"] = chosen.schema.target.kind
                out["stores"] = [{"name": g.name, "kind": g.schema.target.kind} for g in stores]
            return out

        return guarded(run)

    @server.tool(name="templates", description=TEMPLATES)
    async def templates(element: str = "") -> dict[str, Any]:
        def run() -> dict[str, Any]:
            store = TemplateStore(ledger.conn, read_only=True)
            if not element:
                return {"templates": [template_dict(t) for t in store.list(graph.name)]}
            return {
                "element": element,
                "impact": [
                    {
                        "template_id": i.template_id,
                        "question": i.canonical_question,
                        "status": i.status,
                        "trust": i.trust,
                        "via": list(i.via),
                        "answers": i.answers,
                    }
                    for i in store.impact(graph.name, element)
                ],
            }

        return guarded(run)

    @server.tool(name="ask_compound", description=ASK_COMPOUND + (TARGET if others else ""))
    async def ask_compound_tool(
        question: str,
        synthesize: bool = False,
        target: str = "",
        caller: str = "",
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        result = await _ask_compound(question, synthesize, target)
        asked_as(caller, ctx, result)
        return result

    async def _ask_compound(question: str, synthesize: bool, target: str) -> dict[str, Any]:
        compound = CompoundSettings(ask=settings, synthesize=synthesize)
        if others and not target:  # plan across every store

            def run() -> dict[str, Any]:
                cross = CrossSettings(ask=settings)
                return _plain(ask_cross(question, stores, ledger, provider, cross).bundle)

            return guarded(run)
        return guarded(
            lambda: _plain(ask_compound(question, store(target), ledger, provider, compound).bundle)
        )

    @server.tool(name="why", description=WHY)
    async def why(answer_id: str) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if findings.is_finding(ledger, answer_id):  # a finding id: its own trail
                return _plain(findings.why_dict(findings.why(ledger, answer_id)))
            trail = _plain(provenance.why(ledger.conn, answer_id))
            resting = findings.resting_on_answer(ledger, answer_id)
            return {**trail, "findings": resting} if resting else trail

        return guarded(run)

    @server.tool(name="recall", description=RECALL)
    async def recall_tool(
        template_id: str,
        correct_with: str = "",
        recompute: bool = False,
        note: str = "",
        caller: str = "",
        dry_run: bool = False,
        scope: str = "everyone",
        team: str = "",
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        by = caller_of(caller, ctx) or ANONYMOUS

        def run() -> dict[str, Any]:
            out: dict[str, Any] = {}
            subject = template_id
            if correct_with:
                out["corrected"] = recall.correct(
                    ledger, graph, template_id, by=by, new_id=correct_with,
                    note=note, dry_run=dry_run, scope=scope, team=team,
                )  # fmt: skip
                subject = out["corrected"]["old"]  # "everyone" corrects the family's default
            elif scope != "everyone":
                raise ShuttleError("a correction for one asker or team needs `correct_with`")
            if recompute and not (dry_run and correct_with):
                scoped = out.get("corrected", {}).get("scope", "everyone") != "everyone"
                out["recompute"] = recall.recompute(
                    ledger, graph, subject, settings, dry_run=dry_run,
                    new_id=out["corrected"]["new"] if scoped else "",
                    agents=out["corrected"]["readers"] if scoped else None,
                )  # fmt: skip
            report = recall.report(ledger.conn, subject)
            # findings that rest on an answer of this stored query, by path; after a
            # recompute their queries are run again to say whose supporting rows changed
            checked = graph if recompute and not dry_run else None
            resting = findings.resting_on_template(ledger, checked, report["id"])
            return _plain({**report, **out, **({"findings": resting} if resting else {})})

        return guarded(run)

    @server.tool(name="impact", description=IMPACT + (TARGET if others else ""))
    async def impact(element: str, target: str = "") -> dict[str, Any]:
        return guarded(
            lambda: {
                "element": element,
                **_plain(provenance.impact(ledger.conn, store(target).name, element)),
                "findings": findings.resting_on_element(ledger, store(target).name, element),
            }
        )

    @server.tool(name="drift", description=DRIFT)
    async def drift_tool(apply: bool = False) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            report = drift.check_drift(graph.conn, ledger.conn, graph.name, dry_run=not apply)
            return {**_plain(report), "changed": report.changed}

        return guarded(run)


def _register_meanings(server: MCPServer, shared: _Shared) -> None:
    """`describe`, `definitions`, `set_definition` and `plan`."""
    graph, ledger, provider, others = shared.graph, shared.ledger, shared.provider, shared.others
    store, describer = shared.store, shared.describer
    caller_of, guarded = shared.caller_of, shared.guarded

    @server.tool(name="describe", description=DESCRIBE + (TARGET if others else ""))
    async def describe_tool(target: str = "", apply: bool = False) -> dict[str, Any]:
        return guarded(
            lambda: dataclasses.asdict(
                describe(store(target), ledger, provider, model=describer, dry_run=not apply)
            )
        )

    @server.tool(name="definitions", description=DEFINITIONS + (TARGET if others else ""))
    async def definitions(name: str = "", value: str = "", target: str = "") -> dict[str, Any]:
        def run() -> dict[str, Any]:
            held = MeaningStore(ledger.conn, read_only=True)
            graph_name = store(target).name
            if name:
                record = held.get(graph_name, name, value)
                return {
                    "definition": _plain(held.rests_on(graph_name, name, value)),
                    "evidence": [dataclasses.asdict(e) for e in record.evidence] if record else [],
                }
            return {
                "definitions": [
                    {"kind": r.kind, "name": r.name, "value": r.value, "meaning": r.text,
                     "confidence": r.confidence, "source": r.source, "set_by": r.by or r.model,
                     "stale": r.stale, "uses": r.uses}
                    for r in held.list(graph_name)
                ],
                "uses_not_yet_shown": held.pending(graph_name),
            }  # fmt: skip

        return guarded(run)

    @server.tool(name="set_definition", description=SET_DEFINITION + (TARGET if others else ""))
    async def set_definition(
        name: str, meaning: str, value: str = "", reads: list[str] | None = None,
        caller: str = "", note: str = "", keep_templates: bool = False, target: str = "",
        ctx: Context | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        by = caller_of(caller, ctx) or ANONYMOUS

        def run() -> dict[str, Any]:
            held = MeaningStore(ledger.conn)
            graph_name = store(target).name
            kind = held._kind_of(graph_name, name)
            if kind is None:  # not a schema element: a business term
                return held.define(graph_name, name, meaning, reads=reads or (), by=by, note=note)
            return held.correct(graph_name, kind, name, meaning, value=value, by=by, note=note,
                                demote=not keep_templates)  # fmt: skip

        return guarded(run)

    @server.tool(name="plan", description=PLAN)
    async def plan(plan_id: str = "") -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if plan_id:
                return {
                    "plan_id": plan_id,
                    "steps": _plain(provenance.plan_dag(ledger.conn, plan_id)),
                }
            rows = PlanStore(ledger.conn, read_only=True).list(graph.name)
            return {
                "plans": [
                    {
                        "plan_id": r["plan"]["id"],
                        "at": r["plan"]["at"],
                        "kind": r["plan"]["kind"],
                        "method": r["plan"]["method"],
                        "status": r["plan"]["status"],
                        "question": r["question"],
                        "steps": len(r["steps"]),
                    }
                    for r in rows
                ]
            }

        return guarded(run)


def _register_teach(server: MCPServer, shared: _Shared) -> None:
    """Teach mode: `run`, `remember`, `ask_deep`, and for findings `note`, `find`, `rerun`."""
    graph, ledger, provider = shared.graph, shared.ledger, shared.provider
    settings, teach = shared.settings, shared.teach
    caller_of, asked_as, guarded = shared.caller_of, shared.asked_as, shared.guarded

    @server.tool(name="run", description=RUN)
    async def run(
        query: str, params: dict[str, Any] | None = None, question: str = "",
        caller: str = "", ctx: Context | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        who = caller_of(caller, ctx)

        def ran() -> dict[str, Any]:
            outcome = teaching.run(query, params, question, graph, ledger, settings, caller=who)
            # a failed query is kept for a finding's flow only under an id the agent passed
            # (`note` traces only those): a client's name is every session's
            findings.attempted(ledger, graph, outcome, query, params, question, caller)
            return teaching.run_dict(outcome)

        return guarded(ran)

    @server.tool(name="remember", description=REMEMBER)
    async def remember(
        answer_id: str, caller: str = "", ctx: Context | None = None
    ) -> dict[str, Any]:
        def kept() -> dict[str, Any]:
            # who taught it: the `caller`, else whoever ran the query, else the client
            who = caller.strip()
            if not who:
                with contextlib.suppress(ShuttleError):
                    who = memory.answer_agent(ledger.conn, answer_id)
            who = who or _client_name(ctx).strip()
            return teaching.remembered_dict(
                teaching.remember(answer_id, graph, ledger, provider, settings, teach, caller=who)
            )

        return guarded(kept)

    @server.tool(name="ask_deep", description=ASK_DEEP)
    async def ask_deep(
        question: str, caller: str = "", ctx: Context | None = None
    ) -> dict[str, Any]:
        asker = caller_of(caller, ctx)
        result = guarded(
            lambda: outcome_dict(
                pipeline_ask(question, graph, ledger, provider, settings, asker=asker)
            )
        )
        asked_as(caller, ctx, result)
        return result

    @server.tool(name="note", description=NOTE)
    async def note(
        text: str, title: str, kind: str = "finding", answer_ids: list[str] | None = None,
        question: str = "", entities: list[dict[str, str]] | None = None,
        purposes: dict[str, str] | None = None, supersedes: str = "", caller: str = "",
        dry_run: bool = False, ctx: Context | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        who = caller_of(caller, ctx)
        return guarded(
            lambda: findings.noted_dict(
                findings.note(
                    text,
                    title,
                    graph,
                    ledger,
                    provider,
                    kind=kind,
                    answer_ids=answer_ids or (),
                    question=question,
                    entities=entities or (),
                    purposes=purposes,
                    supersedes=supersedes,
                    caller=who,
                    dry_run=dry_run,
                    # a client's name is every session's, not one investigation's: with
                    # it standing in, other sessions' steps would be read as this one's
                    trace=bool(caller.strip()),
                )  # fmt: skip
            )
        )

    @server.tool(name="find", description=FIND)
    async def find(
        question: str = "", fields: list[str] | None = None,
        labels: list[str] | None = None, entities: list[str] | None = None,
        agent: str = "", kind: str = "", since: str = "", caller: str = "",
        check: bool = True, limit: int = 5, ruled_out: bool = False,
        ctx: Context | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        who = caller_of(caller, ctx)
        filters = findings.Filters(
            tuple(fields or ()), tuple(labels or ()), tuple(entities or ()), agent, kind,
            since, ruled_out=ruled_out,
        )  # fmt: skip
        return guarded(
            lambda: findings.found_dict(
                findings.find(
                    question,
                    graph,
                    ledger,
                    provider,
                    filters=filters,
                    caller=who,
                    check=check,
                    limit=limit,
                    judge=True,
                )  # fmt: skip
            )
        )

    @server.tool(name="rerun", description=RERUN)
    async def rerun(
        id: str, overrides: dict[str, dict[str, Any]] | None = None,
        params: dict[str, Any] | None = None, from_step: int = 1, caller: str = "",
        dry_run: bool = False, replace: dict[str, str] | None = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        who = caller_of(caller, ctx)
        return guarded(
            lambda: findings.rerun_dict(
                findings.rerun(
                    id,
                    graph,
                    ledger,
                    overrides=overrides,
                    params=params,
                    replace=replace,
                    from_step=from_step,
                    caller=who,
                    dry_run=dry_run,
                    ask_settings=settings,
                )  # fmt: skip
            )
        )
