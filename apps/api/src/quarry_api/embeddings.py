"""Text embeddings for the schema catalog.

Deliberately minimal: a protocol, a deterministic fake for tests/CI and a local Ollama adapter.
The full provider layer (retries, rate limiting, usage tracking) comes in T04.
"""

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol

import httpx

from quarry_api.config import Settings

# nomic-embed-text produces 768-d vectors; the pgvector columns are sized to match.
EMBEDDING_DIM = 768

_TOKEN = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    @property
    def model(self) -> str: ...

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one EMBEDDING_DIM vector per input text, in order."""
        ...


class FakeEmbedder:
    """Deterministic hashing-trick embedder: shared words give similar vectors, no network."""

    model = "fake-hash-v1"

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    @staticmethod
    def _embed_one(text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_DIM
        for token in _TOKEN.findall(text.lower()):
            digest = hashlib.sha256(token.encode()).digest()
            index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIM
            vector[index] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0.0:
            vector[0] = 1.0
            return vector
        return [v / norm for v in vector]


class EmbeddingError(RuntimeError):
    pass


class OllamaEmbedder:
    """Calls a local Ollama server (`POST /api/embed`). Free, runs offline."""

    def __init__(self, client: httpx.AsyncClient, model: str) -> None:
        self._client = client
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        response = await self._client.post(
            "/api/embed", json={"model": self._model, "input": list(texts)}
        )
        response.raise_for_status()
        embeddings = response.json().get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise EmbeddingError("Ollama returned an unexpected number of embeddings")
        for vector in embeddings:
            if not isinstance(vector, list) or len(vector) != EMBEDDING_DIM:
                raise EmbeddingError(f"expected {EMBEDDING_DIM}-d embeddings from {self._model}")
        return [[float(v) for v in vector] for vector in embeddings]


def create_ollama_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=settings.ollama_base_url, timeout=settings.ollama_timeout_s)
