"""Registration, login, token refresh and logout."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, Response, status

from flowcore.config import Environment, Settings
from flowcore.core.deps import SessionDep, SettingsDep
from flowcore.core.errors import UnauthorizedError
from flowcore.core.responses import Envelope
from flowcore.modules.auth import service
from flowcore.modules.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

REFRESH_COOKIE = "flowcore_refresh"
# The cookie is only sent to the auth endpoints, never with ordinary API calls.
REFRESH_COOKIE_PATH = "/api/v1/auth"

RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]


def _token_response(
    tokens: service.TokenPair, response: Response, settings: Settings
) -> TokenResponse:
    now = datetime.now(UTC)
    refresh_expires_in = int((tokens.refresh_expires_at - now).total_seconds())
    # The refresh token lives only in this cookie, where scripts cannot read it (ADR-0009).
    response.set_cookie(
        REFRESH_COOKIE,
        tokens.refresh_token,
        max_age=refresh_expires_in,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.environment is Environment.PRODUCTION,
        samesite="strict",
    )
    return TokenResponse(
        access_token=tokens.access_token,
        expires_in=int((tokens.access_expires_at - now).total_seconds()),
        refresh_expires_in=refresh_expires_in,
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, session: SessionDep) -> Envelope[UserOut]:
    """Create an account. Create or join a workspace afterwards to start working."""
    user = await service.register(
        session, email=body.email, password=body.password, display_name=body.display_name
    )
    return Envelope(data=UserOut.model_validate(user))


@router.post("/login")
async def login(
    body: LoginRequest, response: Response, session: SessionDep, settings: SettingsDep
) -> Envelope[TokenResponse]:
    tokens = await service.login(session, settings, email=body.email, password=body.password)
    return Envelope(data=_token_response(tokens, response, settings))


@router.post("/refresh")
async def refresh(
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    refresh_token: RefreshCookie = None,
) -> Envelope[TokenResponse]:
    """Exchange the refresh cookie for a new pair. The old refresh token stops working."""
    if not refresh_token:
        raise UnauthorizedError("Refresh token required", code="auth.invalid_token")
    tokens = await service.refresh(session, settings, refresh_token=refresh_token)
    return Envelope(data=_token_response(tokens, response, settings))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    session: SessionDep,
    refresh_token: RefreshCookie = None,
) -> None:
    """End the session: every refresh token from the same login is revoked."""
    if refresh_token:
        await service.logout(session, refresh_token=refresh_token)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
