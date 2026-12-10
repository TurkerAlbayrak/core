"""Cursor pagination against PostgreSQL, directly and through the HTTP layer."""

import uuid

import pytest
from fastapi import APIRouter, FastAPI
from httpx2 import AsyncClient
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.pagination import CursorParams, paginate
from flowcore.core.responses import Envelope, Meta
from flowcore.models import Workspace
from tests.factories import make_workspace

pytestmark = pytest.mark.integration


async def _make_workspaces(session: AsyncSession, count: int) -> list[uuid.UUID]:
    return [(await make_workspace(session, name="paged")).id for _ in range(count)]


async def test_pages_cover_every_row_once_newest_first(session: AsyncSession) -> None:
    created = await _make_workspaces(session, 5)
    statement = select(Workspace).where(Workspace.name == "paged")

    seen: list[uuid.UUID] = []
    page_sizes: list[int] = []
    cursor: str | None = None
    while True:
        page = await paginate(
            session, statement, key=Workspace.id, params=CursorParams(limit=2, cursor=cursor)
        )
        seen += [workspace.id for workspace in page.items]
        page_sizes.append(len(page.items))
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    assert page_sizes == [2, 2, 1]
    assert seen == list(reversed(created))


async def test_exact_fit_has_no_next_cursor(session: AsyncSession) -> None:
    await _make_workspaces(session, 2)

    page = await paginate(
        session,
        select(Workspace).where(Workspace.name == "paged"),
        key=Workspace.id,
        params=CursorParams(limit=2),
    )

    assert len(page.items) == 2
    assert page.next_cursor is None


class WorkspaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str


@pytest.fixture
def paged_app(db_app: FastAPI) -> FastAPI:
    router = APIRouter()

    @router.get("/test/workspaces")
    async def list_workspaces(session: SessionDep, page: CursorDep) -> Envelope[list[WorkspaceOut]]:
        result = await paginate(
            session,
            select(Workspace).where(Workspace.name == "paged"),
            key=Workspace.id,
            params=page,
        )
        return Envelope(
            data=[WorkspaceOut.model_validate(item) for item in result.items],
            meta=Meta(next_cursor=result.next_cursor),
        )

    db_app.include_router(router)
    return db_app


@pytest.mark.usefixtures("paged_app")
async def test_http_listing_uses_envelope_and_cursor(
    session: AsyncSession, api_client: AsyncClient
) -> None:
    created = await _make_workspaces(session, 3)

    first = await api_client.get("/test/workspaces", params={"limit": 2})
    body = first.json()
    second = await api_client.get(
        "/test/workspaces", params={"limit": 2, "cursor": body["meta"]["next_cursor"]}
    )

    assert first.status_code == 200
    assert [item["id"] for item in body["data"]] == [str(created[2]), str(created[1])]
    assert first.headers["X-Request-ID"]
    assert second.json() == {
        "data": [{"id": str(created[0]), "name": "paged"}],
        "meta": {"next_cursor": None},
    }


@pytest.mark.usefixtures("paged_app")
async def test_invalid_cursor_is_a_client_error(api_client: AsyncClient) -> None:
    response = await api_client.get("/test/workspaces", params={"cursor": "not-a-cursor"})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "pagination.invalid_cursor"


@pytest.mark.usefixtures("paged_app")
async def test_limit_above_maximum_is_rejected(api_client: AsyncClient) -> None:
    response = await api_client.get("/test/workspaces", params={"limit": 201})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "request.validation_failed"
    assert error["details"][0]["loc"] == ["query", "limit"]
