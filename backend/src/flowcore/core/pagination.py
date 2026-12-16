"""Keyset (cursor) pagination over UUIDv7 primary keys.

UUIDv7 ids are time-ordered, so ordering by id gives newest-first lists without a
separate timestamp column, and ``WHERE id < :cursor`` stays fast and stable while new
rows are inserted (unlike OFFSET).
"""

import base64
import binascii
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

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


def _keyset[*Ts](
    statement: Select[*Ts], key: InstrumentedAttribute[uuid.UUID], params: CursorParams
) -> Select[*Ts]:
    if params.cursor is not None:
        statement = statement.where(key < decode_cursor(params.cursor))
    # Fetch one extra row to learn whether another page exists without a COUNT query.
    return statement.order_by(key.desc()).limit(params.limit + 1)


def _page[T](rows: list[T], params: CursorParams, cursor_of: Callable[[T], uuid.UUID]) -> Page[T]:
    items = rows[: params.limit]
    next_cursor = encode_cursor(cursor_of(items[-1])) if len(rows) > params.limit else None
    return Page(items=items, next_cursor=next_cursor)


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
    rows = list((await session.scalars(_keyset(statement, key, params))).all())
    return _page(rows, params, lambda item: cast(uuid.UUID, getattr(item, key.key)))


async def paginate_rows[E, V](
    session: AsyncSession,
    statement: Select[E, V],
    *,
    key: InstrumentedAttribute[uuid.UUID],
    params: CursorParams,
) -> Page[tuple[E, V]]:
    """Like :func:`paginate` for an entity selected together with one extra column.

    ``key`` is the UUIDv7 id of the entity, which must be the first selected element.
    """
    result = await session.execute(_keyset(statement, key, params))
    rows = [(entity, value) for entity, value in result]
    return _page(rows, params, lambda row: cast(uuid.UUID, getattr(row[0], key.key)))
