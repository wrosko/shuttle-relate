"""Command line. Thin: parse arguments, call a function, print."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from shuttle import (
    cli_demo,
    cli_findings,
    cli_meanings,
    cli_plans,
    cli_recall,
    cli_targets,
    cli_teach,
    cli_templates,
    cli_try,
    cli_ui,
    readings,
    recall,
)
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
from shuttle.retrieve import RetrievalSettings

LEDGER_HELP = "the memory store (.rl; default: $SHUTTLE_LEDGER)"
ANSWER_HELP = "an answer id, as printed by `ask` or `--json`"
NOTE_HELP = "a line kept with the record"
SEED_HELP = "random seed (default: 7, the committed data)"
SCALE_HELP = "tiny, small (the committed data), medium or large"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        args.run(args)
        return 0
    except ShuttleError as error:
        print(f"shuttle: {error}", file=sys.stderr)
        return 2


def _add(parent: Any, name: str, run: Any, text: str, *, store: bool, dry_run: bool) -> Any:
    command = parent.add_parser(name, help=text)
    command.set_defaults(run=run)
    if store:
        command.add_argument("--store", required=True, help="the graph to question (.rl)")
        command.add_argument("--graph", help="graph name (default: the store's file name)")
    command.add_argument("--ledger", help=LEDGER_HELP)
    if dry_run:
        command.add_argument("--dry-run", action="store_true", help="no model calls and no writes")
    return command


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shuttle",
        description="Plain-language questions over a Relate graph, for AI agents: answered from "
        "stored query templates or freshly written queries, or refused. Every judgment is kept "
        "in one Relate memory store and reused.",
        epilog="Start here (two keys in .env):  shuttle try --web\n"
        "Without keys, a recording:      shuttle demo setup  &&  shuttle demo run\n"
        "Check your setup:               shuttle doctor\n"
        "Serve the tools to an agent:    shuttle mcp --store data/company.rl --ledger LEDGER.rl\n"
        "Every command that writes takes --dry-run. Errors are one line.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    _register_core(commands)
    _register_templates(commands)
    _register_demo(commands)
    _register_store(commands)

    command = _add(commands, "mcp", _mcp, "serve the tools to an AI agent over MCP (stdio)",
                   store=True, dry_run=False)  # fmt: skip
    cli_targets.add_sql(command)
    cli_plans.register(commands, _add)
    cli_meanings.register(commands, _add)
    cli_teach.register(commands, _add)
    cli_recall.register(commands, _add)
    cli_findings.register(commands, _add)
    cli_ui.register(commands)
    cli_try.register(commands)
    return parser


def _register_core(commands: Any) -> None:
    config = commands.add_parser("config", help="inspect configuration")
    config_commands = config.add_subparsers(dest="config_command", required=True, metavar="COMMAND")
    show = config_commands.add_parser("show", help="resolved backends and models (never keys)")
    show.set_defaults(run=lambda _: print(load_settings().describe()))

    command = _add(commands, "ask", _ask, "answer a question, or refuse", store=True, dry_run=True)
    command.add_argument("question", help="the question, in plain language (quote it)")
    command.add_argument("--order", help="rungs to try, e.g. registry,grammar,generator")
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")
    command.add_argument("--miss", choices=("teach", "writers"),
                         help="what a miss does (default: writers)")  # fmt: skip
    command.add_argument("--as", dest="asker", default="",
                         help="who asks: their own reading of the words, if they hold one, is "
                         "served, and the answer is recorded as theirs")  # fmt: skip
    cli_targets.add_sql(command, target=True)

    command = _add(commands, "resolve", _resolve, "choose a reading of an ambiguous question",
                   store=True, dry_run=True)  # fmt: skip
    command.add_argument("answer_id", help="the id of the ambiguous answer")
    command.add_argument("choice", help="the number of a candidate reading, or 'none'")
    command.add_argument(
        "--by",
        default="anonymous",
        help="the caller id to record (default: anonymous, labelled as such)",
    )
    command.add_argument("--note", default="", help=NOTE_HELP)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    command = _add(
        commands, "explain", _explain, "the decision trail of an answer", store=False, dry_run=False
    )
    command.add_argument("answer_id", help=ANSWER_HELP)

    command = _add(commands, "correct", _correct, "correct a decision", store=True, dry_run=True)
    command.add_argument("decision_id", help="the decision to correct (from `shuttle explain`)")
    command.add_argument("choice", help="the right option id (true/false for a yes/no decision)")
    command.add_argument("--by", required=True, help="who is correcting")
    command.add_argument("--note", default="", help=NOTE_HELP)
    command.add_argument("--order", help="rungs to try when recompiling")
    command.add_argument(
        "--no-recompile", action="store_true", help="record the correction; recompute nothing"
    )

    command = _add(
        commands,
        "replay",
        _replay,
        "re-run every recorded answer from the memory store: zero model calls",
        store=True,
        dry_run=False,
    )
    command.add_argument("--order", help="replay with this rung order in place of the recorded one")


def _register_templates(commands: Any) -> None:
    templates = commands.add_parser("templates", help="the template registry")
    sub = templates.add_subparsers(dest="templates_command", required=True, metavar="COMMAND")
    command = _add(sub, "list", _templates_list, "list templates", store=False, dry_run=False)
    command.add_argument("--graph", help="only this graph's templates")
    command = _add(sub, "add", _templates_add, "register a template", store=True, dry_run=True)
    command.add_argument("--question", help="the question the query answers")
    command.add_argument("--cypher", help="the query; $name parameters and/or literals")
    command.add_argument("--params", default="{}", help="JSON object of example values")
    command.add_argument("--from-answer", help="register the query of a recorded answer")
    command.add_argument("--literals", action="store_true", help="turn literals into parameters")
    command.add_argument("--description", default="", help="what the query returns, in words")
    command.add_argument("--by", required=True, help="who or what wrote the template")
    command.add_argument("--approved-by", default="", help="approve it now, as this approver")
    cli_templates.add_search(sub, _add)
    cli_templates.add_embed(commands, _add)
    command = _add(sub, "approve", _templates_approve, "record a person's approval of a template",
                   store=False, dry_run=True)  # fmt: skip
    command.add_argument("template_id", help="the template's id (from `templates list`)")
    command.add_argument("--by", required=True, help="the person or named approver")
    command.add_argument("--note", default="", help=NOTE_HELP)
    command = _add(sub, "impact", _templates_impact, "what a rename breaks", store=True,
                   dry_run=False)  # fmt: skip
    command.add_argument("element", help="a label, a relationship type, or Owner.property")


def _register_demo(commands: Any) -> None:
    demo = commands.add_parser(
        "demo", help="the demo: set up the synthetic company graph, run it, record it"
    )
    demo_commands = demo.add_subparsers(dest="demo_command", required=True, metavar="COMMAND")
    command = demo_commands.add_parser("generate", help="generate the company graph into a store")
    command.set_defaults(run=_demo_generate)
    command.add_argument("--scale", choices=_scales(), default="small", help=SCALE_HELP)
    command.add_argument("--seed", type=int, default=7, help=SEED_HELP)
    command.add_argument("--out", default="data/company.rl", help="store to write (.rl)")
    command.add_argument("--force", action="store_true", help="replace an existing store")
    command.add_argument("--dry-run", action="store_true", help="print counts; write nothing")
    command = demo_commands.add_parser(
        "cryptic",
        help="build the cryptic twin: the same data under terse legacy-style names, with "
        "the question sets' gold rewritten and verified",
    )
    command.set_defaults(run=_demo_cryptic)
    command.add_argument("--out", required=True, help="folder to write (stores, questions, key)")
    command.add_argument("--data", help="folder with the original question files (default: ./data)")
    command.add_argument("--scale", choices=_scales(), default="small", help=SCALE_HELP)
    command.add_argument("--seed", type=int, default=7, help=SEED_HELP)
    command.add_argument("--force", action="store_true", help="replace the folder's contents")
    command.add_argument("--dry-run", action="store_true", help="build in memory; write nothing")
    command = demo_commands.add_parser("questions", help="build questions with gold Cypher")
    command.set_defaults(run=_demo_questions)
    command.add_argument("--store", required=True, help="the generated store (.rl), read-only")
    command.add_argument("--out", default="data/questions.jsonl", help="file to write (.jsonl)")
    command.add_argument("--seed", type=int, default=7, help=SEED_HELP)
    command.add_argument(
        "--per-shape", type=int, default=8, help="paraphrases built per question shape (8)"
    )
    command.add_argument("--dry-run", action="store_true", help="build and report; write nothing")
    command = demo_commands.add_parser(
        "setup", help="build data/company.rl from the committed dump and verify it"
    )
    command.set_defaults(run=_demo_setup)
    command.add_argument("--data", help="folder with company-small.jsonl.gz (default: ./data)")
    command.add_argument("--store", help="store to write (default: <data>/company.rl)")
    command.add_argument("--force", action="store_true", help="replace an existing store")
    command.add_argument("--dry-run", action="store_true", help="parse and checksum only")
    command.add_argument("--no-sql", action="store_true", help="skip the SQLite finance store")

    cli_demo.register(demo_commands, commands)
    cli_targets.register(demo_commands)


def _register_store(commands: Any) -> None:
    store = commands.add_parser("store", help="portable dump and load of Relate stores")
    store_commands = store.add_subparsers(dest="store_command", required=True, metavar="COMMAND")
    command = store_commands.add_parser("dump", help="write a store to a .jsonl.gz dump")
    command.set_defaults(run=_store_dump)
    command.add_argument("store", help="the store to read (.rl), opened read-only")
    command.add_argument("--out", required=True, help="the dump file (.jsonl.gz)")
    command.add_argument("--name", help="name recorded in the header (default: the store's name)")
    command.add_argument("--force", action="store_true", help="replace an existing dump")
    command.add_argument(
        "--dry-run", action="store_true", help="read and fingerprint; write nothing"
    )
    command = store_commands.add_parser("load", help="load a dump into a new store, verified")
    command.set_defaults(run=_store_load)
    command.add_argument("dump", help="the dump file (.jsonl.gz)")
    command.add_argument("--out", help="the store to create (.rl); required unless --check")
    command.add_argument("--force", action="store_true", help="replace an existing store")
    command.add_argument("--check", action="store_true", help="load in memory and verify only")
    command.add_argument("--dry-run", action="store_true", help="parse and checksum only")

    command = store_commands.add_parser(
        "query", help="run one read-only query on a store as it is; no memory, no model"
    )
    command.set_defaults(run=_store_query)
    command.add_argument("store", help="the store to read (.rl), opened read-only")
    command.add_argument("query", help="the query (quote it)")
    command.add_argument("--params", default="{}", help="its parameters, as a JSON object")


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
            second_prompt=settings.writer_second_prompt,
            mode=settings.writer_mode,
            on_disagree=settings.on_disagree,
        )
    return AskSettings(
        order=order,
        registry=RegistrySettings(min_trust=settings.min_trust),
        retrieval=RetrievalSettings(
            above=settings.shortlist_above,
            fallback="" if settings.match_fallback == "off" else settings.match_fallback,
            fallback_above=settings.two_stage_above,
        ),
        statement_timeout_s=settings.statement_timeout_s,
        row_cap=settings.row_cap,
        writer=writer,
    )


def _provider(settings: Settings, ledger: Ledger) -> Any:
    # The writer's backend is built on first use: a question the registry answers needs no
    # writer key, and a missing key becomes a refusal that names the variable.
    return build_provider(settings, ledger.iter_decisions(), lazy_generate=True)


def _print_notes(data: Mapping[str, Any]) -> None:
    if data.get("reading_for"):
        print(readings.said(data))
    for note in data.get("blind_spots", ()):
        print(f"note: the stored query {note['note']}")


def asked_by(ledger: Ledger, outcome: Any, asker: str) -> None:
    """Record who an answer went to (`--as`), as the MCP server does with `caller`."""
    answer_id = getattr(outcome, "answer_id", "")
    if asker and answer_id and not ledger.read_only:
        from shuttle.graph.teach import link_asker

        link_asker(ledger.conn, answer_id, asker)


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
    if args.sql or args.target:  # more than one store: route, or ask the named one
        return cli_targets.ask(args)
    settings = load_settings()
    if args.miss == "teach" and not args.dry_run:  # people get the writers unless they ask
        return cli_teach.ask(args)
    ask_settings = _ask_settings(args, settings)
    graph = _graph(args)
    ledger = _ledger(args, settings, write=True)
    if args.dry_run:
        print(settings.describe(ledger=args.ledger))
        store = TemplateStore(ledger.conn, read_only=True)
        shortlist = candidates(
            args.question, store.list(graph.name), ask_settings.registry, graph.schema
        )
        print(f"dry run: would try {' -> '.join(ask_settings.order)}; nothing called or written")
        print(f"registry candidates ({len(shortlist)} approved templates):")
        for record in shortlist:
            print(f"  {record.id}  {record.canonical_question}")
        return
    outcome = ask(
        args.question, graph, ledger, _provider(settings, ledger), ask_settings,
        asker=args.asker,
    )  # fmt: skip
    asked_by(ledger, outcome, args.asker)
    noted = recall.annotate(ledger, graph, outcome_dict(outcome))
    if args.json:
        print(json.dumps(noted, ensure_ascii=False, default=str))
    else:
        _print_outcome(outcome)
        _print_notes(noted)


def _resolve(args: argparse.Namespace) -> None:
    settings = load_settings()
    ledger = _ledger(args, settings, write=True)
    if args.dry_run:
        ledger.get_answer(args.answer_id)  # an unknown id is an error here too
        offered = ledger.candidates(args.answer_id)
        if not offered:
            raise ConfigError(
                f"answer {args.answer_id} is not ambiguous: there is nothing to resolve"
            )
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
    reach = correction.dependants
    if reach.get("templates"):
        print(f"templates reached: {', '.join(reach['templates'])}")
        print(f"answers served from them: {len(reach['answers'])}; "
              f"plans using those answers: {', '.join(reach['plans']) or 'none'}")  # fmt: skip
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


def _scales() -> list[str]:
    from shuttle.demo.builder import SCALES

    return list(SCALES)


def _demo_cryptic(args: argparse.Namespace) -> None:
    from shuttle.demo.cryptic_build import build_twin
    from shuttle.demo.setup import data_dir

    result = build_twin(Path(args.out), data_dir(args.data), seed=args.seed, scale=args.scale,
                        force=args.force, dry_run=args.dry_run)  # fmt: skip
    print(f"cryptic twin: {result.nodes} nodes, {result.relationships} relationships")
    if args.dry_run:
        print("dry run: nothing written")
        return
    print(
        f"questions rewritten and verified against the original: {result.questions} graph, "
        f"{result.sql_questions} SQL, {result.cross_questions} cross-store; 0 differ"
    )
    print(f"wrote {result.out}")


def _demo_generate(args: argparse.Namespace) -> None:
    from shuttle.demo.generate import generate

    result = generate(args.seed, args.scale, Path(args.out), force=args.force, dry_run=args.dry_run)
    print(
        f"seed={result.seed} scale={result.scale}: {sum(result.nodes.values())} nodes, "
        f"{sum(result.rels.values())} relationships (built in {result.build_s:.1f}s)"
    )
    for label, count in result.nodes.items():
        print(f"  node {label:14s} {count}")
    for kind, count in result.rels.items():
        print(f"  rel  {kind:20s} {count}")
    if args.dry_run:
        print("dry run: nothing written")
    else:
        print(
            f"wrote {result.path} ({result.size_bytes / 1e6:.1f} MB); "
            f"load {result.load_s:.1f}s, total {result.build_s + result.load_s:.1f}s"
        )


def _demo_questions(args: argparse.Namespace) -> None:
    from shuttle.graph.demo_questions import build_questions

    store = Path(args.store)
    if store.suffix != ".rl" or not store.exists():
        raise ConfigError(f"store not found (a .rl file): {store}")
    records, report = build_questions(
        store, args.out, args.seed, args.per_shape, dry_run=args.dry_run
    )
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    shapes = len({r["shape_id"] for r in answerable})
    other = len({r["shape_id"] for r in unanswerable})
    print(
        f"{len(records)} questions over {shapes + other} shapes: {len(answerable)} answerable "
        f"({shapes} shapes) and {len(unanswerable)} unanswerable ({other} shapes)"
    )
    for key, value in report.items():
        if value:
            print(f"  {key}: {value}")
    print("dry run: nothing written" if args.dry_run else f"wrote {args.out}")


def _demo_setup(args: argparse.Namespace) -> None:
    from shuttle.demo import memory as demo_memory
    from shuttle.demo.setup import data_dir, setup

    data = data_dir(args.data)
    result = setup(
        data, Path(args.store) if args.store else None, force=args.force, dry_run=args.dry_run
    )
    state = "verified" if result.verified else "MISMATCH"
    where = "" if result.store is None else f" -> {result.store}"
    print(
        f"{result.nodes} nodes, {result.rels} relationships, {state}, {result.seconds:.1f}s{where}"
    )
    if not args.no_sql:
        cli_targets.setup_sql(data, result.store, force=args.force, dry_run=args.dry_run)
    if result.store is None:
        print("dry run: nothing written")
        return
    if demo_memory.dump_path(data).is_file():
        loaded = demo_memory.load(data, force=True)
        state = "verified" if loaded["ok"] else "MISMATCH"
        print(
            f"recorded memory of the demo agents: {loaded['nodes']} nodes, {loaded['rels']} "
            f"relationships, {state} -> {loaded['store']}"
        )
        _demo_findings(data, Path(loaded["store"]), result.store)
    print("\nNext, live (two keys in .env):  uv run shuttle try --web")
    print("Next, a recording (no key):    uv run shuttle demo run   or   uv run shuttle ui --demo")
    question = result.question or "How many customers are active?"
    store = _relative(result.store)
    print("With your keys in .env (see README):")
    ledger = store.parent / "ledger.rl"
    print(f'  uv run shuttle ask --store {store} --ledger {ledger} "{question}"')


def _demo_findings(data: Path, recorded: Path, store: Path) -> None:
    """A second memory store, the recorded one plus the findings layer, when the layer file is
    there. The recorded store itself is left as loaded. No model call."""
    from shuttle.demo import findings_layer
    from shuttle.errors import ShuttleError

    layer = findings_layer.layer_path(data)
    if not layer.is_file():
        return
    out = recorded.with_name(findings_layer.STORE_NAME)
    shutil.copyfile(recorded, out)
    try:
        done = findings_layer.apply(layer, out, store)
    except ShuttleError as exc:
        out.unlink(missing_ok=True)
        print(f"the findings layer was not applied: {' '.join(str(exc).split())}")
        return
    print(f"the same memory with {len(done['findings'])} findings of a recorded run -> {out}")


def _relative(path: Path) -> Path:
    """`path` relative to the working directory when it is below it, for hints to copy."""
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve())
    except ValueError:
        return Path(path)


def _store_dump(args: argparse.Namespace) -> None:
    from shuttle.graph.dumpio import dump_store

    store, out = Path(args.store), Path(args.out)
    if store.suffix != ".rl" or not store.exists():
        raise ConfigError(f"store not found (a .rl file): {store}")
    if out.exists() and not (args.force or args.dry_run):
        raise ConfigError(f"{out} exists; pass --force to replace it")
    header = dump_store(store, out, args.name, dry_run=args.dry_run)
    print(
        f"{header['nodes']} nodes, {header['rels']} relationships, "
        f"hashes {header['node_hash']} {header['rel_hash']}"
    )
    print(
        "dry run: nothing written"
        if args.dry_run
        else f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB)"
    )


def _store_query(args: argparse.Namespace) -> None:
    from shuttle.graph import records
    from shuttle.graph.store import connect

    store = Path(args.store)
    if store.suffix != ".rl" or not store.exists():
        raise ConfigError(f"store not found (a .rl file): {store}")
    try:
        params = json.loads(args.params)
    except ValueError:
        params = None
    if not isinstance(params, dict):
        raise ConfigError("--params must be a JSON object")
    conn = connect(store, read_only=True)
    try:
        columns, rows, more = records.read(conn, args.query, params)
    finally:
        conn.close()
    print("\t".join(columns))
    for row in rows:
        print("\t".join(json.dumps(v, ensure_ascii=False, default=str) for v in row))
    print(f"({len(rows)} row{'' if len(rows) == 1 else 's'}{', more not shown' if more else ''})")


def _store_load(args: argparse.Namespace) -> None:
    from shuttle.graph.dumpio import DumpError, load_dump

    dump = Path(args.dump)
    if not dump.is_file():
        raise ConfigError(f"dump not found: {dump}")
    if not (args.out or args.check or args.dry_run):
        raise ConfigError(
            "pass --out STORE.rl to write a store, or --check / --dry-run to verify only"
        )
    out = None if args.check or args.dry_run else Path(args.out)
    result = load_dump(dump, out, force=args.force, dry_run=args.dry_run)
    loaded = result["loaded"]
    state = "verified" if result["ok"] else "MISMATCH"
    print(f"{loaded['nodes']} nodes, {loaded['rels']} relationships, {state}")
    if not result["ok"]:
        raise DumpError("the loaded graph does not match the dump header")
    if out is not None:
        print(f"wrote {out}")


def _mcp(args: argparse.Namespace) -> None:
    from shuttle.mcp_server import build_server

    settings = load_settings()
    ledger = _ledger(args, settings, write=True)
    # Start without keys: the read-only tools need none; a tool that needs a model then
    # returns a refusal naming the missing variable.
    provider = build_provider(settings, ledger.iter_decisions(), lazy_generate=True,
                              lazy_decide=True)  # fmt: skip
    missing = settings.missing_keys()
    if missing:
        print(f"shuttle mcp: {' and '.join(missing)} not set: schema, templates, explain, why, "
              "impact, drift and plan work; ask, ask_compound, resolve and correct refuse when "
              "they need a model call", file=sys.stderr)  # fmt: skip
    server = build_server(
        _graph(args), ledger, provider, _ask_settings(args, settings),
        others=cli_targets.sql_graphs(args),
        teach=cli_teach.TeachSettings() if settings.miss == "teach" else None,
    )  # fmt: skip
    server.run("stdio")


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
        raise ShuttleError(f"replay diverged on {len(report.diverged)} answers{notes_hint(args)}")


def notes_hint(args: argparse.Namespace) -> str:
    """Why a replay may diverge: schema notes found beside the store change every decision
    state, so a memory store recorded without them (the demo's) does not replay with them."""
    from shuttle.graph.schema import notes_beside

    if os.environ.get("SHUTTLE_SCHEMA_NOTES", "").strip():
        return ""
    notes = notes_beside(args.store)
    if notes is None:
        return ""
    return (
        f" (schema notes from {notes} were attached; a memory store recorded without them, "
        "such as the demo's, replays with SHUTTLE_SCHEMA_NOTES=off)"
    )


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
