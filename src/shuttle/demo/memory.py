"""The demo's recorded memory: a real-sized memory store shipped as a dump, and the tour over it.

`data/demo/memory.jsonl.gz` is the memory three named agents filled while answering a stream
of questions about the demo company (how it was made: docs/demo-memory.md). `load` builds a
store from it, verified by content hashes. `tour` then does, on throwaway copies and with no
model call, what the story shows:

    corrected   the stored query with the most answers its question never asked for is
                corrected with its nearest second opinion, and every answer that rested on it
                is recomputed
    renamed     the field most stored queries read is renamed on a copy of the data, and the
                drift check stops the stored queries that read the old name

Which stored query and which field are chosen by counting in the memory itself; nothing about
the demo is named in code.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from dataclasses import field as _field
from pathlib import Path
from typing import Any

from shuttle import recall
from shuttle.contracts import CompiledQuery, QuerySource
from shuttle.errors import ShuttleError, StoreError
from shuttle.explorer import views
from shuttle.explorer.server import weave_of
from shuttle.graph import blindspots, connect, demo_change, drift, explore, weave
from shuttle.graph.dumpio import load_dump
from shuttle.graph.ledger import Ledger
from shuttle.graph.registry import TemplateStore, element_key
from shuttle.graph.store import run_query
from shuttle.pipeline import AskSettings, open_graph

DUMP_NAME = "memory.jsonl.gz"
STORE_NAME = "memory.rl"
FOLDER = "demo"
CORRECTED, RENAMED = "corrected", "renamed"
CORRECTOR = "data-lead"
RENAME_SUFFIX = "_code"


def dump_path(data: Path) -> Path:
    return data / FOLDER / DUMP_NAME


def load(data: Path, out: Path | None = None, *, force: bool = False) -> dict[str, Any]:
    """Build the recorded memory store from the committed dump (default `<data>/memory.rl`).
    Offline; the load is verified against the dump's hashes."""
    dump = dump_path(data)
    if not dump.is_file():
        raise ShuttleError(f"{dump} not found")
    out = out or data / STORE_NAME
    result = load_dump(dump, out, force=force)
    return {"store": out, **result["loaded"], "ok": bool(result["ok"])}


@dataclass
class Tour:
    """What the tour did, for the terminal and the explorer. Paths are stores in `workdir`."""

    memory: Path
    counts: dict[str, int] = field(default_factory=dict)
    agents: list[str] = field(default_factory=list)
    subject: dict[str, Any] | None = None  # recall report of the stored query with a blind spot
    opinion: dict[str, Any] | None = None  # its nearest second opinion
    corrected: Path | None = None
    recomputed: dict[str, Any] | None = None
    field: str = ""
    fan_out: int = 0  # stored queries that read the field
    field_answers: int = 0  # past answers that came from them
    renamed: Path | None = None
    renamed_data: Path | None = None
    renamed_to: str = ""
    graph: str = ""
    stopped: int = 0
    stopped_answers: int = 0
    readings: list[dict[str, Any]] = _field(default_factory=list)  # what each reading returns


def subject_of(conn: Any) -> dict[str, Any] | None:
    """The recall report of the stored query with a note that the most answers rested on,
    one with a second opinion first. None when the memory holds no such stored query."""
    store = TemplateStore(conn, read_only=True)
    best: dict[str, Any] | None = None
    for record in store.list():
        if not blindspots._run(conn, blindspots.FILTERS, id=record.id):
            continue
        found = recall.report(conn, record.id)
        if not found["affected"] or found["corrected_by"]:
            continue
        key = (bool(found["opinions"]), found["affected"], found["answers"])
        if best is None or key > (bool(best["opinions"]), best["affected"], best["answers"]):
            best = found
    return best


def widest_field(conn: Any) -> tuple[str, int]:
    """The property most stored queries read (ties: by name), and how many read it."""
    props = [f for f in weave.fields(conn) if f["kind"] == "property" and f["present"]]
    if not props:
        return "", 0
    top = max(props, key=lambda f: (f["queries"], f["name"]))
    return top["name"], top["queries"]


def tour(memory: Path, graph_store: Path, workdir: Path) -> Tour:
    """Run the tour on copies in `workdir` (see the module docstring). `memory` and
    `graph_store` are only read. No model call, no network."""
    workdir.mkdir(parents=True, exist_ok=True)
    main = workdir / STORE_NAME
    shutil.copyfile(memory, main)
    out = Tour(main)
    conn = connect(main, read_only=True)
    try:
        shown = weave_of(conn)
        out.counts = dict(shown["counts"])  # the numbers the explorer's graph view shows
        out.agents = [a["name"] for a in shown["agents"] if a["name"]]
        names = weave.graphs(conn)
        out.graph = names[0] if names else graph_store.stem
        out.subject = subject_of(conn)
        out.field, out.fan_out = widest_field(conn)
        if out.field:
            key = element_key(out.graph, "property", out.field)
            reach = views.impact(explore.element(conn, key))
            out.fan_out, out.field_answers = len(reach["templates"]), len(reach["answers"])
    finally:
        conn.close()
    if out.subject and out.subject["opinions"]:
        out.opinion = out.subject["opinions"][0]
        out.corrected = workdir / CORRECTED / STORE_NAME
        out.corrected.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(memory, out.corrected)
        graph = open_graph(graph_store, out.graph, False)
        ledger = Ledger.open(out.corrected)
        try:
            recall.correct(
                ledger, graph, out.subject["id"], new_id=out.opinion["id"], by=CORRECTOR,
                note=out.opinion["says"],
            )  # fmt: skip
            out.recomputed = recall.recompute(ledger, graph, out.subject["id"], AskSettings())
        finally:
            ledger.close()
            graph.conn.close()
        out.readings = readings(main, graph_store, out.subject, out.recomputed)
    if out.field and "." in out.field:
        _rename(out, memory, graph_store, workdir / RENAMED)
    return out


def _summed(columns: tuple[str, ...], rows: tuple[tuple[Any, ...], ...]) -> dict[str, float]:
    """Each column whose values are all numbers, summed over the rows. Pure."""
    out: dict[str, float] = {}
    for i, name in enumerate(columns):
        values = [row[i] for row in rows]
        if values and all(isinstance(v, int | float) and not isinstance(v, bool) for v in values):
            out[name] = round(sum(values), 2)
    return out


def readings(
    memory: Path, graph_store: Path, subject: dict[str, Any], done: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """What the corrected stored query and the one that replaced it return for the same
    question: each is run once, read-only, with the values its answers were run with (the
    first recomputed answer's). Rows and the numeric columns summed; nothing is recorded.
    Empty when there is nothing recomputed or a query does not run."""
    items = (done or {}).get("recomputed") or []
    if not items:
        return []
    first = items[0]
    old_params = next(
        (row["params"] for row in subject["served"] if row["answer"] == first["answer"]), None
    )
    conn = connect(memory, read_only=True)
    try:
        old = recall.find_template(conn, done["old"])
        new = recall.find_template(conn, done["new"])
    finally:
        conn.close()
    if old_params is None:
        return []
    old_values = {**{p.name: p.example for p in old.parameters}, **old_params}
    data = connect(graph_store, read_only=True)
    out = []
    try:
        for record, values, filled in (
            (old, old_values, recall.by_field(old, old_values)),
            (new, dict(first["params"]), first["filled"]),
        ):
            query = CompiledQuery(record.template.text, values, record.template.target,
                                  QuerySource.REGISTRY, record.id)  # fmt: skip
            try:
                rows = run_query(data, query)
            except StoreError:
                return []
            out.append({
                "id": record.id,
                "filled": filled,
                "columns": list(rows.columns),
                "rows": [[round(v, 2) if isinstance(v, float) else v for v in r]
                         for r in rows.rows[:8]],  # fmt: skip
                "row_count": len(rows.rows),
                "summed": _summed(rows.columns, rows.rows),
            })  # fmt: skip
    finally:
        data.close()
    return out


def _rename(out: Tour, memory: Path, graph_store: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    out.renamed, out.renamed_data = folder / STORE_NAME, folder / graph_store.name
    shutil.copyfile(memory, out.renamed)
    shutil.copyfile(graph_store, out.renamed_data)
    owner, _, prop = out.field.rpartition(".")
    out.renamed_to = prop + RENAME_SUFFIX
    data = connect(out.renamed_data, read_only=False)
    try:
        demo_change.rename_property(data, owner, prop, out.renamed_to)
        data.commit()
    finally:
        data.close()
    ledger = Ledger.open(out.renamed)
    try:
        # the schema as it was, kept as the snapshot to compare with (a no-op when one exists)
        before = open_graph(graph_store, out.graph, False)
        try:
            if drift.latest_snapshot(ledger.conn, before.name) is None:
                drift.check_drift(before.conn, ledger.conn, before.name)
        finally:
            before.conn.close()
    finally:
        ledger.close()
    graph = open_graph(out.renamed_data, out.graph, False)
    ledger = Ledger.open(out.renamed)
    try:
        report = drift.check_drift(graph.conn, ledger.conn, graph.name)
        out.stopped = len(report.demoted)
        out.stopped_answers = sum(d.answers for d in report.demoted)
    finally:
        ledger.close()
        graph.conn.close()


def facts(tour: Tour) -> dict[str, Any]:
    """The tour as the explorer and the terminal read it: ids, names and counts only."""
    done = tour.recomputed or {}
    return {
        "counts": dict(tour.counts),
        "subject": tour.subject["id"] if tour.subject else "",
        "opinion": tour.opinion["id"] if tour.opinion else "",
        "corrected": CORRECTED if tour.corrected else "",
        "corrector": CORRECTOR,
        "recomputed": len(done.get("recomputed", [])),
        "skipped": len(done.get("skipped", [])),
        "field": tour.field,
        "fan_out": tour.fan_out,
        "field_answers": tour.field_answers,
        "renamed": RENAMED if tour.renamed else "",
        "renamed_to": f"{tour.field.rpartition('.')[0]}.{tour.renamed_to}" if tour.renamed else "",
        "stopped": tour.stopped,
        "stopped_answers": tour.stopped_answers,
        "readings": tour.readings,
    }


def number(value: float) -> str:
    """A summed value as the page shows it: whole numbers plain, others with two decimals."""
    return f"{int(value):,}" if float(value).is_integer() else f"{value:,.2f}"


def _n(count: int, one: str, many: str = "") -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"


def _runs(done: dict[str, Any]) -> list[str]:
    """The values the correcting query was run with for the recomputed answers, each
    different set once."""
    seen = dict.fromkeys(recall.filled_text(item["filled"]) for item in done["recomputed"])
    return [text for text in seen if text]


def lines(tour: Tour) -> list[str]:
    """The tour for the terminal. Every number is read from the memory, and is the number the
    explorer's story shows for the same step."""
    c = tour.counts
    out = [
        "",
        "== The recorded memory: what the agents built",
        f"  {_n(c['agents'], 'agent')} ({', '.join(tour.agents)}) asked the memory "
        f"{c['questions']} times",
        f"  {_n(c['queries'], 'stored query', 'stored queries')} read "
        f"{_n(c['fields'], 'part')} of the data model",
        f"  {c['from_memory']} of {_n(c['asks'], 'answer')} came from memory: a query some "
        "agent had already worked out",
    ]
    sub = tour.subject
    if sub:
        who = (sub["written_by"] or "").removeprefix("agent:") or "an agent"
        out += ["", "== A blind spot", f'  stored query {sub["id"][:8]}, written by {who}: '
                f'"{sub["question"]}"']  # fmt: skip
        out += [f"  note: {n['note']}" for n in sub["notes"]]
        out.append(
            f"  {_n(sub['answers'], 'answer')} rested on it, given to "
            f"{', '.join(sub['agents']) or 'no named agent'}; the note is about "
            f"{sub['affected']} of them"
        )
    other = tour.opinion
    if sub and other:
        via = ", ".join(str(n["name"]) for n in other["path"][1:-1])
        writer = (other["written_by"] or "").removeprefix("agent:") or "an agent"
        out += ["", f"== A second opinion, {_n(other['hops'], 'hop')} away through {via}"]
        if other.get("fills"):
            out += [f"  stored query {other['id'][:8]}, written by {writer}, takes its values "
                    f"from each question ({recall.filled_text(other['fills'])} here)",
                    f'  first written for: "{other["question"]}"']  # fmt: skip
        else:
            out.append(f'  stored query {other["id"][:8]}, written by {writer}: '
                       f'"{other["question"]}"')  # fmt: skip
        out.append(f"  it {other['says']}")
    done = tour.recomputed
    if sub and other and done is not None:
        out += ["", "== Corrected once (on a copy of the memory)",
                f"  {CORRECTOR} replaced {sub['id'][:8]} with {other['id'][:8]}: "
                f"{_n(sub['answers'], 'answer')} marked as answered from a since-corrected query",
                f"  {len(done['recomputed'])} recomputed from the values already stored, with "
                f"no model call ({len(done['skipped'])} skipped)",
                *[f"  run with {text}" for text in _runs(done)],
                *[f"  {r['id'][:8]} returns, run once read-only with "
                  f"{recall.filled_text(r['filled'])}: "
                  + ", ".join(f"{k} {number(v)}" for k, v in r["summed"].items())
                  + " (summed over its rows)"
                  for r in tour.readings],
                "  a second reading, not ground truth: a person or agent still decides "
                "whether it is right",
                f"  the same from the command line: shuttle recall {sub['id'][:8]} "
                f"--correct-with {other['id'][:8]} --by {CORRECTOR} --recompute"]  # fmt: skip
    if tour.renamed:
        owner = tour.field.rpartition(".")[0]
        out += ["", f"== A field is renamed: {tour.field} -> {owner}.{tour.renamed_to} "
                "(on a copy of the data)",
                f"  {_n(tour.fan_out, 'stored query', 'stored queries')} read it; "
                f"{_n(tour.field_answers, 'past answer')} came from them",
                f"  {_n(tour.stopped, 'stored query', 'stored queries')} stopped being served, "
                "each with the reason kept; nothing deleted"]  # fmt: skip
    out += ["", "See it as a graph: uv run shuttle ui --demo"]
    return out
