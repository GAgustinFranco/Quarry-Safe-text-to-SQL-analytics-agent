"""Text embeddings for the schema catalog: protocol, dimension and a deterministic fake."""

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol

from quarry_api.providers.base import ProviderError

# nomic-embed-text produces 768-d vectors; the pgvector columns are sized to match.
EMBEDDING_DIM = 768

_TOKEN = re.compile(r"[a-z0-9]+")


class EmbeddingError(ProviderError):
    pass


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
