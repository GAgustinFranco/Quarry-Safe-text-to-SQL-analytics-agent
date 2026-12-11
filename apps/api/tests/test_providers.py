import json
import random
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from quarry_api.config import Settings
from quarry_api.providers import (
    FakeEmbedder,
    FakeLLM,
    Message,
    ProviderError,
    StructuredOutputError,
    UsageTracker,
    complete_structured,
    create_embedder,
    create_llm,
)
from quarry_api.providers.base import CallContext, Pricing
from quarry_api.providers.gemini import GeminiLLM
from quarry_api.providers.groq import GroqLLM
from quarry_api.providers.http import JsonPoster, RetryPolicy
from quarry_api.providers.ollama import OllamaEmbedder, OllamaLLM

MESSAGES = [
    Message(role="system", content="You write SQL."),
    Message(role="user", content="How many orders?"),
]

Handler = Callable[[httpx.Request], httpx.Response]


class Captured:
    """Mock handler that records requests and replies with a fixed JSON body (after failures)."""

    def __init__(self, body: dict[str, Any], failures: int = 0) -> None:
        self.body = body
        self.failures = failures
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self.requests) <= self.failures:
            return httpx.Response(429)
        return httpx.Response(200, json=self.body)

    @property
    def payload(self) -> Any:
        return json.loads(self.requests[-1].content)


async def _no_sleep(_: float) -> None:
    return None


def _wiring(handler: Handler, provider: str, model: str) -> tuple[JsonPoster, CallContext]:
    poster = JsonPoster(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        policy=RetryPolicy(max_retries=2),
        sleep=_no_sleep,
        rng=random.Random(0),
    )
    ctx = CallContext(provider, model, Pricing(1.0, 2.0), UsageTracker())
    return poster, ctx


async def test_ollama_chat_request_and_usage() -> None:
    handler = Captured({"message": {"content": "{}"}, "prompt_eval_count": 12, "eval_count": 3})
    poster, ctx = _wiring(handler, "ollama", "qwen2.5-coder:7b")

    completion = await OllamaLLM(poster, ctx, "http://ollama.test/").complete(
        MESSAGES, max_tokens=50, json_mode=True
    )

    assert str(handler.requests[0].url) == "http://ollama.test/api/chat"
    assert handler.payload == {
        "model": "qwen2.5-coder:7b",
        "messages": [
            {"role": "system", "content": "You write SQL."},
            {"role": "user", "content": "How many orders?"},
        ],
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 50},
        "format": "json",
    }
    assert completion.text == "{}"
    assert (completion.usage.input_tokens, completion.usage.output_tokens) == (12, 3)
    assert ctx.tracker.records == [completion.usage]


async def test_groq_request_auth_and_usage_after_a_429() -> None:
    handler = Captured(
        {
            "choices": [{"message": {"content": "SELECT 1"}}],
            "usage": {"prompt_tokens": 1_000_000, "completion_tokens": 500_000},
        },
        failures=1,
    )
    poster, ctx = _wiring(handler, "groq", "llama-3.3-70b-versatile")

    completion = await GroqLLM(poster, ctx, SecretStr("gsk-test")).complete(MESSAGES)

    request = handler.requests[-1]
    assert request.url.host == "api.groq.com"
    assert request.headers["authorization"] == "Bearer gsk-test"
    assert handler.payload["model"] == "llama-3.3-70b-versatile"
    assert "response_format" not in handler.payload
    usage = completion.usage
    assert completion.text == "SELECT 1"
    assert usage.attempts == 2 and usage.latency_ms >= 0
    assert usage.cost_usd == pytest.approx(1.0 + 1.0)  # 1M in * $1 + 0.5M out * $2


async def test_gemini_maps_roles_system_prompt_and_key_header() -> None:
    handler = Captured(
        {
            "candidates": [{"content": {"parts": [{"text": '{"a":'}, {"text": " 1}"}]}}],
            "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4},
        }
    )
    poster, ctx = _wiring(handler, "gemini", "gemini-2.5-flash")
    messages = [*MESSAGES, Message("assistant", "Sure."), Message("user", "Go")]

    completion = await GeminiLLM(poster, ctx, SecretStr("g-key")).complete(messages, json_mode=True)

    request = handler.requests[0]
    assert request.url.path.endswith("/models/gemini-2.5-flash:generateContent")
    assert "key" not in request.url.params  # never in the URL
    assert request.headers["x-goog-api-key"] == "g-key"
    payload = handler.payload
    assert payload["systemInstruction"] == {"parts": [{"text": "You write SQL."}]}
    assert [c["role"] for c in payload["contents"]] == ["user", "model", "user"]
    assert payload["generationConfig"]["responseMimeType"] == "application/json"
    assert completion.text == '{"a": 1}'
    assert (completion.usage.input_tokens, completion.usage.output_tokens) == (9, 4)


async def test_unexpected_response_shape_is_a_provider_error() -> None:
    poster, ctx = _wiring(Captured({"promptFeedback": {"blockReason": "SAFETY"}}), "gemini", "m")
    with pytest.raises(ProviderError, match="unexpected Gemini response"):
        await GeminiLLM(poster, ctx, SecretStr("k")).complete(MESSAGES)
    assert ctx.tracker.records == []


async def test_fake_llm_is_deterministic() -> None:
    first = await FakeLLM().complete(MESSAGES)
    again = await FakeLLM().complete(MESSAGES)
    other = await FakeLLM().complete([Message("user", "Something else")])

    assert first == again
    assert first.text != other.text
    assert first.usage.input_tokens == 6 and first.usage.latency_ms == 0.0
    assert json.loads((await FakeLLM().complete(MESSAGES, json_mode=True)).text)


async def test_fake_llm_script_and_responder() -> None:
    scripted = FakeLLM(["one", "two"])
    assert [(await scripted.complete(MESSAGES)).text for _ in range(2)] == ["one", "two"]
    with pytest.raises(ProviderError, match="exhausted"):
        await scripted.complete(MESSAGES)
    assert len(scripted.tracker.records) == 2 and len(scripted.calls) == 3

    echo = FakeLLM(lambda messages: messages[-1].content.upper())
    assert (await echo.complete(MESSAGES)).text == "HOW MANY ORDERS?"


class Answer(BaseModel):
    sql: str
    confidence: float


async def test_structured_output_validates_with_pydantic() -> None:
    llm = FakeLLM(['```json\n{"sql": "SELECT 1", "confidence": 0.9}\n```'])

    result = await complete_structured(llm, MESSAGES, Answer)

    assert result.value == Answer(sql="SELECT 1", confidence=0.9)
    assert len(result.usages) == 1
    sent = llm.calls[0]
    assert sent[0].role == "system" and '"confidence"' in sent[0].content


async def test_structured_output_feeds_errors_back_and_retries() -> None:
    llm = FakeLLM(['{"sql": "SELECT 1"}', '{"sql": "SELECT 1", "confidence": 1}'])

    result = await complete_structured(llm, MESSAGES, Answer)

    assert result.value.confidence == 1.0 and len(result.usages) == 2
    retry = llm.calls[1]
    assert retry[-2] == Message("assistant", '{"sql": "SELECT 1"}')
    assert retry[-1].role == "user" and "confidence" in retry[-1].content


async def test_structured_output_gives_up_with_raw_text() -> None:
    llm = FakeLLM(["not json", "still not json"])
    with pytest.raises(StructuredOutputError) as exc_info:
        await complete_structured(llm, MESSAGES, Answer)
    assert exc_info.value.raw == "still not json"


@pytest.fixture
def http() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(500)))


@pytest.mark.usefixtures("no_env_file")
@pytest.mark.parametrize(
    ("env", "cls", "model"),
    [
        ({}, FakeLLM, "fake-llm-v1"),
        ({"LLM_PROVIDER": "ollama"}, OllamaLLM, "qwen2.5-coder:7b"),
        ({"LLM_PROVIDER": "groq", "GROQ_API_KEY": "k"}, GroqLLM, "llama-3.3-70b-versatile"),
        (
            {"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "k", "LLM_MODEL": "gemini-2.0-flash"},
            GeminiLLM,
            "gemini-2.0-flash",
        ),
    ],
)
def test_provider_is_chosen_by_env_var(
    monkeypatch: pytest.MonkeyPatch,
    http: httpx.AsyncClient,
    env: dict[str, str],
    cls: type,
    model: str,
) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    llm = create_llm(Settings(), http)

    assert isinstance(llm, cls) and llm.model == model


@pytest.mark.usefixtures("no_env_file")
@pytest.mark.parametrize("provider", ["gemini", "groq"])
def test_hosted_provider_requires_api_key(
    monkeypatch: pytest.MonkeyPatch, http: httpx.AsyncClient, provider: str
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", provider)
    with pytest.raises(ValueError, match="_API_KEY is required"):
        create_llm(Settings(), http)


@pytest.mark.usefixtures("no_env_file")
def test_embedder_is_chosen_by_env_var(
    monkeypatch: pytest.MonkeyPatch, http: httpx.AsyncClient
) -> None:
    assert isinstance(create_embedder(Settings(), http), FakeEmbedder)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "ollama")
    embedder = create_embedder(Settings(), http)
    assert isinstance(embedder, OllamaEmbedder) and embedder.model == "nomic-embed-text"
