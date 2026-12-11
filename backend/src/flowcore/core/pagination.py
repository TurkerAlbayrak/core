"""Keyset (cursor) pagination over UUIDv7 primary keys.

UUIDv7 ids are time-ordered, so ordering by id gives newest-first lists without a
separate timestamp column, and ``WHERE id < :cursor`` stays fast and stable while new
rows are inserted (unlike OFFSET).
"""

import base64
import binascii
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from flowcore.core.errors import BadRequestError

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


@dataclass(frozen=True, slots=True)
class CursorParams:
    limit: int = DEFAULT_LIMIT
    cursor: str | None = None


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    next_cursor: str | None


def encode_cursor(value: uuid.UUID) -> str:
    """Opaque, URL-safe token. Clients must not rely on its contents."""
    return base64.urlsafe_b64encode(value.bytes).rstrip(b"=").decode()


def decode_cursor(token: str) -> uuid.UUID:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        return uuid.UUID(bytes=raw)
    except (binascii.Error, ValueError) as exc:
        raise BadRequestError(
            "Invalid pagination cursor", code="pagination.invalid_cursor"
        ) from exc


async def paginate[T](
    session: AsyncSession,
    statement: Select[T],
    *,
    key: InstrumentedAttribute[uuid.UUID],
    params: CursorParams,
) -> Page[T]:
    """Return one page of ``statement`` ordered by ``key`` descending (newest first).

    ``statement`` must select a single ORM entity whose ``key`` attribute is its UUIDv7 id.
    """
    if params.cursor is not None:
        statement = statement.where(key < decode_cursor(params.cursor))
    # Fetch one extra row to learn whether another page exists without a COUNT query.
    statement = statement.order_by(key.desc()).limit(params.limit + 1)
    rows = list((await session.scalars(statement)).all())

    items = rows[: params.limit]
    next_cursor = None
    if len(rows) > params.limit:
        last: Any = items[-1]
        next_cursor = encode_cursor(getattr(last, key.key))
    return Page(items=items, next_cursor=next_cursor)
