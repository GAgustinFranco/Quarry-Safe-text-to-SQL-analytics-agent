"""Bring-your-own database: settings, fail-closed runtime and the `/datasource` endpoint (no DB)."""

import uuid

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from quarry_api import runs
from quarry_api.analytics.datasource import (
    EXTERNAL_WARNINGS,
    DataSourceInfo,
    ReadOnlyReport,
    UnsafeDataSource,
    allowed_tables,
)
from quarry_api.analytics.seed import ALLOWED_TABLES
from quarry_api.auth.routes import get_principal
from quarry_api.auth.store import Principal
from quarry_api.config import Settings
from quarry_api.sql.validator import Violation, validate_sql

pytestmark = pytest.mark.usefixtures("no_env_file")

PRINCIPAL = Principal(uuid.uuid4(), "ana@example.com", "jwt")


def _external() -> Settings:
    return Settings(analytics_source="external", analytics_allowed_tables=" Sales, regions,sales ")


def _info(*, failures: tuple[str, ...] = ()) -> DataSourceInfo:
    report = ReadOnlyReport(failures=failures, warnings=("The role has no statement_timeout.",))
    return DataSourceInfo(
        kind="external",
        database="shop",
        allowed_tables=("sales", "regions"),
        report=report,
        warnings=EXTERNAL_WARNINGS + report.warnings,
    )


def test_demo_source_uses_the_seeded_allow_list() -> None:
    assert allowed_tables(Settings()) == ALLOWED_TABLES


def test_external_allow_list_is_parsed_lowercased_and_deduplicated() -> None:
    settings = _external()
    assert allowed_tables(settings) == ("sales", "regions")


def test_external_source_requires_an_explicit_allow_list() -> None:
    with pytest.raises(ValidationError, match="ANALYTICS_ALLOWED_TABLES is required"):
        Settings(analytics_source="external")


@pytest.mark.parametrize("names", ["public.sales", "sales;drop", '"Sales"', "1sales"])
def test_external_allow_list_rejects_non_identifiers(names: str) -> None:
    with pytest.raises(ValidationError, match="invalid table names"):
        Settings(analytics_source="external", analytics_allowed_tables=names)


def test_same_validator_enforces_the_external_allow_list() -> None:
    external = allowed_tables(_external())
    assert validate_sql(
        "SELECT region, sum(amount) FROM sales GROUP BY 1", allowed_tables=external
    ).ok
    verdict = validate_sql("SELECT * FROM orders", allowed_tables=external)
    assert verdict.violation is Violation.TABLE_NOT_ALLOWED


def test_conninfo_carries_the_ssl_mode() -> None:
    settings = Settings(analytics_db_sslmode="require")
    assert "sslmode=require" in settings.analytics_conninfo()


async def test_runtime_fails_closed_on_a_writable_role(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing(settings: Settings) -> DataSourceInfo:
        return _info(failures=("Role has write privileges on: public.sales.",))

    monkeypatch.setattr(runs, "inspect_datasource_async", failing)
    runtime = runs.AgentRuntime(Settings(), async_sessionmaker[AsyncSession]())
    with pytest.raises(UnsafeDataSource, match="write privileges"):
        await runtime.graph()
    assert runtime._graph is None


async def test_datasource_endpoint_shows_warnings_and_failures(
    app: FastAPI, client: AsyncClient
) -> None:
    async def info() -> DataSourceInfo:
        return _info(failures=("Role can CREATE schemas in the database.",))

    app.dependency_overrides[get_principal] = lambda: PRINCIPAL
    app.state.agent.datasource = info
    response = await client.get("/datasource")
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "external"
    assert body["read_only"] is False
    assert body["allowed_tables"] == ["sales", "regions"]
    assert body["warnings"][: len(EXTERNAL_WARNINGS)] == list(EXTERNAL_WARNINGS)
    assert body["failures"] == ["Role can CREATE schemas in the database."]


async def test_datasource_endpoint_requires_auth(client: AsyncClient) -> None:
    assert (await client.get("/datasource")).status_code == 401


async def test_agent_is_disabled_with_a_clear_reason(app: FastAPI, client: AsyncClient) -> None:
    async def unsafe() -> None:
        raise UnsafeDataSource("Role has privileged attributes: SUPERUSER.")

    app.dependency_overrides[get_principal] = lambda: PRINCIPAL
    app.state.agent.graph = unsafe
    response = await client.post("/runs", json={"question": "Revenue by month?"})
    assert response.status_code == 503
    assert "not read-only" in response.json()["detail"]
