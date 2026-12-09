"""Anthropic backend (`generate` only), through the official SDK.

Request layout for prompt caching: the system block is the stable instructions + graph schema
and carries the cache marker; the per-question content is the user turn after it. Structured
output via `output_config.format`, effort low, no temperature, no assistant prefill.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any

import anthropic

from shuttle.contracts import DecisionQuestion, DecisionResult, GenerationResult, Prompt, Usage
from shuttle.errors import ProviderError, QuotaError
from shuttle.providers.embedding import LocalEmbedding

# USD per token: (input, output, cache read). Cache writes (5 min) cost 1.25x input.
# claude-haiku-5-5 has a second rate card for prompts over 100K tokens.
PRICES = {
    "claude-haiku-5-5": ((0.10e-6, 0.50e-6, 0.01e-6), (0.50e-6, 2.50e-6, 0.05e-6)),
    "claude-sonnet-5-5": ((2.0e-6, 10.0e-6, 0.10e-6),),
    "claude-opus-5-5": ((4.0e-6, 20.0e-6, 0.20e-6),),
}
LONG_PROMPT_TOKENS = 100_000


def cost_usd(model: str, usage: Usage) -> float:
    cards = PRICES.get(model)
    if cards is None:
        return 0.0
    prompt_tokens = (
        usage.input_tokens + usage.cache_read_input_tokens + usage.cache_creation_input_tokens
    )
    long_prompt = prompt_tokens > LONG_PROMPT_TOKENS and len(cards) > 1
    price_in, price_out, price_read = cards[1] if long_prompt else cards[0]
    return (
        usage.input_tokens * price_in
        + usage.cache_creation_input_tokens * price_in * 1.25
        + usage.cache_read_input_tokens * price_read
        + usage.output_tokens * price_out
    )


def cache_write_premium_usd(model: str, cache_creation_input_tokens: int) -> float:
    """What a call paid for writing `cache_creation_input_tokens` to the prompt cache beyond
    what reading them from a warm cache would have cost: the one-off part of a cold call."""
    cards = PRICES.get(model)
    if cards is None or cache_creation_input_tokens <= 0:
        return 0.0
    price_in, _, price_read = cards[0]
    return cache_creation_input_tokens * (price_in * 1.25 - price_read)


class AnthropicGenerate(LocalEmbedding):
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = "claude-haiku-5-5",
        *,
        effort: str = "low",
        max_tokens: int = 16000,
        client: anthropic.Anthropic | None = None,
    ):
        self.model = model
        self._effort = effort
        self._max_tokens = max_tokens
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=4)
        self.rate_limited = 0  # HTTP 429 responses that outlasted the SDK's retries

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        raise ProviderError("the anthropic backend only supports generate, not decide")

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        model = prompt.model or self.model  # a prompt may name its writer
        started = time.perf_counter()
        try:
            response = self._client.messages.create(
                model=model,
                max_tokens=self._max_tokens,
                system=[
                    {
                        "type": "text",
                        "text": prompt.stable,
                        "cache_control": {"type": "ephemeral"},
                    }
                ],
                messages=[{"role": "user", "content": prompt.content}],
                output_config={
                    "effort": self._effort,
                    "format": {"type": "json_schema", "schema": dict(schema)},
                },
            )
        except anthropic.AuthenticationError:
            raise ProviderError("Anthropic rejected the key in ANTHROPIC_API_KEY") from None
        except anthropic.RateLimitError:
            self.rate_limited += 1
            raise ProviderError("Anthropic rate limit reached after retries") from None
        except anthropic.APIStatusError as exc:
            if _is_quota(exc.status_code, str(exc.message)):
                raise QuotaError("Anthropic", _one_line(str(exc.message))) from None
            raise ProviderError(
                f"Anthropic call failed (HTTP {exc.status_code}): {exc.message}"
            ) from None
        except anthropic.APIConnectionError:
            raise ProviderError("could not reach the Anthropic API") from None
        latency = time.perf_counter() - started

        usage = Usage(
            input_tokens=response.usage.input_tokens or 0,
            output_tokens=response.usage.output_tokens or 0,
            cache_read_input_tokens=response.usage.cache_read_input_tokens or 0,
            cache_creation_input_tokens=response.usage.cache_creation_input_tokens or 0,
        )
        text = next((block.text for block in response.content if block.type == "text"), "")
        data: Mapping[str, Any] | None = None
        stop_reason = response.stop_reason or ""
        if stop_reason not in ("refusal", "max_tokens"):
            try:
                parsed = json.loads(text)
            except ValueError:
                stop_reason = "invalid_json"
            else:
                if isinstance(parsed, dict):
                    data = parsed
                else:
                    stop_reason = "invalid_json"
        return GenerationResult(
            data=data,
            text=text,
            model=response.model or model,
            backend=self.name,
            stop_reason=stop_reason,
            cost_usd=cost_usd(model, usage),
            latency_s=latency,
            usage=usage,
        )


QUOTA_PHRASES = ("usage limit", "credit balance", "billing", "quota")


def _is_quota(status: int, message: str) -> bool:
    """The account is out of budget (not a bad request, not a rate limit)."""
    text = message.lower()
    return status == 402 or (status in (400, 403) and any(p in text for p in QUOTA_PHRASES))


def _one_line(message: str, limit: int = 160) -> str:
    return " ".join(message.split())[:limit]
