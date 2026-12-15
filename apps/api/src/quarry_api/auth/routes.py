"""Login, current user and API key endpoints, plus the `get_principal` dependency.

Every protected endpoint depends on `get_principal`, which accepts either a bearer access token
(`Authorization: Bearer <jwt>`, for the web UI) or an API key (`X-API-Key`, for scripts).
"""

import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Security, status
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from quarry_api.auth.security import InvalidToken, create_access_token, decode_access_token
from quarry_api.auth.store import AuthStore, Principal
from quarry_api.config import Settings
from quarry_api.db import get_session
from quarry_api.ratelimit import limit_login

_bearer = HTTPBearer(auto_error=False, description="Access token from POST /auth/token")
_api_key = APIKeyHeader(name="X-API-Key", auto_error=False, description="Key from /auth/api-keys")

router = APIRouter(prefix="/auth", tags=["auth"])

Session = Annotated[AsyncSession, Depends(get_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _unauthorized() -> HTTPException:
    # One message for every failure: no hint whether the user, key or token was the problem.
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_principal(
    session: Session,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    api_key: Annotated[str | None, Security(_api_key)],
) -> Principal:
    store = AuthStore(session)
    if bearer is not None:
        try:
            secret = settings.jwt_secret.get_secret_value()
            user_id = decode_access_token(bearer.credentials, secret)
        except InvalidToken:
            raise _unauthorized() from None
        user = await store.active_user(user_id)
        if user is not None:
            return Principal(user.id, user.email, "jwt")
    elif api_key:
        user = await store.user_for_api_key(api_key)
        if user is not None:
            return Principal(user.id, user.email, "api_key")
    raise _unauthorized()


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int  # seconds


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    auth_method: str


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ApiKeyInfo(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    created_at: datetime
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyInfo):
    key: str = Field(description="Shown only once; store it securely.")


@router.post("/token", response_model=TokenResponse, dependencies=[Depends(limit_login)])
async def login(
    body: LoginRequest,
    session: Session,
    settings: Annotated[Settings, Depends(get_settings_dep)],
) -> TokenResponse:
    """Exchange email and password for a short-lived access token."""
    user = await AuthStore(session).authenticate(body.email, body.password)
    if user is None:
        raise _unauthorized()
    ttl = timedelta(minutes=settings.jwt_ttl_minutes)
    token = create_access_token(user.id, settings.jwt_secret.get_secret_value(), ttl)
    return TokenResponse(access_token=token, expires_in=int(ttl.total_seconds()))


@router.get("/me", response_model=MeResponse)
async def me(principal: CurrentPrincipal) -> MeResponse:
    return MeResponse(id=principal.user_id, email=principal.email, auth_method=principal.method)


@router.post("/api-keys", response_model=ApiKeyCreated, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    body: ApiKeyCreate, principal: CurrentPrincipal, session: Session
) -> ApiKeyCreated:
    row, key = await AuthStore(session).create_api_key(principal.user_id, body.name)
    await session.commit()
    return ApiKeyCreated(**_info(row).model_dump(), key=key)


@router.get("/api-keys", response_model=list[ApiKeyInfo])
async def list_api_keys(principal: CurrentPrincipal, session: Session) -> list[ApiKeyInfo]:
    return [_info(row) for row in await AuthStore(session).list_api_keys(principal.user_id)]


@router.delete("/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    key_id: uuid.UUID, principal: CurrentPrincipal, session: Session
) -> Response:
    if not await AuthStore(session).revoke_api_key(principal.user_id, key_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="API key not found")
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _info(row: object) -> ApiKeyInfo:
    return ApiKeyInfo.model_validate(row, from_attributes=True)
