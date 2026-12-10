"""Command-line commands for recall and blind spots: `shuttle recall` and `shuttle blindspots`.
Thin: parse arguments, call a function, print. Registered by `shuttle.cli`. No model call."""

from __future__ import annotations

import argparse
import json
from typing import Any

from shuttle import findings, recall
from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.graph import blindspots
from shuttle.graph.registry import TemplateStore


def register(commands: Any, add: Any) -> None:
    text = (
        "every answer that rested on one stored query, and who got it; correct it once and "
        "recompute those answers (no model call)"
    )
    command = add(commands, "recall", _recall, text, store=False, dry_run=True)
    command.add_argument("template_id", help="the stored query's id, or a unique start of it")
    command.add_argument("--store", help="the graph (.rl); needed to correct or recompute")
    command.add_argument("--graph", help="graph name (default: the store's file name)")
    command.add_argument(
        "--correct-with",
        metavar="TEMPLATE_ID",
        help="correct it with this other stored query (for example its second opinion)",
    )
    command.add_argument("--cypher", help="or correct it with this query text ($name parameters)")
    command.add_argument("--params", default="{}", help="example values for --cypher, as JSON")
    command.add_argument("--by", default="", help="who corrects (required to correct)")
    command.add_argument("--note", default="", help="why, kept with the correction")
    command.add_argument(
        "--for",
        dest="scope",
        choices=("everyone", "me", "team"),
        default="everyone",
        help="whose reading changes: everyone (default: the old query is retired), me (only "
        "--by: the old query stays everyone else's) or team (--team, or --by's team)",
    )
    command.add_argument("--team", default="", help="with --for team: the team")
    command.add_argument(
        "--recompute",
        action="store_true",
        help="re-run the correcting query for every answer that rested on this one",
    )
    command.add_argument("--json", action="store_true", help="print the result as JSON")

    text = "read stored queries for comparisons with fixed values and note what they leave out"
    command = add(commands, "blindspots", _blindspots, text, store=True, dry_run=True)
    command.add_argument("--force", action="store_true", help="read every stored query again")
    command.add_argument("--json", action="store_true", help="print the notes as JSON")


def _recall(args: argparse.Namespace) -> None:
    from shuttle import cli

    settings = load_settings()
    writes = bool(args.correct_with or args.cypher or args.recompute)
    if writes and not args.store:
        raise ConfigError("correcting or recomputing runs queries: pass --store GRAPH.rl")
    ledger = cli._ledger(args, settings, write=writes)
    out: dict[str, Any] = {}
    try:
        graph = cli._graph(args) if writes else None
        subject = args.template_id
        if args.correct_with or args.cypher:
            out["corrected"] = recall.correct(
                ledger, graph, args.template_id, by=args.by, new_id=args.correct_with or "",
                cypher=args.cypher or "", params=json.loads(args.params), note=args.note,
                dry_run=args.dry_run, scope=args.scope, team=args.team,
            )  # fmt: skip
            subject = out["corrected"]["old"]
        elif args.scope != "everyone":
            raise ConfigError("--for me or --for team needs --correct-with or --cypher")
        scoped = out.get("corrected", {}).get("readers")
        if args.recompute and not (args.dry_run and "corrected" in out):
            out["recompute"] = recall.recompute(
                ledger, graph, subject, cli._ask_settings(args, settings),
                dry_run=args.dry_run, new_id=out["corrected"]["new"] if scoped else "",
                agents=scoped,
            )  # fmt: skip
        out["report"] = recall.report(ledger.conn, subject)
        checked = graph if args.recompute and not args.dry_run else None
        resting = findings.resting_on_template(ledger, checked, out["report"]["id"])
        if resting:
            out["findings"] = resting
    finally:
        ledger.close()
    if args.json:
        print(json.dumps(out, ensure_ascii=False, default=str))
        return
    for line in report_lines(out["report"]):
        print(line)
    if "corrected" in out:
        done = out["corrected"]
        verb = "would be corrected" if done["dry_run"] else "corrected"
        whose = {"me": f" for {done['by']} only", "team": f" for team {done['team']} only"}
        print(f"{verb}{whose.get(done['scope'], '')} by {done['by']} with stored query "
              f"{done['new']}: {done['answers']} answers rested on it")  # fmt: skip
        if done["scope"] != "everyone":
            print("  the old query stays everyone else's reading; the new one is kept as "
                  "another reading of the same words")  # fmt: skip
    if "recompute" in out:
        for line in recompute_lines(out["recompute"]):
            print(line)
    for line in finding_lines(out.get("findings", ())):
        print(line)


def report_lines(report: dict[str, Any]) -> list[str]:
    """A recall report as terminal lines."""
    lines = [
        f'stored query {report["id"]}: "{report["question"]}"',
        f"  written by {report['written_by'] or 'unknown'}; trust {report['trust']}",
    ]
    lines += [f"  note: {n['note']}" for n in report["notes"]]
    agents = ", ".join(report["agents"]) or "no named agent"
    kept = sum(1 for row in report["served"] if row.get("how") == "kept from")
    split = f" ({report['answers'] - kept} served from it, {kept} kept from it)"
    lines.append(
        f"  {report['answers']} answers rested on it{split}, given to {agents}"
        + (f"; {len(report['plans'])} multi-step questions used them" if report["plans"] else "")
    )
    if report["unasked"]:
        lines.append(
            f"  {report['unasked']} of them answered a question that did not name the values "
            "the query filters on"
        )
    for row in report["served"]:
        who = ", ".join(row["agents"]) or "-"
        mark = " [recomputed]" if row["recomputed_as"] else ""
        mark += " [values not asked for]" if row["unasked"] else ""
        lines.append(
            f'    {row["at"][:19]}  {who:<12} {row["answer"][:8]}  "{row["question"]}"{mark}'
        )
    for other in report["opinions"][:3]:
        path = " -> ".join(str(n["name"]) for n in other["path"][1:-1])
        lines.append(
            f"  second opinion, {other['hops']} hops away through {path}: "
            f'"{other["question"]}" {other["says"]} ({other["id"][:8]})'
        )
    for link in report["corrected_by"]:
        lines.append(
            f'  corrected by {link["by"]}: replaced by {link["id"][:8]} "{link["question"]}"; '
            f"{report['recomputed']} of {report['answers']} answers recomputed"
        )
        lines += [f"    run with {recall.filled_text(v)}" for v in link.get("filled", [])]
    for link in report["corrects"]:
        lines.append(f'  corrects {link["id"][:8]} "{link["question"]}" (by {link["by"]})')
    return lines


def finding_lines(resting: Any) -> list[str]:
    """The findings that rest on a stored query, as terminal lines."""
    lines = []
    for item in resting:
        said = f'finding {item["finding_id"][:8]} "{item["title"]}" (by {item["by"]}) rests on it'
        if item["changed"]:
            said += "; rests on something that changed (" + "; ".join(item["changed"]) + ")"
        if "freshness" in item:
            said += f"; supporting rows now: {item['freshness']} ({item['detail']})"
        lines.append(said)
    return lines


def recompute_lines(done: dict[str, Any]) -> list[str]:
    verb = "would be recomputed" if done["dry_run"] else "recomputed"
    lines = [
        f"{len(done['recomputed'])} answers {verb} with stored query {done['new'][:8]}, "
        f"no model call ({done['already']} already were; {len(done['skipped'])} skipped)"
    ]
    for item in done["recomputed"]:
        new = (
            f" -> {item['new_answer'][:8]}, {item['new_rows']} rows" if "new_answer" in item else ""
        )
        note = f" ({item['note']})" if item.get("note") else ""
        if item.get("filled"):
            note = f" with {recall.filled_text(item['filled'])}{note}"
        lines.append(f'    {item["answer"][:8]}{new}  "{item["question"]}"{note}')
    for item in done["skipped"]:
        lines.append(f'    {item["answer"][:8]} skipped ({item["why"]})  "{item["question"]}"')
    return lines


def _blindspots(args: argparse.Namespace) -> None:
    from shuttle import cli

    settings = load_settings()
    graph = cli._graph(args)
    ledger = cli._ledger(args, settings, write=True)
    try:
        written = 0
        if not args.dry_run:
            written = blindspots.record(ledger.conn, graph.conn, graph.name, force=args.force)
        found = []
        for record in TemplateStore(ledger.conn, read_only=True).list(graph.name):
            for note in blindspots.template_notes(ledger.conn, record.id):
                found.append({"template": record.id, "question": record.canonical_question, **note})
    finally:
        ledger.close()
    if args.json:
        print(json.dumps({"written": written, "notes": found}, ensure_ascii=False))
        return
    if args.dry_run:
        print("dry run: nothing read from the data, nothing written; notes already stored:")
    else:
        print(f"{written} comparisons with fixed values linked to their fields")
    for item in found:
        print(f'  {item["template"][:8]}  {item["note"]}  "{item["question"]}"')
