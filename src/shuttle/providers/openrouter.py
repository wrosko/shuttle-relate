"""OpenRouter Decisions API backend (`decide` only).

`POST https://openrouter.ai/api/alpha/decisions` with
`{model, state, questions: {id: {type, instructions, criteria}}}`. The response carries
per-option probabilities and `usage.cost`.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import httpx

from shuttle.contracts import (
    DecisionAnswer,
    DecisionQuestion,
    DecisionResult,
    GenerationResult,
    Prompt,
    Usage,
)
from shuttle.errors import ProviderError, QuotaError
from shuttle.providers.base import check_questions, local_answer
from shuttle.providers.embedding import LocalEmbedding

URL = "https://openrouter.ai/api/alpha/decisions"
MAX_OPTION_ID = 128  # longer ids are rejected upstream for some models
RETRY_STATUS = {408, 429, 500, 502, 503, 504}


class OpenRouterDecisions(LocalEmbedding):
    name = "openrouter"

    def __init__(
        self,
        api_key: str,
        model: str = "google/gemini-decision-1",
        *,
        timeout_s: float = 60.0,
        max_retries: int = 4,
        client: httpx.Client | None = None,
    ):
        self.model = model
        self._key = api_key
        self._max_retries = max_retries
        self._client = client or httpx.Client(timeout=timeout_s)
        self.rate_limited = 0  # HTTP 429 responses seen (each is retried with backoff)

    def decide(self, state: str, questions: tuple[DecisionQuestion, ...]) -> DecisionResult:
        check_questions(questions)
        answers: dict[str, DecisionAnswer] = {}
        body_questions: dict[str, dict[str, Any]] = {}
        aliases: dict[str, dict[str, str]] = {}  # question id -> {alias: real option id}
        for q in questions:
            local = local_answer(q)
            if local is not None:
                answers[q.id] = local
                continue
            entry: dict[str, Any] = {"type": str(q.type), "instructions": q.instructions}
            if q.options:
                criteria, aliases[q.id] = _criteria(q)
                entry["criteria"] = criteria
            body_questions[q.id] = entry

        cost, latency, usage, model = 0.0, 0.0, Usage(), self.model
        if body_questions:
            payload, latency = self._post(
                {"model": self.model, "state": state, "questions": body_questions}
            )
            raw_usage = payload.get("usage") or {}
            cost = float(raw_usage.get("cost") or 0.0)
            usage = Usage(
                input_tokens=int(raw_usage.get("input_tokens") or 0),
                output_tokens=int(raw_usage.get("output_tokens") or 0),
            )
            model = payload.get("model") or self.model
            raw_answers = payload.get("answers") or {}
            for q in questions:
                if q.id in body_questions:
                    answers[q.id] = _parse_answer(q, raw_answers.get(q.id), aliases.get(q.id, {}))
        return DecisionResult(
            answers=tuple(answers[q.id] for q in questions),
            model=model,
            backend=self.name,
            cost_usd=cost,
            latency_s=latency,
            usage=usage,
        )

    def generate(self, prompt: Prompt, schema: Mapping[str, Any]) -> GenerationResult:
        raise ProviderError("the openrouter backend only supports decide, not generate")

    def _post(self, body: dict[str, Any]) -> tuple[dict[str, Any], float]:
        error = "no attempt made"
        wait = 0.0
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(wait or min(1.5 * 2 ** (attempt - 1), 20.0))
                wait = 0.0
            started = time.perf_counter()
            try:
                response = self._client.post(
                    URL, json=body, headers={"Authorization": f"Bearer {self._key}"}
                )
            except httpx.HTTPError as exc:
                error = f"network error ({type(exc).__name__})"
                continue
            latency = time.perf_counter() - started
            if response.status_code == 200:
                return response.json(), latency
            error = f"HTTP {response.status_code}: {response.text[:300]}"
            if response.status_code in (401, 403):
                raise ProviderError(
                    "OpenRouter rejected the key in OPENROUTER_API_KEY "
                    f"(HTTP {response.status_code})"
                    + (
                        ": the key is not accepted, or it has reached its own spending limit "
                        "(`shuttle doctor --live` says which)"
                        if response.status_code == 403
                        else ""
                    )
                )
            if response.status_code == 402:
                raise QuotaError("OpenRouter", "HTTP 402: the account has no credit left")
            if response.status_code == 429:
                self.rate_limited += 1
                retry_after = response.headers.get("retry-after", "")
                wait = min(float(retry_after), 30.0) if retry_after.isdigit() else 0.0
            if response.status_code not in RETRY_STATUS:
                break
        raise ProviderError(f"OpenRouter decision call failed: {error}")


KEY_URL = "https://openrouter.ai/api/v1/key"


def key_status(api_key: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """Whether OpenRouter accepts this key and what it may still spend: one GET that costs
    nothing. Returns `ok`, a one-line `detail` and, when the key has a limit of its own,
    `limit_remaining` in USD. The key is never part of the result."""
    own = client is None
    client = client or httpx.Client(timeout=10.0)
    try:
        response = client.get(KEY_URL, headers={"Authorization": f"Bearer {api_key}"})
    except httpx.HTTPError as exc:
        return {"ok": False, "detail": f"could not reach OpenRouter ({type(exc).__name__})"}
    finally:
        if own:
            client.close()
    if response.status_code != 200:
        return {"ok": False, "detail": f"OpenRouter rejected the key (HTTP {response.status_code})"}
    try:
        data = response.json().get("data") or {}
    except ValueError:
        data = {}
    remaining = data.get("limit_remaining")
    if isinstance(remaining, (int, float)) and remaining <= 0:
        return {
            "ok": False,
            "limit_remaining": float(remaining),
            "detail": "the key has reached its own spending limit: decision calls will be "
            "refused (HTTP 403) until the limit is raised",
        }
    out: dict[str, Any] = {"ok": True, "detail": "accepted"}
    if isinstance(remaining, (int, float)):
        out["limit_remaining"] = float(remaining)
        out["detail"] = f"accepted; ${remaining:.2f} left under the key's own limit"
    return out


def _criteria(question: DecisionQuestion) -> tuple[dict[str, str], dict[str, str]]:
    """Request criteria plus an alias map for option ids too long to send as they are."""
    criteria: dict[str, str] = {}
    alias_to_id: dict[str, str] = {}
    for index, option in enumerate(question.options):
        if len(option.id) > MAX_OPTION_ID:
            alias = f"option_{index}"
            while alias in question.option_ids or alias in alias_to_id:
                alias += "_"
            alias_to_id[alias] = option.id
            criteria[alias] = (
                f"{option.id}: {option.description}" if option.description else option.id
            )
        else:
            criteria[option.id] = option.description
    return criteria, alias_to_id


def _parse_answer(
    question: DecisionQuestion, raw: Mapping[str, Any] | None, aliases: Mapping[str, str]
) -> DecisionAnswer:
    declined = DecisionAnswer(question.id, question.type, None)
    if not raw:
        return declined
    kind = raw.get("type")
    if kind == "noul" and raw.get("noul") is not None:
        p = float(raw["noul"])
        return DecisionAnswer(
            question.id,
            question.type,
            "true" if p >= 0.5 else "false",
            max(p, 1.0 - p),
            (("true", p), ("false", 1.0 - p)),
            value=p,
        )
    if kind == "choice" and raw.get("choice") is not None:
        choice = aliases.get(raw["choice"], raw["choice"])
        if choice not in question.option_ids:
            return declined  # the model answered outside the menu: treat as no answer
        probabilities = tuple(
            (aliases.get(k, k), float(v)) for k, v in (raw.get("probabilities") or {}).items()
        )
        probability = dict(probabilities).get(choice, float(raw.get("confidence") or 0.0))
        return DecisionAnswer(question.id, question.type, choice, probability, probabilities)
    if kind in ("score", "box") and raw.get(kind) is not None:
        return DecisionAnswer(
            question.id,
            question.type,
            str(raw[kind]),
            float(raw.get("confidence") or 0.0),
            value=raw[kind],
        )
    return declined
