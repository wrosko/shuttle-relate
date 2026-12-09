"""A scripted, deterministic provider for tests. Makes no network calls and needs no key."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from shuttle.contracts import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
    DecisionType,
    GenerationResult,
    Method,
    Prompt,
)
from shuttle.errors import ProviderError
from shuttle.providers.embedding import HashEmbedding

Scripted = str | bool | float | tuple[str, float] | None
DecisionScript = Mapping[str, Scripted] | Callable[[str, DecisionQuestion], Scripted]
GenerationScript = Sequence[Mapping[str, Any] | None] | Callable[[Prompt], Mapping[str, Any] | None]


class FakeProvider(HashEmbedding):
    """Answers from a script.

    `decisions` maps a question id to a choice: an option id, `(option id, probability)`, a
    bool or probability for noul questions, or None for "declined". It may also be a function
    of `(state, question)`. An unscripted question is an error unless `default_first` is set,
    in which case the first option (or "true") is chosen.

    `generations` is a list of JSON objects served in order (None means the model produced no
    valid output), or a function of the prompt.

    Every call is appended to `decide_calls` / `generate_calls`.
    """

    name = "fake"
    model = "fake-model"

    def __init__(
        self,
        decisions: DecisionScript | None = None,
        generations: GenerationScript | None = None,
        *,
        default_first: bool = False,
    ):
        self._decisions = decisions if decisions is not None else {}
        self._generations = generations if generations is not None else []
        self._default_first = default_first
        self._generation_index = 0
        self.decide_calls: list[tuple[str, tuple[DecisionQuestion, ...]]] = []
        self.generate_calls: list[tuple[Prompt, Mapping[str, Any]]] = []

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        self.decide_calls.append((state, questions))
        answers = tuple(self._answer(state, q) for q in questions)
        return DecisionResult(answers=answers, model=self.model, backend=self.name)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        self.generate_calls.append((prompt, schema))
        if callable(self._generations):
            data = self._generations(prompt)
        elif self._generation_index < len(self._generations):
            data = self._generations[self._generation_index]
            self._generation_index += 1
        else:
            raise ProviderError("FakeProvider has no scripted generation left")
        return GenerationResult(
            data=data,
            text=json.dumps(data, sort_keys=True) if data is not None else "",
            model=self.model,
            backend=self.name,
            stop_reason="end_turn" if data is not None else "refusal",
            method=Method.FAKE,
        )

    def _answer(self, state: str, question: DecisionQuestion) -> DecisionAnswer:
        if callable(self._decisions):
            scripted = self._decisions(state, question)
        elif question.id in self._decisions:
            scripted = self._decisions[question.id]
        elif self._default_first:
            scripted = question.options[0].id if question.options else True
        else:
            raise ProviderError(f"FakeProvider has no scripted decision for {question.id!r}")

        if scripted is None:
            return DecisionAnswer(question.id, question.type, None, method=Method.FAKE)
        if question.type is DecisionType.NOUL:
            if isinstance(scripted, str | tuple):
                raise ProviderError(f"noul question {question.id!r} needs a bool or probability")
            p = float(scripted)
            return DecisionAnswer(
                question.id,
                question.type,
                "true" if p >= 0.5 else "false",
                max(p, 1.0 - p),
                (("true", p), ("false", 1.0 - p)),
                value=p,
                method=Method.FAKE,
            )
        choice, probability = scripted if isinstance(scripted, tuple) else (str(scripted), 1.0)
        if question.options and choice not in question.option_ids:
            raise ProviderError(
                f"scripted choice {choice!r} is not an option of question {question.id!r}"
            )
        return DecisionAnswer(
            question.id,
            question.type,
            choice,
            probability,
            ((choice, probability),),
            method=Method.FAKE,
        )
