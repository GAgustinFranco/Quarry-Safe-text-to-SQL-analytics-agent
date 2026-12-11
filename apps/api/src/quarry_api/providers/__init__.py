"""Provider layer: one protocol for every LLM (fake, Ollama, Gemini, Groq) plus embeddings.

Retries with backoff + jitter, rate limiting and per-call usage live here so graph nodes never
talk to a vendor API directly.
"""

from quarry_api.providers.base import (
    Completion,
    LLMProvider,
    Message,
    ProviderError,
    Usage,
    UsageTracker,
)
from quarry_api.providers.embeddings import EMBEDDING_DIM, Embedder, EmbeddingError, FakeEmbedder
from quarry_api.providers.factory import create_embedder, create_http_client, create_llm
from quarry_api.providers.fake import FakeLLM
from quarry_api.providers.structured import Structured, StructuredOutputError, complete_structured

__all__ = [
    "EMBEDDING_DIM",
    "Completion",
    "Embedder",
    "EmbeddingError",
    "FakeEmbedder",
    "FakeLLM",
    "LLMProvider",
    "Message",
    "ProviderError",
    "Structured",
    "StructuredOutputError",
    "Usage",
    "UsageTracker",
    "complete_structured",
    "create_embedder",
    "create_http_client",
    "create_llm",
]
