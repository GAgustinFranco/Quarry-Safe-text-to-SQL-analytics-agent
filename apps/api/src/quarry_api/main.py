"""FastAPI app factory. Run with `uv run python -m quarry_api.serve` (selector loop on Windows)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker

from quarry_api import __version__
from quarry_api.auth.routes import router as auth_router
from quarry_api.config import Settings, get_settings
from quarry_api.conversations import router as conversations_router
from quarry_api.datasource_api import router as datasource_router
from quarry_api.db import create_engine
from quarry_api.health import router as health_router
from quarry_api.logging_config import configure_logging
from quarry_api.middleware import request_context_middleware
from quarry_api.ratelimit import RateLimits
from quarry_api.runs import AgentRuntime
from quarry_api.runs import router as runs_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    yield
    await app.state.agent.aclose()
    await app.state.engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Quarry API",
        version=__version__,
        description="Ask your database in plain English. Safely.",
        lifespan=lifespan,
    )
    engine = create_engine(settings)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    app.state.agent = AgentRuntime(settings, app.state.sessionmaker)
    app.state.rate_limits = RateLimits.from_settings(settings)

    app.middleware("http")(request_context_middleware)
    if settings.allowed_origins:
        # Bearer tokens, no cookies: credentials stay off. Added last, so it wraps error responses.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.allowed_origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
            max_age=600,
        )
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(conversations_router)
    app.include_router(runs_router)
    app.include_router(datasource_router)
    return app
