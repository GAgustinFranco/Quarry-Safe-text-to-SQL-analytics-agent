"""Groq free tier via its OpenAI-compatible chat completions endpoint."""

import time
from typing import Any

from pydantic import SecretStr

from quarry_api.providers.base import CallContext, Completion, Message, ProviderError
from quarry_api.providers.http import JsonPoster

URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


class GroqLLM:
    def __init__(self, poster: JsonPoster, ctx: CallContext, api_key: SecretStr) -> None:
        self._poster = poster
        self._ctx = ctx
        self._api_key = api_key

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
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        started = time.perf_counter()
        data, attempts = await self._poster.post(URL, payload, headers)
        try:
            text = str(data["choices"][0]["message"]["content"])
            usage = data.get("usage") or {}
            input_tokens = int(usage.get("prompt_tokens", 0))
            output_tokens = int(usage.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("unexpected Groq response") from exc
        return self._ctx.finish(text, input_tokens, output_tokens, started, attempts)
