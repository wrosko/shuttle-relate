"""The recorded demo run: where it lives, how it is made and how it is checked.

A recording is three small files (by default in `data/demo/`):

    decisions.jsonl    every decision-model call the scenario made, one JSON line per call
    generations.jsonl  every writer call, one JSON line per call
    manifest.json      models and settings used, and for every step whether it was recorded
                       and the facts it produced (readings, queries, rows)

The call files are in the format of `CachedDecisions` / `CachedGenerations`: each call keeps
its original cost, latency and token usage. Replay runs the scenario again with those files
and no model behind them (`RecordedOnly`), then compares every step with the manifest. A step
the manifest marks as not recorded prints "not recorded yet"; a recorded step that comes out
differently is a divergence. Either makes the run fail.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import math
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

from shuttle.config import KEY_VARS, Settings
from shuttle.demo.scenario import (
    DIVERGED,
    NOT_RECORDED,
    OK,
    STEPS,
    Script,
    Step,
    load_script,
    run_scenario,
)
from shuttle.errors import ConfigError
from shuttle.misspath import WriterSettings
from shuttle.pipeline import AskSettings, settings_from_json, settings_json
from shuttle.providers import RoutedProvider, build_provider
from shuttle.providers.layered import CachedDecisions, CachedGenerations
from shuttle.providers.replay import RecordedOnly
from shuttle.registry import RegistrySettings

DECISIONS, GENERATIONS, MANIFEST, SCRIPT = (
    "decisions.jsonl",
    "generations.jsonl",
    "manifest.json",
    "script.json",
)
FORMAT = 1
REPLAY, LIVE = "replay", "live"


@dataclass(frozen=True)
class DemoResult:
    mode: str
    steps: tuple[Step, ...]
    config: tuple[str, ...]  # what was used, for printing before the run
    workdir: Path | None = None  # kept only when the caller named one
    spent_usd: float = 0.0  # fresh spend of this process (live and record)
    written: tuple[str, ...] = ()  # recording files written (record)

    @property
    def ok(self) -> bool:
        return all(step.status == OK for step in self.steps)

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "ok": self.ok,
            "config": list(self.config),
            "spent_usd": self.spent_usd,
            "written": list(self.written),
            "steps": [step.as_dict() for step in self.steps],
        }


def read_manifest(folder: Path) -> dict[str, Any]:
    path = folder / MANIFEST
    if not path.is_file():
        raise ConfigError(
            f"no recorded demo run in {folder} ({MANIFEST} is missing); record one with "
            "`shuttle demo record`, or run live with `shuttle demo run --mode live`"
        )
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from None
    if manifest.get("format") != FORMAT:
        raise ConfigError(f"{path} has format {manifest.get('format')!r}; this version reads 1")
    return manifest


def recording_state(folder: Path, script: Script | None = None) -> dict[str, Any]:
    """What `shuttle doctor` reports about the recording: present, complete, stale."""
    state: dict[str, Any] = {"folder": str(folder), "present": False, "complete": False}
    try:
        manifest = read_manifest(folder)
    except ConfigError as exc:
        state["problem"] = str(exc)
        return state
    steps = manifest.get("steps", [])
    missing = [s["key"] for s in steps if not s.get("recorded")]
    state.update(
        present=True,
        steps=len(steps),
        recorded=len(steps) - len(missing),
        not_recorded=missing,
        recorded_at=manifest.get("recorded_at", ""),
        size_bytes=sum(
            (folder / name).stat().st_size
            for name in (DECISIONS, GENERATIONS, MANIFEST)
            if (folder / name).is_file()
        ),
    )
    stale = script is not None and manifest.get("script_sha256") != script.sha256
    state["stale"] = stale
    state["complete"] = not missing and not stale and len(steps) == len(STEPS)
    return state


def ask_settings(settings: Settings) -> AskSettings:
    """The pipeline settings a live or recorded demo run uses: the configured writers and trust
    floor, the default rung order."""
    return AskSettings(
        registry=RegistrySettings(min_trust=settings.min_trust),
        statement_timeout_s=settings.statement_timeout_s,
        row_cap=settings.row_cap,
        writer=WriterSettings(
            primary_model=settings.writer_primary,
            second_model=settings.writer_second,
            second_prompt=settings.writer_second_prompt,
        ),
    )


def _live_backends(settings: Settings) -> Settings:
    """Live and record always use the real backends, whatever SHUTTLE_*_BACKEND says."""
    return dataclasses.replace(settings, decide_backend="openrouter", generate_backend="anthropic")


def _need_keys(settings: Settings, backends: tuple[str, ...], what: str) -> None:
    missing = [KEY_VARS[b] for b in backends if not settings.has_key(KEY_VARS[b])]
    if missing:
        raise ConfigError(
            f"not set: {' and '.join(missing)}. {what} needs "
            f"{'it' if len(missing) == 1 else 'both'} (put keys in .env, see .env.example); "
            "`shuttle demo run` without --mode live needs no key."
        )


def _config_lines(mode: str, decide_model: str, asked: AskSettings, extra: str = "") -> list[str]:
    writer = asked.writer or WriterSettings()
    lines = [
        f"mode      {mode}" + (f" ({extra})" if extra else ""),
        f"decide    OpenRouter Decisions API, model {decide_model}",
        f"writers   Anthropic API, models {writer.primary_model} and {writer.second_model} "
        "(independent; agreement approves)",
        f"order     {' -> '.join(asked.order)} -> refuse; registry serves trust >= "
        f"{asked.registry.min_trust}",
    ]
    return lines


def _with_workdir(workdir: Path | None, call: Callable[[Path], Any]) -> Any:
    if workdir is not None:
        return call(workdir)
    with tempfile.TemporaryDirectory(prefix="shuttle-demo-") as temporary:
        return call(Path(temporary) / "run")


def run_replay(
    script_path: Path,
    folder: Path,
    graph_path: Path,
    workdir: Path | None = None,
    on_config: Callable[[list[str]], None] | None = None,
    on_step: Callable[[Step], None] | None = None,
) -> DemoResult:
    """Run the scenario from the recording in `folder`: no key, no network, no model call."""
    script = load_script(script_path)
    manifest = read_manifest(folder)
    if manifest.get("script_sha256") != script.sha256:
        raise ConfigError(
            f"the recording in {folder} was made with another script than {script_path}; "
            "record again with `shuttle demo record`, or run with `--mode live`"
        )
    asked = settings_from_json(manifest["settings"])
    decider = RecordedOnly(manifest["decide_model"])
    generator = RecordedOnly(manifest["generate_model"])
    provider = RoutedProvider(
        CachedDecisions(decider, folder / DECISIONS, max_spend_usd=math.inf),
        CachedGenerations(generator, folder / GENERATIONS, max_spend_usd=math.inf),
    )
    config = _config_lines(
        REPLAY, manifest["decide_model"], asked,
        f"recorded {manifest.get('recorded_at', '?')}; no key, no network, no model call",
    )  # fmt: skip
    if manifest.get("note"):
        config.append(f"note      {manifest['note']}")
    if on_config is not None:
        on_config(config)
    recorded = {s["key"]: s for s in manifest.get("steps", [])}

    def check(step: Step) -> None:
        known = recorded.get(step.key)
        if known is None or not known.get("recorded"):
            step.status = NOT_RECORDED
            step.detail = (known or {}).get("reason") or step.detail or "not in the recording"
        elif step.status != OK:
            step.detail = f"recorded as complete, but now: {step.detail}"
            step.status = DIVERGED
        elif step.expect != known.get("expect"):
            step.status = DIVERGED
            changed = ", ".join(_differences(known.get("expect") or {}, step.expect))
            step.detail = f"the step ran, but its result differs from the recorded one: {changed}"
        if on_step is not None:
            on_step(step)

    steps = _with_workdir(
        workdir,
        lambda where: run_scenario(
            script, graph_path, where, provider, asked,
            misses=lambda: len(decider.misses) + len(generator.misses), on_step=check,
        ),
    )  # fmt: skip
    return DemoResult(REPLAY, tuple(steps), tuple(config), workdir)


def _differences(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    return [key for key in sorted({*old, *new}) if old.get(key) != new.get(key)] or ["(unknown)"]


def run_live(
    script_path: Path,
    graph_path: Path,
    settings: Settings,
    workdir: Path | None = None,
    on_config: Callable[[list[str]], None] | None = None,
    on_step: Callable[[Step], None] | None = None,
) -> DemoResult:
    """Run the scenario with the real backends. Needs both keys; a missing one is a
    ConfigError naming the variable."""
    script = load_script(script_path)
    live = _live_backends(settings)
    asked = ask_settings(live)
    config = _config_lines(LIVE, live.decide_model, asked, "real model calls with your keys")
    config.append(f"env file  {live.env_file or '(none found)'}")
    if on_config is not None:
        on_config(config)
    _need_keys(live, ("openrouter", "anthropic"), "Live mode")
    provider = _Spend(build_provider(live))
    steps = _with_workdir(
        workdir,
        lambda where: run_scenario(script, graph_path, where, provider, asked, on_step=on_step),
    )
    return DemoResult(LIVE, tuple(steps), tuple(config), workdir, spent_usd=provider.spent_usd)


class _Spend:
    """The provider of a live run, totalling what its calls cost (from their usage)."""

    def __init__(self, inner: Any):
        self._inner = inner
        self.name = inner.name
        self.spent_usd = 0.0

    def decide(self, state: str, questions: Any) -> Any:
        result = self._inner.decide(state, questions)
        self.spent_usd += result.cost_usd
        return result

    def generate(self, prompt: Any, schema: Any) -> Any:
        result = self._inner.generate(prompt, schema)
        self.spent_usd += result.cost_usd
        return result

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def record(
    script_path: Path,
    folder: Path,
    graph_path: Path,
    settings: Settings,
    cache_dir: Path,
    *,
    max_spend_usd: float = 0.5,
    cached_writers: bool = False,
    note: str = "",
    backends: tuple[Any, Any] | None = None,
    on_config: Callable[[list[str]], None] | None = None,
    on_step: Callable[[Step], None] | None = None,
) -> DemoResult:
    """Run the scenario live and write the recording to `folder`.

    Every model call goes through an on-disk cache in `cache_dir` (keep it outside the
    repository) with a hard spend cap, so recording again costs nothing for calls already
    made. With `cached_writers` the writer backend is that cache alone: no Anthropic call is
    made, and a writer prompt the cache lacks leaves its step unrecorded. A step that fails
    is written to the manifest as not recorded, with the reason. `backends` (a decide and a
    generate provider) replaces the real ones; tests pass scripted ones.
    """
    script = load_script(script_path)
    live = dataclasses.replace(settings, decide_backend="openrouter", generate_backend="anthropic")
    if backends is None:
        needed = ("openrouter",) if cached_writers else ("openrouter", "anthropic")
        _need_keys(live, needed, "Recording")
        real = build_provider(live, lazy_generate=True)
        backends = (real.decider, real.generator)
    asked = ask_settings(live)
    how = "writer calls from the cache only" if cached_writers else "real model calls"
    config = _config_lines("record", live.decide_model, asked, how)
    config.append(f"cache     {cache_dir} (spend cap ${max_spend_usd:.2f} per file)")
    config.append(f"env file  {live.env_file or '(none found)'}")
    if on_config is not None:
        on_config(config)
    writer_backend = RecordedOnly(live.generate_model) if cached_writers else backends[1]
    with tempfile.TemporaryDirectory(prefix="shuttle-record-") as temporary:
        fresh = Path(temporary)
        decisions = CachedDecisions(
            backends[0], cache_dir / DECISIONS, max_spend_usd=max_spend_usd, stop_at_cap=True
        )
        generations = CachedGenerations(
            writer_backend, cache_dir / GENERATIONS, max_spend_usd=max_spend_usd, stop_at_cap=True
        )
        provider = RoutedProvider(
            CachedDecisions(decisions, fresh / DECISIONS, max_spend_usd=math.inf),
            CachedGenerations(generations, fresh / GENERATIONS, max_spend_usd=math.inf),
        )
        misses = (lambda: len(writer_backend.misses)) if cached_writers else (lambda: 0)
        steps = run_scenario(
            script, graph_path, fresh / "run", provider, asked, misses=misses, on_step=on_step
        )
        manifest = {
            "format": FORMAT,
            "recorded_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "shuttle_version": metadata.version("shuttle"),
            "script_sha256": script.sha256,
            "graph": script.graph,
            "decide_model": decisions.model,  # as the call files are keyed
            "generate_model": generations.model,
            "settings": settings_json(asked),
            "calls": {
                "decide": decisions.hits + decisions.misses,
                "decide_served_from_cache": decisions.hits,
                "generate": generations.hits + generations.misses,
                "generate_served_from_cache": generations.hits,
                "fresh_spend_usd": decisions.fresh_cost_usd + generations.fresh_cost_usd,
            },
            "note": note,
            "steps": [
                {
                    "key": step.key,
                    "title": step.title,
                    "recorded": step.status == OK,
                    "reason": "" if step.status == OK else step.detail,
                    "expect": step.expect if step.status == OK else {},
                }
                for step in steps
            ],
        }
        folder.mkdir(parents=True, exist_ok=True)
        written = []
        for name in (DECISIONS, GENERATIONS):
            if (fresh / name).is_file():
                shutil.copyfile(fresh / name, folder / name)
            else:
                (folder / name).write_text("", encoding="utf-8")
            written.append(str(folder / name))
        (folder / MANIFEST).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        written.append(str(folder / MANIFEST))
    return DemoResult(
        "record", tuple(steps), tuple(config), None,
        decisions.fresh_cost_usd + generations.fresh_cost_usd, tuple(written),
    )  # fmt: skip
