"""Resilient JSON POSTs: client-side rate limiting plus retries with backoff + jitter."""

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from quarry_api.providers.base import ProviderError

Sleep = Callable[[float], Awaitable[None]]

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
_ERROR_BODY_CHARS = 200


@dataclass
class RateLimiter:
    """Spaces calls at least ``60 / requests_per_minute`` seconds apart (free tiers cap RPM).

    Pacing up front is cheaper than hitting 429s and backing off afterwards.
    """

    requests_per_minute: float
    clock: Callable[[], float] = time.monotonic
    sleep: Sleep = asyncio.sleep
    _next_slot: float = field(default=0.0, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    async def acquire(self) -> None:
        async with self._lock:
            now = self.clock()
            wait = self._next_slot - now
            if wait > 0:
                await self.sleep(wait)
            self._next_slot = max(now, self._next_slot) + 60.0 / self.requests_per_minute


@dataclass(frozen=True)
class RetryPolicy:
    """``max_retries`` extra attempts; full-jitter backoff: uniform(0, min(cap, base * 2**n))."""

    max_retries: int = 3
    base_delay_s: float = 0.5
    max_delay_s: float = 20.0

    def delay(self, retry: int, rng: random.Random, retry_after: float | None = None) -> float:
        if retry_after is not None:  # the server knows best, within our cap
            return min(retry_after, self.max_delay_s)
        return rng.uniform(0.0, min(self.max_delay_s, self.base_delay_s * 2**retry))


def _retry_after(response: httpx.Response) -> float | None:
    try:
        value = float(response.headers.get("retry-after", ""))
    except ValueError:
        return None  # absent, or an HTTP date: fall back to backoff
    return max(value, 0.0)


@dataclass
class JsonPoster:
    """Sends one logical request; returns the parsed JSON body and how many attempts it took."""

    client: httpx.AsyncClient
    policy: RetryPolicy = field(default_factory=RetryPolicy)
    limiter: RateLimiter | None = None
    sleep: Sleep = asyncio.sleep
    rng: random.Random = field(default_factory=random.Random)

    async def post(
        self, url: str, payload: Mapping[str, Any], headers: Mapping[str, str] | None = None
    ) -> tuple[Any, int]:
        attempt = 0
        while True:
            attempt += 1
            if self.limiter is not None:
                await self.limiter.acquire()
            can_retry = attempt <= self.policy.max_retries
            try:
                response = await self.client.post(url, json=payload, headers=headers)
            except httpx.TransportError as exc:  # timeouts, refused connections, resets
                if not can_retry:
                    raise ProviderError(f"request failed: {type(exc).__name__}") from exc
                await self.sleep(self.policy.delay(attempt - 1, self.rng))
                continue
            if response.status_code in RETRYABLE_STATUS and can_retry:
                await self.sleep(self.policy.delay(attempt - 1, self.rng, _retry_after(response)))
                continue
            if response.is_error:
                body = response.text[:_ERROR_BODY_CHARS]
                raise ProviderError(
                    f"HTTP {response.status_code} after {attempt} attempt(s): {body}",
                    status=response.status_code,
                )
            try:
                return response.json(), attempt
            except ValueError as exc:
                raise ProviderError("response is not valid JSON") from exc
