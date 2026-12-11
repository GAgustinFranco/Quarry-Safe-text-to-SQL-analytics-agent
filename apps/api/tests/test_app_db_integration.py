"""Runs against the real app DB from env/.env (docker compose); skipped when it is not reachable."""

import pytest
from httpx import ASGITransport, AsyncClient

from quarry_api.config import Settings
from quarry_api.db import create_engine, ping
from quarry_api.main import create_app

pytestmark = pytest.mark.integration


async def test_health_ok_against_real_app_db() -> None:
    settings = Settings(environment="test", app_db_connect_timeout_s=2)
    probe_engine = create_engine(settings)
    reachable = await ping(probe_engine)
    await probe_engine.dispose()
    if not reachable:
        pytest.skip("app DB not reachable (run `docker compose up -d app-db`)")

    app = create_app(settings)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    await app.state.engine.dispose()

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "app_db": "ok"}
