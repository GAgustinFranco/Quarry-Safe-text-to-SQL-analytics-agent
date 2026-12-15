"""HTTP rate limiting: the sliding window, client IP behind a proxy, and 429s on login and runs."""

from collections.abc import AsyncIterator

import pytest
from fastapi import Request
from httpx import ASGITransport, AsyncClient
from test_agent_graph import GOOD_SQL, draft, understood
from test_runs_api import ANA, BOB, Harness, RecordingAuditLog

from quarry_api.auth.routes import get_principal
from quarry_api.auth.store import AuthStore, User
from quarry_api.config import Settings
from quarry_api.main import create_app
from quarry_api.ratelimit import RateLimiter, client_ip
from quarry_api.runs import get_audit_log


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_allows_up_to_the_limit_then_reports_the_wait() -> None:
    clock = FakeClock()
    limiter = RateLimiter(limit=2, window_s=60, clock=clock)

    assert limiter.hit("a") == 0
    clock.now += 10
    assert limiter.hit("a") == 0
    clock.now += 5
    assert limiter.hit("a") == pytest.approx(45)  # the first hit leaves the window at t+60
    assert limiter.hit("b") == 0  # keys are independent


def test_limiter_window_slides_and_blocked_hits_do_not_count() -> None:
    clock = FakeClock()
    limiter = RateLimiter(limit=1, window_s=60, clock=clock)
    limiter.hit("a")
    for _ in range(5):
        clock.now += 10
        assert limiter.hit("a") > 0

    clock.now += 10  # t+60: the only recorded hit expires
    assert limiter.hit("a") == 0


def _request(peer: str, *forwarded: str) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


@pytest.mark.parametrize(
    ("hops", "forwarded", "expected"),
    [
        (0, ("6.6.6.6",), "10.0.0.1"),  # no trusted proxy: the header is ignored
        (1, ("203.0.113.7",), "203.0.113.7"),
        (1, ("6.6.6.6, 203.0.113.7",), "203.0.113.7"),  # spoofed left entry is skipped
        (1, ("6.6.6.6", "203.0.113.7"), "203.0.113.7"),  # repeated headers are joined
        (2, ("6.6.6.6, 203.0.113.7, 10.1.1.1",), "203.0.113.7"),
        (2, ("203.0.113.7",), "10.0.0.1"),  # shorter than the proxy chain: use the peer
        (1, ("not-an-ip",), "10.0.0.1"),
        (1, (), "10.0.0.1"),
    ],
)
def test_client_ip_trusts_only_the_configured_proxy_hops(
    hops: int, forwarded: tuple[str, ...], expected: str
) -> None:
    assert client_ip(_request("10.0.0.1", *forwarded), hops) == expected


async def test_login_is_limited_per_client_ip(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_user(self: AuthStore, email: str, password: str) -> User | None:
        return None

    monkeypatch.setattr(AuthStore, "authenticate", no_user)
    limited = settings.model_copy(
        update={
            "rate_limit_enabled": True,
            "rate_limit_login": 2,
            "rate_limit_trusted_proxy_hops": 1,
        }
    )
    app = create_app(limited)
    body = {"email": "demo@quarry.example", "password": "guess"}
    first_ip = {"X-Forwarded-For": "203.0.113.7"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        allowed = [await client.post("/auth/token", json=body, headers=first_ip) for _ in range(2)]
        blocked = await client.post("/auth/token", json=body, headers=first_ip)
        spoofed = await client.post(
            "/auth/token", json=body, headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.7"}
        )
        other_ip = await client.post(
            "/auth/token", json=body, headers={"X-Forwarded-For": "198.51.100.9"}
        )

    assert [r.status_code for r in allowed] == [401, 401]
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["Retry-After"]) <= limited.rate_limit_login_window_s
    assert "Too many requests" in blocked.json()["detail"]
    assert spoofed.status_code == 429  # a forged left-hand entry does not reset the budget
    assert other_ip.status_code == 401


@pytest.fixture
async def limited(settings: Settings) -> AsyncIterator[Harness]:
    app = create_app(settings.model_copy(update={"rate_limit_enabled": True, "rate_limit_runs": 1}))
    audit = RecordingAuditLog()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        harness = Harness(app, client, audit)
        app.dependency_overrides[get_principal] = lambda: harness.principal
        app.dependency_overrides[get_audit_log] = lambda: audit
        yield harness


async def test_runs_are_limited_per_user_and_blocked_ones_are_audited(limited: Harness) -> None:
    script = [understood(), draft(GOOD_SQL), "We have 42 customers."]
    await limited.use_graph(script * 2, costs=[12.5, 12.5])

    await limited.stream("/runs", {"question": "how many customers?"})
    blocked = await limited.client.post("/runs", json={"question": "and again?"})
    limited.principal = BOB
    other_user = await limited.client.post("/runs", json={"question": "how many customers?"})

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert other_user.status_code == 200
    rate_limited = [e for e in limited.audit.entries if e.status == "rate_limited"]
    assert len(rate_limited) == 1
    assert rate_limited[0].user_id == ANA.user_id
    assert rate_limited[0].action == "question"
