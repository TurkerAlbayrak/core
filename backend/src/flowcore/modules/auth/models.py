"""Identity tables."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, false, true
from sqlalchemy.dialects.postgresql import CITEXT
from sqlalchemy.orm import Mapped, mapped_column

from flowcore.core.db import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    # citext: uniqueness and lookups are case-insensitive without lower() everywhere.
    email: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str]
    display_name: Mapped[str]
    is_active: Mapped[bool] = mapped_column(default=True, server_default=true())
    # Sees and runs the whole installation (/api/v1/system/...), not a workspace role.
    # Granted only in the database: UPDATE users SET is_platform_admin = true WHERE ...
    is_platform_admin: Mapped[bool] = mapped_column(default=False, server_default=false())


class RefreshToken(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One issued refresh token (ADR-0009).

    Only the SHA-256 hash is stored. Every refresh revokes the presented token and issues a
    new one in the same family; presenting an already revoked token means it leaked, so
    the whole family is revoked.
    """

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(unique=True)
    family_id: Mapped[uuid.UUID] = mapped_column(index=True)
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
