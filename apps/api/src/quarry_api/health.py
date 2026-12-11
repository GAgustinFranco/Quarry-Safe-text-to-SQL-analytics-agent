"""Health check: reports whether the app DB is reachable."""

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel

from quarry_api.db import ping

DbProbe = Callable[[], Awaitable[bool]]

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    app_db: Literal["ok", "unavailable"]


def get_db_probe(request: Request) -> DbProbe:
    """Dependency returning a probe for the app DB (overridable in tests)."""
    engine = request.app.state.engine
    return lambda: ping(engine)


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": HealthResponse}},
)
async def health(
    response: Response, probe: Annotated[DbProbe, Depends(get_db_probe)]
) -> HealthResponse:
    """Return 200 when the app DB answers, 503 otherwise."""
    if await probe():
        return HealthResponse(status="ok", app_db="ok")
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(status="degraded", app_db="unavailable")
