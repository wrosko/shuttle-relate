"""One-command demo setup: build a local store from the committed dump and verify it."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

from shuttle.errors import ShuttleError
from shuttle.graph.dumpio import DumpError, load_dump

DUMP_NAME = "company-small.jsonl.gz"
QUESTIONS_NAME = "questions.jsonl"
STORE_NAME = "company.rl"


@dataclass(frozen=True)
class SetupResult:
    store: Path | None
    nodes: int
    rels: int
    verified: bool
    seconds: float
    question: str


def data_dir(given: str | None = None) -> Path:
    """The folder holding the committed demo files: `--data`, else ./data, else the repo's."""
    if given:
        return Path(given)
    for candidate in (Path.cwd() / "data", Path(__file__).resolve().parents[3] / "data"):
        if (candidate / DUMP_NAME).is_file():
            return candidate
    raise ShuttleError(
        f"{DUMP_NAME} not found in ./data; run from the repository root or pass --data"
    )


def first_question(questions: Path) -> str:
    """A short answerable question from the shipped set (empty if there is no file)."""
    if not questions.is_file():
        return ""
    best = ""
    with open(questions, encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            if record.get("answerable") and record.get("hops", 9) <= 1:
                text = record["question"]
                if not best or len(text) < len(best):
                    best = text
    return best


def setup(
    data: Path, store: Path | None = None, *, force: bool = False, dry_run: bool = False
) -> SetupResult:
    """Load `<data>/company-small.jsonl.gz` into `store` (default `<data>/company.rl`).

    The load is verified by counts and id-independent hashes before the store replaces any
    existing file. Dry run parses and checksums the dump only. Offline, no key, no model call.
    """
    dump = data / DUMP_NAME
    if not dump.is_file():
        raise ShuttleError(f"{dump} not found")
    store = store or data / STORE_NAME
    started = time.perf_counter()
    if store.exists() and not force and not dry_run:
        # An up-to-date store is fine; say so rather than failing a repeat run.
        raise DumpError(f"{store} exists; pass --force to rebuild it")
    result = load_dump(dump, None if dry_run else store, force=force, dry_run=dry_run)
    loaded = result["loaded"]
    return SetupResult(
        None if dry_run else store,
        loaded["nodes"],
        loaded["rels"],
        bool(result["ok"]),
        time.perf_counter() - started,
        first_question(data / QUESTIONS_NAME),
    )
