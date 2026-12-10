import json

import httpx
import pytest

from shuttle.config import load_settings
from shuttle.contracts import (
    DecisionQuestion,
    DecisionType,
    Method,
    Option,
    Prompt,
    Question,
    Usage,
)
from shuttle.errors import ConfigError, MissingKeyError, ProviderError, ReplayMissError
from shuttle.providers import FakeProvider, Provider, ReplayProvider, RoutedProvider, build_provider
from shuttle.providers.anthropic_backend import AnthropicGenerate, cost_usd
from shuttle.providers.openrouter import URL, OpenRouterDecisions

START = DecisionQuestion(
    "start", DecisionType.CHOICE, "Which label?", (Option("Person", "people"), Option("Movie"))
)
IN_SCOPE = DecisionQuestion("in_scope", DecisionType.NOUL, "Can the schema answer this?")
ONLY = DecisionQuestion("only", DecisionType.CHOICE, "One way", (Option("STOP"),))
OUT_SCHEMA = {"type": "object", "properties": {"cypher": {"type": "string"}}}

# ----------------------------------------------------------------------------- fake


def test_fake_provider_is_scripted_and_deterministic():
    fake = FakeProvider({"start": ("Movie", 0.8), "in_scope": 0.9})
    first = fake.decide("state", (START, IN_SCOPE))
    assert first == fake.decide("state", (START, IN_SCOPE))
    assert isinstance(fake, Provider)
    start, scope = first.answers
    assert (start.choice, start.probability, start.method) == ("Movie", 0.8, Method.FAKE)
    assert (scope.choice, scope.value) == ("true", 0.9)
    assert scope.probability == pytest.approx(0.9)
    assert (first.cost_usd, first.backend, len(fake.decide_calls)) == (0.0, "fake", 2)
    assert first.answer("start") is start and first.answer("nope") is None


def test_fake_provider_noul_false_and_declined():
    result = FakeProvider({"in_scope": False, "start": None}).decide("s", (IN_SCOPE, START))
    assert (result.answers[0].choice, result.answers[0].probability) == ("false", 1.0)
    assert result.answers[1].declined


def test_fake_provider_rejects_unscripted_and_invalid_choices():
    with pytest.raises(ProviderError, match="no scripted decision for 'start'"):
        FakeProvider().decide("s", (START,))
    with pytest.raises(ProviderError, match="not an option"):
        FakeProvider({"start": "Robot"}).decide("s", (START,))
    assert FakeProvider(default_first=True).decide("s", (START,)).answers[0].choice == "Person"


def test_fake_provider_callable_script_sees_state_and_question():
    fake = FakeProvider(lambda state, q: q.options[-1].id if "last" in state else q.options[0].id)
    assert fake.decide("pick last", (START,)).answers[0].choice == "Movie"
    assert fake.decide("pick", (START,)).answers[0].choice == "Person"


def test_fake_provider_generations_in_order_then_error():
    fake = FakeProvider(generations=[{"cypher": "RETURN 1"}, None])
    prompt = Prompt("stable", "q")
    first = fake.generate(prompt, OUT_SCHEMA)
    assert first.data == {"cypher": "RETURN 1"} and json.loads(first.text) == first.data
    second = fake.generate(prompt, OUT_SCHEMA)
    assert second.data is None and second.stop_reason == "refusal"
    with pytest.raises(ProviderError, match="no scripted generation"):
        fake.generate(prompt, OUT_SCHEMA)
    assert fake.generate_calls == [(prompt, OUT_SCHEMA)] * 3


# ----------------------------------------------------------------------------- openrouter


def _openrouter(handler, **kwargs):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenRouterDecisions("test-key", client=client, max_retries=1, **kwargs)


def test_openrouter_request_shape_and_parsing(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "google/gemini-decision-1",
                "answers": {
                    "start": {
                        "type": "choice",
                        "choice": "Movie",
                        "probabilities": {"Movie": 0.7, "Person": 0.3},
                    },
                    "in_scope": {"type": "noul", "noul": 0.2},
                },
                "usage": {"cost": 0.0004, "input_tokens": 120, "output_tokens": 3},
            },
        )

    result = _openrouter(handler).decide("the state", (START, IN_SCOPE, ONLY))
    assert seen["url"] == URL and seen["auth"] == "Bearer test-key"
    assert seen["body"] == {
        "model": "google/gemini-decision-1",
        "state": "the state",
        "questions": {
            "start": {
                "type": "choice",
                "instructions": "Which label?",
                "criteria": {"Person": "people", "Movie": ""},
            },
            "in_scope": {"type": "noul", "instructions": "Can the schema answer this?"},
        },
    }
    start, scope, only = result.answers
    assert (start.choice, start.probability) == ("Movie", 0.7)
    assert dict(start.probabilities) == {"Movie": 0.7, "Person": 0.3}
    assert (scope.choice, scope.value) == ("false", 0.2)
    assert scope.probability == pytest.approx(0.8)
    assert (only.choice, only.probability, only.method) == ("STOP", 1.0, Method.LOCAL)
    assert result.cost_usd == pytest.approx(0.0004)
    assert result.usage == Usage(input_tokens=120, output_tokens=3)
    assert result.latency_s >= 0 and result.backend == "openrouter"


def test_openrouter_single_option_questions_make_no_call():
    def handler(request):
        raise AssertionError("no request expected")

    result = _openrouter(handler).decide("s", (ONLY,))
    assert result.answers[0].choice == "STOP" and result.cost_usd == 0.0


def test_openrouter_aliases_option_ids_over_128_chars():
    long_id = "is: " + "x" * 200
    question = DecisionQuestion(
        "value", DecisionType.CHOICE, "Which value?", (Option(long_id, "stored"), Option("NONE"))
    )

    def handler(request):
        criteria = json.loads(request.content)["questions"]["value"]["criteria"]
        assert all(len(key) <= 128 for key in criteria)
        alias = next(key for key in criteria if key != "NONE")
        assert criteria[alias].startswith(long_id)
        answer = {"type": "choice", "choice": alias, "probabilities": {alias: 0.9, "NONE": 0.1}}
        return httpx.Response(200, json={"answers": {"value": answer}, "usage": {"cost": 0.0}})

    answer = _openrouter(handler).decide("s", (question,)).answers[0]
    assert answer.choice == long_id
    assert dict(answer.probabilities) == {long_id: 0.9, "NONE": 0.1}


def test_openrouter_missing_or_off_menu_answers_are_declined():
    def handler(request):
        answers = {"start": {"type": "choice", "choice": "Robot", "probabilities": {}}}
        return httpx.Response(200, json={"answers": answers, "usage": {}})

    result = _openrouter(handler).decide("s", (START, IN_SCOPE))
    assert [a.declined for a in result.answers] == [True, True]


def test_openrouter_errors_are_typed_and_never_echo_the_key(monkeypatch):
    monkeypatch.setattr("shuttle.providers.openrouter.time.sleep", lambda s: None)
    with pytest.raises(ProviderError, match="OPENROUTER_API_KEY") as info:
        _openrouter(lambda r: httpx.Response(401, text="bad key")).decide("s", (START,))
    assert "test-key" not in str(info.value)
    with pytest.raises(ProviderError, match="HTTP 400: option id too long"):
        _openrouter(lambda r: httpx.Response(400, text="option id too long")).decide("s", (START,))

    calls = []

    def flaky(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, text="busy")
        raise httpx.ConnectError("down")

    with pytest.raises(ProviderError, match="network error"):
        _openrouter(flaky).decide("s", (START,))
    assert len(calls) == 2
    with pytest.raises(ProviderError, match="only supports decide"):
        _openrouter(flaky).generate(Prompt("a", "b"), OUT_SCHEMA)


def test_duplicate_or_empty_questions_are_rejected_before_any_call():
    def handler(request):
        raise AssertionError("no request expected")

    with pytest.raises(ProviderError, match="duplicate decision question id"):
        _openrouter(handler).decide("s", (START, START))
    empty = DecisionQuestion("e", DecisionType.CHOICE, "none", ())
    with pytest.raises(ProviderError, match="has no options"):
        _openrouter(handler).decide("s", (empty,))


# ----------------------------------------------------------------------------- anthropic


class _Block:
    type = "text"

    def __init__(self, text):
        self.text = text


class _Response:
    model = "claude-haiku-5-5"

    def __init__(self, text, stop_reason="end_turn", usage=None):
        self.content = [_Block(text)]
        self.stop_reason = stop_reason
        self.usage = type("U", (), usage or {})()


class _Messages:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class _Client:
    def __init__(self, response):
        self.messages = _Messages(response)


USAGE = {
    "input_tokens": 40,
    "output_tokens": 100,
    "cache_read_input_tokens": 2000,
    "cache_creation_input_tokens": 0,
}


def test_anthropic_request_layout_supports_prompt_caching():
    client = _Client(_Response('{"cypher": "RETURN 1"}', usage=USAGE))
    provider = AnthropicGenerate("unused", client=client)
    result = provider.generate(Prompt("INSTRUCTIONS + SCHEMA", "Question: who?"), OUT_SCHEMA)
    (call,) = client.messages.calls
    assert call["model"] == "claude-haiku-5-5"
    assert call["system"] == [
        {
            "type": "text",
            "text": "INSTRUCTIONS + SCHEMA",
            "cache_control": {"type": "ephemeral"},
        }
    ]
    assert call["messages"] == [{"role": "user", "content": "Question: who?"}]
    assert call["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": OUT_SCHEMA},
    }
    assert "temperature" not in call and "top_p" not in call and "thinking" not in call
    assert result.data == {"cypher": "RETURN 1"}
    assert result.usage == Usage(40, 100, 2000, 0)
    assert result.cost_usd == pytest.approx(40 * 0.1e-6 + 2000 * 0.01e-6 + 100 * 0.5e-6)
    assert result.latency_s >= 0 and result.backend == "anthropic"


def test_anthropic_cost_uses_cache_write_and_long_prompt_rates():
    assert cost_usd("claude-haiku-5-5", Usage(0, 0, 0, 1000)) == pytest.approx(1000 * 0.125e-6)
    long = Usage(input_tokens=150_000, output_tokens=10)
    assert cost_usd("claude-haiku-5-5", long) == pytest.approx(150_000 * 0.5e-6 + 10 * 2.5e-6)
    assert cost_usd("unknown-model", long) == 0.0


@pytest.mark.parametrize(
    "text,stop,expected",
    [
        ("", "refusal", "refusal"),
        ('{"cypher": "MATCH', "max_tokens", "max_tokens"),
        ("not json", "end_turn", "invalid_json"),
        ("[1, 2]", "end_turn", "invalid_json"),
    ],
)
def test_anthropic_output_without_valid_json_has_no_data(text, stop, expected):
    client = _Client(_Response(text, stop_reason=stop, usage=USAGE))
    result = AnthropicGenerate("unused", client=client).generate(Prompt("s", "c"), OUT_SCHEMA)
    assert result.data is None and result.stop_reason == expected
    assert result.usage.cache_read_input_tokens == 2000


def test_anthropic_api_errors_become_provider_errors():
    import anthropic

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.AuthenticationError(
        "bad", response=httpx.Response(401, request=request), body=None
    )
    provider = AnthropicGenerate("unused", client=_Client(error))
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY"):
        provider.generate(Prompt("s", "c"), OUT_SCHEMA)
    provider = AnthropicGenerate("u", client=_Client(anthropic.APIConnectionError(request=request)))
    with pytest.raises(ProviderError, match="could not reach"):
        provider.generate(Prompt("s", "c"), OUT_SCHEMA)
    with pytest.raises(ProviderError, match="only supports generate"):
        provider.decide("s", (START,))


# ----------------------------------------------------------------------------- replay


def _recorded(ledger):
    question = Question("Who acted in The Matrix?", "movies")
    fake = FakeProvider({"start": ("Movie", 0.8), "in_scope": 0.9}, [{"cypher": "RETURN 1"}])
    records = ledger.record_decisions(
        question, "state", (START, IN_SCOPE), fake.decide("state", (START, IN_SCOPE))
    )
    prompt = Prompt("stable", "Question: who?")
    ledger.record_generation(question, prompt, OUT_SCHEMA, fake.generate(prompt, OUT_SCHEMA))
    return question, records, prompt


def test_replay_serves_recorded_decisions_and_generations(ledger):
    _, _, prompt = _recorded(ledger)
    replay = ReplayProvider(ledger.iter_decisions())
    assert len(replay) == 3
    result = replay.decide("state", (IN_SCOPE, START))
    scope, start = result.answers
    assert (start.choice, start.probability, start.method) == ("Movie", 0.8, Method.REPLAY)
    assert (scope.choice, scope.value) == ("true", 0.9)
    assert (result.cost_usd, result.backend) == (0.0, "replay")
    generated = replay.generate(prompt, OUT_SCHEMA)
    assert generated.data == {"cypher": "RETURN 1"} and generated.method is Method.REPLAY


def test_replay_miss_is_a_clear_typed_error(ledger):
    _, _, prompt = _recorded(ledger)
    replay = ReplayProvider(ledger.iter_decisions())
    with pytest.raises(ReplayMissError, match="replay miss: no recorded decision for 'start'"):
        replay.decide("a different state", (START,))
    with pytest.raises(ReplayMissError, match="no recorded generation"):
        replay.generate(Prompt("stable", "another question"), OUT_SCHEMA)
    with pytest.raises(ReplayMissError):
        replay.generate(prompt, {"type": "object"})
    assert isinstance(ReplayMissError("x", "k"), ProviderError)


def test_replay_serves_the_human_correction_not_the_superseded_decision(ledger):
    _, records, _ = _recorded(ledger)
    ledger.record_correction(records[0].id, "Person", by="reviewer")
    answer = ReplayProvider(ledger.iter_decisions()).decide("state", (START,)).answers[0]
    assert (answer.choice, answer.probability) == ("Person", 1.0)


# ----------------------------------------------------------------------------- factory


def _settings(tmp_path, **env):
    return load_settings({"HOME": str(tmp_path / "home"), **env}, cwd=tmp_path)


def test_build_provider_missing_key_names_the_variable(tmp_path):
    with pytest.raises(MissingKeyError) as info:
        build_provider(_settings(tmp_path))
    assert info.value.env_var == "OPENROUTER_API_KEY"
    with pytest.raises(MissingKeyError) as info:
        build_provider(_settings(tmp_path, OPENROUTER_API_KEY="k"))
    assert info.value.env_var == "ANTHROPIC_API_KEY"


def test_build_provider_routes_each_verb_to_its_backend(tmp_path):
    settings = _settings(tmp_path, OPENROUTER_API_KEY="k", ANTHROPIC_API_KEY="k")
    provider = build_provider(settings)
    assert isinstance(provider, RoutedProvider) and isinstance(provider, Provider)
    assert provider.name == "openrouter+anthropic"
    assert provider.decider.model == "google/gemini-decision-1"
    assert provider.generator.model == "claude-haiku-5-5"


def test_build_provider_fake_and_replay_need_no_key(tmp_path, ledger):
    fake = _settings(tmp_path, SHUTTLE_DECIDE_BACKEND="fake", SHUTTLE_GENERATE_BACKEND="fake")
    assert build_provider(fake).decide("s", (START,)).answers[0].choice == "Person"
    replay = _settings(tmp_path, SHUTTLE_DECIDE_BACKEND="replay", SHUTTLE_GENERATE_BACKEND="replay")
    with pytest.raises(ConfigError, match="needs a ledger"):
        build_provider(replay)
    _recorded(ledger)
    provider = build_provider(replay, ledger.iter_decisions())
    assert provider.decider is provider.generator
    assert provider.decide("state", (START,)).answers[0].choice == "Movie"


# ----------------------------------------------------------------------------- miss-path support


def test_a_prompt_can_name_its_writer_model_and_is_priced_and_keyed_by_it():
    client = _Client(_Response('{"cypher": "RETURN 1"}', usage=USAGE))
    provider = AnthropicGenerate("unused", client=client)
    named = Prompt("s", "c", "claude-opus-5-5")
    result = provider.generate(named, OUT_SCHEMA)
    assert client.messages.calls[0]["model"] == "claude-opus-5-5"
    assert result.cost_usd == pytest.approx(40 * 4e-6 + 2000 * 0.2e-6 + 100 * 20e-6)
    assert cost_usd("claude-sonnet-5-5", Usage(0, 0, 1000, 1000)) == pytest.approx(
        1000 * 0.1e-6 + 1000 * 2.5e-6
    )
    assert named.key(OUT_SCHEMA) != Prompt("s", "c").key(OUT_SCHEMA)
    assert named.key(OUT_SCHEMA) != Prompt("s", "c", "claude-haiku-5-5").key(OUT_SCHEMA)


def test_generation_cache_makes_reruns_free_and_enforces_the_cap(tmp_path):
    import dataclasses

    from shuttle.providers.layered import CachedGenerations

    class Priced(FakeProvider):
        def generate(self, prompt, schema):
            result = super().generate(prompt, schema)
            return dataclasses.replace(result, cost_usd=0.02, usage=Usage(10, 5, 90, 0))

    path = tmp_path / "cache" / "generations.jsonl"
    inner = Priced(generations=lambda prompt: {"cypher": prompt.content})
    cached = CachedGenerations(inner, path, max_spend_usd=0.03)
    first = cached.generate(Prompt("s", "a", "claude-opus-5-5"), OUT_SCHEMA)
    assert cached.generate(Prompt("s", "a", "claude-opus-5-5"), OUT_SCHEMA).data == first.data
    assert (cached.misses, cached.hits, len(inner.generate_calls)) == (1, 1, 1)
    cached.generate(Prompt("s", "a", "claude-haiku-5-5"), OUT_SCHEMA)  # another writer: a miss
    assert cached.fresh_cost_usd == pytest.approx(0.04)
    with pytest.raises(ProviderError, match="spend cap reached"):
        cached.generate(Prompt("s", "b"), OUT_SCHEMA)

    again = CachedGenerations(Priced(), path, max_spend_usd=1.0)
    replayed = again.generate(Prompt("s", "a", "claude-opus-5-5"), OUT_SCHEMA)
    assert replayed.data == {"cypher": "a"} and replayed.cost_usd == pytest.approx(0.02)
    assert replayed.usage == Usage(10, 5, 90, 0) and again.fresh_cost_usd == 0.0
    assert again.usage == {"fake-model": [10, 5, 90, 0]}


def test_openrouter_counts_rate_limits_and_backs_off(monkeypatch):
    waits = []
    monkeypatch.setattr("shuttle.providers.openrouter.time.sleep", waits.append)
    responses = iter(
        [
            httpx.Response(429, headers={"retry-after": "3"}, text="slow down"),
            httpx.Response(429, text="slow down"),
            httpx.Response(200, json={"answers": {"in_scope": {"type": "noul", "noul": 0.8}}}),
        ]
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda request: next(responses)))
    provider = OpenRouterDecisions("test-key", client=client)
    result = provider.decide("s", (IN_SCOPE,))
    assert result.answers[0].p_true == pytest.approx(0.8)
    assert provider.rate_limited == 2 and waits == [3.0, 3.0]


def test_lazy_generate_turns_a_missing_key_into_a_provider_error(tmp_path):
    settings = _settings(tmp_path, SHUTTLE_DECIDE_BACKEND="fake")
    provider = build_provider(settings, lazy_generate=True)  # no key needed to build
    assert provider.decide("s", (START,)).answers[0].choice == "Person"
    with pytest.raises(ProviderError, match="ANTHROPIC_API_KEY is not set"):
        provider.generate(Prompt("s", "c"), OUT_SCHEMA)


def test_lazy_decide_lets_a_server_start_without_a_key(tmp_path):
    settings = _settings(tmp_path, SHUTTLE_GENERATE_BACKEND="fake")
    provider = build_provider(settings, lazy_decide=True)  # no OPENROUTER_API_KEY: still built
    with pytest.raises(ProviderError, match="OPENROUTER_API_KEY is not set"):
        provider.decide("s", (START,))
    assert settings.missing_keys() == ["OPENROUTER_API_KEY"]


def test_an_exhausted_account_is_a_typed_one_line_quota_error():
    import anthropic

    from shuttle.errors import QuotaError, ShuttleError

    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    limit = anthropic.BadRequestError(
        "You have reached your specified API usage limits.\nYou will regain access later.",
        response=httpx.Response(400, request=request),
        body=None,
    )
    client = _Client(limit)
    with pytest.raises(QuotaError) as info:
        AnthropicGenerate("unused", client=client).generate(Prompt("s", "c"), OUT_SCHEMA)
    assert isinstance(info.value, ShuttleError) and info.value.provider == "Anthropic"
    assert "\n" not in str(info.value) and "usage limit" in str(info.value)
    assert len(client.messages.calls) == 1  # no retry storm
    # an ordinary bad request is still an ordinary provider error
    bad = anthropic.BadRequestError(
        "messages: field required", response=httpx.Response(400, request=request), body=None
    )
    with pytest.raises(ProviderError) as info:
        AnthropicGenerate("unused", client=_Client(bad)).generate(Prompt("s", "c"), OUT_SCHEMA)
    assert not isinstance(info.value, QuotaError)

    calls = []

    def no_credit(request):
        calls.append(request)
        return httpx.Response(402, text="Insufficient credits")

    provider = OpenRouterDecisions(
        "test-key", client=httpx.Client(transport=httpx.MockTransport(no_credit))
    )
    with pytest.raises(QuotaError, match="OpenRouter is not accepting calls"):
        provider.decide("s", (IN_SCOPE,))
    assert len(calls) == 1


def test_key_status_says_accepted_rejected_or_at_its_limit():
    import httpx

    from shuttle.providers.openrouter import key_status

    def client(status, body):
        return httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, json=body))
        )

    ok = key_status("k", client(200, {"data": {"limit": 9.0, "limit_remaining": 2.5}}))
    assert ok["ok"] and ok["limit_remaining"] == 2.5 and "$2.50 left" in ok["detail"]
    assert key_status("k", client(200, {"data": {"limit": None, "limit_remaining": None}}))["ok"]
    spent = key_status("k", client(200, {"data": {"limit": 9.0, "limit_remaining": 0}}))
    assert not spent["ok"] and "spending limit" in spent["detail"]
    bad = key_status("k", client(403, {"error": "no"}))
    assert not bad["ok"] and "HTTP 403" in bad["detail"]
    assert "k" not in json.dumps({key: val for key, val in bad.items() if key != "ok"}).split()
