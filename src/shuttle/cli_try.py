"""`shuttle try`: use shuttle live, in the terminal, with your own keys.

A real agent (Anthropic's `claude-haiku-5-5` unless `--model` says otherwise) answers the
questions you type, through the same tools `shuttle mcp` serves and into one memory file. Each
step is printed as it happens. Thin: resolve the data and the memory, check the keys, hand over
to `shuttle.session.shell.Shell`.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
import os
import signal
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from shuttle.config import Settings, load_settings
from shuttle.errors import ConfigError, ShuttleError
from shuttle.providers.agent import AGENT_MODELS, DEFAULT_AGENT_MODEL, AgentClient

LIVE_FOLDER = "live"
DUMPS = {
    "company": "company-small.jsonl.gz",
    "ntsb": "ntsb/ntsb-2022.jsonl.gz",
    "retail": "retail/retail-2011-sep-nov.jsonl.gz",
}
# the page's word for each data set, on its switch
TITLES = {"company": "Company", "retail": "Retail", "ntsb": "NTSB"}
# Measured on the suggested steps of each shipped data set, claude-haiku-5-5: company $0.012 to
# $0.014, retail $0.011 to $0.015, ntsb under $0.011 (docs/live-demo.md; 2026-12-10: company
# $0.012 and $0.014, retail $0.011, ntsb $0.010).
TOUR_COST = "about $0.013"
KEY_USES = {
    "ANTHROPIC_API_KEY": "the agent",
    "OPENROUTER_API_KEY": "shuttle's judgments",
}
NO_KEY = (
    "Missing {what}. Put {them} in {where} (copy .env.example). "
    "No keys: `uv run shuttle demo setup && uv run shuttle demo run` replays a recording."
)


def register(commands: Any) -> None:
    command = commands.add_parser(
        "try",
        help="use shuttle live in the terminal: a real agent answers your questions through "
        "shuttle's tools, step by step (needs ANTHROPIC_API_KEY and OPENROUTER_API_KEY)",
        description="A live session. Type a question, or press Enter for the next suggested "
        "step. A real agent answers through shuttle's tools; every step is shown: what it "
        "asked the memory, the query it wrote, the rows, what the memory kept. /help lists "
        "the commands (/why, /relate, /memory, /correct, /change, /as).",
    )
    command.set_defaults(run=_try)
    command.add_argument(
        "--data",
        choices=sorted(DUMPS),
        default="company",
        help="a data set shipped with the repository: company (synthetic, the default), "
        "ntsb (one year of the real NTSB aviation accident database) or retail (three months "
        "of a real UK gift wholesaler's invoices, UCI Online Retail II)",
    )
    command.add_argument(
        "--store", help="your own Relate store (.rl) instead of --data; opened read-only"
    )
    command.add_argument(
        "--memory", help="the memory file (.rl; default: data/live/<name>-memory.rl)"
    )
    command.add_argument(
        "--model",
        default=DEFAULT_AGENT_MODEL,
        choices=AGENT_MODELS,
        help=f"the agent's model (default: {DEFAULT_AGENT_MODEL})",
    )
    command.add_argument(
        "--fresh",
        action="store_true",
        help="start from an empty memory and, for --data, a fresh copy of the data "
        "(--web does this by itself)",
    )
    command.add_argument(
        "--keep",
        action="store_true",
        help="with --web: go on with the memory and the data copy of the last session",
    )
    command.add_argument(
        "--budget",
        type=float,
        default=1.0,
        help="stop once the session has spent this (USD); no model turn or tool call starts "
        "after that, so only the call running when it is reached can pass it",
    )
    command.add_argument("--as", dest="who", default="", help="the first agent's name")
    command.add_argument(
        "--tour",
        nargs="?",
        const=True,
        default=False,
        metavar="NAME",
        help="run every suggested step, then exit; with NAME, the steps of that tour instead "
        "of the data set's own (readings: two askers, the same words, two readings; company "
        "data)",
    )
    command.add_argument(
        "--team", default="", help="the first agent's team (its team's readings are served to it)"
    )
    command.add_argument(
        "--no-check", action="store_true", help="skip the two free key checks at the start"
    )
    command.add_argument(
        "--web",
        action="store_true",
        help="the same session as a page in the browser, with questions to click "
        "(http://127.0.0.1:8766/)",
    )
    command.add_argument("--port", type=int, default=8766, help="the port for --web")
    command.add_argument(
        "--no-open", action="store_true", help="with --web: do not open the browser"
    )
    command.add_argument("--data-dir", help="folder with the shipped data (default: ./data)")
    command.add_argument(
        "--dry-run", action="store_true", help="say what would be used; no model call, no write"
    )


def _paths(args: argparse.Namespace) -> tuple[Path, Path, Path | None, str]:
    """(data store, memory file, the dump to build the store from or None, data name)."""
    from shuttle.demo.setup import data_dir

    if args.store:
        store = Path(args.store)
        if not store.exists():
            raise ConfigError(f"Relate store not found: {store}")
        name = store.stem
        memory = Path(args.memory) if args.memory else Path("data") / LIVE_FOLDER / (
            f"{name}-memory.rl"
        )  # fmt: skip
        return store, memory, None, name
    data = data_dir(args.data_dir)
    dump = data / DUMPS[args.data]
    if not dump.is_file():
        raise ConfigError(f"{dump} not found; run from the repository root or pass --data-dir")
    folder = data / LIVE_FOLDER
    memory = Path(args.memory) if args.memory else folder / f"{args.data}-memory.rl"
    return folder / f"{args.data}.rl", memory, dump, args.data


def missing_try_keys(settings: Settings) -> list[str]:
    """The names of the keys `shuttle try` needs and does not have (presence only)."""
    needed = ["ANTHROPIC_API_KEY"]
    if settings.decide_backend == "openrouter":
        needed.append("OPENROUTER_API_KEY")
    return [var for var in needed if not settings.has_key(var)]


def _need_keys(settings: Settings) -> None:
    """One line naming every key `shuttle try` needs and does not have."""
    missing = missing_try_keys(settings)
    if missing:
        raise ConfigError(missing_keys_line(missing))


def missing_keys_line(missing: list[str], env_file: str | None = None) -> str:
    """The one line for missing keys; it names the file SHUTTLE_ENV_FILE points at, when set."""
    what = ", ".join(f"{var} ({KEY_USES[var]})" for var in missing)
    explicit = env_file if env_file is not None else os.environ.get("SHUTTLE_ENV_FILE", "")
    where = explicit or ".env in the repository root"
    return NO_KEY.format(what=what, them="it" if len(missing) == 1 else "them", where=where)


def _check_keys(settings: Settings, client: Any, out: Callable[[str], None]) -> None:
    """Two free requests: does each provider accept its key. Raises one line when not."""
    from shuttle.errors import ProviderError

    if settings.decide_backend == "openrouter":
        from shuttle.providers.openrouter import key_status

        status = key_status(settings.key("openrouter"))
        if not status["ok"]:
            raise ProviderError(
                f"OPENROUTER_API_KEY: {status['detail']}. Check the key in .env, or its limit "
                "at openrouter.ai/settings/keys."
            )
        out(f"keys     OpenRouter: {status['detail']}")
    client.check()
    out("keys     Anthropic: accepted (a key with no credit shows on the first question)")


def starts_empty(args: argparse.Namespace) -> bool:
    """Whether the session starts from an empty memory. The page does unless told to keep
    one (`--keep`, or a memory file of your own with `--memory`): a first screen that shows
    what an earlier session stored reads as if it were prepared. The terminal session keeps
    the memory unless `--fresh` is given."""
    if args.fresh:
        return True
    return bool(args.web) and not args.keep and not args.memory


def _prepare(
    store: Path, memory: Path, dump: Path | None, fresh: bool, aside: bool = False
) -> None:
    """`fresh` starts from an empty memory. With `aside` the memory that was there is moved
    next to it as `<name>.previous.rl` (one is kept), not deleted."""
    from shuttle.graph.dumpio import load_dump

    memory.parent.mkdir(parents=True, exist_ok=True)
    if fresh and memory.exists():
        if aside:
            memory.replace(memory.with_name(memory.stem + ".previous" + memory.suffix))
        else:
            memory.unlink()
    if dump is not None and (fresh or not store.exists()):
        store.parent.mkdir(parents=True, exist_ok=True)
        result = load_dump(dump, store, force=True)
        if not result["ok"]:
            raise ShuttleError(f"the data loaded from {dump} does not match its header")


def _try(
    args: argparse.Namespace,
    *,
    client: AgentClient | None = None,
    provider_for: Callable[[Any], Any] | None = None,
    read: Callable[[str], str] | None = None,
    out: Callable[[str], None] = print,
    serve: Callable[[Any], None] | None = None,
) -> None:
    """`client`, `provider_for` and `read` are for tests: a scripted agent, a scripted decision
    provider and scripted input. With none given, the real ones are used."""
    from shuttle import cli
    from shuttle.graph import live
    from shuttle.providers import build_provider
    from shuttle.session.shell import Shell, usd
    from shuttle.session.tours import NAMED, TOURS

    settings = load_settings()
    store, memory, dump, name = _paths(args)
    store, memory = cli._relative(store), cli._relative(memory)
    tour = TOURS.get(name) if dump is not None else None
    if isinstance(args.tour, str):
        tour = NAMED.get(args.tour)
        if tour is None or dump is None or tour.data != name:
            known = ", ".join(f"{k} (--data {t.data})" for k, t in NAMED.items())
            raise ConfigError(f"no tour {args.tour!r} for this data; tours: {known}")
    live_run = client is None
    if args.web and not args.dry_run:
        _web(args, settings, store, memory, dump, tour, client, provider_for, serve, out, name)
        return
    if live_run and not args.dry_run:
        _need_keys(settings)  # before anything is printed or built
    out(f"shuttle try: a live session on {tour.about if tour else store}")
    out(f"agent    {args.model} (Anthropic API): writes the queries, calls shuttle's tools")
    out(
        f"shuttle  {settings.decide_model} ({settings.decide_backend}): judges whether a stored "
        "query fits a question and whether rows answer it"
    )
    out(
        f"data     {store}"
        + (" (a working copy; /change writes to it)" if dump else " (read-only)")
    )
    out(f"memory   {memory} (one Relate file; everything the agents learn goes here)")
    if args.dry_run:
        build = (
            f"build {store} from {dump}; "
            if dump and (starts_empty(args) or not store.exists())
            else ""
        )
        out(
            f"dry run: would {build}open the memory for writing and start the session. The "
            f"suggested steps cost {TOUR_COST} in all; the session stops at ${usd(args.budget)}. "
            "Nothing was written and no model was called."
        )
        return
    if live_run:
        from shuttle.providers.agent import AnthropicAgent

        client = AnthropicAgent(settings.key("anthropic"), args.model)
        if not args.no_check:
            _check_keys(settings, client, out)
    _prepare(store, memory, dump, args.fresh)
    provider_for = provider_for or (
        lambda ledger: build_provider(settings, ledger.iter_decisions(), lazy_generate=True)
    )
    toolbox = _toolbox(store, memory, provider_for, settings)
    # The MCP library turns INFO logging on when a server is built, and the HTTP client then
    # logs every request to the terminal. shuttle logs nothing itself: keep the screen for
    # the session.
    logging.disable(logging.INFO)
    try:
        shell = Shell(
            toolbox,
            client,
            tour=tour,
            out=out,
            budget_usd=args.budget,
            working_copy=dump is not None,
            **({"who": args.who} if args.who else {}),
            **({"team": args.team} if getattr(args, "team", "") else {}),
        )
        held = live.summary(toolbox.ledger.conn)
        stored = len(held["queries"]) + len(held["findings"])
        if stored:
            out(
                f"         it already holds {len(held['queries'])} stored queries and "
                f"{len(held['findings'])} conclusions from an earlier session (/memory lists "
                "them); --fresh starts empty"
            )
        else:
            out("         it is empty")
        out("")
        if tour and tour.steps:
            out("Type a question about the data, or press Enter to run the next of")
            out(
                f"{len(tour.steps)} suggested steps (all of them: {TOUR_COST}). /tour lists "
                "them, /help the commands, /quit ends."
            )
        else:
            out("Type a question about the data. /help lists the commands, /quit ends.")
        if args.tour:
            for _ in tour.steps if tour else ():
                shell.advance()
        else:
            _loop(shell, read or _reader(), out)
        out("")
        shell.final_cost()
        out(f"The memory is in {memory}. /mcp in a session prints how to use it from Claude Code.")
    finally:
        toolbox.close()
        logging.disable(logging.NOTSET)


def _interrupt(*_: Any) -> None:
    raise KeyboardInterrupt


def _web(
    args: argparse.Namespace,
    settings: Any,
    store: Path,
    memory: Path,
    dump: Path | None,
    tour: Any,
    client: AgentClient | None,
    provider_for: Callable[[Any], Any] | None,
    serve: Callable[[Any], None] | None,
    out: Callable[[str], None],
    name: str = "",
) -> None:
    """The session as a local page. A problem that stops the session from starting (a key, a
    busy file) is printed here and shown on the page, which then offers nothing else.

    On a shipped data set the page can switch to the others (`web.DataSets`); each is opened
    the first time it is chosen, from an empty memory and a fresh working copy, like a page
    session started with its `--data`. With `--store` or `--memory` there is no switch: those
    files are the session."""
    import webbrowser

    from shuttle import cli
    from shuttle.providers import build_provider
    from shuttle.session import web
    from shuttle.session.shell import usd

    def facts_for(store: Path, memory: Path, dump: Path | None, tour: Any) -> dict[str, Any]:
        return {
            "model": args.model,
            "decide_model": settings.decide_model,
            "about": tour.about if tour else str(store),
            "data_title": tour.title if tour else "",
            "store_path": str(store),
            "memory_path": str(memory),
            "working_copy": dump is not None,
            "tour_cost": TOUR_COST,
        }

    session = web.WebSession(facts=facts_for(store, memory, dump, tour))
    switch = dump is not None and not args.memory and name in DUMPS
    sets = web.DataSets(
        session,
        name,
        names=tuple(TITLES) if switch else (),
        titles=TITLES,
        opener=(lambda other: opener(other)) if switch else None,
        budget=args.budget,
    )
    server = web.make_server(sets, args.port)  # first: a port in use is said before any work
    try:
        if client is None:
            _need_keys(settings)
            from shuttle.providers.agent import AnthropicAgent

            client = AnthropicAgent(settings.key("anthropic"), args.model)
            if not args.no_check:
                _check_keys(settings, client, lambda line: None)
        _prepare(store, memory, dump, starts_empty(args), aside=not args.fresh)
        provider_for = provider_for or (
            lambda ledger: build_provider(settings, ledger.iter_decisions(), lazy_generate=True)
        )
        agent = client
        decide = provider_for

        def build(emit: Callable[[dict[str, Any]], None]) -> web.WebShell:
            toolbox = _toolbox(store, memory, decide, settings)
            return web.WebShell(
                toolbox,
                agent,
                tour=tour,
                emit=emit,
                budget_usd=args.budget,
                working_copy=dump is not None,
                **({"who": args.who} if args.who else {}),
                **({"team": args.team} if getattr(args, "team", "") else {}),
            )

        def opener(other: str) -> tuple[dict[str, Any], Callable[..., web.WebShell]]:
            """Another shipped data set, from an empty memory and a fresh working copy."""
            from shuttle.session.tours import TOURS

            paths = argparse.Namespace(**{**vars(args), "data": other, "store": None})
            there, kept, built, _ = _paths(paths)
            there, kept = cli._relative(there), cli._relative(kept)
            its_tour = TOURS[other]

            def build_other(emit: Callable[[dict[str, Any]], None]) -> web.WebShell:
                _prepare(there, kept, built, True, aside=True)  # the slow part: on its worker
                toolbox = _toolbox(there, kept, decide, settings)
                return web.WebShell(
                    toolbox,
                    agent,
                    tour=its_tour,
                    emit=emit,
                    budget_usd=args.budget,
                    working_copy=True,
                )

            return facts_for(there, kept, built, its_tour), build_other

        session.open(build)
    except ShuttleError as error:
        session.error = str(error)
    logging.disable(logging.INFO)  # see _try: the MCP library turns request logging on
    address = f"http://{web.HOST}:{server.server_address[1]}/"
    try:
        if session.error:
            out(f"shuttle: {session.error}")
            out(f"The page says the same: {address}  (Ctrl-C stops it; fix that, then run again)")
        else:
            out(f"shuttle try: the live session is at {address}  (Ctrl-C stops it)")
            out(f"agent {args.model}; data {store}; memory {memory}")
        sys.stdout.flush()
        if serve is not None:
            serve(server)
        else:
            if not args.no_open:
                webbrowser.open(address)
            signal.signal(signal.SIGTERM, _interrupt)  # stop like Ctrl-C: close the files
            with contextlib.suppress(KeyboardInterrupt):
                server.serve_forever()
        opened = [(n, s.shell) for n, s in sets.sessions.items() if s.shell is not None]
        for data_set, shell in opened:
            out("")
            if len(opened) > 1:
                out(f"{data_set}:")
            shell.out, shell.budget_usd = out, args.budget  # the budget is one for all
            shell.final_cost()
        if len(opened) > 1:
            out("")
            out(f"all data sets: ${sets.spent():.4f}; the session stops at ${usd(args.budget)}")
    finally:
        server.server_close()
        sets.close()
        logging.disable(logging.NOTSET)


def _toolbox(
    store: Path, memory: Path, provider_for: Callable[..., Any], settings: Settings
) -> Any:
    """The session's toolbox on a data store and a memory, with shuttle's ask settings."""
    from shuttle import cli
    from shuttle.session.toolbox import Toolbox

    return Toolbox(
        store, memory, provider_for, cli._ask_settings(argparse.Namespace(order=None), settings)
    )


def _reader() -> Callable[[str], str]:
    if sys.stdin.isatty():
        with contextlib.suppress(ImportError):
            import readline  # noqa: F401  (line editing and history for input())
        return input

    def piped(prompt: str) -> str:
        line = sys.stdin.readline()
        if not line:
            raise EOFError
        print(f"{prompt}{line.rstrip()}")
        return line

    return piped


def _loop(shell: Any, read: Callable[[str], str], out: Callable[[str], None]) -> None:
    while True:
        try:
            line = read(f"\n{shell.who}> ")
        except (EOFError, KeyboardInterrupt):
            return
        try:
            if not shell.handle(line):
                return
        except KeyboardInterrupt:
            out("interrupted; the memory keeps what was stored so far")
        except ShuttleError as error:
            out(f"shuttle: {error}")
