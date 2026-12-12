"""Async SQLAlchemy engine and sessions for the app DB (read-write, owned by Quarry)."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from quarry_api.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Create the engine lazily: no connection is opened until first use."""
    return create_async_engine(
        settings.app_db_url,
        pool_size=settings.app_db_pool_size,
        pool_pre_ping=True,
        # Keep bound parameters (password and key hashes, questions) out of DB exception
        # messages, which end up in error logs and tracebacks.
        hide_parameters=True,
        connect_args={"timeout": settings.app_db_connect_timeout_s},
    )


async def ping(engine: AsyncEngine) -> bool:
    """Return True if the database answers `SELECT 1`."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # any driver/network error means "not reachable"
        return False
    return True


def get_engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency yielding a session bound to the app engine."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session
