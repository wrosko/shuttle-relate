"""Command-line commands for the two-mode demo and `shuttle doctor`. Thin: parse arguments,
call a function, print. Registered by `shuttle.cli`."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from shuttle.config import KEY_VARS, load_settings
from shuttle.demo import memory as demo_memory
from shuttle.demo import recording
from shuttle.demo.scenario import DIVERGED, NOT_RECORDED, OK, STEPS, Step, load_script
from shuttle.demo.setup import STORE_NAME, data_dir
from shuttle.errors import ConfigError, ShuttleError

FOLDER = "demo"
CACHE = "~/.cache/shuttle-demo"
RECORD_COMMAND = "uv run shuttle demo record"


def register(demo_commands: Any, commands: Any) -> None:
    run = demo_commands.add_parser(
        "run", help="the ten-step demo: replay (default; no key, offline) or live"
    )
    run.set_defaults(run=_run)
    run.add_argument(
        "--mode",
        choices=(recording.REPLAY, recording.LIVE),
        default=recording.REPLAY,
        help="replay a recorded run (default), or call the models (your keys)",
    )
    run.add_argument(
        "--workdir",
        help="keep the run's memory store here (default: a temporary folder, removed afterwards)",
    )
    record = demo_commands.add_parser(
        "record", help="run the demo live and write the recording that replay mode uses"
    )
    record.set_defaults(run=_record)
    record.add_argument(
        "--cache-dir",
        default=CACHE,
        help=f"on-disk cache of model calls, outside the repository (default: {CACHE})",
    )
    record.add_argument(
        "--max-spend",
        type=float,
        default=0.5,
        help="hard cap in USD on each cache file's recorded spend (0.50)",
    )
    record.add_argument(
        "--cached-writers",
        action="store_true",
        help="make no writer (Anthropic) call: use only writer responses already in the cache",
    )
    record.add_argument("--note", default="", help="a line stored in the manifest")
    for command in (run, record):
        command.add_argument("--script", help="the scenario (default: <recording>/script.json)")
        command.add_argument("--recording", help="recording folder (default: <data>/demo)")
        command.add_argument("--data", help="folder with the demo data (default: ./data)")
        command.add_argument("--store", help="the demo graph (default: <data>/company.rl)")
        command.add_argument("--json", action="store_true", help="print the run as one JSON object")
        command.add_argument(
            "--dry-run",
            action="store_true",
            help="print the configuration and the steps; no model calls, nothing written",
        )
    doctor = commands.add_parser(
        "doctor", help="check the setup: keys present (never values), demo store, recording"
    )
    doctor.set_defaults(run=_doctor)
    doctor.add_argument("--data", help="folder with the demo data (default: ./data)")
    doctor.add_argument("--json", action="store_true", help="print the checks as JSON")
    doctor.add_argument(
        "--live", action="store_true",
        help="also ask OpenRouter whether it accepts the key and what it may still spend "
        "(one free request; no model call)",
    )  # fmt: skip


def _paths(args: argparse.Namespace) -> tuple[Path, Path, Path]:
    """(recording folder, script, graph store), from the arguments and the data folder."""
    data = None
    if not (args.recording and args.store):
        data = data_dir(args.data)
    folder = Path(args.recording) if args.recording else data / FOLDER
    script = Path(args.script) if args.script else folder / recording.SCRIPT
    store = Path(args.store) if args.store else data / STORE_NAME
    return folder, script, store


def _need_store(store: Path) -> None:
    if not store.exists():
        raise ConfigError(f"{store} not found: run `uv run shuttle demo setup` first")


def _print_step(step: Step) -> None:
    print(f"\n== {step.title}")
    if step.status == NOT_RECORDED:
        print(f"  not recorded yet ({step.detail}); to record it: {RECORD_COMMAND}")
        return
    for line in step.lines:
        print(line)
    if step.status == DIVERGED:
        print(f"  DIVERGED from the recording: {step.detail}")
    elif step.status != OK:
        print(f"  FAILED: {step.detail}")


def _finish(result: recording.DemoResult, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.as_dict(), ensure_ascii=False, default=str))
    bad = [step for step in result.steps if step.status != OK]
    if not as_json:
        print()
        if result.workdir is not None:
            print(
                f"memory store kept: {result.workdir / 'memory.rl'} (try `shuttle plan list "
                f"--ledger {result.workdir / 'memory.rl'}`)"
            )
        if result.mode != recording.REPLAY:
            print(f"spent in this run: ${result.spent_usd:.4f}")
        for path in result.written:
            print(f"wrote {path}")
        if not bad:
            print(f"demo complete: setup and {len(result.steps) - 1} steps ok ({result.mode} mode)")
    if bad:
        words = ", ".join(f"{step.key} ({step.status.replace('_', ' ')})" for step in bad)
        raise ShuttleError(
            f"demo incomplete: {len(bad)} of {len(result.steps)} steps did not complete: {words}"
        )


def _dry_run(mode: str, folder: Path, script_path: Path, store: Path) -> None:
    script = load_script(script_path)
    print(f"dry run ({mode}): no model calls, nothing written")
    print(f"script    {script_path}")
    print(f"graph     {store} ({'found' if store.exists() else 'MISSING: run demo setup'})")
    state = recording.recording_state(folder, script)
    print(f"recording {folder}: " + _recording_words(state))
    if mode != recording.REPLAY:
        print(load_settings().describe())
    for _, title, _ in STEPS:
        print(f"  {title}")


def _recording_words(state: dict[str, Any]) -> str:
    if not state["present"]:
        return "none"
    words = f"{state['recorded']} of {state['steps']} steps recorded"
    if state["not_recorded"]:
        words += " (not yet: " + ", ".join(state["not_recorded"]) + ")"
    if state.get("stale"):
        words += "; STALE: made with another script"
    return words + f"; {state['size_bytes'] / 1000:.0f} kB; recorded {state['recorded_at']}"


def _run(args: argparse.Namespace) -> None:
    folder, script, store = _paths(args)
    if args.dry_run:
        _dry_run(args.mode, folder, script, store)
        return
    _need_store(store)
    workdir = Path(args.workdir) if args.workdir else None
    show: dict[str, Any] = {}
    if not args.json:
        show = {"on_config": lambda lines: print("\n".join(lines)), "on_step": _print_step}
    if args.mode == recording.REPLAY:
        if not args.json and (folder / demo_memory.DUMP_NAME).is_file():
            _print_tour(folder.parent, store)
            print("\n\nStep by step: how such a memory is built, replayed from a recording")
        result = recording.run_replay(script, folder, store, workdir, **show)
    else:
        result = recording.run_live(script, store, load_settings(), workdir, **show)
    _finish(result, args.json)


def _print_tour(data: Path, store: Path) -> None:
    """The recorded memory and what the tour does to copies of it (offline, no model call)."""
    with tempfile.TemporaryDirectory(prefix="shuttle-tour-") as tmp:
        built = Path(tmp) / "loaded.rl"
        demo_memory.load(data, built)
        for line in demo_memory.lines(demo_memory.tour(built, store, Path(tmp) / "tour")):
            print(line)


def _record(args: argparse.Namespace) -> None:
    folder, script, store = _paths(args)
    if args.dry_run:
        _dry_run("record", folder, script, store)
        return
    _need_store(store)
    show: dict[str, Any] = {}
    if not args.json:
        show = {"on_config": lambda lines: print("\n".join(lines)), "on_step": _print_step}
    result = recording.record(
        script,
        folder,
        store,
        load_settings(),
        Path(args.cache_dir).expanduser(),
        max_spend_usd=args.max_spend,
        cached_writers=args.cached_writers,
        note=args.note,
        **show,
    )
    _finish(result, args.json)


def _try_state(settings: Any) -> dict[str, Any]:
    """Whether `shuttle try` has the keys it needs (presence only; `--live` asks OpenRouter)."""
    needed = ["ANTHROPIC_API_KEY"]
    if settings.decide_backend == "openrouter":
        needed.append("OPENROUTER_API_KEY")
    missing = [var for var in needed if not settings.has_key(var)]
    return {"ready": not missing, "missing": missing}


def _doctor(args: argparse.Namespace) -> None:
    settings = load_settings()
    report: dict[str, Any] = {
        "env_file": str(settings.env_file) if settings.env_file else None,
        "keys": {name: settings.has_key(name) for name in KEY_VARS.values()},
        "ledger": str(settings.ledger_path) if settings.ledger_path else None,
        "try": _try_state(settings),
    }
    try:
        data = data_dir(args.data)
    except ShuttleError as exc:
        report["demo"] = {"problem": str(exc)}
    else:
        script_path = data / FOLDER / recording.SCRIPT
        script = load_script(script_path) if script_path.is_file() else None
        report["demo"] = {
            "store": str(data / STORE_NAME),
            "store_exists": (data / STORE_NAME).exists(),
            "recording": recording.recording_state(data / FOLDER, script),
        }
    if args.live:
        from shuttle.providers.openrouter import key_status

        key = settings.key("openrouter") if settings.has_key(KEY_VARS["openrouter"]) else ""
        report["openrouter"] = (
            key_status(key) if key else {"ok": False, "detail": "OPENROUTER_API_KEY is not set"}
        )
    from shuttle import cli_targets

    demo_data = None if "problem" in report["demo"] else data
    report["targets"] = cli_targets.doctor_lines(settings.ledger_path, demo_data)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
        return
    print(f"env file   {report['env_file'] or '(none found; copy .env.example to .env)'}")
    for name, present in report["keys"].items():
        print(
            f"key        {name}: {'set' if present else 'not set'}"
            + ("" if present else " (needed for live mode only)")
        )
    ready = report["try"]
    print(
        "try        "
        + (
            "ready: `uv run shuttle try --web`"
            if ready["ready"]
            else "not ready: add " + " and ".join(ready["missing"]) + " to .env"
        )
    )
    if "openrouter" in report:
        state = report["openrouter"]
        print(f"openrouter {'ok' if state['ok'] else 'PROBLEM'}: {state['detail']}")
    print(f"ledger     {report['ledger'] or '(SHUTTLE_LEDGER not set; the demo needs none)'}")
    demo = report["demo"]
    sql_lines = [line for line in report["targets"] if line.startswith("sql store")]
    for line in report["targets"]:
        if line not in sql_lines:
            print(line)
    print(
        "optional   the keyless recording; `shuttle try` does not need it "
        "(`uv run shuttle demo setup` builds it)"
    )
    for line in sql_lines:
        print("  " + line)
    if "problem" in demo:
        print(f"  demo data  {demo['problem']}")
        return
    print(
        f"  demo store {demo['store']}: "
        + ("found" if demo["store_exists"] else "not built (optional)")
    )
    state = demo["recording"]
    print(f"  recording  {state['folder']}: {_recording_words(state)}")
    ready = demo["store_exists"] and state["complete"]
    print(
        "  replay     "
        + (
            "ready: `uv run shuttle demo run` needs no key"
            if ready
            else "not built (optional; only for the keyless recording)"
        )
    )
