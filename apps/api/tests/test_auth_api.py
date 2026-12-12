"""Auth endpoints. The first tests need no DB (they fail before any lookup); the rest use the
real app DB inside a rolled-back transaction."""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from quarry_api.auth import AuthStore
from quarry_api.auth.security import create_access_token
from quarry_api.config import Settings
from quarry_api.db import get_session
from quarry_api.main import create_app

PASSWORD = "correct horse battery staple"
PROTECTED = [
    ("GET", "/auth/me"),
    ("GET", "/auth/api-keys"),
    ("POST", "/auth/api-keys"),
    ("DELETE", f"/auth/api-keys/{uuid.uuid4()}"),
    ("POST", "/conversations"),
    ("GET", f"/conversations/{uuid.uuid4()}/turns"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_protected_endpoints_require_credentials(
    client: AsyncClient, method: str, path: str
) -> None:
    response = await client.request(method, path, json={"name": "k"})

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.parametrize(
    "token",
    [
        "not-a-jwt",
        create_access_token(uuid.uuid4(), "some-other-secret-of-32-characters!!", timedelta(1)),
    ],
)
async def test_invalid_bearer_token_is_rejected(client: AsyncClient, token: str) -> None:
    response = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401


async def test_openapi_declares_both_auth_schemes(client: AsyncClient) -> None:
    schema = (await client.get("/openapi.json")).json()

    assert set(schema["components"]["securitySchemes"]) == {"HTTPBearer", "APIKeyHeader"}
    assert "security" in schema["paths"]["/auth/me"]["get"]
    assert "security" not in schema["paths"]["/health"]["get"]


# --- with the app DB -----------------------------------------------------------------------


@pytest.fixture
def db_app(no_env_file: None, db_sessionmaker: async_sessionmaker[AsyncSession]) -> FastAPI:
    app = create_app(Settings(environment="test"))

    async def session() -> AsyncIterator[AsyncSession]:
        async with db_sessionmaker() as s:
            yield s

    app.dependency_overrides[get_session] = session
    return app


@pytest.fixture
async def api(db_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=db_app), base_url="http://test") as c:
        yield c


async def make_user(sessionmaker: async_sessionmaker[AsyncSession], email: str) -> uuid.UUID:
    async with sessionmaker() as session:
        user = await AuthStore(session).create_user(email, PASSWORD)
        await session.commit()
        return user.id


async def login(api: AsyncClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    response = await api.post("/auth/token", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.mark.integration
async def test_login_returns_a_token_that_authenticates(
    api: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    user_id = await make_user(db_sessionmaker, "ana@example.com")

    response = await api.post(
        "/auth/token", json={"email": " ANA@example.com ", "password": PASSWORD}
    )
    body = response.json()
    me = await api.get("/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})

    assert body["token_type"] == "bearer" and body["expires_in"] == 3600
    assert me.json() == {"id": str(user_id), "email": "ana@example.com", "auth_method": "jwt"}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("email", "password"),
    [("ana@example.com", "wrong password!"), ("nobody@example.com", PASSWORD)],
)
async def test_bad_credentials_get_the_same_401(
    api: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession], email: str, password: str
) -> None:
    await make_user(db_sessionmaker, "ana@example.com")

    response = await api.post("/auth/token", json={"email": email, "password": password})

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


@pytest.mark.integration
async def test_api_key_lifecycle(
    api: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await make_user(db_sessionmaker, "ana@example.com")
    auth = await login(api, "ana@example.com")

    created = await api.post("/auth/api-keys", json={"name": "notebook"}, headers=auth)
    key = created.json()["key"]
    me = await api.get("/auth/me", headers={"X-API-Key": key})
    listed = await api.get("/auth/api-keys", headers=auth)
    revoked = await api.delete(f"/auth/api-keys/{created.json()['id']}", headers=auth)
    after = await api.get("/auth/me", headers={"X-API-Key": key})

    assert created.status_code == 201 and key.startswith("qk_")
    assert me.json()["auth_method"] == "api_key"
    (info,) = listed.json()
    assert "key" not in info and info["prefix"] == key[:10] and info["revoked_at"] is None
    assert revoked.status_code == 204
    assert after.status_code == 401
    assert (await api.get("/auth/me", headers={"X-API-Key": "qk_made-up"})).status_code == 401


@pytest.mark.integration
async def test_users_cannot_touch_each_others_keys_or_conversations(
    api: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    await make_user(db_sessionmaker, "ana@example.com")
    await make_user(db_sessionmaker, "bob@example.com")
    ana, bob = await login(api, "ana@example.com"), await login(api, "bob@example.com")
    key_id = (await api.post("/auth/api-keys", json={"name": "k"}, headers=ana)).json()["id"]
    conversation = (await api.post("/conversations", headers=ana)).json()["id"]

    assert (await api.delete(f"/auth/api-keys/{key_id}", headers=bob)).status_code == 404
    assert (await api.get("/auth/api-keys", headers=bob)).json() == []
    assert (await api.get(f"/conversations/{conversation}/turns", headers=bob)).status_code == 404
    own = await api.get(f"/conversations/{conversation}/turns", headers=ana)
    assert own.status_code == 200 and own.json() == []


@pytest.mark.integration
async def test_deactivated_user_loses_access(
    api: AsyncClient, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    user_id = await make_user(db_sessionmaker, "ana@example.com")
    auth = await login(api, "ana@example.com")
    async with db_sessionmaker() as session:
        user = await AuthStore(session).active_user(user_id)
        assert user is not None
        user.is_active = False
        await session.commit()

    assert (await api.get("/auth/me", headers=auth)).status_code == 401
    response = await api.post(
        "/auth/token", json={"email": "ana@example.com", "password": PASSWORD}
    )
    assert response.status_code == 401
