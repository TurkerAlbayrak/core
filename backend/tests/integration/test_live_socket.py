"""The WebSocket that streams live events: protocol, authorization and its expiry."""

import asyncio
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import delete
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from flowcore.config import Environment, Settings
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import User, Workspace, WorkspaceMember
from flowcore.modules.events import router as live_router
from flowcore.modules.events.bus import EventHub, LiveEvent
from tests.engine import Sessions
from tests.factories import make_user, make_workspace
from tests.workflow_definitions import simple_definition

pytestmark = pytest.mark.integration


@pytest.fixture
def live_app(database_url: str, key_prefix: str) -> FastAPI:
    return create_app(
        Settings(
            _env_file=None,
            environment=Environment.TEST,
            database_url=database_url,
            queue_prefix=key_prefix,
        )
    )


@pytest.fixture
def live_client(live_app: FastAPI) -> Iterator[TestClient]:
    """Runs the app, engine and hub included, in its own event loop."""
    with TestClient(live_app) as client:
        # A client that connects earlier misses events and gets a resync instead.
        assert client.portal is not None
        client.portal.call(live_app.state.event_hub.listening.wait)
        yield client


@pytest.fixture
async def member(committing_sessions: Sessions) -> tuple[Workspace, User]:
    async with committing_sessions() as session, session.begin():
        user = await make_user(session)
        workspace = await make_workspace(session, owner=user)
    return workspace, user


def token_for(app: FastAPI, user: User, ttl_seconds: int = 60) -> str:
    settings: Settings = app.state.settings
    token, _ = create_access_token(
        user.id, secret=settings.jwt_secret.get_secret_value(), ttl_seconds=ttl_seconds
    )
    return token


def url_of(workspace_id: uuid.UUID) -> str:
    return f"/api/v1/workspaces/{workspace_id}/ws"


def close_code(socket: WebSocketTestSession) -> int:
    try:
        while True:
            socket.receive_json()
    except WebSocketDisconnect as closed:
        return closed.code


def next_event(socket: WebSocketTestSession) -> dict[str, Any]:
    event: dict[str, Any] = socket.receive_json()
    return event


def test_a_member_sees_an_execution_live(
    live_app: FastAPI, live_client: TestClient, member: tuple[Workspace, User]
) -> None:
    workspace, user = member
    token = token_for(live_app, user)
    headers = {"Authorization": f"Bearer {token}"}
    base = f"/api/v1/workspaces/{workspace.id}"
    body = {"name": "Orders", "definition": simple_definition(7)}
    workflow = live_client.post(f"{base}/workflows", json=body, headers=headers).json()["data"]

    with live_client.websocket_connect(url_of(workspace.id)) as socket:
        socket.send_json({"type": "auth", "token": token})
        assert socket.receive_json() == {"type": "ready"}
        started = live_client.post(
            f"{base}/workflows/{workflow['id']}/execute", headers=headers
        ).json()["data"]
        seen = [next_event(socket)]
        while seen[-1]["type"] != "execution.succeeded":
            seen.append(next_event(socket))

        assert {event["execution_id"] for event in seen} == {started["id"]}
        assert {"node.running", "node.succeeded"} <= {event["type"] for event in seen}


def test_a_client_can_follow_one_execution(
    live_app: FastAPI, live_client: TestClient, member: tuple[Workspace, User]
) -> None:
    workspace, user = member
    hub: EventHub = live_app.state.event_hub
    followed, other = uuid.uuid4(), uuid.uuid4()

    async def announce(execution_id: uuid.UUID) -> None:
        event = LiveEvent(
            type="execution.running",
            execution_id=execution_id,
            workflow_id=uuid.uuid4(),
            at="2026-12-28T09:00:00Z",
        )
        hub._deliver(f"{hub._prefix}:events:{workspace.id}", event.model_dump_json())

    async def following() -> bool:
        return any(s.execution_id == followed for s in hub._subscriptions[workspace.id])

    assert live_client.portal is not None
    with live_client.websocket_connect(url_of(workspace.id)) as socket:
        socket.send_json({"type": "auth", "token": token_for(live_app, user)})
        assert socket.receive_json() == {"type": "ready"}
        socket.send_json({"type": "subscribe", "execution_id": str(followed)})
        while not live_client.portal.call(following):
            pass
        live_client.portal.call(announce, other)
        live_client.portal.call(announce, followed)
        assert next_event(socket)["execution_id"] == str(followed)


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ({"type": "auth", "token": "nonsense"}, 4401),
        ({"type": "subscribe", "execution_id": None}, 4401),
        ({"type": "unknown"}, 4400),
    ],
)
def test_a_connection_must_authenticate_first(
    live_client: TestClient, member: tuple[Workspace, User], message: dict[str, Any], code: int
) -> None:
    with live_client.websocket_connect(url_of(member[0].id)) as socket:
        socket.send_json(message)
        assert close_code(socket) == code


def test_a_silent_connection_is_closed(
    live_client: TestClient, member: tuple[Workspace, User], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_router, "AUTH_TIMEOUT_SECONDS", 0.05)
    with live_client.websocket_connect(url_of(member[0].id)) as socket:
        assert close_code(socket) == 4401


async def test_another_workspace_does_not_exist_for_the_caller(
    live_app: FastAPI,
    live_client: TestClient,
    member: tuple[Workspace, User],
    committing_sessions: Sessions,
) -> None:
    async with committing_sessions() as session, session.begin():
        foreign = await make_workspace(session)

    def connect() -> int:
        with live_client.websocket_connect(url_of(foreign.id)) as socket:
            socket.send_json({"type": "auth", "token": token_for(live_app, member[1])})
            return close_code(socket)

    assert await asyncio.to_thread(connect) == 4404


async def test_a_removed_member_stops_receiving(
    live_app: FastAPI,
    live_client: TestClient,
    member: tuple[Workspace, User],
    committing_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_router, "ACCESS_CHECK_SECONDS", 0.05)
    workspace, user = member
    ready = asyncio.Event()
    loop = asyncio.get_running_loop()

    def connect() -> int:
        with live_client.websocket_connect(url_of(workspace.id)) as socket:
            socket.send_json({"type": "auth", "token": token_for(live_app, user)})
            assert socket.receive_json() == {"type": "ready"}
            loop.call_soon_threadsafe(ready.set)
            return close_code(socket)

    connection = asyncio.create_task(asyncio.to_thread(connect))
    await ready.wait()
    async with committing_sessions() as session, session.begin():
        await session.execute(delete(WorkspaceMember).where(WorkspaceMember.user_id == user.id))
    async with asyncio.timeout(5):
        assert await connection == 4404


def test_an_expired_token_ends_the_connection(
    live_app: FastAPI,
    live_client: TestClient,
    member: tuple[Workspace, User],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(live_router, "ACCESS_CHECK_SECONDS", 0.2)
    with live_client.websocket_connect(url_of(member[0].id)) as socket:
        socket.send_json({"type": "auth", "token": token_for(live_app, member[1], 2)})
        assert socket.receive_json() == {"type": "ready"}
        assert close_code(socket) == 4401
