"""Live asks for the explorer: a typed question runs the real pipeline while the page watches.

One worker thread opens the data stores (read-only) and the memory store (read-write) and is
the only thread that ever touches them: a `.rl` file admits one connection, and a connection
must be used from the thread that opened it. Every read the page makes and every ask is a job
on that thread, so they run one at a time. The pipeline writes to the memory store only; the
data graph stays read-only and a written query is still classified read-only before it runs.

A session has a spend cap. The cost of each ask is taken from what the pipeline reports and
added up; once the total reaches the cap, further asks are refused.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from shuttle.contracts import (
    DecisionQuestion,
    DecisionResult,
    GenerationResult,
    Prompt,
    SchemaSummary,
)
from shuttle.errors import ShuttleError
from shuttle.graph import drift
from shuttle.graph import teach as memory
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import AskSettings, Graph
from shuttle.pipeline import resolve as pipeline_resolve
from shuttle.plan.model import CompoundAnswer
from shuttle.present import outcome_dict
from shuttle.targets.router import ask_routed

DEFAULT_CAP_USD = 1.0
# The two callers the ask box can speak as, so a session shows one agent reusing what another
# worked out. The name is recorded with the answer; it changes nothing about how it is made.
AGENTS = ("support-bot", "finance-bot")
MAX_QUESTION = 1000  # characters
SHOWN_ROWS = 50


class LiveOff(ShuttleError):
    """Live asks are not available in this session; the message says why."""


class Busy(ShuttleError):
    """Another ask is still running."""


class CapReached(ShuttleError):
    """The session's spend cap is used up."""


@dataclass
class Session:
    """What the worker thread owns: the open stores, the provider and the ask settings."""

    graph: Graph
    ledger: Ledger
    provider: Any
    settings: AskSettings
    others: Sequence[Graph] = ()

    def close(self) -> None:
        self.ledger.close()
        for graph in (self.graph, *self.others):
            if graph.conn is not None:
                graph.conn.close()


class Watch:
    """A provider that passes every call through and notes it, so the page can show what an
    ask is doing while it runs. It decides nothing itself."""

    def __init__(self, inner: Any):
        self.inner = inner
        self.name = inner.name
        self.embedding_model = getattr(inner, "embedding_model", "")
        self._lock = threading.Lock()
        self._steps: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def embed(self, texts: Sequence[str]) -> Any:
        return self.inner.embed(texts)

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        step = self._begin({"kind": "decide", "slots": [q.id for q in questions]})
        try:
            result = self.inner.decide(state, questions)
        except BaseException:
            self._end(step, failed=True)
            raise
        self._end(step, model=result.model, cost_usd=result.cost_usd)
        return result

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        step = self._begin({"kind": "write", "model": prompt.model})
        try:
            result = self.inner.generate(prompt, schema)
        except BaseException:
            self._end(step, failed=True)
            raise
        self._end(step, cost_usd=getattr(result, "cost_usd", 0.0))
        return result

    def _begin(self, step: dict[str, Any]) -> dict[str, Any]:
        step.update(done=False, failed=False, started=time.perf_counter(), seconds=0.0)
        with self._lock:
            self._steps.append(step)
        return step

    def _end(self, step: dict[str, Any], **more: Any) -> None:
        with self._lock:
            step.update(more, done=True, seconds=time.perf_counter() - step["started"])

    def reset(self) -> None:
        with self._lock:
            self._steps = []

    def steps(self) -> list[dict[str, Any]]:
        now = time.perf_counter()
        with self._lock:
            return [
                {
                    **{k: v for k, v in s.items() if k != "started"},
                    "seconds": s["seconds"] if s["done"] else now - s["started"],
                }
                for s in self._steps
            ]


class Live:
    """The live side of one explorer. `opener` is called once, on the worker thread, and
    returns the `Session`. With `missing` key variables (or no opener) nothing is opened and
    every ask is refused with a message that says what to set."""

    def __init__(
        self,
        opener: Callable[[], Session] | None,
        *,
        missing: Sequence[str] = (),
        cap_usd: float = DEFAULT_CAP_USD,
        suggested: Sequence[Mapping[str, str]] = (),
        agents: Sequence[str] = AGENTS,
        off: str = "",
    ):
        self.agents = tuple(agents)
        self.off = off  # why live asks are off when it is neither a missing key nor no data
        self.missing = tuple(missing)
        self.cap_usd = cap_usd
        self.spent_usd = 0.0
        self.asked: list[dict[str, Any]] = []
        self._suggested = tuple(suggested)
        self._busy = threading.Lock()
        self._running: dict[str, Any] | None = None
        self._pool: ThreadPoolExecutor | None = None
        self.session: Session | None = None
        if opener is not None and not self.missing:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shuttle-live")
            try:
                self.session = self._pool.submit(self._open, opener).result()
            except BaseException:
                self._pool.shutdown()
                raise

    @staticmethod
    def _open(opener: Callable[[], Session]) -> Session:
        session = opener()
        session.provider = Watch(session.provider)
        graph, ledger = session.graph, session.ledger
        # a new memory store has no picture of the schema yet: take the first snapshot
        if (
            graph.conn is not None
            and drift.check_drift(graph.conn, ledger.conn, graph.name, dry_run=True).baseline
        ):
            drift.check_drift(graph.conn, ledger.conn, graph.name)
        return session

    @property
    def enabled(self) -> bool:
        return self.session is not None

    def why_off(self) -> str:
        if self.missing:
            return (
                f"Live asks are off: {' and '.join(self.missing)} "
                f"{'is' if len(self.missing) == 1 else 'are'} not set. Put "
                f"{'it' if len(self.missing) == 1 else 'them'} in .env and start again."
            )
        if self.off:
            return self.off
        return "Live asks are off: start with --store GRAPH.rl (or --demo) to ask questions."

    def call(self, job: Callable[[], Any]) -> Any:
        """Run `job` on the worker thread and return what it returns."""
        if self._pool is None:
            raise LiveOff(self.why_off())
        return self._pool.submit(job).result()

    # ------------------------------------------------------------------ what the page reads

    def status(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "enabled": self.enabled,
            "missing": list(self.missing),
            "why_off": "" if self.enabled else self.why_off(),
            "cap_usd": self.cap_usd,
            "spent_usd": self.spent_usd,
            "asked": list(self.asked),
            "suggested": [],
            "stores": [],
            "agents": list(self.agents),
        }
        if self.session is not None:
            stores = (self.session.graph, *self.session.others)
            out["stores"] = [g.name for g in stores]
            out["suggested"] = [dict(s) for s in self._suggested] or suggestions(
                self.session.graph.schema
            )
        return out

    def progress(self) -> dict[str, Any]:
        """What the running ask has done so far. Safe from any thread: it reads no store."""
        running = self._running
        if running is None or self.session is None:
            return {"busy": False, "steps": []}
        return {
            "busy": True,
            "question": running["question"],
            "seconds": time.perf_counter() - running["started"],
            "steps": self.session.provider.steps(),
        }

    # ------------------------------------------------------------------ asking

    def ask(self, question: str, caller: str = "") -> dict[str, Any]:
        question = " ".join(str(question or "").split())
        if not question:
            raise ShuttleError("type a question first")
        if len(question) > MAX_QUESTION:
            raise ShuttleError(f"a question may be at most {MAX_QUESTION} characters")
        return self._guarded(question, lambda s: self._ask(s, question, caller))

    def resolve(self, answer_id: str, choice: str, caller: str = "") -> dict[str, Any]:
        def run(session: Session) -> Any:
            outcome = pipeline_resolve(
                answer_id, choice, session.graph, session.ledger, session.settings,
                by=caller or "caller",
            )  # fmt: skip
            self._asked_by(session, outcome, caller)
            return outcome

        return self._guarded(f"reading {choice}", run)

    def _ask(self, session: Session, question: str, caller: str = "") -> Any:
        outcome = ask_routed(
            question,
            (session.graph, *session.others),
            session.ledger,
            session.provider,
            session.settings,
        )
        self._asked_by(session, outcome, caller)
        return outcome

    @staticmethod
    def _asked_by(session: Session, outcome: Any, caller: str) -> None:
        """Record which caller this answer went to (attribution only; never fails an ask)."""
        answer_id = getattr(outcome, "answer_id", "")
        if caller and answer_id:
            with contextlib.suppress(ShuttleError):
                memory.link_asker(session.ledger.conn, answer_id, caller)

    def _guarded(self, question: str, run: Callable[[Session], Any]) -> dict[str, Any]:
        if self.session is None:
            raise LiveOff(self.why_off())
        if self.spent_usd >= self.cap_usd:
            raise CapReached(
                f"This session has spent ${self.spent_usd:.4f}, which reaches its cap of "
                f"${self.cap_usd:.2f}. Start again (or raise --spend-cap) to ask more."
            )
        if not self._busy.acquire(blocking=False):
            raise Busy("another question is still being answered; wait for it to finish")
        session = self.session
        try:
            session.provider.reset()
            self._running = {"question": question, "started": time.perf_counter()}
            started = time.perf_counter()
            outcome = self.call(lambda: run(session))
            wall = time.perf_counter() - started
            return self._payload(outcome, wall)
        finally:
            self._running = None
            self._busy.release()

    def _payload(self, outcome: Any, wall_s: float) -> dict[str, Any]:
        if isinstance(outcome, CompoundAnswer):  # no one store answered: planned across stores
            shown: dict[str, Any] = {
                "status": "planned",
                "answer_id": "",
                "plan_id": outcome.plan_id,
                "cost_usd": outcome.cost_usd,
            }
            ref = f"Plan:{outcome.plan_id}"
        else:
            shown = outcome_dict(outcome)
            if "rows" in shown:
                shown["row_count"] = len(shown["rows"])
                shown["rows"] = shown["rows"][:SHOWN_ROWS]
            ref = f"Answer:{shown['answer_id']}"
        self.spent_usd += shown.get("cost_usd") or 0.0
        self.asked.append({"id": ref, "wall_s": wall_s})
        return {
            "id": ref,
            "outcome": shown,
            "wall_s": wall_s,
            "spent_usd": self.spent_usd,
            "cap_usd": self.cap_usd,
        }

    def close(self) -> None:
        if self._pool is None:
            return
        if self.session is not None:
            self._pool.submit(self.session.close).result()
            self.session = None
        self._pool.shutdown()
        self._pool = None


# ---------------------------------------------------------------------------- suggestions


def suggestions(schema: SchemaSummary, limit: int = 6) -> list[dict[str, str]]:
    """Questions to try, made from the loaded graph's own labels, properties and values.
    Nothing here knows any particular dataset. The first two differ only in a value, so the
    second shows a stored query being reused; the last is one the data cannot answer."""
    out: list[dict[str, str]] = []
    nodes = sorted((n for n in schema.nodes if n.count), key=lambda n: (-n.count, n.label))
    grouped = [
        (node, prop)
        for node in nodes
        for prop in node.properties
        if prop.type == "STRING" and prop.values_complete and 2 <= len(prop.values) <= 12
    ]
    if grouped:
        node, prop = grouped[0]
        first, second = prop.values[0], prop.values[1]
        ask = f"How many {node.label} records have {prop.name} “{{}}”?"
        out.append({"question": ask.format(first), "hint": "a first ask", "as": AGENTS[0]})
        out.append(
            {"question": ask.format(second), "hint": "another agent, the same kind of question",
             "as": AGENTS[1]}
        )  # fmt: skip
    for node, prop in grouped[1:3]:
        out.append(
            {"question": f"How many {node.label} records are there for each {prop.name}?",
             "hint": "a breakdown"}
        )  # fmt: skip
    for rel in sorted(schema.relationships, key=lambda r: (-r.count, r.type)):
        if len(out) >= limit - 1:
            break
        if len(rel.endpoints) == 1 and rel.endpoints[0][0] != rel.endpoints[0][1]:
            start, end = rel.endpoints[0]
            out.append(
                {"question": f"Which {end} has the most {start} records linked by {rel.type}?",
                 "hint": "follows a relationship"}
            )  # fmt: skip
    if not out and nodes:
        out.append({"question": f"How many {nodes[0].label} records are there?", "hint": "a count"})
    out = out[: limit - 1]
    out.append(
        {"question": "What will the weather be tomorrow?", "hint": "the data cannot answer this"}
    )
    return out
