import asyncio
import sys
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

import quarry_api.audit  # noqa: F401  (registers audit_log on Base.metadata)
import quarry_api.conversations  # noqa: F401  (registers users, api_keys, conversations)
from quarry_api.catalog.models import Base
from quarry_api.config import Settings
from quarry_api.db import create_engine, ping
from quarry_api.main import create_app

APP_DB_TABLES = ("users", "api_keys", "conversations", "conversation_turns", "audit_log")

if sys.platform == "win32":
    # psycopg's async connections (LangGraph's Postgres checkpointer) need a selector loop.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture
def no_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore any local .env so tests only see explicit values and env vars."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture
def settings(no_env_file: None) -> Settings:
    # Port 1 is never a Postgres server, so the real DB probe fails fast.
    # Rate limiting off: tests that need it enable it explicitly (test_ratelimit.py).
    return Settings(
        environment="test", app_db_port=1, app_db_connect_timeout_s=1, rate_limit_enabled=False
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def app_db_conn() -> AsyncIterator[AsyncConnection]:
    """A real app DB connection inside a transaction that is rolled back (skip if unreachable)."""
    engine = create_engine(Settings(environment="test", app_db_connect_timeout_s=2))
    if not await ping(engine):
        await engine.dispose()
        pytest.skip("app DB not reachable (run `docker compose up -d app-db`)")
    async with engine.connect() as conn:
        transaction = await conn.begin()
        tables = [Base.metadata.tables[name] for name in APP_DB_TABLES]
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
        yield conn
        await transaction.rollback()
    await engine.dispose()


@pytest.fixture
def db_sessionmaker(app_db_conn: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Sessions whose commits only release a savepoint of the rolled-back test transaction."""
    return async_sessionmaker(
        bind=app_db_conn, join_transaction_mode="create_savepoint", expire_on_commit=False
    )


@pytest.fixture
async def db_session(
    db_sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with db_sessionmaker() as session:
        yield session
