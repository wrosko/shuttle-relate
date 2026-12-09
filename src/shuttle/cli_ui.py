"""`shuttle ui`: open the visual explorer on a memory store. Thin: parse arguments, build the
`Explorer`, serve until interrupted. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import shutil
import tempfile
import webbrowser
from pathlib import Path
from typing import Any

from shuttle.config import load_settings
from shuttle.demo import recording
from shuttle.demo.scenario import OK, Step
from shuttle.demo.setup import STORE_NAME, data_dir, setup
from shuttle.errors import ConfigError, ShuttleError
from shuttle.explorer.server import HOST, Explorer, StoreRef, make_server
from shuttle.graph.ledger import timestamp

DEMO_FOLDER = "demo"
DRIFT_STEP = "drift"


def register(commands: Any) -> None:
    ui = commands.add_parser(
        "ui",
        help="explore a memory store in the browser: graph, ask timeline, why, impact, drift "
        "(local and read-only; `--demo` needs no key)",
    )
    ui.set_defaults(run=_ui)
    ui.add_argument("--ledger", help="the memory store to explore (.rl; default: $SHUTTLE_LEDGER)")
    ui.add_argument(
        "--store", help="the graph it answers questions about (.rl); adds a live drift check"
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
            StoreRef(DRIFT_STEP, "Copy after the schema change (step 7)", copy,
                     workdir / DRIFT_STEP / store.name)
        )  # fmt: skip
    return Explorer(tuple(stores), tuple(steps))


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
    try:
        if args.demo:
            data, store = _demo_store(args)
            if args.dry_run:
                print(
                    f"dry run: would replay the recorded demo from {data / DEMO_FOLDER} into a "
                    f"temporary memory store and serve it on http://{HOST}:{args.port}/"
                )
                return
            workdir = Path(tempfile.mkdtemp(prefix="shuttle-ui-"))
            explorer = demo_explorer(data, store, workdir / "run")
        else:
            explorer = _explorer(args)
            if args.dry_run:
                print(f"dry run: would serve {explorer.stores[0].ledger} read-only on "
                      f"http://{HOST}:{args.port}/")  # fmt: skip
                return
        _serve(explorer, args.port, open_browser=not args.no_open)
    finally:
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)


def _explorer(args: argparse.Namespace) -> Explorer:
    ledger = Path(args.ledger) if args.ledger else load_settings().ledger_path
    if ledger is None:
        raise ConfigError(
            "no memory store given: pass --ledger PATH.rl, set SHUTTLE_LEDGER, or try "
            "`shuttle ui --demo`"
        )
    if not Path(ledger).exists():
        raise ConfigError(f"memory store not found: {ledger}")
    data = Path(args.store) if args.store else None
    if data is not None and not data.exists():
        raise ConfigError(f"graph store not found: {data}")
    return Explorer((StoreRef("memory", "Memory store", Path(ledger), data, args.graph or ""),))


def _serve(explorer: Explorer, port: int, *, open_browser: bool) -> None:
    server = make_server(explorer, port)
    address = f"http://{HOST}:{server.server_address[1]}/"
    print(
        f"shuttle explorer: {address}  (read-only, this machine only; Ctrl-C to stop)", flush=True
    )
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
