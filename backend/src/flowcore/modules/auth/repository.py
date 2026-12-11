"""Queries on users and refresh tokens."""

import uuid
from collections.abc import Iterable
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.modules.auth.models import RefreshToken, User


async def get_user(session: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await session.get(User, user_id)


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    # citext column: the comparison is case-insensitive.
    return await session.scalar(select(User).where(User.email == email))


async def get_users(session: AsyncSession, user_ids: Iterable[uuid.UUID]) -> list[User]:
    ids = list(user_ids)
    if not ids:
        return []
    return list((await session.scalars(select(User).where(User.id.in_(ids)))).all())


async def get_refresh_token_for_update(
    session: AsyncSession, token_hash: str
) -> RefreshToken | None:
    """Lock the row so two concurrent refreshes with one token cannot both succeed."""
    return await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update()
    )


async def revoke_refresh_family(session: AsyncSession, family_id: uuid.UUID, now: datetime) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
