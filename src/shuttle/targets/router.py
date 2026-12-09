"""Choose the store a question is for, when several are configured and the caller did not say.

One decision call: the state holds the compact schema of every store, the options are the
store names plus "several". The choice is a recorded decision that the answer rests on, so
`why` shows it. With a single store nothing here runs and nothing is asked: the path is
exactly the single-store `ask`.
"""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Sequence
from dataclasses import dataclass

from shuttle.contracts import (
    Ambiguous,
    Answer,
    DecisionQuestion,
    DecisionType,
    Option,
    Question,
    Refusal,
    RefusalReason,
)
from shuttle.errors import ConfigError
from shuttle.graph.ledger import Ledger
from shuttle.pipeline import AskSettings, Graph, Recorder, ask
from shuttle.providers.base import Provider
from shuttle.registry.match import STATE_GUARD

SEVERAL = "several"
ROUTE_INSTRUCTIONS = (
    "Which data store holds what the user's question asks for? Choose a store when every fact "
    "the question needs is in that one store. Choose 'several' when answering needs facts "
    "from more than one store: for example things found in one store (by name, segment, "
    "region or another attribute kept there) and figures about them kept in another."
)
MIN_PROBABILITY = 0.5  # below this the choice of store is not trusted (unmeasured default)


@dataclass(frozen=True)
class Routing:
    """The decision: `target` is a store name, "several", or "" when the model declined."""

    target: str
    probability: float = 0.0
    probabilities: tuple[tuple[str, float], ...] = ()
    decision_ids: tuple[str, ...] = ()
    cost_usd: float = 0.0


def joint_name(graphs: Sequence[Graph]) -> str:
    """The name a question asked of several stores is recorded under."""
    return "+".join(g.name for g in graphs)


def route_state(question: str, graphs: Sequence[Graph]) -> str:
    """The decision state: every store's compact schema, then the question. Deterministic."""
    parts = ["Data stores:"]
    for graph in graphs:
        kind = f"{graph.schema.target.kind}, queried in {graph.schema.target.dialect}"
        parts.append(f"Store {graph.name} ({kind}):\n{graph.schema.compact()}")
    parts.append(f"User question: {question}")
    parts.append(STATE_GUARD)
    return "\n\n".join(parts)


def choose_target(
    question: str, graphs: Sequence[Graph], recorder: Recorder, instructions: str = ""
) -> Routing:
    """Ask the decision model which store the question is for."""
    options = (
        *(Option(g.name, f"the {g.schema.target.kind} store {g.name}") for g in graphs),
        Option(SEVERAL, "more than one store is needed"),
    )
    asked = DecisionQuestion(
        "target", DecisionType.CHOICE, instructions or ROUTE_INSTRUCTIONS, options
    )
    before = recorder.cost_usd
    answer = recorder.decide(route_state(question, graphs), (asked,)).answer("target")
    ids = tuple(dict.fromkeys(recorder.decision_ids))
    cost = recorder.cost_usd - before
    if answer is None or answer.declined:
        return Routing("", decision_ids=ids, cost_usd=cost)
    return Routing(str(answer.choice), answer.probability, answer.probabilities, ids, cost)


def pick(graphs: Sequence[Graph], target: str) -> Graph:
    found = next((g for g in graphs if g.name == target), None)
    if found is None:
        names = ", ".join(g.name for g in graphs)
        raise ConfigError(f"no store named {target!r}; configured stores: {names}")
    return found


def ask_routed(
    question: str,
    graphs: Sequence[Graph],
    ledger: Ledger,
    provider: Provider,
    settings: AskSettings | None = None,
    *,
    target: str | None = None,
    record: bool = True,
    min_probability: float = MIN_PROBABILITY,
) -> Answer | Refusal | Ambiguous:
    """`ask` over the named store, or over the store a decision model chooses.

    With one store, or with `target` given, this is `shuttle.pipeline.ask` on that store and
    nothing else. Otherwise one decision picks the store; "several" (or an untrusted choice)
    is refused with a reason that says to use `ask_compound`: one query cannot span stores.
    """
    if target:
        return ask(question, pick(graphs, target), ledger, provider, settings, record=record)
    if len(graphs) == 1:
        return ask(question, graphs[0], ledger, provider, settings, record=record)
    started = time.perf_counter()
    asked = Question(question, joint_name(graphs))
    if record:
        ledger.record_question(asked)
    recorder = Recorder(ledger, provider, asked, record)
    routing = choose_target(question, graphs, recorder)
    names = [g.name for g in graphs]
    if routing.target in names and routing.probability >= min_probability:
        outcome = ask(
            question, pick(graphs, routing.target), ledger, provider, settings,
            record=record, prior_decisions=routing.decision_ids,
        )  # fmt: skip
        return dataclasses.replace(outcome, cost_usd=outcome.cost_usd + routing.cost_usd)
    if routing.target == SEVERAL:
        reason = RefusalReason.UNSUPPORTED_TARGET
        detail = (
            f"answering this needs more than one store ({', '.join(names)}); one query cannot "
            "span stores: ask it as a compound question (ask_compound / `shuttle compound`)"
        )
    else:
        reason = RefusalReason.LOW_CONFIDENCE
        detail = (
            f"could not tell which store the question is for (p={routing.probability:.2f}); "
            f"name one of: {', '.join(names)}"
        )
    refusal = Refusal(
        asked, reason, detail, decision_ids=routing.decision_ids, cost_usd=routing.cost_usd,
        latency_s=time.perf_counter() - started,
    )  # fmt: skip
    if not record:
        return refusal
    stored = ledger.record_answer(refusal)
    return dataclasses.replace(refusal, answer_id=stored.id)
