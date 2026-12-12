"""Users and API keys in the app DB. The caller commits."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func, select
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from quarry_api.auth.security import (
    DUMMY_PASSWORD_HASH,
    MIN_PASSWORD_LENGTH,
    generate_api_key,
    hash_api_key,
    hash_password,
    verify_password,
)
from quarry_api.catalog.models import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApiKey(Base):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    prefix: Mapped[str] = mapped_column(String(16))  # first characters, to tell keys apart in a UI
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)  # SHA-256 hex; never the key
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class Principal:
    """The authenticated caller of a request."""

    user_id: uuid.UUID
    email: str
    method: Literal["jwt", "api_key"]


class AuthStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_user(self, email: str, password: str) -> User:
        if len(password) < MIN_PASSWORD_LENGTH:
            raise ValueError(f"password must have at least {MIN_PASSWORD_LENGTH} characters")
        user = User(id=uuid.uuid4(), email=_normalize(email), password_hash=hash_password(password))
        self._session.add(user)
        await self._session.flush()
        return user

    async def authenticate(self, email: str, password: str) -> User | None:
        """The active user with these credentials, or None (same work either way)."""
        user = await self._session.scalar(select(User).where(User.email == _normalize(email)))
        if user is None:
            verify_password(password, DUMMY_PASSWORD_HASH)
            return None
        if not verify_password(password, user.password_hash) or not user.is_active:
            return None
        return user

    async def active_user(self, user_id: uuid.UUID) -> User | None:
        user = await self._session.get(User, user_id)
        return user if user is not None and user.is_active else None

    async def create_api_key(self, user_id: uuid.UUID, name: str) -> tuple[ApiKey, str]:
        """Store a new key's hash; the plaintext key is returned once and never stored."""
        key = generate_api_key()
        row = ApiKey(
            id=uuid.uuid4(), user_id=user_id, name=name, prefix=key[:10], key_hash=hash_api_key(key)
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row, key

    async def user_for_api_key(self, key: str) -> User | None:
        user = await self._session.scalar(
            select(User)
            .join(ApiKey, ApiKey.user_id == User.id)
            .where(ApiKey.key_hash == hash_api_key(key), ApiKey.revoked_at.is_(None))
        )
        return user if user is not None and user.is_active else None

    async def list_api_keys(self, user_id: uuid.UUID) -> list[ApiKey]:
        rows = await self._session.scalars(
            select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at)
        )
        return list(rows.all())

    async def revoke_api_key(self, user_id: uuid.UUID, key_id: uuid.UUID) -> bool:
        """Revoke one of the user's own keys; False if it is not theirs (or does not exist)."""
        row = await self._session.get(ApiKey, key_id)
        if row is None or row.user_id != user_id:
            return False
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            await self._session.flush()
        return True


def _normalize(email: str) -> str:
    return email.strip().lower()
