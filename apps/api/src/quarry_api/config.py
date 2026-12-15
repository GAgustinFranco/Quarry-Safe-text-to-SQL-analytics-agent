"""Application settings loaded from environment variables (and an optional .env file)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

# Repo root .env (apps/api/src/quarry_api/config.py -> repo root), then a local one.
_REPO_ROOT = Path(__file__).resolve().parents[4]
_ENV_FILES = (_REPO_ROOT / ".env", Path(".env"))
# Unquoted lower-case identifiers only: what the validator's allow-list compares against.
_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_$]{0,62}")
DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me"  # noqa: S105 - placeholder, refused in prod


class Settings(BaseSettings):
    """Typed, validated configuration. Unknown env vars are ignored."""

    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    environment: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    app_db_host: str = "localhost"
    app_db_port: int = Field(default=5432, ge=1, le=65535)
    app_db_user: str = "quarry"
    app_db_password: SecretStr = SecretStr("quarry")
    app_db_name: str = "quarry_app"
    app_db_pool_size: int = Field(default=5, ge=1, le=50)
    app_db_connect_timeout_s: float = Field(default=5.0, gt=0, le=60)

    # Analytics DB: the admin user only seeds; the agent connects as the read-only role.
    # "external" = bring-your-own Postgres: the read-only credentials below point at it, the
    # allow-list must be explicit, and the role is verified read-only before the agent uses it.
    analytics_source: Literal["demo", "external"] = "demo"
    # Comma-separated public tables the agent may query (external only; demo uses seed.py's list).
    analytics_allowed_tables: str = ""
    analytics_db_sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = (
        "prefer"
    )
    analytics_db_host: str = "localhost"
    analytics_db_port: int = Field(default=5433, ge=1, le=65535)
    analytics_db_name: str = "quarry_analytics"
    analytics_db_admin_user: str = "analytics_admin"
    analytics_db_admin_password: SecretStr = SecretStr("analytics_admin")
    analytics_db_readonly_user: str = Field(
        default="quarry_readonly", pattern=r"^[a-z_][a-z0-9_]+$"
    )
    analytics_db_readonly_password: SecretStr = SecretStr("quarry_readonly")
    # Per-query execution limits for agent SQL (the role's 15s statement_timeout is the backstop).
    query_timeout_ms: int = Field(default=5_000, ge=100, le=15_000)
    query_max_rows: int = Field(default=1_000, ge=1, le=100_000)
    query_max_result_bytes: int = Field(default=1_000_000, ge=1_000, le=50_000_000)
    # EXPLAIN total cost above which a human must approve the query (typical queries: < 5k).
    approval_cost_threshold: float = Field(default=100_000, gt=0)

    # Embeddings for the schema catalog: deterministic fake (tests/CI) or a local Ollama model.
    embedding_provider: Literal["fake", "ollama"] = "fake"
    embedding_model: str = "nomic-embed-text"
    ollama_base_url: str = "http://localhost:11434"
    ollama_timeout_s: float = Field(default=60.0, gt=0, le=600)

    # LLM provider layer (free tiers only). Model and rate limit default per provider when unset.
    llm_provider: Literal["fake", "ollama", "gemini", "groq"] = "fake"
    llm_model: str | None = None
    llm_timeout_s: float = Field(default=60.0, gt=0, le=600)
    llm_max_retries: int = Field(default=3, ge=0, le=10)
    llm_requests_per_minute: float | None = Field(default=None, gt=0)
    # Per-million-token prices for cost tracking; 0 on free tiers, set them to model a paid plan.
    llm_input_cost_per_mtok: float = Field(default=0.0, ge=0)
    llm_output_cost_per_mtok: float = Field(default=0.0, ge=0)
    gemini_api_key: SecretStr = SecretStr("")
    groq_api_key: SecretStr = SecretStr("")

    # Auth: HS256 signing key for access tokens (the dev default is refused in prod).
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    jwt_ttl_minutes: int = Field(default=60, ge=1, le=24 * 60)

    # Browser origins allowed to call the API cross-origin (comma-separated, exact match), e.g. the
    # Vercel web app. Empty: no CORS headers (the web app's /api rewrite is same-origin).
    cors_origins: str = ""

    # HTTP rate limits (in-process, per instance; see ratelimit.py). Login is keyed by client IP,
    # runs (questions and approvals together) by authenticated user.
    rate_limit_enabled: bool = True
    rate_limit_login: int = Field(default=10, ge=1)
    rate_limit_login_window_s: int = Field(default=300, ge=1)
    rate_limit_runs: int = Field(default=20, ge=1)
    rate_limit_runs_window_s: int = Field(default=600, ge=1)
    # Proxies in front of the API that append to X-Forwarded-For (Render: 1). 0 ignores the header.
    rate_limit_trusted_proxy_hops: int = Field(default=0, ge=0, le=5)

    @model_validator(mode="after")
    def _real_secret_in_prod(self) -> "Settings":
        secret = self.jwt_secret.get_secret_value()
        if self.environment == "prod" and (secret == DEV_JWT_SECRET or len(secret) < 32):
            raise ValueError("JWT_SECRET must be set to a random value of 32+ characters in prod")
        return self

    @model_validator(mode="after")
    def _explicit_allow_list_for_external(self) -> "Settings":
        if self.analytics_source != "external":
            return self
        if not self.external_allowed_tables:
            raise ValueError("ANALYTICS_ALLOWED_TABLES is required when ANALYTICS_SOURCE=external")
        bad = [t for t in self.external_allowed_tables if not _TABLE_NAME.fullmatch(t)]
        if bad:
            raise ValueError(f"invalid table names in ANALYTICS_ALLOWED_TABLES: {bad}")
        return self

    @property
    def external_allowed_tables(self) -> tuple[str, ...]:
        """The parsed ANALYTICS_ALLOWED_TABLES list (lower-cased, unique, in order)."""
        names = (name.strip().lower() for name in self.analytics_allowed_tables.split(","))
        return tuple(dict.fromkeys(name for name in names if name))

    @property
    def allowed_origins(self) -> list[str]:
        """The parsed CORS_ORIGINS list, without trailing slashes ("*" is refused)."""
        origins = (o.strip().rstrip("/") for o in self.cors_origins.split(","))
        return [o for o in dict.fromkeys(origins) if o and o != "*"]

    def analytics_conninfo(self, *, admin: bool = False) -> str:
        """psycopg conninfo for the analytics DB (read-only role unless admin=True)."""
        if admin:
            user, password = self.analytics_db_admin_user, self.analytics_db_admin_password
        else:
            user, password = self.analytics_db_readonly_user, self.analytics_db_readonly_password
        return make_conninfo(
            host=self.analytics_db_host,
            port=self.analytics_db_port,
            dbname=self.analytics_db_name,
            user=user,
            password=password.get_secret_value(),
            connect_timeout=5,
            sslmode=self.analytics_db_sslmode,
        )

    def app_db_conninfo(self) -> str:
        """psycopg conninfo for the app DB (used by the agent's checkpointer)."""
        return make_conninfo(
            host=self.app_db_host,
            port=self.app_db_port,
            dbname=self.app_db_name,
            user=self.app_db_user,
            password=self.app_db_password.get_secret_value(),
            connect_timeout=int(self.app_db_connect_timeout_s),
        )

    @property
    def app_db_url(self) -> URL:
        """Async SQLAlchemy URL for the app DB. A URL object keeps the password masked in repr."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.app_db_user,
            password=self.app_db_password.get_secret_value(),
            host=self.app_db_host,
            port=self.app_db_port,
            database=self.app_db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
