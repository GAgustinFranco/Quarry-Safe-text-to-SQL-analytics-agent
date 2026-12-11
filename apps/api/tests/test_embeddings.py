import json
import math

import httpx
import pytest

from quarry_api.providers.base import ProviderError
from quarry_api.providers.embeddings import EMBEDDING_DIM, EmbeddingError, FakeEmbedder
from quarry_api.providers.http import JsonPoster
from quarry_api.providers.ollama import OllamaEmbedder


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


async def test_fake_embedder_is_deterministic_and_normalized() -> None:
    first, again = await FakeEmbedder().embed(["orders status", "orders status"])
    assert first == again
    assert len(first) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(v * v for v in first)), 1.0)


async def test_fake_embedder_shared_words_are_closer() -> None:
    query, related, unrelated = await FakeEmbedder().embed(
        ["order status", "Column orders.status: order status", "carrier of the shipment"]
    )
    assert _cosine(query, related) > _cosine(query, unrelated)


async def test_fake_embedder_handles_text_without_tokens() -> None:
    (vector,) = await FakeEmbedder().embed(["  --  "])
    assert vector[0] == 1.0 and sum(abs(v) for v in vector) == 1.0


def _ollama(handler: httpx.MockTransport) -> OllamaEmbedder:
    poster = JsonPoster(httpx.AsyncClient(transport=handler))
    return OllamaEmbedder(poster, "nomic-embed-text", "http://ollama.test/")


async def test_ollama_embedder_posts_batch_and_parses_vectors() -> None:
    seen: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(
            200, json={"embeddings": [[0.5] * EMBEDDING_DIM] * len(body["input"])}
        )

    vectors = await _ollama(httpx.MockTransport(handle)).embed(["a", "b"])

    assert seen == [{"model": "nomic-embed-text", "input": ["a", "b"]}]
    assert len(vectors) == 2 and vectors[0] == [0.5] * EMBEDDING_DIM


async def test_ollama_embedder_rejects_wrong_dimension() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"embeddings": [[0.1] * 3]}))
    with pytest.raises(EmbeddingError):
        await _ollama(transport).embed(["a"])


async def test_ollama_embedder_raises_on_http_error() -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(404, json={"error": "model not found"})
    )
    with pytest.raises(ProviderError) as exc_info:
        await _ollama(transport).embed(["a"])
    assert exc_info.value.status == 404


async def test_ollama_embedder_skips_empty_input() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    assert await _ollama(httpx.MockTransport(fail)).embed([]) == []
