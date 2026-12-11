from fastapi import FastAPI
from httpx import AsyncClient

from quarry_api.health import DbProbe, get_db_probe


def _probe_returning(value: bool) -> DbProbe:
    async def probe() -> bool:
        return value

    return probe


async def test_health_ok_when_app_db_reachable(app: FastAPI, client: AsyncClient) -> None:
    app.dependency_overrides[get_db_probe] = lambda: _probe_returning(True)

    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "app_db": "ok"}


async def test_health_503_when_app_db_down(app: FastAPI, client: AsyncClient) -> None:
    app.dependency_overrides[get_db_probe] = lambda: _probe_returning(False)

    response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "app_db": "unavailable"}


async def test_health_503_with_real_probe_and_unreachable_db(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 503


async def test_openapi_docs_exposed(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()

    assert schema["info"]["title"] == "Quarry API"
    assert "/health" in schema["paths"]
    assert (await client.get("/docs")).status_code == 200
