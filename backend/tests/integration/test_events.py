"""HTTP events: one publish starts every active workflow listening to it."""

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from flowcore.core.errors import ConflictError
from flowcore.models import Execution, User, Workflow, Workspace, WorkspaceRole
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.triggers import events
from flowcore.modules.workspaces.service import Access
from tests.engine import Sessions
from tests.factories import make_member, make_user, make_workflow, make_workspace
from tests.integration.conftest import wait_until_blocked

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


def listening_to(event: str) -> dict[str, Any]:
    return {
        "nodes": [
            {"id": "start", "type": "trigger.event", "config": {"event": event}},
            {"id": "shape", "type": "data.transform", "config": {"set": {"seen": True}}},
        ],
        "edges": [{"source": "start", "target": "shape"}],
    }


class RecordingDispatcher:
    def __init__(self) -> None:
        self.submitted: list[uuid.UUID] = []

    async def submit(self, execution_id: uuid.UUID) -> None:
        self.submitted.append(execution_id)


@pytest.fixture
def dispatcher(db_app: FastAPI) -> RecordingDispatcher:
    dispatcher = RecordingDispatcher()
    db_app.dependency_overrides[get_dispatcher] = lambda: dispatcher
    return dispatcher


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


@pytest.fixture
def headers(owner: User, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(owner)


async def listener(
    session: AsyncSession, workspace: Workspace, event: str, *, is_active: bool = True
) -> Workflow:
    workflow, _ = await make_workflow(
        session, workspace, definition=listening_to(event), is_active=is_active
    )
    return workflow


async def test_every_active_listener_gets_an_execution(
    api_client: AsyncClient,
    headers: dict[str, str],
    session: AsyncSession,
    workspace: Workspace,
    dispatcher: RecordingDispatcher,
) -> None:
    first = await listener(session, workspace, "order.created")
    second = await listener(session, workspace, "order.created")
    await listener(session, workspace, "order.created", is_active=False)
    await listener(session, workspace, "order.cancelled")
    elsewhere = await make_workspace(session)
    await listener(session, elsewhere, "order.created")

    response = await api_client.post(
        f"/api/v1/workspaces/{workspace.id}/events/order.created",
        json={"input": {"order": 1}},
        headers=headers,
    )

    assert response.status_code == 202, response.text
    started = response.json()["data"]
    assert sorted(e["workflow_id"] for e in started) == sorted([str(first.id), str(second.id)])
    assert {e["trigger_type"] for e in started} == {"event"}
    assert all(e["input"] == {"order": 1} for e in started)
    assert sorted(map(str, dispatcher.submitted)) == sorted(e["id"] for e in started)


async def test_publishing_again_with_the_same_key_starts_nothing_new(
    api_client: AsyncClient,
    headers: dict[str, str],
    session: AsyncSession,
    workspace: Workspace,
    dispatcher: RecordingDispatcher,
) -> None:
    await listener(session, workspace, "tick")
    url = f"/api/v1/workspaces/{workspace.id}/events/tick"
    key = {"Idempotency-Key": "t-1"}

    first = await api_client.post(url, headers=headers | key)
    again = await api_client.post(url, headers=headers | key)

    assert [e["id"] for e in again.json()["data"]] == [e["id"] for e in first.json()["data"]]
    assert len(first.json()["data"]) == 1


async def test_an_event_without_listeners_starts_nothing(
    api_client: AsyncClient,
    headers: dict[str, str],
    workspace: Workspace,
    dispatcher: RecordingDispatcher,
) -> None:
    response = await api_client.post(
        f"/api/v1/workspaces/{workspace.id}/events/nobody.listens", headers=headers
    )

    assert response.status_code == 202
    assert response.json()["data"] == []


async def test_invalid_names_and_viewers_are_refused(
    api_client: AsyncClient,
    headers: dict[str, str],
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    dispatcher: RecordingDispatcher,
) -> None:
    viewer = auth_headers(await make_member(session, workspace, WorkspaceRole.VIEWER))
    base = f"/api/v1/workspaces/{workspace.id}/events"

    assert (await api_client.post(f"{base}/Bad Name", headers=headers)).status_code == 422
    assert (await api_client.post(f"{base}/tick", headers=viewer)).status_code == 403


async def test_a_publish_that_loses_a_race_returns_the_winners_executions(
    committing_sessions: Sessions, engine: AsyncEngine
) -> None:
    async with committing_sessions() as session, session.begin():
        user = await make_user(session)
        workspace = await make_workspace(session, owner=user)
        await listener(session, workspace, "tick")
        await listener(session, workspace, "tick")
    access = Access(workspace=workspace, role=WorkspaceRole.OWNER, user=user)

    async def publish(session: AsyncSession) -> list[tuple[uuid.UUID, bool]]:
        started = await events.publish(
            session, access, "tick", payload={"n": 1}, idempotency_key="t-1"
        )
        return [(execution.id, created) for execution, created in started]

    async with committing_sessions() as winner, committing_sessions() as loser:
        # Hold the winner just before its commit until the loser waits for its rows.
        commit = winner.commit
        ready, go = asyncio.Event(), asyncio.Event()

        async def commit_later() -> None:
            ready.set()
            await go.wait()
            await commit()

        winner.commit = commit_later  # type: ignore[method-assign]
        first = asyncio.create_task(publish(winner))
        await asyncio.wait_for(ready.wait(), timeout=5)
        second = asyncio.create_task(publish(loser))
        await wait_until_blocked(engine)
        go.set()
        started, repeated = await asyncio.gather(first, second)

    assert [created for _, created in started] == [True, True]
    assert repeated == [(execution_id, False) for execution_id, _ in started]


async def test_a_conflicting_key_starts_no_listener(
    committing_sessions: Sessions,
) -> None:
    async with committing_sessions() as session, session.begin():
        user = await make_user(session)
        workspace = await make_workspace(session, owner=user)
        await listener(session, workspace, "tick")
    access = Access(workspace=workspace, role=WorkspaceRole.OWNER, user=user)
    async with committing_sessions() as session:
        await events.publish(session, access, "tick", payload={"n": 1}, idempotency_key="t-1")
    async with committing_sessions() as session, session.begin():
        # A new listener, recorded before the conflict of the old one is found or after.
        await listener(session, workspace, "tick")

    async with committing_sessions() as session:
        with pytest.raises(ConflictError):
            await events.publish(session, access, "tick", payload={"n": 2}, idempotency_key="t-1")

    async with committing_sessions() as session:
        assert len((await session.scalars(select(Execution))).all()) == 1
