"""FastAPI dependencies shared by all routers."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.pagination import DEFAULT_LIMIT, MAX_LIMIT, CursorParams


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request. Services commit explicitly; anything uncommitted is rolled
    back when the session closes."""
    sessionmaker: async_sessionmaker[AsyncSession] = request.app.state.sessionmaker
    async with sessionmaker() as session:
        yield session


def cursor_params(
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=64)] = None,
) -> CursorParams:
    return CursorParams(limit=limit, cursor=cursor)


SessionDep = Annotated[AsyncSession, Depends(get_session)]
CursorDep = Annotated[CursorParams, Depends(cursor_params)]
