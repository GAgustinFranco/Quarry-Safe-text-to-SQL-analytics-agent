"""Application settings loaded from environment variables (and an optional .env file)."""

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

    @model_validator(mode="after")
    def _real_secret_in_prod(self) -> "Settings":
        secret = self.jwt_secret.get_secret_value()
        if self.environment == "prod" and (secret == DEV_JWT_SECRET or len(secret) < 32):
            raise ValueError("JWT_SECRET must be set to a random value of 32+ characters in prod")
        return self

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
