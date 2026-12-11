"""Registration, login and token lifecycle (ADR-0009).

The only entry point into the auth module for routers and other modules.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.config import Settings
from flowcore.core.db import new_id
from flowcore.core.errors import ConflictError, UnauthorizedError
from flowcore.core.logging import get_logger
from flowcore.core.security import (
    TokenError,
    TokenExpiredError,
    create_access_token,
    decode_access_token,
    generate_secret,
    hash_password,
    hash_secret,
    password_needs_rehash,
    verify_password,
)
from flowcore.modules.auth import repository
from flowcore.modules.auth.models import RefreshToken, User

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class TokenPair:
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


# --- Users -----------------------------------------------------------------------------


async def register(session: AsyncSession, *, email: str, password: str, display_name: str) -> User:
    if await repository.get_user_by_email(session, email) is not None:
        raise ConflictError("Email is already registered", code="user.email_taken")

    user = User(email=email, password_hash=hash_password(password), display_name=display_name)
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:  # lost a race with a concurrent registration
        await session.rollback()
        raise ConflictError("Email is already registered", code="user.email_taken") from exc
    logger.info("user_registered", user_id=str(user.id))
    return user


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await repository.get_user(session, user_id)


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    return await repository.get_user_by_email(session, email)


async def get_users(session: AsyncSession, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, User]:
    return {user.id: user for user in await repository.get_users(session, user_ids)}


# --- Tokens ----------------------------------------------------------------------------


async def _issue_tokens(
    session: AsyncSession, user: User, settings: Settings, *, family_id: uuid.UUID
) -> TokenPair:
    now = _now()
    access_token, access_expires_at = create_access_token(
        user.id,
        secret=settings.jwt_secret.get_secret_value(),
        ttl_seconds=settings.access_token_ttl_seconds,
        now=now,
    )
    refresh_token = generate_secret()
    refresh_expires_at = now + timedelta(seconds=settings.refresh_token_ttl_seconds)
    session.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_secret(refresh_token),
            family_id=family_id,
            expires_at=refresh_expires_at,
        )
    )
    return TokenPair(access_token, access_expires_at, refresh_token, refresh_expires_at)


async def login(
    session: AsyncSession, settings: Settings, *, email: str, password: str
) -> TokenPair:
    user = await repository.get_user_by_email(session, email)
    # The hash is checked even for unknown emails, and every failure gets the same error,
    # so neither timing nor the response reveals which emails are registered.
    password_ok = verify_password(password, user.password_hash if user else None)
    if user is None or not password_ok or not user.is_active:
        raise UnauthorizedError("Invalid email or password")

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    tokens = await _issue_tokens(session, user, settings, family_id=new_id())
    await session.commit()
    logger.info("user_logged_in", user_id=str(user.id))
    return tokens


async def refresh(session: AsyncSession, settings: Settings, *, refresh_token: str) -> TokenPair:
    """Rotate: revoke the presented token and issue a new pair in the same family."""
    now = _now()
    stored = await repository.get_refresh_token_for_update(session, hash_secret(refresh_token))
    if stored is None:
        raise UnauthorizedError("Invalid refresh token", code="auth.invalid_token")

    if stored.revoked_at is not None:
        # A rotated token came back: someone else holds a copy. End every session that
        # descends from the same login, the legitimate one included.
        await repository.revoke_refresh_family(session, stored.family_id, now)
        await session.commit()
        logger.warning(
            "refresh_token_reused", user_id=str(stored.user_id), family_id=str(stored.family_id)
        )
        raise UnauthorizedError("Refresh token was already used", code="auth.token_reused")

    if stored.expires_at <= now:
        raise UnauthorizedError("Refresh token expired", code="auth.token_expired")

    user = await repository.get_user(session, stored.user_id)
    if user is None or not user.is_active:
        await repository.revoke_refresh_family(session, stored.family_id, now)
        await session.commit()
        raise UnauthorizedError("Invalid refresh token", code="auth.invalid_token")

    stored.revoked_at = now
    tokens = await _issue_tokens(session, user, settings, family_id=stored.family_id)
    await session.commit()
    return tokens


async def logout(session: AsyncSession, *, refresh_token: str) -> None:
    """Revoke the token's whole family. Unknown tokens are ignored: logout is idempotent."""
    stored = await repository.get_refresh_token_for_update(session, hash_secret(refresh_token))
    if stored is None:
        return
    await repository.revoke_refresh_family(session, stored.family_id, _now())
    await session.commit()
    logger.info("user_logged_out", user_id=str(stored.user_id))


async def authenticate_access_token(session: AsyncSession, settings: Settings, token: str) -> User:
    """Resolve a bearer token to an active user or raise 401."""
    try:
        claims = decode_access_token(token, secret=settings.jwt_secret.get_secret_value())
    except TokenExpiredError as exc:
        raise UnauthorizedError("Access token expired", code="auth.token_expired") from exc
    except TokenError as exc:
        raise UnauthorizedError("Invalid access token", code="auth.invalid_token") from exc

    user = await repository.get_user(session, claims.user_id)
    if user is None or not user.is_active:
        raise UnauthorizedError("Invalid access token", code="auth.invalid_token")
    return user
