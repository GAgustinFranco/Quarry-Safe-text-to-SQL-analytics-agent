import pytest
from httpx import ASGITransport, AsyncClient

from quarry_api.config import Settings
from quarry_api.main import create_app

pytestmark = pytest.mark.usefixtures("no_env_file")

WEB = "https://quarry.vercel.app"


def _client(cors_origins: str) -> AsyncClient:
    settings = Settings(environment="test", app_db_port=1, cors_origins=cors_origins)
    return AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test")


def test_origins_are_parsed_and_wildcard_refused() -> None:
    settings = Settings(cors_origins=f" {WEB}/ , *, {WEB},http://localhost:3000")

    assert settings.allowed_origins == [WEB, "http://localhost:3000"]


async def test_preflight_allows_configured_origin() -> None:
    headers = {
        "Origin": WEB,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type",
    }
    async with _client(WEB) as client:
        response = await client.options("/runs", headers=headers)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == WEB
    assert "access-control-allow-credentials" not in response.headers


async def test_other_origins_get_no_cors_headers() -> None:
    async with _client(WEB) as client:
        response = await client.get("/openapi.json", headers={"Origin": "https://evil.example"})

    assert "access-control-allow-origin" not in response.headers


async def test_no_cors_when_unset() -> None:
    async with _client("") as client:
        response = await client.get("/openapi.json", headers={"Origin": WEB})

    assert "access-control-allow-origin" not in response.headers
