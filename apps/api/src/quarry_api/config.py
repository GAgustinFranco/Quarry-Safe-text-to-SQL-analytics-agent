"""Application settings loaded from environment variables (and an optional .env file)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

# Repo root .env (apps/api/src/quarry_api/config.py -> repo root), then a local one.
_REPO_ROOT = Path(__file__).resolve().parents[4]
_ENV_FILES = (_REPO_ROOT / ".env", Path(".env"))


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

    # Embeddings for the schema catalog: deterministic fake (tests/CI) or a local Ollama model.
    embedding_provider: Literal["fake", "ollama"] = "fake"
    embedding_model: str = "nomic-embed-text"
    ollama_base_url: str = "http://localhost:11434"
    ollama_timeout_s: float = Field(default=60.0, gt=0, le=600)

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
