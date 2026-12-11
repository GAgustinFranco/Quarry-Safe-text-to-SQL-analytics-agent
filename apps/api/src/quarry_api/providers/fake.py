"""Deterministic offline LLM for tests and CI: same input -> same output and usage, no network."""

import hashlib
import json
from collections.abc import Callable, Sequence

from quarry_api.providers.base import Completion, Message, ProviderError, Usage, UsageTracker

Responder = Callable[[list[Message]], str]


def _default_reply(messages: list[Message], json_mode: bool) -> str:
    transcript = "\n".join(f"{m.role}:{m.content}" for m in messages)
    digest = hashlib.sha256(transcript.encode()).hexdigest()[:12]
    return json.dumps({"fake": digest}) if json_mode else f"fake reply {digest}"


class FakeLLM:
    """Replies from a script (in order), a responder function, or a hash of the transcript.

    Token counts are whitespace word counts and latency is 0, so usage is reproducible too.
    """

    name = "fake"
    model = "fake-llm-v1"

    def __init__(
        self,
        script: Sequence[str] | Responder | None = None,
        *,
        tracker: UsageTracker | None = None,
    ) -> None:
        self._responder = script if callable(script) else None
        self._script = list(script) if script is not None and not callable(script) else None
        self.tracker = tracker or UsageTracker()
        self.calls: list[list[Message]] = []

    async def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> Completion:
        self.calls.append(list(messages))
        if self._script is not None:
            if not self._script:
                raise ProviderError("fake script exhausted")
            text = self._script.pop(0)
        elif self._responder is not None:
            text = self._responder(messages)
        else:
            text = _default_reply(messages, json_mode)
        usage = Usage(
            provider=self.name,
            model=self.model,
            input_tokens=sum(len(m.content.split()) for m in messages),
            output_tokens=len(text.split()),
            latency_ms=0.0,
            cost_usd=0.0,
        )
        self.tracker.record(usage)
        return Completion(text=text, usage=usage)
