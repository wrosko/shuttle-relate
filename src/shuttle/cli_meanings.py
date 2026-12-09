"""`shuttle describe` and `shuttle meanings`: draft, list, show, correct and refresh what the
schema's elements mean. Thin: parse arguments, call a function, print."""

from __future__ import annotations

import argparse
import dataclasses
import json
from typing import Any

from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.graph.meanings import MeaningStore
from shuttle.graph.registry import LABEL, PROPERTY, RELATIONSHIP
from shuttle.meanings.describe import describe

JSON_HELP = "print the result as JSON"


def register(commands: Any, add: Any) -> None:
    from shuttle import cli_targets

    text = "draft what every label, relationship, field and coded value means, from the data"
    command = add(commands, "describe", _describe, text, store=True, dry_run=True)
    command.add_argument("--model", default="", help="describer model (default: primary writer)")
    command.add_argument("--per-call", type=int, default=4, help="labels per model call")
    command.add_argument("--sample", type=int, default=2000, help="rows sampled per label")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    cli_targets.add_sql(command)

    meanings = commands.add_parser("meanings", help="recorded meanings of schema elements")
    sub = meanings.add_subparsers(dest="meanings_command", required=True, metavar="COMMAND")
    command = add(sub, "list", _list, "current meanings of a store", store=False, dry_run=False)
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    command = add(sub, "show", _show, "one meaning with its evidence", store=False, dry_run=False)
    command.add_argument("element", help="a label, a relationship type, or Owner.property")
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--value", default="", help="a coded value of the property")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    text = "replace a meaning; templates that used the element stop being served"
    command = add(sub, "correct", _correct, text, store=False, dry_run=True)
    command.add_argument("element", help="a label, a relationship type, or Owner.property")
    command.add_argument("meaning", help="what it means, in plain language (quote it)")
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--value", default="", help="a coded value of the property")
    command.add_argument("--by", default="caller", help="who is correcting (default: caller)")
    command.add_argument("--note", default="", help="why")
    command.add_argument("--keep-templates", action="store_true",
                         help="do not demote the templates that used the element")  # fmt: skip
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    text = "let prompts show the usage recorded since the last refresh"
    command = add(sub, "refresh", _refresh, text, store=False, dry_run=True)
    command.add_argument("--graph", required=True, help="the store's name in the memory store")

    # The same records as first-class definitions: field meanings, business terms and the
    # readings callers chose, each with who set it.
    definitions = commands.add_parser(
        "definitions", help="what terms and fields mean, who set it, what rests on it"
    )
    sub = definitions.add_subparsers(dest="definitions_command", required=True, metavar="COMMAND")
    command = add(sub, "list", _list, "current definitions of a store", store=False, dry_run=False)
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    text = "one definition: who set it, the templates, answers and plans that rest on it"
    command = add(sub, "show", _rests_on, text, store=False, dry_run=False)
    command.add_argument("name", help='a term ("active customer"), a question, or an element')
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--value", default="", help="a coded value of a property")
    command.add_argument("--json", action="store_true", help=JSON_HELP)
    text = "set a term's definition (or replace a field's meaning), recording who set it"
    command = add(sub, "set", _define, text, store=False, dry_run=True)
    command.add_argument("name", help='a term ("active customer") or a schema element')
    command.add_argument("meaning", help="what it means, in plain language (quote it)")
    command.add_argument("--graph", required=True, help="the store's name in the memory store")
    command.add_argument("--by", required=True, help="who is setting it (a person or agent id)")
    command.add_argument(
        "--reads", default="", help="for a term: the elements it reads, comma-separated"
    )
    command.add_argument("--value", default="", help="a coded value of a property")
    command.add_argument("--note", default="", help="why")
    command.add_argument("--keep-templates", action="store_true",
                         help="do not demote the templates that used the element")  # fmt: skip
    command.add_argument("--json", action="store_true", help=JSON_HELP)


def _dump(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, default=str, indent=1))


def _describe(args: argparse.Namespace) -> None:
    from shuttle import cli, cli_targets

    settings = load_settings()
    # with --sql the SQL stores are described; without, the graph
    targets = cli_targets.sql_graphs(args) if args.sql else [cli._graph(args)]
    model = args.model or settings.writer_primary
    ledger = None if args.dry_run else cli._ledger(args, settings, write=True)
    provider = None if ledger is None else cli._provider(settings, ledger)
    results = [
        describe(graph, ledger, provider, model=model, per_call=args.per_call,
                 sample=args.sample, dry_run=args.dry_run)
        for graph in targets
    ]  # fmt: skip
    if args.json:
        _dump([dataclasses.asdict(result) for result in results])
        return
    for result in results:
        _print_described(result)


def _print_described(result: Any) -> None:
    if result.dry_run:
        print(
            f"dry run: would ask {result.model or 'the configured model'} about "
            f"{result.elements} schema elements of {result.graph} in {result.calls} calls"
        )
        return
    print(
        f"{result.graph}: {result.stored} meanings stored for {result.elements} schema "
        f"elements ({result.drafted} drafted, {result.skipped} kept as a person recorded "
        f"them) in {result.calls} calls by {result.model}; ${result.cost_usd:.4f}, "
        f"{result.latency_s:.1f} s, {result.cache_read_tokens} prompt tokens read from cache"
    )
    for name in result.missing:
        print(f"no meaning returned for {name}")
    for problem in result.problems:
        print(f"problem: {problem}")


def _store(args: argparse.Namespace, *, write: bool) -> MeaningStore:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=write)
    return MeaningStore(ledger.conn, read_only=not write or getattr(args, "dry_run", False))


def _line(record: Any) -> str:
    what = record.name + (f" = {record.value}" if record.value else "")
    flags = (" stale" if record.stale else "") + (f" uses={record.uses}" if record.uses else "")
    head = f"{record.kind:<12} {what:<34} {record.confidence:.2f} {record.source}{flags}"
    return f"{head}  {record.text}"


def _list(args: argparse.Namespace) -> None:
    records = _store(args, write=False).list(args.graph)
    if args.json:
        _dump([dataclasses.asdict(r) for r in records])
        return
    for record in records:
        print(_line(record))
    print(f"{len(records)} meanings recorded for {args.graph}")


def _show(args: argparse.Namespace) -> None:
    record = _store(args, write=False).get(args.graph, args.element, args.value)
    if record is None:
        raise ConfigError(f"no meaning recorded for {args.element} in {args.graph}")
    if args.json:
        _dump(dataclasses.asdict(record))
        return
    print(_line(record))
    print(f"recorded {record.at} by {record.by or record.model or 'unknown'}")
    for e in record.evidence:
        print(f"  {e.at}  {e.kind} by {e.by}  {e.note}")
    for old in record.replaces:
        print(f"replaces: {old}")


def _kind(element: str, store: MeaningStore, graph: str) -> str:
    known = store._kind_of(graph, element)
    if known:
        return known
    if "." in element:
        return PROPERTY
    return RELATIONSHIP if element.isupper() else LABEL


def _correct(args: argparse.Namespace) -> None:
    store = _store(args, write=True)
    if args.dry_run:
        old = store.get(args.graph, args.element, args.value)
        print(f"dry run: would replace {old.text!r}" if old else "dry run: nothing to replace")
        return
    out = store.correct(args.graph, _kind(args.element, store, args.graph), args.element,
                        args.meaning, value=args.value, by=args.by, note=args.note,
                        demote=not args.keep_templates)  # fmt: skip
    if args.json:
        _dump(out)
        return
    print(f"recorded; replaced: {out['replaced'] or '(nothing)'}")
    for row in out["demoted"]:
        print(f"demoted (no longer served): {row['template']}  {row['question']}")


def rests_on(store: MeaningStore, graph: str, name: str, value: str = "") -> dict[str, Any]:
    found = store.rests_on(graph, name, value)
    if found is None:
        raise ConfigError(f"no definition of {name!r} recorded for {graph}")
    return found


def print_rests_on(found: dict[str, Any]) -> None:
    what = found["name"] + (f" = {found['value']}" if found["value"] else "")
    print(f"{found['kind']} {what}: {found['text']}")
    print(f"set by {found['set_by'] or 'unknown'} at {found['set_at']} ({found['source']})")
    print("reads: " + (", ".join(found["reads"]) or "-"))
    for row in found["templates"]:
        print(f"template {row['template']}  ({row['answers']} answers served)  {row['question']}")
    print(f"{len(found['templates'])} templates and {len(found['plans'])} plans rest on it")
    for old in found["replaced"]:
        print(f"replaced: {old['text']} (set by {old['set_by'] or 'unknown'} at {old['at']})")


def _rests_on(args: argparse.Namespace) -> None:
    found = rests_on(_store(args, write=False), args.graph, args.name, args.value)
    if args.json:
        _dump(found)
        return
    print_rests_on(found)


def _define(args: argparse.Namespace) -> None:
    store = _store(args, write=True)
    element = store._kind_of(args.graph, args.name)
    if args.dry_run:
        old = store.rests_on(args.graph, args.name, args.value)
        print(f"dry run: would replace {old['text']!r}" if old else "dry run: nothing to replace")
        return
    if element:  # a schema element: replace its meaning (templates that used it are demoted)
        out = store.correct(args.graph, element, args.name, args.meaning, value=args.value,
                            by=args.by, note=args.note, demote=not args.keep_templates)  # fmt: skip
    else:
        reads = [part.strip() for part in args.reads.split(",") if part.strip()]
        out = store.define(args.graph, args.name, args.meaning, reads=reads, by=args.by,
                           note=args.note)  # fmt: skip
    if args.json:
        _dump(out)
        return
    print(f"recorded by {args.by}; replaced: {out['replaced'] or '(nothing)'}")
    for name in out.get("unknown", ()):
        print(f"not a recorded schema element (not linked): {name}")
    for row in out.get("demoted", ()):
        print(f"demoted (no longer served): {row['template']}  {row['question']}")


def _refresh(args: argparse.Namespace) -> None:
    store = _store(args, write=True)
    if args.dry_run:
        print(f"dry run: {store.pending(args.graph)} uses not yet shown in prompts")
        return
    print(f"{store.consolidate(args.graph)} meanings now show their recorded usage")
