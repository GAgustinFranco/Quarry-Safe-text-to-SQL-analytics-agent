import pytest
from pydantic import SecretStr, ValidationError

from quarry_api.config import Settings

pytestmark = pytest.mark.usefixtures("no_env_file")


def test_settings_load_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_DB_HOST", "db.internal")
    monkeypatch.setenv("APP_DB_PORT", "6543")
    monkeypatch.setenv("APP_DB_PASSWORD", "s3cret")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")

    settings = Settings()

    assert settings.app_db_url.host == "db.internal"
    assert settings.app_db_url.port == 6543
    assert settings.app_db_url.drivername == "postgresql+asyncpg"
    assert settings.log_level == "DEBUG"


def test_secrets_are_not_exposed_in_repr() -> None:
    settings = Settings(app_db_password=SecretStr("s3cret"))

    assert "s3cret" not in repr(settings)
    assert "s3cret" not in repr(settings.app_db_url)


@pytest.mark.parametrize(
    ("var", "value"),
    [("APP_DB_PORT", "not-a-port"), ("APP_DB_PORT", "70000"), ("LOG_LEVEL", "LOUD")],
)
def test_invalid_env_is_rejected(monkeypatch: pytest.MonkeyPatch, var: str, value: str) -> None:
    monkeypatch.setenv(var, value)

    with pytest.raises(ValidationError):
        Settings()
