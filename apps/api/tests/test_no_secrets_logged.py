"""No secret ever reaches the logs or the audit log, even at DEBUG level.

Drives a whole auth flow (login, failed login, API key create/use/revoke) plus an audited agent
run, then searches every captured log record (raw and JSON-formatted) and every audit row for
the password, tokens, API key, signing secret and stored hashes.
"""

import logging
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from test_agent_graph import GOOD_SQL, draft, run, understood

from quarry_api.agent import AgentState
from quarry_api.audit import AuditContext, AuditEntry, AuditLog, audited_run
from quarry_api.auth import ApiKey, AuthStore, Principal, User
from quarry_api.config import Settings
from quarry_api.db import get_session
from quarry_api.logging_config import JsonFormatter
from quarry_api.main import create_app

pytestmark = pytest.mark.integration

PASSWORD = "s3cret-Passw0rd-never-logged"
WRONG_PASSWORD = "wr0ng-Passw0rd-never-logged"
JWT_SECRET = "jwt-signing-secret-never-logged-0123456789"


@pytest.fixture
async def api(
    no_env_file: None, db_sessionmaker: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    app: FastAPI = create_app(
        Settings(environment="test", log_level="DEBUG", jwt_secret=SecretStr(JWT_SECRET))
    )

    async def session() -> AsyncIterator[AsyncSession]:
        async with db_sessionmaker() as s:
            yield s

    app.dependency_overrides[get_session] = session
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_secrets_never_reach_logs_or_audit_rows(
    api: AsyncClient,
    db_sessionmaker: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)  # root: also enables SQLAlchemy/asyncpg/httpx debug output
    async with db_sessionmaker() as s:
        user = await AuthStore(s).create_user("ana@example.com", PASSWORD)
        await s.commit()

    failed = await api.post("/auth/token", json={"email": user.email, "password": WRONG_PASSWORD})
    login = await api.post("/auth/token", json={"email": user.email, "password": PASSWORD})
    token = login.json()["access_token"]
    bearer = {"Authorization": f"Bearer {token}"}
    created = await api.post("/auth/api-keys", json={"name": "ci"}, headers=bearer)
    key = created.json()["key"]
    me = await api.get("/auth/me", headers={"X-API-Key": key})
    await api.get("/auth/me", headers={"Authorization": f"Bearer {token}x"})  # tampered
    await api.delete(f"/auth/api-keys/{created.json()['id']}", headers=bearer)
    await api.get("/auth/me", headers={"X-API-Key": key})  # revoked
    state, _, _ = await run([understood(), draft(GOOD_SQL), "42 customers."])

    async def answer() -> AgentState:
        return state

    principal = Principal(user.id, user.email, "api_key")
    await audited_run(AuditLog(db_sessionmaker), AuditContext(principal, "question"), answer)

    assert (failed.status_code, login.status_code, me.status_code) == (401, 200, 200)
    stored_user = await db_session.get(User, user.id)
    stored_key = (await db_session.scalars(select(ApiKey))).one()
    assert stored_user is not None and PASSWORD not in stored_user.password_hash
    secrets = {
        "password": PASSWORD,
        "wrong password": WRONG_PASSWORD,
        "access token": token,
        "token signature": token.rsplit(".", 1)[1],
        "api key": key,
        "api key body": key.removeprefix("qk_"),
        "jwt secret": JWT_SECRET,
        "password hash": stored_user.password_hash,
        "api key hash": stored_key.key_hash,
    }

    formatter = JsonFormatter()
    assert caplog.records, "expected log output to inspect"
    logged = "\n".join(
        f"{record.getMessage()}\n{formatter.format(record)}\n{record.__dict__!r}"
        for record in caplog.records
    )
    audit = "\n".join(
        repr({c.name: getattr(row, c.name) for c in AuditEntry.__table__.columns})
        for row in (await db_session.scalars(select(AuditEntry))).all()
    )
    assert audit, "expected an audit row to inspect"
    for name, value in secrets.items():
        assert value not in logged, f"{name} leaked into the logs"
        assert value not in audit, f"{name} leaked into the audit log"


async def test_db_errors_do_not_echo_bound_parameters(db_session: AsyncSession) -> None:
    store = AuthStore(db_session)
    await store.create_user("ana@example.com", PASSWORD)

    with pytest.raises(IntegrityError) as excinfo:
        async with db_session.begin_nested():
            await store.create_user("ana@example.com", PASSWORD)  # duplicate email

    message = str(excinfo.value)
    assert "scrypt$" not in message  # the new user's password hash is not echoed
    assert "ana@example.com" not in message
