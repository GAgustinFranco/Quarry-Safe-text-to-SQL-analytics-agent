import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import SecretStr, ValidationError

from quarry_api.auth.security import (
    API_KEY_PREFIX,
    InvalidToken,
    create_access_token,
    decode_access_token,
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_password,
)
from quarry_api.config import Settings

SECRET = "test-secret-with-at-least-32-characters!"
USER = uuid.UUID("12345678-1234-5678-1234-567812345678")


def test_password_hash_is_salted_and_verifies() -> None:
    first, second = hash_password("correct horse battery"), hash_password("correct horse battery")

    assert first != second  # random salt
    assert "correct horse battery" not in first
    assert verify_password("correct horse battery", first)
    assert not verify_password("wrong horse battery", first)


@pytest.mark.parametrize("encoded", ["", "plain", "bcrypt$1$2$3$4$5", "scrypt$x$8$1$abc$def"])
def test_malformed_password_hash_never_verifies(encoded: str) -> None:
    assert not verify_password("anything", encoded)


def test_access_token_round_trips_the_user_id() -> None:
    token = create_access_token(USER, SECRET, timedelta(minutes=5))

    assert decode_access_token(token, SECRET) == USER


def test_expired_token_is_rejected() -> None:
    past = datetime.now(UTC) - timedelta(hours=2)
    token = create_access_token(USER, SECRET, timedelta(minutes=5), now=past)

    with pytest.raises(InvalidToken):
        decode_access_token(token, SECRET)


def test_token_signed_with_another_secret_is_rejected() -> None:
    token = create_access_token(USER, "another-secret-with-at-least-32-chars!!", timedelta(1))

    with pytest.raises(InvalidToken):
        decode_access_token(token, SECRET)


def test_tampered_token_is_rejected() -> None:
    header, _, signature = create_access_token(USER, SECRET, timedelta(1)).split(".")
    forged_claims = jwt.encode({"sub": str(uuid.uuid4())}, "x" * 32, algorithm="HS256")
    forged = f"{header}.{forged_claims.split('.')[1]}.{signature}"

    with pytest.raises(InvalidToken):
        decode_access_token(forged, SECRET)


def test_unsigned_alg_none_token_is_rejected() -> None:
    now = datetime.now(UTC)
    claims = {"sub": str(USER), "iss": "quarry", "iat": now, "exp": now + timedelta(1)}
    token = jwt.encode(claims, key=None, algorithm="none")

    with pytest.raises(InvalidToken):
        decode_access_token(token, SECRET)


def test_token_without_expiry_is_rejected() -> None:
    claims = {"sub": str(USER), "iss": "quarry", "iat": datetime.now(UTC)}
    token = jwt.encode(claims, SECRET, algorithm="HS256")

    with pytest.raises(InvalidToken):
        decode_access_token(token, SECRET)


def test_api_keys_are_random_and_only_their_hash_is_kept() -> None:
    key, other = generate_api_key(), generate_api_key()

    assert key.startswith(API_KEY_PREFIX) and key != other
    assert len(key) > 40
    digest = hash_api_key(key)
    assert digest == hash_api_key(key) and key not in digest and len(digest) == 64


def test_prod_refuses_the_dev_jwt_secret(no_env_file: None) -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(environment="prod")
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(environment="prod", jwt_secret=SecretStr("short"))

    settings = Settings(environment="prod", jwt_secret=SecretStr(SECRET))
    assert SECRET not in repr(settings)
