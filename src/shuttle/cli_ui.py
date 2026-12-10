"""`shuttle ui`: open the visual explorer on a memory store. Thin: parse arguments, build the
`Explorer`, serve until interrupted. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
import webbrowser
from pathlib import Path
from typing import Any

from shuttle import cli_targets
from shuttle.config import Settings, load_settings
from shuttle.demo import findings_layer, recording
from shuttle.demo import memory as demo_memory
from shuttle.demo.scenario import OK, Step
from shuttle.demo.setup import STORE_NAME, data_dir, setup
from shuttle.errors import ConfigError, ShuttleError
from shuttle.explorer.live import AGENTS, DEFAULT_CAP_USD, Live, Session
from shuttle.explorer.server import HOST, Explorer, StoreRef, make_server
from shuttle.graph.ledger import Ledger, timestamp
from shuttle.pipeline import open_graph
from shuttle.providers import build_provider

DEMO_FOLDER = "demo"
DRIFT_STEP = "drift"


def register(commands: Any) -> None:
    ui = commands.add_parser(
        "ui",
        help="see shuttle work in the browser: ask a graph questions live (needs keys), then "
        "why, what breaks if, and what is kept (local only; `--demo` replays with no key)",
    )
    ui.set_defaults(run=_ui)
    ui.add_argument(
        "--store",
        help="the graph to ask questions of (.rl). With model keys set, the page has an ask box "
        "that runs the real pipeline",
    )
    ui.add_argument(
        "--ledger",
        help="the memory store (.rl; default: $SHUTTLE_LEDGER, else with --store a temporary "
        "empty one). Alone, it is explored read-only",
    )
    cli_targets.add_sql(ui)
    ui.add_argument(
        "--live",
        action="store_true",
        help="with --demo: start from an empty memory store instead of the recorded replay "
        "(needs keys)",
    )
    ui.add_argument(
        "--spend-cap",
        type=float,
        default=DEFAULT_CAP_USD,
        metavar="USD",
        help=f"refuse further live asks once this session has spent this much "
        f"(default {DEFAULT_CAP_USD:.2f})",
    )
    ui.add_argument("--graph", help="graph name (default: the one the memory store names)")
    ui.add_argument("--port", type=int, default=8765, help=f"port on {HOST} (default 8765)")
    ui.add_argument(
        "--demo",
        action="store_true",
        help="first replay the recorded demo into a temporary memory store (offline, no key), "
        "then explore that",
    )
    ui.add_argument("--data", help="folder with the demo data, for --demo (default: ./data)")
    ui.add_argument("--no-open", action="store_true", help="do not open a browser window")
    ui.add_argument(
        "--dry-run",
        action="store_true",
        help="print what would be served; start nothing, write nothing",
    )


def demo_explorer(data: Path, store: Path, workdir: Path) -> Explorer:
    """Replay the recorded demo into `workdir` and return an explorer over what it wrote: the
    run's memory store, and the copy the schema-change step worked on. The writer is closed
    before this returns. No model call, no network."""
    folder = data / DEMO_FOLDER
    steps: list[dict[str, Any]] = []

    def keep(step: Step) -> None:
        steps.append(
            {"key": step.key, "title": step.title, "status": step.status,
             "detail": step.detail, "lines": list(step.lines), "at": timestamp()}
        )  # fmt: skip

    result = recording.run_replay(folder / recording.SCRIPT, folder, store, workdir, on_step=keep)
    bad = [step.key for step in result.steps if step.status != OK]
    if bad:
        raise ShuttleError(
            f"the recorded demo did not replay cleanly ({', '.join(bad)}); "
            "see `uv run shuttle demo run`"
        )
    stores = [StoreRef("memory", "Demo memory store", workdir / "memory.rl", store)]
    copy = workdir / DRIFT_STEP / "memory.rl"
    if copy.exists():
        stores.append(
            StoreRef(DRIFT_STEP, "Copy after the schema change (step 8)", copy,
                     workdir / DRIFT_STEP / store.name)
        )  # fmt: skip
    return Explorer(tuple(stores), tuple(steps))


RECORDED = "recorded"
REPLAY_LABEL = "Step-by-step replay (ten recorded steps)"


def tour_explorer(data: Path, store: Path, workdir: Path) -> Explorer:
    """The demo explorer: the recorded memory of the three agents first (with the copies its
    tour corrects and renames), then the ten-step replay. Without the memory dump it is the
    replay alone. No model call, no network."""
    replay = demo_explorer(data, store, workdir)
    if not demo_memory.dump_path(data).is_file():
        return replay
    built = workdir / RECORDED / "loaded.rl"
    built.parent.mkdir(parents=True, exist_ok=True)
    demo_memory.load(data, built)
    tour = demo_memory.tour(built, store, workdir / RECORDED)
    stores = [StoreRef(RECORDED, "Recorded memory of three agents", tour.memory, store,
                       tour.graph, change=demo_memory.RENAMED if tour.renamed else "")]  # fmt: skip
    if tour.corrected:
        stores.append(StoreRef(demo_memory.CORRECTED, "Copy after the correction",
                               tour.corrected, store, tour.graph))  # fmt: skip
    if tour.renamed:
        stores.append(StoreRef(demo_memory.RENAMED, "Copy after the field was renamed",
                               tour.renamed, tour.renamed_data, tour.graph))  # fmt: skip
    old = [
        StoreRef(s.key, REPLAY_LABEL if s.key == "memory" else s.label, s.ledger, s.data,
                 s.graph, DRIFT_STEP if s.key == "memory" and len(replay.stores) > 1 else "")
        for s in replay.stores
    ]  # fmt: skip
    # findings are never applied to the stores the story reads: the layer goes onto one more
    # copy of the recorded memory, listed last
    extra = _with_findings(data, store, built, tour.graph, workdir / RECORDED)
    return Explorer((*stores, *old, *extra), replay.demo_steps, demo_memory.facts(tour))


FINDINGS = "findings"
FINDINGS_LABEL = "Recorded memory with findings"


def _with_findings(
    data: Path, store: Path, recorded: Path, graph: str, workdir: Path
) -> list[StoreRef]:
    """A copy of the recorded memory (`recorded`, as loaded) with the demo's findings layer
    replayed onto it, as one more store. None when `data/demo/findings.json` is absent. A layer
    that does not replay leaves the explorer as it was and says so on the terminal. No model
    call."""
    layer = findings_layer.layer_path(data)
    if not layer.is_file():
        return []
    copy = workdir / FINDINGS / demo_memory.STORE_NAME
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(recorded, copy)
    try:
        findings_layer.apply(layer, copy, store, graph)
    except ShuttleError as exc:
        print(f"the findings layer was not applied: {' '.join(str(exc).split())}", flush=True)
        return []
    return [StoreRef(FINDINGS, FINDINGS_LABEL, copy, store, graph)]


def _demo_store(args: argparse.Namespace) -> tuple[Path, Path]:
    data = data_dir(args.data)
    store = Path(args.store) if args.store else data / STORE_NAME
    if not store.exists():
        if args.dry_run:
            raise ConfigError(f"{store} not found: `uv run shuttle demo setup` builds it")
        print(f"building {store} from the committed dump (offline)")
        setup(data, store)
    return data, store


def _ui(args: argparse.Namespace) -> None:
    workdir: Path | None = None
    explorer: Explorer | None = None
    settings = load_settings()
    try:
        if args.dry_run:
            print(_dry_run(args, settings))
            return
        workdir = Path(tempfile.mkdtemp(prefix="shuttle-ui-"))
        explorer = _explorer(args, settings, workdir)
        _serve(explorer, args.port, open_browser=not args.no_open)
    finally:
        if explorer is not None and explorer.live is not None:
            explorer.live.close()
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)


def _dry_run(args: argparse.Namespace, settings: Settings) -> str:
    where = f"http://{HOST}:{args.port}/"
    if args.demo:
        data, _ = _demo_store(args)
        if args.live:
            return f"dry run: would start from an empty memory store and serve it on {where}"
        return (
            f"dry run: would replay the recorded demo from {data / DEMO_FOLDER} into a "
            f"temporary memory store and serve it on {where}"
        )
    ledger = _ledger_path(args, settings)
    if ledger is None and not args.store:
        raise ConfigError(_NO_STORE)
    if ledger is not None and not ledger.exists() and not args.store:
        raise ConfigError(f"memory store not found: {ledger}")
    mode = "read-only" if not args.store or settings.missing_keys() else "with live asks"
    return f"dry run: would serve {ledger or 'a temporary memory store'} {mode} on {where}"


REPLAY_OFF = (
    "This is the recorded replay: nothing here calls a model. To ask live, run "
    "`shuttle try` in the terminal, or `shuttle ui --demo --live` for this page."
)
_NO_STORE = (
    "nothing to show: pass --store GRAPH.rl to ask questions, --ledger PATH.rl (or set "
    "SHUTTLE_LEDGER) to explore a memory store, or try `shuttle ui --demo`"
)


def _ledger_path(args: argparse.Namespace, settings: Settings) -> Path | None:
    path = args.ledger or settings.ledger_path
    return Path(path) if path else None


def _explorer(args: argparse.Namespace, settings: Settings, workdir: Path) -> Explorer:
    """The explorer the arguments ask for. Live asks are on when a data graph is known and
    the model keys are set; otherwise the same page is served read-only and says why."""
    missing = settings.missing_keys()
    suggested: list[dict[str, str]] = []
    if args.demo:
        data, store = _demo_store(args)
        suggested = _demo_questions(data / DEMO_FOLDER / recording.SCRIPT)
        if args.live and not missing:
            ledger = workdir / "live" / "memory.rl"
            ledger.parent.mkdir(parents=True)
            explorer = Explorer((StoreRef("memory", "Live memory store", ledger, store),))
        else:
            if args.live:
                print(f"{' and '.join(missing)} not set: showing the recorded replay instead")
            explorer = tour_explorer(data, store, workdir / "run")
    else:
        ledger = _ledger_path(args, settings)
        store = Path(args.store) if args.store else None
        if store is not None and not store.exists():
            raise ConfigError(f"graph store not found: {store}")
        if ledger is None:
            if store is None:
                raise ConfigError(_NO_STORE)
            ledger = workdir / "memory.rl"
            print("memory: a temporary store, deleted on exit (pass --ledger to keep it)")
        if not ledger.exists() and (store is None or missing):
            raise ConfigError(
                f"memory store not found: {ledger}"
                + (f" (a new one needs {' and '.join(missing)} for live asks)" if store else "")
            )
        explorer = Explorer((StoreRef("memory", "Memory store", ledger, store, args.graph or ""),))
    main = explorer.stores[0]
    if args.demo and not args.live:
        # The replay is a recording: it never turns live asks on by itself, whatever keys a
        # .env file in this folder or a parent happens to hold. `--live` is the switch.
        explorer.live = Live(None, off=REPLAY_OFF)
        return explorer
    if main.data is None:
        explorer.live = Live(None)
        return explorer
    if missing:
        explorer.live = Live(None, missing=missing)
        return explorer
    print(settings.describe(ledger=main.ledger), flush=True)

    def opener() -> Session:
        from shuttle import cli

        graph = open_graph(main.data, args.graph)
        others = cli_targets.sql_graphs(args)
        ledger = Ledger.open(main.ledger)
        provider = build_provider(settings, ledger.iter_decisions(), lazy_generate=True)
        return Session(graph, ledger, provider, cli._ask_settings(args, settings), others)

    explorer.live = Live(opener, cap_usd=args.spend_cap, suggested=suggested)
    return explorer


def _demo_questions(script: Path) -> list[dict[str, str]]:
    """The demo script's own questions as suggestions, for the demo graph only."""
    try:
        raw = json.loads(script.read_text())
    except (OSError, ValueError):
        return []
    agents = raw.get("agents") or {}
    one, two = agents.get("first", AGENTS[0]), agents.get("second", AGENTS[1])
    found = [
        (raw.get("first"), "a first ask", one),
        (raw.get("paraphrase"), "another agent, the same kind of question", two),
        ((raw.get("ambiguous") or {}).get("question"), "can be read two ways", one),
        (raw.get("unanswerable"), "the data cannot answer this", two),
    ]
    return [
        {"question": q, "hint": hint, "as": who}
        for q, hint, who in found
        if isinstance(q, str) and q
    ]


def _serve(explorer: Explorer, port: int, *, open_browser: bool) -> None:
    server = make_server(explorer, port)
    address = f"http://{HOST}:{server.server_address[1]}/"
    live = explorer.live is not None and explorer.live.enabled
    mode = f"live asks on, spend cap ${explorer.live.cap_usd:.2f}" if live else "read-only"
    print(f"shuttle explorer: {address}  ({mode}, this machine only; Ctrl-C to stop)", flush=True)
    if explorer.live is not None and not live:
        print(f"  {explorer.live.why_off()}", flush=True)
    for store in explorer.stores:
        print(f"  {store.label}: {store.ledger}", flush=True)
    if open_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()
