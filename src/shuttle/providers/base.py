"""The one interface for every model call.

`decide` asks typed questions and gets options with probabilities. `generate` gets structured
JSON back for a prompt. Backends live only in this package; no vendor SDK or model HTTP client
is imported anywhere else. Cost and latency come back with every result.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from shuttle.contracts import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionType,
    GenerationResult,
    Method,
    Prompt,
)
from shuttle.contracts import DecisionResult as DecisionResult
from shuttle.errors import ProviderError


@runtime_checkable
class Provider(Protocol):
    name: str
    embedding_model: str

    def embed(self, texts: Sequence[str]) -> tuple[tuple[float, ...], ...]: ...

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult: ...

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult: ...


def check_questions(questions: tuple[DecisionQuestion, ...]) -> None:
    """Reject malformed requests before any backend sees them."""
    seen: set[str] = set()
    for q in questions:
        if q.id in seen:
            raise ProviderError(f"duplicate decision question id {q.id!r}")
        seen.add(q.id)
        if q.type is DecisionType.CHOICE:
            if not q.options:
                raise ProviderError(f"choice question {q.id!r} has no options")
            if len(set(q.option_ids)) != len(q.options):
                raise ProviderError(f"choice question {q.id!r} has duplicate option ids")


def local_answer(question: DecisionQuestion) -> DecisionAnswer | None:
    """A choice with a single option needs no model."""
    if question.type is DecisionType.CHOICE and len(question.options) == 1:
        only = question.options[0].id
        return DecisionAnswer(
            question.id, question.type, only, 1.0, ((only, 1.0),), method=Method.LOCAL
        )
    return None
