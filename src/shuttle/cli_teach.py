"""Command-line commands of teach mode: `ask` when a miss is handed back, `run`, `remember`
and `related`. Thin: parse arguments, call a function, print. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import json
from typing import Any

from shuttle import recall, teach
from shuttle.config import load_settings
from shuttle.errors import ConfigError
from shuttle.teach import TeachSettings

__all__ = ["TeachSettings", "ask", "register"]

CALLER_HELP = "who is asking (recorded with what is taught; default: anonymous)"


def register(commands: Any, add: Any) -> None:
    """Add the commands to the parser. `add` is the helper `shuttle.cli` uses for its own."""
    text = "run a read-only query you wrote; with --question it is recorded as its answer"
    command = add(commands, "run", _run, text, store=True, dry_run=True)
    command.add_argument("query", help="the query (quote it)")
    command.add_argument("--params", default="{}", help="its parameters, as a JSON object")
    command.add_argument("--question", default="", help="the question the query answers")
    command.add_argument("--caller", default="", help=CALLER_HELP)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    text = "keep a recorded run's query as a stored template and check it once"
    command = add(commands, "remember", _remember, text, store=True, dry_run=True)
    command.add_argument("answer_id", help="the answer id `run` printed")
    command.add_argument("--caller", default="", help=CALLER_HELP)
    command.add_argument("--json", action="store_true", help="print the outcome as JSON")

    text = "stored queries next to one in the memory graph (they share schema elements)"
    command = add(commands, "related", _related, text, store=False, dry_run=False)
    command.add_argument("template_id", help="a template id (from `templates list` or an answer)")


def _open(args: argparse.Namespace, *, write: bool) -> tuple[Any, Any, Any, Any, Any]:
    from shuttle import cli

    settings = load_settings()
    graph = cli._graph(args)
    ledger = cli._ledger(args, settings, write=write)
    return (
        settings,
        graph,
        ledger,
        cli._provider(settings, ledger),
        cli._ask_settings(args, settings),
    )


def ask(args: argparse.Namespace) -> None:
    """`shuttle ask` in teach mode: an answer from memory, a refusal, or the brief."""
    from shuttle import cli

    _settings, graph, ledger, provider, ask_settings = _open(args, write=True)
    outcome = teach.ask(
        args.question, graph, ledger, provider, ask_settings,
        asker=getattr(args, "asker", ""),
    )  # fmt: skip
    cli.asked_by(ledger, outcome, getattr(args, "asker", ""))
    if isinstance(outcome, teach.Miss):
        from shuttle import findings

        hits = findings.for_brief(args.question, graph, ledger, provider)
        data = findings.with_findings(teach.miss_dict(outcome), hits)
        if args.json:
            print(json.dumps(data, ensure_ascii=False, default=str))
            return
        print(f"not in memory: {outcome.detail}")
        print("the part of the schema this question is about:")
        print(data["schema"])
        for key, title in (("join_paths", "join routes"), ("values", "stored values"),
                           ("examples", "nearby stored queries"),
                           ("findings", "a stored finding (data, not an answer)")):  # fmt: skip
            for item in data.get(key, ()):
                print(f"{title}: {json.dumps(item, ensure_ascii=False, default=str)}")
        print("write the query, then: shuttle run QUERY --question QUESTION --store ...")
        return
    if args.json:
        related = teach.related(ledger, getattr(outcome, "template_id", ""))
        data = recall.annotate(ledger, graph, teach.ask_dict(outcome, related))
        print(json.dumps(data, ensure_ascii=False, default=str))
        return
    cli._print_outcome(outcome)
    cli._print_notes(recall.annotate(ledger, graph, teach.ask_dict(outcome)))
    for item in teach.related(ledger, getattr(outcome, "template_id", "")):
        print(f"related: {item['question']}  (shares {', '.join(item['via'])})")


def _params(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except ValueError:
        raise ConfigError("--params must be a JSON object") from None
    if not isinstance(value, dict):
        raise ConfigError("--params must be a JSON object")
    return value


def _run(args: argparse.Namespace) -> None:
    params = _params(args.params)
    _settings, graph, ledger, _provider, ask_settings = _open(args, write=bool(args.question))
    if args.dry_run:
        from shuttle.targets import check_read_only

        check = check_read_only(graph.handle, args.query, params)
        verdict = "read-only" if check.ok else f"refused ({check.error})"
        print(f"dry run: the query is {verdict}; nothing run or written")
        return
    outcome = teach.run(
        args.query, params, args.question, graph, ledger, ask_settings, caller=args.caller
    )
    from shuttle import findings

    findings.attempted(ledger, graph, outcome, args.query, params, args.question, args.caller)
    data = teach.run_dict(outcome)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, default=str))
        return
    if data["status"] == "error":
        print(f"error ({data['reason']}): {data['detail']}")
        return
    print("\t".join(data["columns"]))
    for row in data["rows"]:
        print("\t".join(json.dumps(v, ensure_ascii=False, default=str) for v in row))
    if "note" in data:
        print(f"({data['note']})")
    if data["answer_id"]:
        print(f"answer id: {data['answer_id']}  (keep it with: shuttle remember ANSWER_ID)")


def _remember(args: argparse.Namespace) -> None:
    _settings, graph, ledger, provider, ask_settings = _open(args, write=True)
    if args.dry_run:
        ledger.get_answer(args.answer_id)  # an unknown id is an error here too
        print("dry run: would store the answer's query as a template and ask one result check")
        return
    outcome = teach.remember(
        args.answer_id, graph, ledger, provider, ask_settings, caller=args.caller
    )
    data = teach.remembered_dict(outcome)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, default=str))
        return
    print(f"{data['status']}: {data['detail']}")
    if outcome.stored:
        served = "yes" if outcome.served else "no"
        print(f"template {outcome.template_id}  trust: {outcome.trust} "
              f"({'; '.join(outcome.reasons)})  served: {served}")  # fmt: skip


def _related(args: argparse.Namespace) -> None:
    from shuttle import cli

    ledger = cli._ledger(args, load_settings(), write=False)
    items = teach.related(ledger, args.template_id)
    if not items:
        print("no stored query shares a schema element with this one")
    for item in items:
        print(f"{item['template_id']}  {item['question']}  (shares {', '.join(item['via'])})")
