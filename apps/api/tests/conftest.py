import asyncio
import sys
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from quarry_api.config import Settings
from quarry_api.main import create_app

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
    return Settings(environment="test", app_db_port=1, app_db_connect_timeout_s=1)


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
