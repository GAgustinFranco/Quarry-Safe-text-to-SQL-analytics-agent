"""In-process HTTP rate limiting for the abuse-prone endpoints (login and agent runs).

A sliding-window log per key, held in memory: enough for the single-instance demo
(`WEB_CONCURRENCY=1`), no Redis. Limits reset on restart and are not shared between processes; a
multi-instance deployment would need a shared store. `POST /auth/token` is keyed by client IP,
`POST /runs` and approvals by authenticated user (see `runs.py`). Blocked requests get 429 with a
`Retry-After` header and are not counted, so the wait it announces is exact.

Client IP: `X-Forwarded-For` is client-controlled except for the entries our own proxies append on
the right. With `RATE_LIMIT_TRUSTED_PROXY_HOPS=N` the IP is the N-th entry from the right (the
address the outermost trusted proxy saw); with 0 (default) the header is ignored and the socket
peer is used. Render's proxy appends the client address, so the demo uses 1.
"""

import ipaddress
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from quarry_api.config import Settings

_MAX_KEYS = 10_000  # stale keys are swept once the table grows past this


class RateLimiter:
    """At most `limit` hits per key in any `window_s`-second sliding window."""

    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def hit(self, key: str) -> float:
        """Record a hit for `key`; 0 if allowed, else the seconds until the next one is."""
        now = self._clock()
        cutoff = now - self.window_s
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= self.limit:
            return hits[0] - cutoff
        hits.append(now)
        if len(self._hits) > _MAX_KEYS:
            self._sweep(cutoff)
        return 0.0

    def _sweep(self, cutoff: float) -> None:
        stale = [key for key, hits in self._hits.items() if not hits or hits[-1] <= cutoff]
        for key in stale:
            del self._hits[key]


@dataclass(frozen=True)
class RateLimits:
    """The app's limiters (None when rate limiting is disabled)."""

    login: RateLimiter | None
    runs: RateLimiter | None
    trusted_proxy_hops: int = 0

    @classmethod
    def from_settings(cls, settings: Settings) -> "RateLimits":
        if not settings.rate_limit_enabled:
            return cls(None, None, settings.rate_limit_trusted_proxy_hops)
        return cls(
            login=RateLimiter(settings.rate_limit_login, settings.rate_limit_login_window_s),
            runs=RateLimiter(settings.rate_limit_runs, settings.rate_limit_runs_window_s),
            trusted_proxy_hops=settings.rate_limit_trusted_proxy_hops,
        )


def client_ip(request: Request, trusted_proxy_hops: int) -> str:
    """The client address: the socket peer, or the entry our trusted proxies put in XFF."""
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops <= 0:
        return peer
    header = ",".join(request.headers.getlist("x-forwarded-for"))
    forwarded = [part.strip() for part in header.split(",") if part.strip()]
    if len(forwarded) < trusted_proxy_hops:
        return peer  # not via the expected proxy chain: don't trust the header
    candidate = forwarded[-trusted_proxy_hops]
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return peer


def too_many_requests(retry_after: float) -> HTTPException:
    seconds = max(1, math.ceil(retry_after))
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many requests. Please try again in {seconds} seconds.",
        headers={"Retry-After": str(seconds)},
    )


def get_rate_limits(request: Request) -> RateLimits:
    limits: RateLimits = request.app.state.rate_limits
    return limits


def limit_login(request: Request) -> None:
    """Dependency: throttle login attempts per client IP (successful ones count too)."""
    limits = get_rate_limits(request)
    if limits.login is None:
        return
    retry_after = limits.login.hit(client_ip(request, limits.trusted_proxy_hops))
    if retry_after:
        raise too_many_requests(retry_after)
