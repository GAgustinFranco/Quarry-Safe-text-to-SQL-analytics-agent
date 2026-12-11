"""Local Ollama server: chat (`/api/chat`) and embeddings (`/api/embed`). Free, offline."""

import time
from collections.abc import Sequence
from typing import Any

from quarry_api.providers.base import CallContext, Completion, Message, ProviderError
from quarry_api.providers.embeddings import EMBEDDING_DIM, EmbeddingError
from quarry_api.providers.http import JsonPoster

DEFAULT_MODEL = "qwen2.5-coder:7b"


class OllamaLLM:
    def __init__(self, poster: JsonPoster, ctx: CallContext, base_url: str) -> None:
        self._poster = poster
        self._ctx = ctx
        self._url = f"{base_url.rstrip('/')}/api/chat"

    @property
    def name(self) -> str:
        return self._ctx.provider

    @property
    def model(self) -> str:
        return self._ctx.model

    async def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> Completion:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        if json_mode:
            payload["format"] = "json"
        started = time.perf_counter()
        data, attempts = await self._poster.post(self._url, payload)
        try:
            text = str(data["message"]["content"])
            input_tokens = int(data.get("prompt_eval_count", 0))
            output_tokens = int(data.get("eval_count", 0))
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("unexpected Ollama chat response") from exc
        return self._ctx.finish(text, input_tokens, output_tokens, started, attempts)


class OllamaEmbedder:
    def __init__(self, poster: JsonPoster, model: str, base_url: str) -> None:
        self._poster = poster
        self._model = model
        self._url = f"{base_url.rstrip('/')}/api/embed"

    @property
    def model(self) -> str:
        return self._model

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        data, _ = await self._poster.post(self._url, {"model": self._model, "input": list(texts)})
        embeddings = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise EmbeddingError("Ollama returned an unexpected number of embeddings")
        for vector in embeddings:
            if not isinstance(vector, list) or len(vector) != EMBEDDING_DIM:
                raise EmbeddingError(f"expected {EMBEDDING_DIM}-d embeddings from {self._model}")
        return [[float(v) for v in vector] for vector in embeddings]
