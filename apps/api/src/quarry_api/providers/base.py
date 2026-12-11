"""Provider-neutral types: chat messages, completions, per-call usage and the LLM protocol."""

import logging
import time
from dataclasses import dataclass, field
from typing import Literal, Protocol

logger = logging.getLogger(__name__)

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class Usage:
    """What one LLM call cost: tokens, wall-clock latency (including retries) and USD."""

    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float
    attempts: int = 1


@dataclass(frozen=True)
class Completion:
    text: str
    usage: Usage


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens. Free tiers are 0; set it to estimate a paid plan."""

    input_per_mtok: float = 0.0
    output_per_mtok: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1e6


class ProviderError(RuntimeError):
    """A provider call failed (after retries, if the failure was retryable)."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class UsageTracker:
    """Records the usage of every call; logs metadata only (never prompts, outputs or keys)."""

    records: list[Usage] = field(default_factory=list)

    def record(self, usage: Usage) -> None:
        self.records.append(usage)
        logger.info("llm call", extra={"llm_usage": usage.__dict__})

    @property
    def total_tokens(self) -> int:
        return sum(u.input_tokens + u.output_tokens for u in self.records)

    @property
    def total_cost_usd(self) -> float:
        return sum(u.cost_usd for u in self.records)


@dataclass(frozen=True)
class CallContext:
    """What every adapter shares: who it is, how to price calls and where to record usage."""

    provider: str
    model: str
    pricing: Pricing
    tracker: UsageTracker

    def finish(
        self, text: str, input_tokens: int, output_tokens: int, started: float, attempts: int
    ) -> Completion:
        usage = Usage(
            provider=self.provider,
            model=self.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            cost_usd=self.pricing.cost(input_tokens, output_tokens),
            attempts=attempts,
        )
        self.tracker.record(usage)
        return Completion(text=text, usage=usage)


class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    async def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
        json_mode: bool = False,
    ) -> Completion:
        """Return the model's reply; usage is attached and recorded in the tracker."""
        ...
