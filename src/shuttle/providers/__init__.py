"""Model backends. The only package that imports a vendor SDK or a model HTTP client."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from shuttle.config import Settings
from shuttle.contracts import (
    DecisionQuestion,
    DecisionRecord,
    DecisionResult,
    GenerationResult,
    Prompt,
)
from shuttle.errors import ConfigError, MissingKeyError, ProviderError
from shuttle.providers.base import Provider
from shuttle.providers.embedding import LocalEmbedding, configure
from shuttle.providers.fake import FakeProvider
from shuttle.providers.replay import ReplayProvider

__all__ = [
    "FakeProvider",
    "Provider",
    "ReplayProvider",
    "RoutedProvider",
    "build_provider",
    "cache_write_premium_usd",
]


def cache_write_premium_usd(model: str, cache_creation_input_tokens: int) -> float:
    """The one-off part of a writer call's cost: what writing the prompt cache cost beyond
    reading it warm. 0.0 for a model with no price card or a call that wrote nothing."""
    if not cache_creation_input_tokens:
        return 0.0
    from shuttle.providers.anthropic_backend import cache_write_premium_usd as premium

    return premium(model.removeprefix("writer:"), cache_creation_input_tokens)


class LazyGenerate(LocalEmbedding):
    """A `generate` backend built on first use, so a run the registry answers needs no writer
    key. A missing key surfaces as a ProviderError (a refusal that names the variable)."""

    def __init__(self, name: str, model: str, build: Any):
        self.name = name
        self.model = model
        self._build = build
        self._inner: Provider | None = None

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        raise ProviderError(f"the {self.name} backend only supports generate, not decide")

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        if self._inner is None:
            try:
                self._inner = self._build()
            except MissingKeyError as exc:
                raise ProviderError(str(exc)) from None
        return self._inner.generate(prompt, schema)


class LazyDecide(LocalEmbedding):
    """A `decide` backend built on first use, so a server can start and serve its read-only
    tools without a key. A missing key surfaces as a ProviderError that names the variable."""

    def __init__(self, name: str, model: str, build: Any):
        self.name = name
        self.model = model
        self._build = build
        self._inner: Provider | None = None

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        if self._inner is None:
            try:
                self._inner = self._build()
            except MissingKeyError as exc:
                raise ProviderError(str(exc)) from None
        return self._inner.decide(state, questions)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        raise ProviderError(f"the {self.name} backend only supports decide, not generate")


class RoutedProvider(LocalEmbedding):
    """One Provider made of a `decide` backend and a `generate` backend."""

    def __init__(self, decider: Provider, generator: Provider):
        self.decider = decider
        self.generator = generator
        self.name = f"{decider.name}+{generator.name}"

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        return self.decider.decide(state, questions)

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        return self.generator.generate(prompt, schema)


def build_provider(
    settings: Settings,
    replay_records: Iterable[DecisionRecord] | None = None,
    *,
    lazy_generate: bool = False,
    lazy_decide: bool = False,
) -> RoutedProvider:
    """The provider the configuration asks for.

    Raises MissingKeyError (naming the variable) when a live backend has no key. Replay
    backends need `replay_records`, normally `Ledger.iter_decisions()`. With `lazy_generate`
    a live generate backend is built only when first called; `lazy_decide` does the same for a
    live decide backend.
    """
    configure(settings.embedder)
    shared: dict[str, Provider] = {}

    def backend(name: str, model: str) -> Provider:
        if name == "openrouter":
            from shuttle.providers.openrouter import OpenRouterDecisions

            return OpenRouterDecisions(settings.key("openrouter"), model)
        if name == "anthropic":
            from shuttle.providers.anthropic_backend import AnthropicGenerate

            return AnthropicGenerate(settings.key("anthropic"), model)
        if name == "fake":
            return shared.setdefault("fake", FakeProvider(default_first=True))
        if name == "replay":
            if replay_records is None:
                raise ConfigError("replay mode needs a ledger: set SHUTTLE_LEDGER to a .rl store")
            if "replay" not in shared:
                shared["replay"] = ReplayProvider(replay_records)
            return shared["replay"]
        raise ConfigError(f"unknown backend {name!r}")

    if lazy_decide and settings.decide_backend == "openrouter":
        decider: Provider = LazyDecide(
            "openrouter",
            settings.decide_model,
            lambda: backend("openrouter", settings.decide_model),
        )
    else:
        decider = backend(settings.decide_backend, settings.decide_model)
    if lazy_generate and settings.generate_backend == "anthropic":
        generator: Provider = LazyGenerate(
            "anthropic",
            settings.generate_model,
            lambda: backend("anthropic", settings.generate_model),
        )
    else:
        generator = backend(settings.generate_backend, settings.generate_model)
    return RoutedProvider(decider, generator)
