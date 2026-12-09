"""Replay provider: serves judgments recorded in a ledger. No model calls, no key."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from shuttle.contracts import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    GenerationResult,
    Method,
    Prompt,
)
from shuttle.errors import NotRecordedError, ReplayMissError
from shuttle.providers.base import check_questions
from shuttle.providers.embedding import LocalEmbedding

GENERATE_KIND = "generate"


class ReplayProvider(LocalEmbedding):
    """Looks each request up by its replay key (state + question, or prompt + schema).

    Build it from `Ledger.iter_decisions()`. Superseded records are skipped, so a human
    correction is what gets replayed; among effective records for one key the latest wins.
    A request with no record raises ReplayMissError.
    """

    name = "replay"
    model = "replay"

    def __init__(self, records: Iterable[DecisionRecord]):
        self._by_key: dict[str, DecisionRecord] = {}
        for record in sorted(records, key=lambda r: r.seq):
            if record.effective:
                self._by_key[record.key] = record

    def __len__(self) -> int:
        return len(self._by_key)

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        check_questions(questions)
        answers = []
        for q in questions:
            record = self._by_key.get(q.key(state))
            if record is None or record.kind == GENERATE_KIND:
                raise ReplayMissError(f"decision for {q.id!r}", q.key(state))
            answers.append(
                DecisionAnswer(
                    q.id,
                    q.type,
                    record.choice,
                    record.probability,
                    record.probabilities,
                    value=record.value,
                    method=Method.REPLAY,
                )
            )
        return DecisionResult(answers=tuple(answers), model=self.model, backend=self.name)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        key = prompt.key(schema)
        record = self._by_key.get(key)
        if record is None or record.kind != GENERATE_KIND:
            raise ReplayMissError("generation", key)
        data = json.loads(record.choice) if record.choice else None
        return GenerationResult(
            data=data,
            text=record.choice or "",
            model=self.model,
            backend=self.name,
            stop_reason="end_turn" if data is not None else "refusal",
            method=Method.REPLAY,
        )


class RecordedOnly(LocalEmbedding):
    """The backend behind a recorded run: it has no model, so every request that reaches it
    is one the recording does not hold. Put it under `CachedDecisions` / `CachedGenerations`
    opened on the recording's files; they serve each recorded call with its original cost,
    latency and method, and anything else lands here and raises NotRecordedError. `model`
    must be the model the recording was made with (it is part of the cache key)."""

    name = "recording"

    def __init__(self, model: str):
        self.model = model
        self.misses: list[str] = []

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        what = "decision for " + ", ".join(q.id for q in questions)
        self.misses.append(what)
        raise NotRecordedError(what)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        what = f"generation by {prompt.model or self.model}"
        self.misses.append(what)
        raise NotRecordedError(what)
