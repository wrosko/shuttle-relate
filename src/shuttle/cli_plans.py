"""Command-line commands for compound questions, provenance, impact and schema drift.
Thin: parse arguments, call a function, print. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import json
from typing import Any

from shuttle import cli_findings, cli_targets, findings
from shuttle.config import load_settings
from shuttle.errors import ConfigError, ShuttleError
from shuttle.graph import drift, provenance
from shuttle.graph.plans import PlanStore
from shuttle.plan import CompoundSettings, ask_compound, replay_plans
from shuttle.registry import candidates

JSON_HELP = "print the result as JSON"


def register(commands: Any, add: Any) -> None:
    """Add the commands to the parser. `add` is the helper `shuttle.cli` uses for its own."""
    text = "answer a question that may need several lookups"
    command = add(commands, "compound", _compound, text, store=True, dry_run=True)
    command.add_argument("question", help="the question, in plain language (quote it)")
    command.add_argument("--order", help="rungs to try for each sub-question")
    command.add_argument("--json", action="store_true", help="print the bundle as JSON")
    command.add_argument("--synthesize", action="store_true", help="add a prose answer")
    command.add_argument("--no-proposer", action="store_true",
                         help="never call the generative model to write sub-questions")  # fmt: skip
    cli_targets.add_sql(command)
    command.add_argument("--join", choices=("inner", "left"), default="inner",
                         help="how a cross-store plan joins a fed step to its source")  # fmt: skip

    command = add(commands, "why", _why, "what an answer rests on", store=False, dry_run=False)
    command.add_argument("answer_id", help="an answer id, as printed by `ask` or `--json`")
    command.add_argument("--json", action="store_true", help=JSON_HELP)

    command = add(commands, "impact", _impact, "what a schema element's rename reaches",
                  store=False, dry_run=False)  # fmt: skip
    command.add_argument("element", help="a label, a relationship type, or Owner.property")
    command.add_argument("--definition", action="store_true",
                         help="ELEMENT names a definition (a term, or a field's meaning): show "
                              "what rests on it and who set it")  # fmt: skip
    command.add_argument("--graph", help="the store's name in the memory store")
    command.add_argument("--store", help="the graph's store (its file name is the graph name)")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    cli_targets.add_sql(command)

    text = "diff the live schema against the stored snapshot"
    command = add(commands, "drift", _drift, text, store=True, dry_run=True)
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    cli_targets.add_sql(command)

    plan = commands.add_parser("plan", help="recorded plans of compound questions")
    sub = plan.add_subparsers(dest="plan_command", required=True, metavar="COMMAND")
    command = add(sub, "show", _plan_show, "a plan's steps", store=False, dry_run=False)
    command.add_argument("plan_id", help="a plan id (from `plan list` or `compound`)")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    command = add(sub, "list", _plan_list, "recorded plans", store=False, dry_run=False)
    command.add_argument("--graph", help="only this graph's plans")
    add(sub, "replay", _plan_replay, "re-derive every plan: zero model calls", store=True,
        dry_run=False)  # fmt: skip


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, default=str, indent=1))


def _compound(args: argparse.Namespace) -> None:
    from shuttle import cli

    if args.sql:  # more than one store: a cross-store plan
        return cli_targets.compound(args)

    settings = load_settings()
    ask_settings = cli._ask_settings(args, settings)
    graph = cli._graph(args)
    ledger = cli._ledger(args, settings, write=True)
    if args.dry_run:
        from shuttle.graph import TemplateStore

        print(settings.describe(ledger=args.ledger))
        store = TemplateStore(ledger.conn, read_only=True)
        servable = candidates(
            args.question, store.list(graph.name), ask_settings.registry, graph.schema
        )
        print("dry run: would ask one routing decision over "
              f"{len(servable)} servable templates, then each sub-question via "
              f"{' -> '.join(ask_settings.order)}; nothing called or written")  # fmt: skip
        return
    compound = CompoundSettings(
        ask=ask_settings, proposer=not args.no_proposer, synthesize=args.synthesize
    )
    out = ask_compound(args.question, graph, ledger, cli._provider(settings, ledger), compound)
    if args.json:
        print(json.dumps(out.bundle, ensure_ascii=False, default=str))
        return
    calls = ", ".join(f"{count} {verb}" for verb, count in out.model_calls)
    print(f"{out.kind} question, {len(out.steps)} step(s) ({out.method}); "
          f"complete: {'yes' if out.complete else 'no'}; trust: {out.trust or '-'}; "
          f"model calls: {calls}; cost ${out.cost_usd:.5f}")  # fmt: skip
    for step in out.bundle["steps"]:
        needs = "".join(f" [needs step {d['step']}: {d['value']}]" for d in step["depends_on"])
        print(f"[{step['step']}] {step['question']}{needs}")
        if step["status"] == "answered":
            how = "a stored template" if step["reused"] else "a new query"
            print(f"    answered via {step['path']} ({how}); trust: {step['trust']}; "
                  f"{step['row_count']} rows; answer id: {step['answer_id']}")  # fmt: skip
            if step["reading"]:
                print(f"    reading: {step['reading']}")
            print("    " + "\t".join(step["columns"]))
            for row in step["rows"][:10]:
                print("    " + "\t".join(json.dumps(v, ensure_ascii=False, default=str)
                                         for v in row))  # fmt: skip
        else:
            print(f"    {step['status']}: {step.get('reason', '')} {step.get('detail', '')}")
    for note in out.notes:
        print(f"note: {note}")
    if out.synthesis:
        print(f"answer: {out.synthesis}")
    print(f"plan id: {out.plan_id}")


def _why(args: argparse.Namespace) -> None:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=False)
    if findings.is_finding(ledger, args.answer_id):  # a finding id: its own trail
        found = findings.why_dict(findings.why(ledger, args.answer_id))
        if args.json:
            return _dump(found)
        for line in cli_findings.finding_lines(found["finding"]):
            print(line)
        for path in found["paths"]:
            print("  path: " + " -> ".join(path["path"]))
        return None
    trail = provenance.why(ledger.conn, args.answer_id)
    resting = findings.resting_on_answer(ledger, args.answer_id)
    if args.json:
        _dump({**trail, "findings": resting} if resting else trail)
        return None
    for item in resting:
        print(f'finding {item["finding_id"][:8]} rests on this answer: "{item["title"]}" '
              f"(by {item['by']})")  # fmt: skip
    print(f"question: {trail['question']}")
    print(f"status: {trail['status']}"
          + (f" via {trail['path']}; trust: {trail['trust']}; {trail['row_count']} rows"
             if trail["status"] == "answered" else ""))  # fmt: skip
    if trail["reading"]:
        print(f"reading: {trail['reading']}")
    if trail["query"]:
        print(f"query: {trail['query']}")
        print(f"params: {trail['params']}")
    print("decisions:")
    for d in trail["decisions"]:
        fix = f"  [corrected to {d['corrected_to']} by {d['corrected_by']}]" if d[
            "corrected_by"
        ] else ""  # fmt: skip
        print(f"  {d['id']}  {d['slot']} = {d['choice']}  p={d['probability']:.2f}  "
              f"{d['method']} {d['model']}{fix}")  # fmt: skip
    if trail["template"]:
        print(f"template: {trail['template']} ({trail['template_question']}); written by "
              f"{trail['template_written_by'] or 'unknown'}; {trail['template_answers']} "
              "answers served from it")  # fmt: skip
        print("evidence:")
        for e in trail["evidence"]:
            print(f"  {e['at']}  {e['kind']} by {e['by']}  {e['note']}")
        print("schema elements:")
        for e in trail["schema_elements"]:
            gone = "" if e["present"] else "  [no longer in the graph]"
            print(f"  {e['kind']} {e['name']}{gone}")
    for m in trail.get("meanings") or ():
        what = m["name"] + (f" = {m['value']}" if m["value"] else "")
        doubt = "; may be out of date" if m["stale"] else ""
        print(f"read as: {what}: {m['text']} ({m['source']}, confidence "
              f"{m['confidence']:.2f}{doubt})")  # fmt: skip
        for reason in m["because"]:
            print(f"    because {reason}")
    for p in trail["plans"]:
        print(f"used by plan {p['plan']} step {p['step']}: {p['question']}")
    if trail["replaces"]:
        print("replaces: " + ", ".join(trail["replaces"]))
    if trail["replaced_by"]:
        print("replaced by: " + ", ".join(trail["replaced_by"]))


def _impact(args: argparse.Namespace) -> None:
    from shuttle import cli

    graph = cli_targets.impact_graph(args)
    if not graph:
        raise ConfigError(
            "give --graph NAME or --store PATH to say which graph (or --sql PATH for a SQL store)"
        )
    ledger = cli._ledger(args, load_settings(), write=False)
    if args.definition:
        from shuttle import cli_meanings
        from shuttle.graph.meanings import MeaningStore

        found = cli_meanings.rests_on(
            MeaningStore(ledger.conn, read_only=True), graph, args.element
        )
        return _dump(found) if args.json else cli_meanings.print_rests_on(found)
    reach = provenance.impact(ledger.conn, graph, args.element)
    resting = findings.resting_on_element(ledger, graph, args.element)
    if args.json:
        _dump({**reach, "findings": resting})
        return
    for item in resting:
        print(f'finding {item["finding_id"][:8]}  through {", ".join(item["through"])}  '
              f'"{item["title"]}" (by {item["by"]})')  # fmt: skip
    for row in reach["detail"]:
        print(f"template {row['template']}  through {row['through']}  {row['question']}")
    print(f"{len(reach['templates'])} templates, {len(reach['answers'])} past answers and "
          f"{len(reach['plans'])} plans depend on {args.element}"
          + (f" (via {', '.join(sorted(reach['via']))})" if reach["via"] else "")
          + "; past answers are those served from the templates"
          + (f"; {len(resting)} findings rest on it" if resting else ""))  # fmt: skip
    if not reach["templates"]:
        print(f"(no stored template of {graph} uses {args.element}; names are case-sensitive: "
              "Label, REL_TYPE or Label.property)")  # fmt: skip


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _drift(args: argparse.Namespace) -> None:
    from shuttle import cli

    if args.sql:  # every store: snapshot or drift-check each, and record the map
        return cli_targets.drift(args)
    settings = load_settings()
    graph = cli._graph(args)
    ledger = cli._ledger(args, settings, write=True)
    report = drift.check_drift(graph.conn, ledger.conn, graph.name, dry_run=args.dry_run)
    if args.json:
        _dump(report.__dict__)
        return
    _print_drift(report)


def _print_drift(report: drift.DriftReport) -> None:
    prefix = "dry run: " if report.dry_run else ""
    if report.baseline:
        print(f"{prefix}no snapshot yet; "
              + ("one would be taken" if report.dry_run else f"took {report.snapshot_id}")
              + f" ({report.elements} schema elements)")  # fmt: skip
        return
    verb = "would be marked" if report.dry_run else "marked"
    for name in report.stale_meanings:
        print(f"meaning {verb} stale (the stored values changed): {name}")
    if not report.changed:
        print(f"{prefix}no schema change since snapshot {report.compared_with}")
        return
    print(f"{prefix}schema changed since snapshot {report.compared_with}")
    print("added:   " + (", ".join(report.added) or "-"))
    print("removed: " + (", ".join(report.removed) or "-"))
    for old, new, overlap in report.renames:
        print(f"renamed? {old} -> {new} (sampled values overlap {overlap:.0%})")
    verb = "would be demoted" if report.dry_run else "demoted (no longer served)"
    for item in report.demoted:
        print(f"{verb}: {item.template_id}  uses {', '.join(item.gone)}  "
              f"({_n(item.answers, 'past answer')})  {item.question}")  # fmt: skip
    print(f"{_n(len(report.demoted), 'template')} {verb}"
          + ("" if report.dry_run else f"; new snapshot {report.snapshot_id}"))  # fmt: skip


def _plan_show(args: argparse.Namespace) -> None:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=False)
    rows = provenance.plan_dag(ledger.conn, args.plan_id)
    if args.json:
        _dump(rows)
        return
    head = rows[0]
    print(f"plan {args.plan_id}: {head['question']}")
    print(f"{head['kind']}, steps found by: {head['method']}, asked at {head['at']}")
    for row in rows:
        needs = "".join(f" <- step {n['ord']} ({n['parameter']}={n['value']})"
                        for n in row["needs"])  # fmt: skip
        print(f"[{row['ord']}] {row['sub_question']}{needs}")
        if row["answer"] is None:
            print(f"    {row['status']}: {row['detail']}")
            continue
        reuse = "reused a stored template" if row["reused"] else "new query"
        print(f"    {row['status']} via {row['path'] or '-'} ({reuse}); trust: "
              f"{row['trust'] or '-'}; {row['row_count']} rows; {row['decisions']} decisions; "
              f"answer id: {row['answer']}")  # fmt: skip
        if row["status"] != "answered" and row["detail"]:
            print(f"    {row['detail']}")
    reused = sum(1 for row in rows if row["reused"])
    print(f"{reused} of {len(rows)} steps reused a stored template")


def _plan_list(args: argparse.Namespace) -> None:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=False)
    for row in PlanStore(ledger.conn, read_only=True).list(args.graph):
        plan = row["plan"]
        print(f"{plan['id']}  {plan['at']}  {plan['kind']}/{plan['method']}  "
              f"{len(row['steps'])} steps  {plan['status']}  {row['question']}")  # fmt: skip


def _plan_replay(args: argparse.Namespace) -> None:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=False)
    report = replay_plans(cli._graph(args), ledger)
    for item in report.items:
        print(f"{'same    ' if item.same else 'DIVERGED'}  {item.plan_id}  {item.question}")
        if not item.same:
            print(f"    recorded: {list(item.recorded)}")
            print(f"    replayed: {list(item.replayed)}")
    print(f"{len(report.items)} plans replayed, {len(report.diverged)} diverged, "
          f"{report.model_calls} model calls")  # fmt: skip
    if report.diverged:
        hint = cli.notes_hint(args)
        raise ShuttleError(f"plan replay diverged on {len(report.diverged)} plans{hint}")
