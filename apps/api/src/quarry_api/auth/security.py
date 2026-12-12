"""Credential primitives: password hashing, access tokens (JWT) and API keys.

- Passwords: scrypt (stdlib, memory-hard) with a per-user random salt; constant-time compare.
- Access tokens: short-lived HS256 JWTs (PyJWT); only `HS256` is accepted on decode, so `alg=none`
  or algorithm-confusion tokens are rejected.
- API keys: 256 random bits shown once; only their SHA-256 is stored. A fast hash is enough here
  because the key is high-entropy (no dictionary to brute-force), unlike a password.
"""

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
_JWT_ALGORITHM = "HS256"
_JWT_ISSUER = "quarry"
API_KEY_PREFIX = "qk_"
MIN_PASSWORD_LENGTH = 12


class InvalidToken(Exception):
    pass


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, _SCRYPT_N, _SCRYPT_R, _SCRYPT_P)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = encoded.split("$")
        if scheme != "scrypt":
            return False
        expected = _unb64(digest)
        actual = _scrypt(password, _unb64(salt), int(n), int(r), int(p))
    except ValueError:  # malformed hash (binascii.Error is a ValueError too)
        return False
    return hmac.compare_digest(actual, expected)


def create_access_token(
    user_id: uuid.UUID, secret: str, ttl: timedelta, *, now: datetime | None = None
) -> str:
    issued = now or datetime.now(UTC)
    claims = {"sub": str(user_id), "iss": _JWT_ISSUER, "iat": issued, "exp": issued + ttl}
    return jwt.encode(claims, secret, algorithm=_JWT_ALGORITHM)


def decode_access_token(token: str, secret: str) -> uuid.UUID:
    """Return the user id of a valid, unexpired token; raise InvalidToken otherwise."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[_JWT_ALGORITHM],
            issuer=_JWT_ISSUER,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        return uuid.UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError) as exc:
        raise InvalidToken(type(exc).__name__) from None


def generate_api_key() -> str:
    return API_KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# Verified against when the user does not exist, so login timing does not reveal valid emails.
DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))
