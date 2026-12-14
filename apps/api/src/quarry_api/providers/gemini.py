"""Google Gemini free tier via the REST `generateContent` endpoint."""

import time
from typing import Any

from pydantic import SecretStr

from quarry_api.providers.base import CallContext, Completion, Message, ProviderError
from quarry_api.providers.http import JsonPoster

BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiLLM:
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
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        config: dict[str, Any] = {"temperature": temperature, "maxOutputTokens": max_tokens}
        if json_mode:
            config["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {
            # Gemini names the assistant role "model"; system prompts go in systemInstruction.
            "contents": [
                {
                    "role": "model" if m.role == "assistant" else "user",
                    "parts": [{"text": m.content}],
                }
                for m in messages
                if m.role != "system"
            ],
            "generationConfig": config,
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        # The key goes in a header, not the URL, so it never shows up in logged URLs.
        headers = {"x-goog-api-key": self._api_key.get_secret_value()}
        started = time.perf_counter()
        data, attempts = await self._poster.post(
            f"{BASE_URL}/{self.model}:generateContent", payload, headers
        )
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(str(part.get("text", "")) for part in parts)
            usage = data.get("usageMetadata") or {}
            input_tokens = int(usage.get("promptTokenCount", 0))
            output_tokens = int(usage.get("candidatesTokenCount", 0))
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("unexpected Gemini response (blocked or empty?)") from exc
        return self._ctx.finish(text, input_tokens, output_tokens, started, attempts)
