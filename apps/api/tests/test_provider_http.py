import random
from collections.abc import Callable

import httpx
import pytest

from quarry_api.providers.base import ProviderError
from quarry_api.providers.http import JsonPoster, RateLimiter, RetryPolicy

URL = "https://llm.test/v1/chat"


class FakeSleep:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)


def _sequence(*responses: httpx.Response | Exception) -> Callable[[httpx.Request], httpx.Response]:
    """Mock handler that replays the given responses (or raises the given errors) in order."""
    queue = list(responses)

    def handle(request: httpx.Request) -> httpx.Response:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return handle


def _poster(
    handler: Callable[[httpx.Request], httpx.Response],
    sleep: FakeSleep,
    max_retries: int = 3,
) -> JsonPoster:
    return JsonPoster(
        httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        policy=RetryPolicy(max_retries=max_retries, base_delay_s=0.5, max_delay_s=20.0),
        sleep=sleep,
        rng=random.Random(42),
    )


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_retryable_status_is_retried_then_succeeds(status: int) -> None:
    sleep = FakeSleep()
    handler = _sequence(httpx.Response(status), httpx.Response(200, json={"ok": True}))

    data, attempts = await _poster(handler, sleep).post(URL, {})

    assert data == {"ok": True} and attempts == 2
    assert len(sleep.delays) == 1


async def test_backoff_is_exponential_with_full_jitter() -> None:
    sleep = FakeSleep()
    handler = _sequence(*[httpx.Response(503)] * 4, httpx.Response(200, json={}))

    _, attempts = await _poster(handler, sleep, max_retries=4).post(URL, {})

    assert attempts == 5
    expected = random.Random(42)
    caps = [0.5, 1.0, 2.0, 4.0]
    assert sleep.delays == [expected.uniform(0.0, cap) for cap in caps]
    assert all(0.0 <= d <= cap for d, cap in zip(sleep.delays, caps, strict=True))


def test_backoff_delay_is_capped() -> None:
    policy = RetryPolicy(base_delay_s=1.0, max_delay_s=5.0)
    rng = random.Random(0)
    assert all(policy.delay(10, rng) <= 5.0 for _ in range(100))


async def test_retry_after_header_is_honoured_within_cap() -> None:
    sleep = FakeSleep()
    handler = _sequence(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(429, headers={"Retry-After": "999"}),
        httpx.Response(200, json={}),
    )

    await _poster(handler, sleep).post(URL, {})

    assert sleep.delays == [7.0, 20.0]


async def test_gives_up_after_max_retries() -> None:
    sleep = FakeSleep()
    handler = _sequence(*[httpx.Response(429, text="slow down")] * 3)

    with pytest.raises(ProviderError) as exc_info:
        await _poster(handler, sleep, max_retries=2).post(URL, {})

    assert exc_info.value.status == 429
    assert "3 attempt(s)" in str(exc_info.value)
    assert len(sleep.delays) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_client_errors_are_not_retried(status: int) -> None:
    sleep = FakeSleep()
    handler = _sequence(httpx.Response(status, json={"error": "bad request"}))

    with pytest.raises(ProviderError) as exc_info:
        await _poster(handler, sleep).post(URL, {})

    assert exc_info.value.status == status and sleep.delays == []


async def test_transport_errors_are_retried() -> None:
    sleep = FakeSleep()
    handler = _sequence(httpx.ConnectTimeout("timeout"), httpx.Response(200, json={"ok": 1}))

    data, attempts = await _poster(handler, sleep).post(URL, {})

    assert data == {"ok": 1} and attempts == 2


async def test_transport_error_after_retries_becomes_provider_error() -> None:
    handler = _sequence(httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    with pytest.raises(ProviderError, match="ConnectError"):
        await _poster(handler, FakeSleep(), max_retries=1).post(URL, {})


async def test_non_json_body_is_a_provider_error() -> None:
    handler = _sequence(httpx.Response(200, text="<html>"))
    with pytest.raises(ProviderError, match="not valid JSON"):
        await _poster(handler, FakeSleep()).post(URL, {})


async def test_rate_limiter_spaces_calls() -> None:
    now = [100.0]
    sleep = FakeSleep()

    async def advancing_sleep(seconds: float) -> None:
        await sleep(seconds)
        now[0] += seconds

    limiter = RateLimiter(requests_per_minute=30, clock=lambda: now[0], sleep=advancing_sleep)

    for _ in range(3):
        await limiter.acquire()
    assert sleep.delays == [2.0, 2.0]

    now[0] += 10.0  # idle time is not banked into a burst beyond one call
    await limiter.acquire()
    await limiter.acquire()
    assert sleep.delays == [2.0, 2.0, 2.0]


async def test_poster_uses_rate_limiter_on_every_attempt() -> None:
    acquired: list[int] = []

    class CountingLimiter(RateLimiter):
        async def acquire(self) -> None:
            acquired.append(1)

    poster = _poster(_sequence(httpx.Response(429), httpx.Response(200, json={})), FakeSleep())
    poster.limiter = CountingLimiter(requests_per_minute=60)

    await poster.post(URL, {})

    assert len(acquired) == 2
