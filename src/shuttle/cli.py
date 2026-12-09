"""Command line. Thin: parse arguments, call a function, print."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from shuttle.config import Settings, load_settings
from shuttle.contracts import Ambiguous, Answer, QuerySource, Refusal, TemplateRecord
from shuttle.errors import ConfigError, ShuttleError
from shuttle.graph import Ledger, TemplateStore, connect
from shuttle.graph.store import MEMORY
from shuttle.misspath import WriterSettings
from shuttle.pipeline import (
    AskSettings,
    Graph,
    affected_by,
    ask,
    correct,
    explain,
    open_graph,
    recompile,
    replay,
    resolve,
)
from shuttle.present import outcome_dict
from shuttle.providers import build_provider
from shuttle.registry import (
    RegistrySettings,
    candidates,
    register_from_answer,
    register_template,
)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        args.run(args)
        return 0
    except ShuttleError as error:
        print(f"shuttle: {error}", file=sys.stderr)
        return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shuttle", description="Graph questions for agents.")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(parent: Any, name: str, run: Any, text: str, *, store: bool, dry_run: bool) -> Any:
        command = parent.add_parser(name, help=text)
        command.set_defaults(run=run)
        if store:
            command.add_argument("--store", required=True, help="the graph to question (.rl)")
            command.add_argument("--graph", help="graph name (default: the store's file name)")
        command.add_argument("--ledger", help="ledger and registry store (default: SHUTTLE_LEDGER)")
        if dry_run:
            command.add_argument(
                "--dry-run", action="store_true", help="no model calls and no writes"
            )
        return command

    config = commands.add_parser("config", help="inspect configuration")
    config_commands = config.add_subparsers(dest="config_command", required=True)
    show = config_commands.add_parser("show", help="resolved backends and models (never keys)")
    show.set_defaults(run=lambda _: print(load_settings().describe()))

    command = add(commands, "ask", _ask, "answer a question, or refuse", store=True, dry_run=True)
    command.add_argument("question")
    command.add_argument("--order", help="rungs to try, e.g. registry,grammar,generator")
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    command = add(commands, "resolve", _resolve, "choose a reading of an ambiguous question",
                  store=True, dry_run=True)  # fmt: skip
    command.add_argument("answer_id")
    command.add_argument("choice", help="the number of a candidate reading, or 'none'")
    command.add_argument("--by", default="caller", help="who is choosing")
    command.add_argument("--note", default="")
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    command = add(commands, "explain", _explain, "the decision trail", store=False, dry_run=False)
    command.add_argument("answer_id")

    command = add(commands, "correct", _correct, "correct a decision", store=True, dry_run=True)
    command.add_argument("decision_id")
    command.add_argument("choice", help="the right option id (true/false for a yes/no decision)")
    command.add_argument("--by", required=True, help="who is correcting")
    command.add_argument("--note", default="")
    command.add_argument("--order", help="rungs to try when recompiling")
    command.add_argument("--no-recompile", action="store_true")

    command = add(commands, "replay", _replay, "re-run the ledger", store=True, dry_run=False)
    command.add_argument("--order", help="replay with this rung order in place of the recorded one")

    templates = commands.add_parser("templates", help="the template registry")
    sub = templates.add_subparsers(dest="templates_command", required=True)
    command = add(sub, "list", _templates_list, "list templates", store=False, dry_run=False)
    command.add_argument("--graph", help="only this graph's templates")
    command = add(sub, "add", _templates_add, "register a template", store=True, dry_run=True)
    command.add_argument("--question", help="the question the query answers")
    command.add_argument("--cypher", help="the query; $name parameters and/or literals")
    command.add_argument("--params", default="{}", help="JSON object of example values")
    command.add_argument("--from-answer", help="register the query of a recorded answer")
    command.add_argument("--literals", action="store_true", help="turn literals into parameters")
    command.add_argument("--description", default="")
    command.add_argument("--by", required=True, help="who or what wrote the template")
    command.add_argument("--approved-by", default="", help="approve it now, as this approver")
    command = add(sub, "approve", _templates_approve, "approve one", store=False, dry_run=True)
    command.add_argument("template_id")
    command.add_argument("--by", required=True, help="the person or named approver")
    command.add_argument("--note", default="")
    command = add(sub, "impact", _templates_impact, "what a rename breaks", store=True,
                  dry_run=False)  # fmt: skip
    command.add_argument("element", help="a label, a relationship type, or Owner.property")

    add(commands, "mcp", _mcp, "serve the tools to an AI agent over MCP (stdio)", store=True,
        dry_run=False)  # fmt: skip
    return parser


# --------------------------------------------------------------------------- helpers


def _ledger(args: argparse.Namespace, settings: Settings, *, write: bool) -> Ledger:
    path = args.ledger or settings.ledger_path
    if not path:
        raise ConfigError("no ledger: pass --ledger or set SHUTTLE_LEDGER to a .rl path")
    dry_run = getattr(args, "dry_run", False)
    read_only = not write or dry_run
    if read_only and not Path(str(path)).exists():
        if write and dry_run:  # nothing to read yet and nothing may be written: use a blank one
            return Ledger(connect(MEMORY, read_only=False))
        raise ConfigError(f"ledger not found: {path}")
    return Ledger.open(path, read_only=read_only)


def _graph(args: argparse.Namespace) -> Graph:
    return open_graph(args.store, args.graph)


def _ask_settings(args: argparse.Namespace, settings: Settings) -> AskSettings:
    order = settings.order
    if getattr(args, "order", None):
        order = tuple(part.strip() for part in args.order.split(",") if part.strip())
    writer = None
    if settings.writer_mode != "off":
        writer = WriterSettings(
            primary_model=settings.writer_primary,
            second_model=settings.writer_second,
            mode=settings.writer_mode,
            on_disagree=settings.on_disagree,
        )
    return AskSettings(
        order=order,
        registry=RegistrySettings(min_trust=settings.min_trust),
        statement_timeout_s=settings.statement_timeout_s,
        row_cap=settings.row_cap,
        writer=writer,
    )


def _provider(settings: Settings, ledger: Ledger) -> Any:
    # The writer's backend is built on first use: a question the registry answers needs no
    # writer key, and a missing key becomes a refusal that names the variable.
    return build_provider(settings, ledger.iter_decisions(), lazy_generate=True)


def _print_outcome(outcome: Answer | Refusal | Ambiguous) -> None:
    data = outcome_dict(outcome)
    if isinstance(outcome, Refusal):
        print(f"refused ({data['reason']}): {data['detail']}")
        if outcome.missing:
            print("missing: " + ", ".join(outcome.missing))
    elif isinstance(outcome, Ambiguous):
        print(f"ambiguous: {data['detail']}")
        for candidate in data["candidates"]:
            print(f"  [{candidate['choice']}] {candidate['reading']}")
            print(f"      {candidate['query']}")
            first = json.dumps(candidate["preview"][:3], ensure_ascii=False, default=str)
            print(f"      {candidate['row_count']} rows; first: {first}")
        print(f"choose with: shuttle resolve {outcome.answer_id} CHOICE --store ...")
    else:
        reused = "a stored template" if outcome.reused else "a new query"
        print(f"answered via {data['path']} ({reused}); trust: {data['trust']}"
              f" ({'; '.join(data['trust_reasons'])})")  # fmt: skip
        if outcome.reading:
            print(f"reading: {outcome.reading}")
        print(f"query: {data['query']}")
        print(f"params: {json.dumps(data['params'], ensure_ascii=False, default=str)}")
        print("\t".join(data["columns"]))
        for row in data["rows"]:
            print("\t".join(json.dumps(v, ensure_ascii=False, default=str) for v in row))
        if outcome.rows.truncated:
            print("(more rows exist)")
    if outcome.answer_id:
        print(f"answer id: {outcome.answer_id}")


def _print_template(record: TemplateRecord) -> None:
    who = f"approved by {record.approved_by}" if record.approved_by else "not approved"
    print(f"{record.id}  {record.status} ({who}; written by {record.proposed_by or 'unknown'})")
    print(f"  trust: {record.trust} ({'; '.join(record.trust_reasons)})")
    print(f"  question: {record.canonical_question}")
    print(f"  query:    {record.template.text}")
    print(f"  graph: {record.template.graph}  used: {record.usage_count}")


# --------------------------------------------------------------------------- commands


def _ask(args: argparse.Namespace) -> None:
    settings = load_settings()
    ask_settings = _ask_settings(args, settings)
    graph = _graph(args)
    ledger = _ledger(args, settings, write=True)
    if args.dry_run:
        print(settings.describe())
        store = TemplateStore(ledger.conn, read_only=True)
        shortlist = candidates(
            args.question, store.list(graph.name), ask_settings.registry, graph.schema
        )
        print(f"dry run: would try {' -> '.join(ask_settings.order)}; nothing called or written")
        print(f"registry candidates ({len(shortlist)} approved templates):")
        for record in shortlist:
            print(f"  {record.id}  {record.canonical_question}")
        return
    outcome = ask(args.question, graph, ledger, _provider(settings, ledger), ask_settings)
    if args.json:
        print(json.dumps(outcome_dict(outcome), ensure_ascii=False, default=str))
    else:
        _print_outcome(outcome)


def _resolve(args: argparse.Namespace) -> None:
    settings = load_settings()
    ledger = _ledger(args, settings, write=True)
    if args.dry_run:
        offered = ledger.candidates(args.answer_id)
        print(f"dry run: would record choice {args.choice} of {len(offered)} candidates")
        for candidate in offered:
            print(f"  [{candidate['choice']}] {candidate['reading']}")
        return
    outcome = resolve(args.answer_id, args.choice, _graph(args), ledger, by=args.by,
                      note=args.note)  # fmt: skip
    if args.json:
        print(json.dumps(outcome_dict(outcome), ensure_ascii=False, default=str))
    else:
        _print_outcome(outcome)


def _explain(args: argparse.Namespace) -> None:
    ledger = _ledger(args, load_settings(), write=False)
    trail = explain(ledger, args.answer_id)
    answer = trail.answer
    print(f"question: {answer.question_text}")
    if answer.query_id is None:
        print(f"refused ({answer.refusal_reason}): {answer.detail}")
    elif trail.query is not None:
        print(f"answered via {answer.path or trail.query.source}: {answer.row_count} rows"
              + (f"; trust: {answer.trust}" if answer.trust else ""))  # fmt: skip
        if answer.reading:
            print(f"reading: {answer.reading}")
        print(f"query:  {trail.query.text}")
        print(f"params: {json.dumps(dict(trail.query.params), ensure_ascii=False, default=str)}")
    if trail.template is not None:
        print(f"template: {trail.template.id} ({trail.template.canonical_question})")
    if answer.recompiled_from:
        print(f"recompiled from answer {answer.recompiled_from}")
    if answer.recompiled_by:
        print(f"replaced by answer {answer.recompiled_by}")
    print("decisions:")
    for d in trail.decisions:
        state = "" if d.effective else f"  [superseded by {d.superseded_by}]"
        who = f" by {d.by}" if d.by else ""
        choice = d.choice if d.kind != "generate" else "(generated query)"
        print(f"  {d.id}  {d.slot} = {choice}  p={d.probability:.2f}  {d.method}{who}{state}")


def _correct(args: argparse.Namespace) -> None:
    settings = load_settings()
    ledger = _ledger(args, settings, write=True)
    if args.dry_run:
        old = ledger.get_decision(args.decision_id)
        affected = affected_by(ledger, args.decision_id)
        print(f"dry run: would change {old.slot} from {old.choice} to {args.choice}")
        print(f"answers that would be recompiled: {len(affected)}")
        for answer in affected:
            print(f"  {answer.id}  {answer.question_text}")
        return
    correction = correct(ledger, args.decision_id, args.choice, by=args.by, note=args.note)
    print(f"recorded correction {correction.decision.id}: {correction.decision.slot} = "
          f"{correction.decision.choice}")  # fmt: skip
    print(f"answers affected: {len(correction.affected)}")
    if args.no_recompile:
        return
    results = recompile(
        correction.decision.id,
        _graph(args),
        ledger,
        _provider(settings, ledger),
        _ask_settings(args, settings),
    )
    for result in results:
        print(f"recompiled {result.old.id} ({result.old.question_text}):")
        _print_outcome(result.new)


def _mcp(args: argparse.Namespace) -> None:
    from shuttle.mcp_server import build_server

    settings = load_settings()
    ledger = _ledger(args, settings, write=True)
    build_server(_graph(args), ledger, _provider(settings, ledger),
                 _ask_settings(args, settings)).run("stdio")  # fmt: skip


def _replay(args: argparse.Namespace) -> None:
    settings = load_settings()
    ledger = _ledger(args, settings, write=False)
    order = None
    if args.order:
        order = tuple(part.strip() for part in args.order.split(",") if part.strip())
    report = replay(_graph(args), ledger, order=order)
    for item in report.items:
        print(f"{'same    ' if item.same else 'DIVERGED'}  {item.answer_id}  {item.question}")
        if not item.same:
            print(f"    recorded: {item.recorded}")
            print(f"    replayed: {item.replayed}")
    print(f"{len(report.items)} answers replayed, {len(report.diverged)} diverged, "
          f"{report.model_calls} model calls")  # fmt: skip
    if report.diverged:
        raise ShuttleError(f"replay diverged on {len(report.diverged)} answers")


def _templates_list(args: argparse.Namespace) -> None:
    ledger = _ledger(args, load_settings(), write=False)
    for record in TemplateStore(ledger.conn, read_only=True).list(args.graph):
        _print_template(record)


def _templates_add(args: argparse.Namespace) -> None:
    settings = load_settings()
    graph = _graph(args)
    ledger = _ledger(args, settings, write=True)
    store = TemplateStore(ledger.conn, read_only=args.dry_run)
    common = {
        "proposed_by": args.by,
        "approved_by": args.approved_by,
        "literals": args.literals,
        "description": args.description,
        "dry_run": args.dry_run,
    }
    if args.from_answer:
        record = register_from_answer(
            ledger, store, graph.conn, graph.schema, args.from_answer, **common
        )
    else:
        if not args.question or not args.cypher:
            raise ConfigError("give --question and --cypher, or --from-answer")
        try:
            params = json.loads(args.params)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"--params is not valid JSON: {exc}") from None
        record = register_template(
            store, graph.conn, graph.schema, args.question, args.cypher, params,
            source=QuerySource.HUMAN, timeout_s=settings.statement_timeout_s, **common,
        )  # fmt: skip
    if args.dry_run:
        print("dry run: the template passed the checks; nothing written")
    _print_template(record)


def _templates_approve(args: argparse.Namespace) -> None:
    ledger = _ledger(args, load_settings(), write=True)
    store = TemplateStore(ledger.conn, read_only=args.dry_run)
    if args.dry_run:
        print("dry run: would approve")
        _print_template(store.get(args.template_id))
        return
    _print_template(store.approve(args.template_id, by=args.by, note=args.note))


def _templates_impact(args: argparse.Namespace) -> None:
    ledger = _ledger(args, load_settings(), write=False)
    graph_name = args.graph or Path(args.store).stem
    impacts = TemplateStore(ledger.conn, read_only=True).impact(graph_name, args.element)
    for impact in impacts:
        print(f"{impact.template_id}  {impact.status}  via {', '.join(impact.via)}  "
              f"answers: {impact.answers}  {impact.canonical_question}")  # fmt: skip
    print(f"{len(impacts)} templates depend on {args.element}")
