"""The agent of `shuttle try`: one tool-use turn of a chat model, through the Anthropic SDK.

This is the fourth verb beside `decide`, `generate` and `embed`, and it is only used by the
live session (`shuttle.session`): the session plays the part an MCP client's own model plays,
so a person can use shuttle without wiring one up. shuttle's own judgments never go through
it.

Request layout for prompt caching: the system prompt and the tool list are stable and carry
the cache marker; a system part that changes (today's date) comes after the marker, then the
conversation. No sampling parameters, no prefill, `tool_choice`
left at auto. Errors become one-line `ProviderError`s that say what to do.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import anthropic

from shuttle.contracts import Usage
from shuttle.errors import ProviderError, QuotaError
from shuttle.providers.anthropic_backend import _is_quota, _one_line, cost_usd

AGENT_MODELS = ("claude-haiku-5-5", "claude-sonnet-5-5")
DEFAULT_AGENT_MODEL = AGENT_MODELS[0]


@dataclass(frozen=True)
class AgentReply:
    """One turn of the agent: its content blocks as plain dicts (text, tool_use, thinking),
    why it stopped, and what the turn cost."""

    content: tuple[Mapping[str, Any], ...]
    stop_reason: str
    usage: Usage = Usage()
    cost_usd: float = 0.0
    latency_s: float = 0.0
    model: str = ""


# The system prompt: one text, or parts of which only the first is stable (cached).
System = str | Sequence[str]


class AgentClient(Protocol):
    model: str

    def reply(
        self,
        system: System,
        tools: Sequence[Mapping[str, Any]],
        messages: Sequence[Mapping[str, Any]],
    ) -> AgentReply: ...


def system_blocks(system: System) -> list[dict[str, Any]]:
    """The system parts as request blocks: the cache marker on the first, the rest after it."""
    parts = [system] if isinstance(system, str) else list(system)
    return [
        {"type": "text", "text": text}
        | ({"cache_control": {"type": "ephemeral"}} if i == 0 else {})
        for i, text in enumerate(parts)
    ]


class AnthropicAgent:
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_AGENT_MODEL,
        *,
        effort: str = "low",
        max_tokens: int = 8000,
        client: anthropic.Anthropic | None = None,
    ):
        self.model = model
        self._effort = effort
        self._max_tokens = max_tokens
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=3)

    def check(self) -> None:
        """Ask Anthropic whether it accepts the key and knows the model: one free request, no
        tokens. A key with no credit still passes this; that shows on the first turn."""
        self._guarded(lambda: self._client.models.retrieve(self.model))

    def reply(
        self,
        system: System,
        tools: Sequence[Mapping[str, Any]],
        messages: Sequence[Mapping[str, Any]],
    ) -> AgentReply:
        started = time.perf_counter()
        response = self._guarded(
            lambda: self._client.messages.create(
                model=self.model,
                max_tokens=self._max_tokens,
                system=system_blocks(system),
                tools=[dict(tool) for tool in tools],
                messages=[dict(message) for message in messages],
                output_config={"effort": self._effort},
                cache_control={"type": "ephemeral"},
            )
        )
        latency = time.perf_counter() - started
        usage = Usage(
            input_tokens=response.usage.input_tokens or 0,
            output_tokens=response.usage.output_tokens or 0,
            cache_read_input_tokens=response.usage.cache_read_input_tokens or 0,
            cache_creation_input_tokens=response.usage.cache_creation_input_tokens or 0,
        )
        data = response.to_dict(mode="json")
        return AgentReply(
            content=tuple(data.get("content") or ()),
            stop_reason=response.stop_reason or "",
            usage=usage,
            cost_usd=cost_usd(self.model, usage),
            latency_s=latency,
            model=response.model or self.model,
        )

    def _guarded(self, call: Any) -> Any:
        try:
            return call()
        except anthropic.AuthenticationError:
            raise ProviderError(
                "Anthropic rejected the key in ANTHROPIC_API_KEY: check the value in .env"
            ) from None
        except anthropic.PermissionDeniedError as exc:
            if _is_quota(exc.status_code, str(exc.message)):
                raise QuotaError("Anthropic", _one_line(str(exc.message))) from None
            raise ProviderError(
                f"the key in ANTHROPIC_API_KEY may not use {self.model} (HTTP 403): "
                f"{_one_line(str(exc.message))}"
            ) from None
        except anthropic.NotFoundError:
            raise ProviderError(
                f"Anthropic does not know the model {self.model!r} for this key"
            ) from None
        except anthropic.RateLimitError:
            raise ProviderError(
                "Anthropic rate limit reached after retries: wait a minute and ask again"
            ) from None
        except anthropic.APIStatusError as exc:
            if _is_quota(exc.status_code, str(exc.message)):
                raise QuotaError("Anthropic", _one_line(str(exc.message))) from None
            raise ProviderError(
                f"Anthropic call failed (HTTP {exc.status_code}): {_one_line(str(exc.message))}"
            ) from None
        except anthropic.APIConnectionError:
            raise ProviderError("could not reach the Anthropic API: check the network") from None
