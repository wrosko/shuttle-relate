"""Command-line commands for findings: `note`, `find`, `rerun` and `findings list|show`.
Thin: parse arguments, call a function, print. Registered by `shuttle.cli`. No model call."""

from __future__ import annotations

import argparse
import json
from typing import Any

from shuttle import findings
from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.providers import build_provider

CALLER_HELP = "who you are (recorded with the finding; default: anonymous)"


def register(commands: Any, add: Any) -> None:
    text = "store a conclusion with the answers it rests on (ids from `run` or `ask`)"
    command = add(commands, "note", _note, text, store=True, dry_run=True)
    command.add_argument("text", help="the conclusion, in your own words (quote it)")
    command.add_argument("--title", required=True, help="one line")
    command.add_argument("--kind", default="finding", choices=findings.KINDS)
    command.add_argument("--answer", action="append", default=[], metavar="ANSWER_ID",
                         help="an answer it rests on (repeat)")  # fmt: skip
    command.add_argument("--question", default="", help="the question it answers")
    command.add_argument("--entity", action="append", default=[], metavar="LABEL:KEY[:NAME]",
                         help="a specific thing it is about (repeat)")  # fmt: skip
    command.add_argument("--purpose", action="append", default=[], metavar="ANSWER_ID=TEXT",
                         help="what one step was for (repeat)")  # fmt: skip
    command.add_argument("--supersedes", default="", help="the id of a finding this replaces")
    command.add_argument("--caller", default="", help=CALLER_HELP)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    text = "stored conclusions for a question, each with its queries, flow and freshness"
    command = add(commands, "find", _find, text, store=True, dry_run=False)
    command.add_argument("question", nargs="?", default="", help="in plain words (quote it)")
    _filters(command)
    command.add_argument("--caller", default="", help="your id: your recent queries are seeds")
    command.add_argument("--no-check", action="store_true",
                         help="do not run the queries behind each finding again")  # fmt: skip
    command.add_argument("--limit", type=int, default=5)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    text = "run a finding's recorded flow again, as it was or with a step changed"
    command = add(commands, "rerun", _rerun, text, store=True, dry_run=True)
    command.add_argument("id", help="a finding id or a flow's plan id (or a unique start)")
    text = "values replaced by name in every step, as a JSON object"
    command.add_argument("--params", default="{}", help=text)
    command.add_argument("--replace", action="append", default=[], metavar="OLD=NEW",
                         help="swap text in every step's query and values (repeat)")  # fmt: skip
    command.add_argument("--overrides", default="{}",
                         help='per-step changes as JSON: {"2": {"params": {...}}}')  # fmt: skip
    command.add_argument("--from-step", type=int, default=1)
    command.add_argument("--caller", default="", help=CALLER_HELP)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    group = commands.add_parser("findings", help="list or show stored findings")
    sub = group.add_subparsers(dest="findings_command", required=True, metavar="COMMAND")
    command = add(sub, "list", _list, "stored findings, newest first", store=False, dry_run=False)
    command.add_argument("--graph", help="graph name (default: every graph in the memory)")
    _filters(command)
    command.add_argument("--json", action="store_true", help="print the findings as JSON")
    text = "one finding: what it rests on, its flow and the paths to its fields"
    command = add(sub, "show", _show, text, store=False, dry_run=False)
    command.add_argument("id", help="a finding id, or a unique start of one")
    command.add_argument("--store", help="the graph (.rl): also run its queries again")
    command.add_argument("--graph", help="graph name (default: the store's file name)")
    command.add_argument("--json", action="store_true", help="print the finding as JSON")


def _filters(command: Any) -> None:
    command.add_argument("--field", action="append", default=[], help="about this field")
    command.add_argument("--label", action="append", default=[], help="about this label")
    command.add_argument("--entity-name", action="append", default=[], metavar="TEXT",
                         help="about an entity with this key or name part")  # fmt: skip
    command.add_argument("--agent", default="", help="written by this agent")
    command.add_argument("--kind", default="", help="finding, definition, route or dead_end")
    command.add_argument("--since", default="", help="written at or after this ISO date")
    command.add_argument("--ruled-out", action="store_true",
                         help="only dead ends: findings of kind dead_end, and findings whose "
                         "flow has a step that led nowhere")  # fmt: skip


def _filter(args: argparse.Namespace, *, superseded: bool = False) -> findings.Filters:
    return findings.Filters(
        tuple(args.field), tuple(args.label), tuple(args.entity_name), args.agent, args.kind,
        args.since, superseded, args.ruled_out,
    )  # fmt: skip


def _object(text: str, flag: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise ConfigError(f"{flag} must be a JSON object")
    return value


def _dump(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, default=str))


def _open(args: argparse.Namespace, *, write: bool) -> tuple[Any, Any, Any, Any]:
    from shuttle import cli

    settings = load_settings()
    graph = cli._graph(args)
    ledger = cli._ledger(args, settings, write=write)
    # note, find and rerun only embed (locally): neither model backend is built, so these
    # commands need no key
    provider = build_provider(
        settings, ledger.iter_decisions(), lazy_generate=True, lazy_decide=True
    )
    return graph, ledger, provider, cli._ask_settings(args, settings)


def finding_lines(data: dict[str, Any]) -> list[str]:
    """One finding (as `finding_dict` or `hit_dict` gives it) as terminal lines."""
    lines = [
        f'{data["kind"]} {data["finding_id"][:8]}: "{data["title"]}"',
        f"  by {data['by'] or 'unknown'} at {data['at'][:19]}; {data['status']}",
        f"  question: {data['question']}",
        f"  {data['text']}",
    ]
    fresh = data.get("freshness")
    if fresh and fresh["status"] != "not_checked":
        lines.append(f"  freshness: {fresh['status']}" + (
            f" ({fresh['detail']})" if fresh.get("detail") else ""))  # fmt: skip
    if data.get("matched"):
        lines.append(f"  reached by: {', '.join(data['matched'])}; shares "
                     f"{data['word_overlap']:.0%} of the question's words")  # fmt: skip
    for item in data.get("changed", ()):
        lines.append(f"  rests on something that changed: {item['what']}: {item['name']}")
    if data["fields"]:
        lines.append("  about: " + ", ".join(data["fields"]))
    for e in data["entities"]:
        lines.append(f"  entity: {e['label']} {e['key']} {e['name']}".rstrip())
    for s in data["rests_on"]:
        lines.append(f"  rests on {s['answer_id'][:8]} ({s['row_count']} rows): {s['query']}")
        if s["params"]:
            lines.append(f"    with {json.dumps(s['params'], ensure_ascii=False, default=str)}")
    flow = data.get("flow")
    if flow:
        lines.append(f"  flow {flow['plan_id'][:8]}:")
        for step in flow["steps"]:
            mark = "" if step["role"] == "support" else f" [{step['role'].replace('_', ' ')}]"
            rows = f"{step['row_count']} rows" if step["outcome"] == "rows" else step["outcome"]
            lines.append(f"    {step['step']}. {step['purpose'] or '(no purpose given)'}: "
                         f"{rows}{mark}")  # fmt: skip
        for link in flow.get("reworked_as", ()):
            what = link["changed"] or "as it was"
            lines.append(f"    run again by {link['by']} ({what}): flow {link['plan_id'][:8]}")
    for other in data.get("shares_steps_with", ()):
        lines.append(f'  shares a stored query with {other["finding_id"][:8]} "{other["title"]}"')
    for old in data.get("supersedes", ()):
        lines.append(f"  supersedes {old[:8]}")
    for new in data.get("superseded_by", ()):
        lines.append(f"  superseded by {new[:8]}")
    return lines


def _note(args: argparse.Namespace) -> None:
    entities = []
    for item in args.entity:
        parts = item.split(":", 2)
        if len(parts) < 2:
            raise ConfigError("--entity is LABEL:KEY or LABEL:KEY:NAME")
        entities.append({"label": parts[0], "key": parts[1], "name": (parts[2:] or [""])[0]})
    purposes = {}
    for item in args.purpose:
        answer_id, _, said = item.partition("=")
        purposes[answer_id.strip()] = said.strip()
    graph, ledger, provider, _ask = _open(args, write=not args.dry_run)
    try:
        noted = findings.note(
            args.text, args.title, graph, ledger, provider, kind=args.kind,
            answer_ids=args.answer, question=args.question, entities=entities,
            purposes=purposes, supersedes=args.supersedes, caller=args.caller,
            dry_run=args.dry_run,
        )  # fmt: skip
    finally:
        ledger.close()
    data = findings.noted_dict(noted)
    if args.json:
        return _dump(data)
    if noted.dry_run:
        print(f"dry run: would store a {data['kind']} resting on {len(data['rests_on'])} "
              f"answers, about {len(data['fields'])} fields, with a flow of "
              f"{len(data['flow']['steps'])} steps; nothing written")  # fmt: skip
        return None
    for line in finding_lines(data):
        print(line)
    return None


def _find(args: argparse.Namespace) -> None:
    graph, ledger, provider, _ask_settings = _open(args, write=True)
    try:
        hits = findings.find(
            args.question, graph, ledger, provider, filters=_filter(args), caller=args.caller,
            check=not args.no_check, limit=args.limit,
        )  # fmt: skip
    finally:
        ledger.close()
    data = findings.found_dict(hits)
    if args.json:
        return _dump(data)
    if not hits:
        print("no stored finding matches")
    for hit in hits:  # a person reads them all; the agent's tool lists the near ones short
        lines = finding_lines(findings.hit_dict(hit))
        if not hit.on_question:
            lines.insert(1, "  near the question, not about it by its words (the agent's `find` "
                            "asks the decision model; this command asks none)")  # fmt: skip
        for line in lines:
            print(line)
    return None


def rerun_lines(data: dict[str, Any]) -> list[str]:
    verb = "would run" if data["status"] == "would_rerun" else "ran"
    lines = [f"{verb} flow {data['derived_from'][:8]}"
             + (f" as flow {data['plan_id'][:8]}" if data["plan_id"] else "")
             + (f"; changed: {data['changed']}" if data["changed"] else "")]  # fmt: skip
    for step in data["steps"]:
        if step["outcome"] in ("rows", "empty"):
            same = {True: "same rows as recorded", False: "other rows than recorded",
                    None: "not compared"}[step["matches_recorded"]]  # fmt: skip
            said = f"{step['row_count']} rows, {same}"
        else:
            said = f"{step['outcome']}: {step.get('detail', '')}"
        lines.append(f"  {step['step']}. {step['purpose'] or step['query'][:60]}: {said}")
    lines.append(f"{data['matching']} of {data['compared']} compared steps match the record")
    return lines


def _rerun(args: argparse.Namespace) -> None:
    params = _object(args.params, "--params")
    overrides = _object(args.overrides, "--overrides")
    if any("=" not in pair for pair in args.replace):
        raise ConfigError("--replace takes OLD=NEW")
    replace = dict(pair.split("=", 1) for pair in args.replace)
    graph, ledger, _provider, ask_settings = _open(args, write=not args.dry_run)
    try:
        done = findings.rerun(
            args.id, graph, ledger, overrides=overrides, params=params, replace=replace or None,
            from_step=args.from_step, caller=args.caller, dry_run=args.dry_run,
            ask_settings=ask_settings,
        )  # fmt: skip
    finally:
        ledger.close()
    data = findings.rerun_dict(done)
    if args.json:
        return _dump(data)
    for line in rerun_lines(data):
        print(line)
    return None


def _list(args: argparse.Namespace) -> None:
    from shuttle import cli
    from shuttle.graph import findings as stored

    ledger = cli._ledger(args, load_settings(), write=False)
    try:
        names = [args.graph] if args.graph else stored.graphs(ledger.conn)
        chosen = _filter(args, superseded=True)
        found = [f for name in names for f in findings.listed(ledger, name, chosen)]
    finally:
        ledger.close()
    if args.json:
        return _dump([findings.finding_dict(f, flow=False) for f in found])
    if not found:
        print("no findings stored")
    for f in found:
        mark = "" if f.status == "current" else f" [{f.status}]"
        mark += " [rests on something that changed]" if f.changed else ""
        print(f'{f.id[:8]}  {f.at[:19]}  {f.by:<12} {f.kind:<10} "{f.title}"  '
              f"({len(f.rests_on)} answers, {len(f.fields)} fields){mark}")  # fmt: skip
    return None


def _show(args: argparse.Namespace) -> None:
    from shuttle import cli

    settings = load_settings()
    ledger = cli._ledger(args, settings, write=False)
    try:
        trail = findings.why(ledger, args.id)
        finding = trail["finding"]
        fresh = findings.Freshness()
        if args.store:
            graph = cli._graph(args)
            fresh = findings.freshness(finding.id, graph, ledger)
    finally:
        ledger.close()
    data = findings.hit_dict(findings.Hit(finding, freshness=fresh))
    if args.json:
        return _dump({**data, "paths": trail["paths"]})
    for line in finding_lines(data):
        print(line)
    seen = set()
    for path in trail["paths"]:
        if path["nodes"][-1]["label"] != "SchemaElement":
            continue
        said = " -> ".join(f"{n['label']} {str(n['name'])[:40]}" for n in path["nodes"])
        if said not in seen:
            seen.add(said)
            print(f"  path: {said}")
    return None
