"""Providers that wrap another provider: recorded-first lookup and an on-disk decision cache."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from shuttle.contracts import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    DecisionType,
    GenerationResult,
    Method,
    Prompt,
    Usage,
)
from shuttle.errors import ProviderError, QuotaError, ReplayMissError
from shuttle.providers.base import Provider
from shuttle.providers.embedding import LocalEmbedding
from shuttle.providers.replay import ReplayProvider


class RecordedFirstProvider(LocalEmbedding):
    """Serves each judgment from recorded decisions when one exists, else asks `live`.

    Used to recompile after a correction: unchanged decisions (and the human correction, which
    shares the corrected decision's replay key) come from the ledger; only decisions whose
    state changed reach the model. Answers served from the record have method "replay".
    """

    def __init__(self, records: Iterable[DecisionRecord], live: Provider):
        self._replay = ReplayProvider(records)
        self._live = live
        self.name = f"recorded+{live.name}"

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        recorded: dict[str, DecisionAnswer] = {}
        missing = []
        for question in questions:
            try:
                recorded[question.id] = self._replay.decide(state, (question,)).answers[0]
            except ReplayMissError:
                missing.append(question)
        if not missing:
            answers = tuple(recorded[q.id] for q in questions)
            return DecisionResult(answers, self._replay.model, self._replay.name)
        live = self._live.decide(state, tuple(missing))
        answers = tuple(recorded.get(q.id) or live.answer(q.id) for q in questions)
        if any(a is None for a in answers):
            raise ProviderError("the live backend did not answer every question")
        return DecisionResult(
            answers, live.model, live.backend, live.cost_usd, live.latency_s, live.usage
        )

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        try:
            return self._replay.generate(prompt, schema)
        except ReplayMissError:
            return self._live.generate(prompt, schema)


class CachedDecisions(LocalEmbedding):
    """An on-disk cache in front of a `decide` backend, with a hard spend cap.

    One JSON line per call, keyed by model + state + questions, so a rerun of an evaluation
    costs nothing. A cached result reports the cost and latency of the original call (what the
    question costs live); `fresh_cost_usd` counts only what this process actually spent. The
    cap covers everything ever written to the cache file: once the recorded spend reaches
    `max_spend_usd`, a call that is not cached raises ProviderError before any request.
    Keep the file outside the repository or in a git-ignored folder.
    """

    def __init__(
        self,
        inner: Provider,
        path: str | Path,
        *,
        max_spend_usd: float,
        stop_at_cap: bool = False,
    ):
        # at the cap: a ProviderError (the question is refused), or with `stop_at_cap` a
        # QuotaError (the caller stops), which is what a long measurement run wants
        self._capped = (
            (lambda text: QuotaError("the decision cache", text)) if stop_at_cap else ProviderError
        )
        self._inner = inner
        self._path = Path(path)
        self._max = max_spend_usd
        self.name = inner.name
        self.model = getattr(inner, "model", "")
        self.spent_usd = 0.0  # all calls recorded in the cache file
        self.fresh_cost_usd = 0.0
        self.hits = 0
        self.misses = 0
        self._entries: dict[str, dict[str, Any]] = {}
        if self._path.exists():
            for line in self._path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    entry = json.loads(line)
                    self._entries[entry["key"]] = entry
                    self.spent_usd += entry["cost_usd"]

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        text = json.dumps([self.model, [q.key(state) for q in questions]])
        key = hashlib.sha256(text.encode()).hexdigest()
        entry = self._entries.get(key)
        if entry is not None:
            self.hits += 1
            return _result(entry)
        if self.spent_usd >= self._max:
            raise self._capped(
                f"spend cap reached: ${self.spent_usd:.4f} of ${self._max:.2f} recorded in "
                f"{self._path.name}; no further model calls"
            )
        result = self._inner.decide(state, questions)
        self.misses += 1
        self.spent_usd += result.cost_usd
        self.fresh_cost_usd += result.cost_usd
        entry = {
            "key": key,
            "model": result.model,
            "backend": result.backend,
            "cost_usd": result.cost_usd,
            "latency_s": result.latency_s,
            "usage": [result.usage.input_tokens, result.usage.output_tokens],
            "answers": [
                [
                    a.question_id,
                    str(a.type),
                    a.choice,
                    a.probability,
                    [list(p) for p in a.probabilities],
                    a.value,
                    str(a.method),
                ]
                for a in result.answers
            ],
        }
        self._entries[key] = entry
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return result

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        return self._inner.generate(prompt, schema)


class CachedGenerations(LocalEmbedding):
    """An on-disk cache in front of a `generate` backend, with a hard spend cap.

    The counterpart of `CachedDecisions`: one JSON line per call, keyed by model + prompt +
    output schema. A cached result reports the original call's cost, latency and token usage;
    `fresh_cost_usd` counts what this process spent. Once the spend recorded in the file
    reaches `max_spend_usd`, an uncached call raises ProviderError before any request. Keep
    the file outside the repository.
    """

    def __init__(
        self,
        inner: Provider,
        path: str | Path,
        *,
        max_spend_usd: float,
        stop_at_cap: bool = False,
    ):
        # at the cap: a ProviderError (the question is refused), or with `stop_at_cap` a
        # QuotaError (the caller stops), which is what a long measurement run wants
        self._capped = (
            (lambda text: QuotaError("the generation cache", text))
            if stop_at_cap
            else ProviderError
        )
        self._inner = inner
        self._path = Path(path)
        self._max = max_spend_usd
        self.name = inner.name
        self.model = getattr(inner, "model", "")
        self.spent_usd = 0.0
        self.fresh_cost_usd = 0.0
        self.hits = 0
        self.misses = 0
        self.usage: dict[str, list[int]] = {}  # model -> summed [in, out, cache read, cache write]
        self._entries: dict[str, dict[str, Any]] = {}
        if self._path.exists():
            for line in self._path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    entry = json.loads(line)
                    self._entries[entry["key"]] = entry
                    self.spent_usd += entry["cost_usd"]

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        return self._inner.decide(state, questions)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        model = prompt.model or self.model
        key = hashlib.sha256(json.dumps([model, prompt.key(schema)]).encode()).hexdigest()
        entry = self._entries.get(key)
        if entry is None:
            if self.spent_usd >= self._max:
                raise self._capped(
                    f"spend cap reached: ${self.spent_usd:.4f} of ${self._max:.2f} recorded in "
                    f"{self._path.name}; no further model calls"
                )
            result = self._inner.generate(prompt, schema)
            self.misses += 1
            self.spent_usd += result.cost_usd
            self.fresh_cost_usd += result.cost_usd
            usage = result.usage
            entry = {
                "key": key,
                "model": result.model,
                "backend": result.backend,
                "data": result.data,
                "text": result.text,
                "stop_reason": result.stop_reason,
                "cost_usd": result.cost_usd,
                "latency_s": result.latency_s,
                "usage": [
                    usage.input_tokens,
                    usage.output_tokens,
                    usage.cache_read_input_tokens,
                    usage.cache_creation_input_tokens,
                ],
                "method": str(result.method),
            }
            self._entries[key] = entry
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        else:
            self.hits += 1
        totals = self.usage.setdefault(entry["model"], [0, 0, 0, 0])
        for index, tokens in enumerate(entry["usage"]):
            totals[index] += tokens
        tokens_in, tokens_out, cache_read, cache_write = entry["usage"]
        return GenerationResult(
            data=entry["data"],
            text=entry["text"],
            model=entry["model"],
            backend=entry["backend"],
            stop_reason=entry["stop_reason"],
            cost_usd=entry["cost_usd"],
            latency_s=entry["latency_s"],
            usage=Usage(tokens_in, tokens_out, cache_read, cache_write),
            method=Method(entry["method"]),
        )


class Metered(LocalEmbedding):
    """Counts what passes through: calls by verb, their cost and the time the models took
    (as each result reports it, so a recorded call counts its original latency). `take()`
    returns the totals since the last `take()`."""

    def __init__(self, inner: Provider):
        self._inner = inner
        self.name = inner.name
        self._totals = {"decide": 0, "generate": 0, "cost_usd": 0.0, "model_s": 0.0}

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        result = self._inner.decide(state, questions)
        if any(a.method not in (Method.REPLAY, Method.LOCAL) for a in result.answers):
            self._totals["decide"] += 1
        self._totals["cost_usd"] += result.cost_usd
        self._totals["model_s"] += result.latency_s
        return result

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        result = self._inner.generate(prompt, schema)
        if result.method is not Method.REPLAY:
            self._totals["generate"] += 1
        self._totals["cost_usd"] += result.cost_usd
        self._totals["model_s"] += result.latency_s
        return result

    def take(self) -> dict[str, Any]:
        totals = self._totals
        self._totals = {"decide": 0, "generate": 0, "cost_usd": 0.0, "model_s": 0.0}
        return totals


def _result(entry: Mapping[str, Any]) -> DecisionResult:
    answers = tuple(
        DecisionAnswer(
            question_id,
            DecisionType(kind),
            choice,
            probability,
            tuple((k, float(p)) for k, p in probabilities),
            value=value,
            method=Method(method),
        )
        for question_id, kind, choice, probability, probabilities, value, method in entry["answers"]
    )
    return DecisionResult(
        answers,
        entry["model"],
        entry["backend"],
        entry["cost_usd"],
        entry["latency_s"],
        Usage(*entry["usage"]),
    )
