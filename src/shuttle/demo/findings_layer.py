"""A layer of findings for the demo: investigations a real agent made, replayed onto a copy
of a memory store.

The recorded demo memory (`data/demo/memory.jsonl.gz`) is not changed. The layer is a small
JSON file, `data/demo/findings.json`, exported from the memory store of a real agent run
(`export`, used by `scripts/export_findings_layer.py`): for each finding, who wrote it, the
steps of its flow (query, values, the question each run was recorded under, whether the
finding cites it) and the finding as the agent wrote it; and each rerun of a flow with what
was changed. `apply` replays it with no model call: every step is run again through `run`
on the data store, then `note` stores the finding, then each rerun is run. Row counts and
digests are therefore those of the data store at replay time, not copies of the recording.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shuttle import findings, teach
from shuttle.contracts import Answer
from shuttle.demo.memory import FOLDER
from shuttle.errors import ShuttleError
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import open_graph
from shuttle.providers import FakeProvider

LAYER = "findings.json"
STORE_NAME = "memory-findings.rl"  # what `demo setup` writes beside the recorded memory
VERSION = 1


def layer_path(data: Path) -> Path:
    return data / FOLDER / LAYER


def read(path: Path) -> dict[str, Any]:
    """The layer file as a dictionary; a clear error when it is not one this code reads."""
    try:
        layer = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ShuttleError(f"cannot read the findings layer {path}: {exc}") from None
    if not isinstance(layer, dict) or layer.get("version") != VERSION:
        raise ShuttleError(f"{path} is not a findings layer of version {VERSION}")
    return layer


def apply(layer: Path, memory: Path, store: Path, graph: str | None = None) -> dict[str, Any]:
    """Replay a findings layer onto the memory store `memory` (written) over the data store
    `store` (read). Returns the ids written: `findings` (in the layer's order) and `reruns`
    (plan ids). No model call, no network; the embedder is the local hash one."""
    data = read(layer)
    opened = open_graph(store, graph, False)
    ledger = Ledger.open(memory)
    provider = FakeProvider()  # only its local hash embedding is used
    written: list[str] = []
    reruns: list[str] = []
    try:
        for item in data.get("investigations", ()):
            caller = item["caller"]
            cited, purposes = [], {}
            for step in item["steps"]:
                asked = step.get("question") or item["question"]
                outcome = teach.run(
                    step["query"], step.get("params") or {}, asked, opened, ledger, caller=caller
                )
                findings.attempted(
                    ledger, opened, outcome, step["query"], step.get("params"), asked, caller
                )
                if isinstance(outcome, Answer) and step.get("cited"):
                    cited.append(outcome.answer_id)
                    if step.get("purpose"):
                        purposes[outcome.answer_id] = step["purpose"]
            said = item["finding"]
            noted = findings.note(
                said["text"], said["title"], opened, ledger, provider,
                kind=said.get("kind", "finding"), answer_ids=cited, question=item["question"],
                entities=said.get("entities") or (),
                purposes=purposes, caller=caller,
            )  # fmt: skip
            written.append(noted.finding.id)
        for again in data.get("reruns", ()):
            done = findings.rerun(
                written[again["investigation"]], opened, ledger, params=again.get("params"),
                overrides=again.get("overrides"), from_step=again.get("from_step", 1),
                caller=again["caller"],
            )  # fmt: skip
            reruns.append(done.plan_id)
    finally:
        ledger.close()
        opened.conn.close()
    return {"findings": written, "reruns": reruns}


def export(memory: Path, ids: tuple[str, ...] = (), about: dict[str, Any] | None = None) -> dict:
    """The findings of a memory store as a layer: every finding (or those whose ids start
    with one of `ids`), oldest first, and the reruns of their flows. Reads only. Steps that
    were refused are left out; a step that failed is kept, and fails again on replay."""
    ledger = Ledger.open(memory, read_only=True)
    try:
        from shuttle.graph import findings as stored

        kept = [
            f
            for name in stored.graphs(ledger.conn)
            for f in reversed(findings.listed(ledger, name))
            if not ids or any(f.id.startswith(i) for i in ids)
        ]
        kept.sort(key=lambda f: f.at)
        investigations, reruns = [], []
        for index, f in enumerate(kept):
            flow = f.flow
            steps = [s for s in (flow.steps if flow else ()) if s.query and s.outcome != "refused"]
            investigations.append(
                {
                    "caller": f.by,
                    "question": f.question,
                    "steps": [
                        {
                            "query": s.query,
                            "params": dict(s.params),
                            "question": s.purpose if s.purpose_from == "question" else "",
                            "cited": s.role == "support",
                            "purpose": s.purpose if s.purpose_from == "agent" else "",
                        }
                        for s in steps
                    ],
                    "finding": {
                        "title": f.title,
                        "text": f.text,
                        "kind": f.kind,
                        "entities": [
                            {"label": e.label, "key": e.key, "name": e.name} for e in f.entities
                        ],
                    },
                }
            )
            position = {s.ord: n for n, s in enumerate(steps, 1)}
            before = {s.ord: s for s in steps}
            for link in flow.reworked if flow else ():
                derived = findings.flow_of(ledger, link.plan_id)
                overrides: dict[str, Any] = {}
                for s in derived.steps:
                    old = before.get(s.ord)
                    if old is None or s.ord not in position:
                        continue
                    change: dict[str, Any] = {}
                    if s.query != old.query:
                        change["query"] = s.query
                    if s.params != old.params:
                        change["params"] = dict(s.params)
                    if change:
                        overrides[str(position[s.ord])] = change
                first = min(
                    (position[s.ord] for s in derived.steps if s.ord in position), default=1
                )
                reruns.append({"investigation": index, "caller": link.by, "overrides": overrides,
                               "from_step": first})  # fmt: skip
    finally:
        ledger.close()
    return {"version": VERSION, "about": about or {}, "investigations": investigations,
            "reruns": reruns}  # fmt: skip
