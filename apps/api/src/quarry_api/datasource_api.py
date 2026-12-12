"""`GET /datasource`: which analytics database the agent queries, with its safety warnings.

The web app shows these warnings in a banner, so a bring-your-own database is never used silently.
"""

import logging
from typing import Literal

import psycopg
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from quarry_api.auth.routes import CurrentPrincipal
from quarry_api.runs import AgentRuntime

logger = logging.getLogger(__name__)

router = APIRouter(tags=["datasource"])


class DataSourceResponse(BaseModel):
    kind: Literal["demo", "external"]
    database: str
    allowed_tables: list[str]
    read_only: bool
    warnings: list[str]
    failures: list[str]


@router.get("/datasource", response_model=DataSourceResponse)
async def datasource(request: Request, _: CurrentPrincipal) -> DataSourceResponse:
    """Describe the analytics source; `read_only=false` means the agent is disabled."""
    runtime: AgentRuntime = request.app.state.agent
    try:
        info = await runtime.datasource()
    except psycopg.Error:
        logger.exception("analytics database could not be inspected")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, detail="Analytics database unavailable"
        ) from None
    return DataSourceResponse(
        kind=info.kind,
        database=info.database,
        allowed_tables=list(info.allowed_tables),
        read_only=info.report.ok,
        warnings=list(info.warnings),
        failures=list(info.report.failures),
    )
