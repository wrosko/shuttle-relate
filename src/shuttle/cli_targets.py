"""Command-line support for more than one store: `--sql [NAME=]PATH` on `ask`, `compound`,
`drift`, `impact` and `mcp`, and the demo's SQL commands. Thin: parse, call, print.
Registered by `shuttle.cli` and `shuttle.cli_plans`; nothing here runs unless `--sql` is given
(or a demo SQL command is used)."""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
from typing import Any

from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.pipeline import Graph, open_sql
from shuttle.targets import named_sql
from shuttle.targets.router import SEVERAL

SQL_HELP = (
    "a SQLite file to answer over as well, read-only (repeatable; NAME defaults to the file name)"
)


def add_sql(command: Any, *, target: bool = False) -> None:
    command.add_argument("--sql", action="append", default=[], metavar="[NAME=]PATH", help=SQL_HELP)
    if target:
        command.add_argument("--target", help="the store to ask (default: a decision chooses)")


def sql_graphs(args: argparse.Namespace) -> list[Graph]:
    out = []
    for spec in getattr(args, "sql", None) or []:
        name, path = named_sql(spec)
        out.append(open_sql(path, name))
    return out


def graphs(args: argparse.Namespace) -> list[Graph]:
    """The Relate graph (`--store`) first, then every `--sql` store. Names must differ."""
    from shuttle import cli

    out = [cli._graph(args), *sql_graphs(args)]
    names = [g.name for g in out]
    if len(set(names)) != len(names):
        raise ConfigError(f"store names must differ: {', '.join(names)} (use --sql NAME=PATH)")
    return out


def ask(args: argparse.Namespace) -> None:
    from shuttle import cli
    from shuttle.graph import TemplateStore
    from shuttle.registry import candidates
    from shuttle.targets.router import ask_routed

    settings = load_settings()
    ask_settings = cli._ask_settings(args, settings)
    stores = graphs(args)
    ledger = cli._ledger(args, settings, write=True)
    if args.dry_run:
        print(settings.describe(ledger=args.ledger))
        how = f"ask {args.target}" if args.target else "one decision chooses the store"
        print(f"dry run: {how}, then {' -> '.join(ask_settings.order)}; nothing called or written")
        registry = TemplateStore(ledger.conn, read_only=True)
        for graph in stores:
            servable = candidates(
                args.question, registry.list(graph.name), ask_settings.registry, graph.schema
            )
            print(f"store {graph.name} ({graph.schema.target.kind}): "
                  f"{len(servable)} approved templates")  # fmt: skip
        return
    outcome = ask_routed(
        args.question, stores, ledger, cli._provider(settings, ledger), ask_settings,
        target=args.target,
    )  # fmt: skip
    from shuttle.plan.model import CompoundAnswer

    if isinstance(outcome, CompoundAnswer):  # no one store's registry answered: a plan
        if args.json:
            print(json.dumps({"store": SEVERAL, "status": "planned", **outcome.bundle},
                             ensure_ascii=False, default=str))  # fmt: skip
            return
        print(f"store: {SEVERAL} (planned across stores)")
        print_plan(outcome)
        return
    if args.json:
        from shuttle.present import outcome_dict

        print(json.dumps({"store": outcome.question.graph, **outcome_dict(outcome)},
                         ensure_ascii=False, default=str))  # fmt: skip
        return
    print(f"store: {outcome.question.graph}")
    cli._print_outcome(outcome)


def compound(args: argparse.Namespace) -> None:
    from shuttle import cli
    from shuttle.plan.cross import CrossSettings, ask_cross

    settings = load_settings()
    ask_settings = cli._ask_settings(args, settings)
    stores = graphs(args)
    ledger = cli._ledger(args, settings, write=True)
    if args.dry_run:
        print(settings.describe(ledger=args.ledger))
        print("dry run: would ask one routing decision over the stored templates of "
              f"{', '.join(g.name for g in stores)}, one value decision per store, then serve "
              f"each step and join fed steps ({args.join}); nothing called or written")  # fmt: skip
        return
    out = ask_cross(
        args.question, stores, ledger, cli._provider(settings, ledger),
        CrossSettings(ask=ask_settings, join=args.join),
    )  # fmt: skip
    if args.json:
        print(json.dumps(out.bundle, ensure_ascii=False, default=str))
        return
    print_plan(out)


def print_plan(out: Any) -> None:
    """A cross-store plan (`CompoundAnswer`) as text: each step, the joins, the notes."""
    calls = ", ".join(f"{count} {verb}" for verb, count in out.model_calls)
    print(f"{out.kind} question, {len(out.steps)} step(s) ({out.method}); "
          f"complete: {'yes' if out.complete else 'no'}; trust: {out.trust or '-'}; "
          f"model calls: {calls}; cost ${out.cost_usd:.5f}")  # fmt: skip
    for step, raw in zip(out.steps, out.bundle["steps"], strict=True):
        where = step.outcome.question.graph if step.outcome is not None else "-"
        print(f"[{raw['step']}] ({where}) {raw['question']}")
        if raw["status"] == "answered":
            print(f"    answered via {raw['path']}; trust: {raw['trust']}; "
                  f"{raw['row_count']} rows; answer id: {raw['answer_id']}")  # fmt: skip
            print("    " + "\t".join(raw["columns"]))
            for row in raw["rows"][:5]:
                print("    " + "\t".join(json.dumps(v, ensure_ascii=False, default=str)
                                         for v in row))  # fmt: skip
        else:
            print(f"    {raw['status']}: {raw.get('reason', '')} {raw.get('detail', '')}")
    for join in out.bundle.get("joins", []):
        left = f"step {join['left_step']}.{join['left_key']}"
        right = f"step {join['right_step']}.{join['right_key']}"
        print(f"join ({join['how']}): {left} = {right}; {join['row_count']} rows")
        print("    " + "\t".join(join["columns"]))
        for row in join["rows"][:10]:
            print("    " + "\t".join(json.dumps(v, ensure_ascii=False, default=str) for v in row))
    for note in out.notes:
        print(f"note: {note}")
    print(f"plan id: {out.plan_id}")


def drift(args: argparse.Namespace) -> None:
    from shuttle import cli, cli_plans
    from shuttle.targets.mapping import map_stores

    stores = graphs(args)
    ledger = cli._ledger(args, load_settings(), write=True)
    mapped = map_stores(stores, ledger.conn, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(
            [{"store": m.name, "kind": m.kind, **dataclasses.asdict(m.report),
              "changed": m.report.changed, "joins": list(m.joins)}
             for m in mapped], ensure_ascii=False, default=str, indent=1))  # fmt: skip
        return
    for item in mapped:
        print(f"== store {item.name} ({item.kind})")
        cli_plans._print_drift(item.report)
        for join in item.joins:
            there = f"{join['to_target']}:{join['to_element']}"
            print(f"join key?  {join['from_element']} ~ {there} "
                  f"(sampled values overlap {join['overlap']:.0%})")  # fmt: skip


def impact_graph(args: argparse.Namespace) -> str:
    """The store an `impact` call is about: `--graph`, else `--sql [NAME=]PATH`, else
    `--store`."""
    if args.graph:
        return args.graph
    if getattr(args, "sql", None):
        return named_sql(args.sql[0])[0]
    return Path(args.store).stem if args.store else ""


# --------------------------------------------------------------------------- demo


def register(demo_commands: Any) -> None:
    command = demo_commands.add_parser(
        "generate-sql", help="generate the company's finance and usage slice as a SQLite file"
    )
    command.set_defaults(run=_generate_sql)
    command.add_argument(
        "--scale", default="small", help="small (the committed manifest) or another scale"
    )
    command.add_argument("--seed", type=int, default=7, help="random seed (default: 7)")
    command.add_argument("--out", default="data/finance.sqlite", help="file to write (.sqlite)")
    command.add_argument("--manifest", help="also write this manifest (counts and hashes)")
    command.add_argument("--force", action="store_true", help="replace an existing file")
    command.add_argument("--dry-run", action="store_true", help="print counts; write nothing")

    command = demo_commands.add_parser(
        "store-questions", help="build SQL-only and cross-store questions with gold"
    )
    command.set_defaults(run=_store_questions)
    command.add_argument("--store", required=True, help="the company graph (.rl), read-only")
    command.add_argument("--sql", required=True, help="the finance SQLite file, read-only")
    command.add_argument("--out", default="data", help="folder for the two .jsonl files")
    command.add_argument("--seed", type=int, default=7, help="random seed (default: 7)")
    command.add_argument("--dry-run", action="store_true", help="build and report; write nothing")

    command = demo_commands.add_parser(
        "seed-stores", help="register the gold templates of the SQL store and cross-store plans"
    )
    command.set_defaults(run=_seed_stores)
    command.add_argument("--store", required=True, help="the company graph (.rl), read-only")
    command.add_argument("--sql", required=True, help="the finance SQLite file, read-only")
    command.add_argument("--ledger", required=True, help="the memory store (.rl) to write to")
    command.add_argument("--questions", default="data", help="folder of the two .jsonl files")
    command.add_argument("--dry-run", action="store_true", help="say what would be registered")

    command = demo_commands.add_parser(
        "rename-column", help="rename a column in a COPY of the SQLite file (a schema change)"
    )
    command.set_defaults(run=_rename_column)
    command.add_argument("sql", help="the SQLite file to change (use a copy)")
    command.add_argument("column", help="table.column")
    command.add_argument("new_name", help="the column's new name")
    command.add_argument("--dry-run", action="store_true", help="say what would change")


def _generate_sql(args: argparse.Namespace) -> None:
    from shuttle.demo.finance import generate_sql, write_manifest

    out = Path(args.out)
    result = generate_sql(out, args.seed, args.scale, force=args.force, dry_run=args.dry_run)
    for table, count in result.tables.items():
        print(f"  table {table:18s} {count} rows")
    if args.dry_run:
        print("dry run: nothing written")
        return
    print(f"wrote {result.path} ({result.size_bytes / 1e6:.2f} MB)")
    if args.manifest:
        write_manifest(out, Path(args.manifest), args.seed, args.scale)
        print(f"wrote {args.manifest}")


def _store_questions(args: argparse.Namespace) -> None:
    from shuttle.demo.storequestions import build_store_questions

    counts = build_store_questions(
        Path(args.store), Path(args.sql), Path(args.out), seed=args.seed, dry_run=args.dry_run
    )
    done = "dry run: nothing written" if args.dry_run else f"wrote them to {args.out}"
    print(f"{counts['sql']} SQL-only questions, {counts['cross']} cross-store questions; {done}")


def _seed_stores(args: argparse.Namespace) -> None:
    from shuttle.demo.storequestions import CROSS_QUESTIONS, SQL_QUESTIONS
    from shuttle.demo.storeseed import seed_templates
    from shuttle.graph import Ledger
    from shuttle.pipeline import open_graph
    from shuttle.targets.mapping import map_stores

    folder = Path(args.questions)
    sets = []
    for name in (SQL_QUESTIONS, CROSS_QUESTIONS):
        if not (folder / name).is_file():
            raise ConfigError(f"{folder / name} not found: run `shuttle demo store-questions`")
        with open(folder / name, encoding="utf-8") as f:
            sets.append([json.loads(line) for line in f if line.strip()])
    if args.dry_run:
        shapes = {r["shape_id"] for r in sets[0]} | {r["steps"][0]["template"] for r in sets[1]}
        print(f"dry run: would map both stores and register {len(shapes)} gold templates plus "
              "the list templates; nothing written")  # fmt: skip
        return
    graph, sql = open_graph(args.store), open_sql(args.sql)
    ledger = Ledger.open(args.ledger)
    try:
        map_stores([graph, sql], ledger.conn)
        seeded = seed_templates(graph, sql, ledger, sets[0], sets[1])
    finally:
        ledger.close()
    print(f"mapped {graph.name} and {sql.name}; registered {len(seeded)} gold templates")


def _rename_column(args: argparse.Namespace) -> None:
    from shuttle.targets.sqlite import rename_column

    table, _, column = args.column.partition(".")
    if not table or not column:
        raise ConfigError("give the column as table.column")
    if args.dry_run:
        print(f"dry run: would rename {table}.{column} to {args.new_name} in {args.sql}")
        return
    rename_column(args.sql, table, column, args.new_name)
    print(f"renamed {table}.{column} to {table}.{args.new_name} in {args.sql}")


def setup_sql(data: Path, store: Path | None, *, force: bool, dry_run: bool) -> None:
    """The SQL half of `shuttle demo setup`: generate `finance.sqlite` beside the graph store
    and verify it against the committed manifest."""
    from shuttle.demo.finance import MANIFEST_NAME, SQL_NAME, generate_sql

    out = (store.parent if store is not None else data) / SQL_NAME
    if out.exists() and not force and not dry_run:
        print(f"{out} exists; pass --force to rebuild it")
        return
    result = generate_sql(out, force=force, dry_run=dry_run, manifest=data / MANIFEST_NAME)
    rows = sum(result.tables.values())
    if dry_run:
        print(f"SQL store: {len(result.tables)} tables, {rows} rows (dry run: nothing written)")
        return
    state = {True: "verified", False: "MISMATCH", None: "not verified (no manifest)"}
    print(f"SQL store: {len(result.tables)} tables, {rows} rows, {state[result.verified]} "
          f"-> {result.path}")  # fmt: skip


def doctor_lines(ledger_path: Path | None, data: Path | None) -> list[str]:
    """What `shuttle doctor` says about targets: those recorded in the memory store and the
    demo's SQLite file."""
    from shuttle.demo.finance import SQL_NAME
    from shuttle.graph import Ledger
    from shuttle.graph import targets as target_map

    lines = []
    if data is not None:
        sqlite_file = data / SQL_NAME
        lines.append(
            f"sql store  {sqlite_file}: "
            + ("found" if sqlite_file.exists() else "missing: run `uv run shuttle demo setup`")
        )
    if ledger_path is None or not Path(str(ledger_path)).exists():
        lines.append("targets    (no memory store yet: none recorded)")
        return lines
    try:
        ledger = Ledger.open(ledger_path, read_only=True)
        try:
            found = target_map.targets(ledger.conn)
        finally:
            ledger.close()
    except Exception as exc:  # doctor reports, it never fails
        return [*lines, f"targets    could not be read: {exc}"]
    if not found:
        lines.append("targets    none recorded (run `shuttle drift --store ... --sql ...`)")
    for t in found:
        lines.append(
            f"target     {t['name']} ({t['kind']}, {t['dialect']}): {t['elements']} schema "
            f"elements, {t['templates']} templates, {t['plans']} plans"
        )
    return lines
