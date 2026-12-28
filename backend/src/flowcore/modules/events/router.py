"""The WebSocket that streams a workspace's live events (docs/architecture/06-api.md).

Protocol, all messages JSON:

1. The client sends ``{"type": "auth", "token": "<access token>"}`` first. Browsers cannot
   set headers on a WebSocket, and a token in the URL would end up in access logs.
2. The server answers ``{"type": "ready"}``, then sends events. ``{"type": "resync"}``
   means that events were lost.
3. The client may send ``{"type": "subscribe", "execution_id": "<id>"}`` to receive only
   one execution's events, or ``null`` for all of them again.

The server closes with 4000 + the HTTP status the same problem has in the REST API: 4400
invalid message, 4401 token missing or expired, 4403 / 4404 no access to the workspace.
"""

import asyncio
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from flowcore.core.errors import AppError, BadRequestError, UnauthorizedError
from flowcore.core.logging import get_logger
from flowcore.modules.events.bus import EventHub, Subscription
from flowcore.modules.workspaces import service as workspaces
from flowcore.modules.workspaces.permissions import Permission

logger = get_logger(__name__)

AUTH_TIMEOUT_SECONDS = 10.0
# How long a removed member or an expired token may keep receiving events.
ACCESS_CHECK_SECONDS = 30.0
CLOSE_CODE_BASE = 4000
CLOSE_INTERNAL_ERROR = 1011

router = APIRouter()


class AuthMessage(BaseModel):
    type: Literal["auth"]
    token: str


class SubscribeMessage(BaseModel):
    type: Literal["subscribe"]
    execution_id: uuid.UUID | None


_client_message: TypeAdapter[AuthMessage | SubscribeMessage] = TypeAdapter(
    Annotated[AuthMessage | SubscribeMessage, Field(discriminator="type")]
)


@router.websocket("/api/v1/workspaces/{workspace_id}/ws")
async def live_events(websocket: WebSocket, workspace_id: uuid.UUID) -> None:
    await websocket.accept()
    try:
        await _serve(websocket, workspace_id)
    except WebSocketDisconnect:
        return
    except AppError as exc:
        await websocket.close(CLOSE_CODE_BASE + exc.status_code, exc.code)
    except Exception:
        logger.exception("live_events_failed", workspace_id=str(workspace_id))
        await websocket.close(CLOSE_INTERNAL_ERROR)


async def _serve(websocket: WebSocket, workspace_id: uuid.UUID) -> None:
    token = await _receive_token(websocket)
    await _check_access(websocket, workspace_id, token)
    hub: EventHub = websocket.app.state.event_hub
    with hub.subscribe(workspace_id) as subscription:
        await websocket.send_json({"type": "ready"})
        # None of them returns: the first to raise says why the connection ends.
        tasks = [
            asyncio.create_task(_read(websocket, subscription)),
            asyncio.create_task(_send(websocket, subscription)),
            asyncio.create_task(_keep_checking(websocket, workspace_id, token)),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            # Not gather(): cancelled itself, it would raise a CancelledError of its own that
            # the server's cancel scope does not recognize.
            await asyncio.wait(tasks)
        problems = [task.exception() for task in tasks if not task.cancelled()]
        for problem in problems:
            if problem is not None:
                raise problem


async def _receive(websocket: WebSocket) -> AuthMessage | SubscribeMessage:
    message = await websocket.receive()
    if message["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(message.get("code", 1000))
    try:
        return _client_message.validate_json(message.get("text") or "")
    except ValidationError as exc:
        raise BadRequestError from exc


async def _receive_token(websocket: WebSocket) -> str:
    try:
        async with asyncio.timeout(AUTH_TIMEOUT_SECONDS):
            message = await _receive(websocket)
    except TimeoutError as exc:
        raise UnauthorizedError from exc
    if not isinstance(message, AuthMessage):
        raise UnauthorizedError
    return message.token


async def _check_access(websocket: WebSocket, workspace_id: uuid.UUID, token: str) -> None:
    # A session per check: one held for the whole connection would occupy the pool.
    async with websocket.app.state.sessionmaker() as session:
        await workspaces.resolve_access(
            session,
            websocket.app.state.settings,
            workspace_id=workspace_id,
            permission=Permission.WORKSPACE_READ,
            bearer_token=token,
            api_key=None,
        )


async def _keep_checking(websocket: WebSocket, workspace_id: uuid.UUID, token: str) -> None:
    while True:
        await asyncio.sleep(ACCESS_CHECK_SECONDS)
        await _check_access(websocket, workspace_id, token)


async def _read(websocket: WebSocket, subscription: Subscription) -> None:
    while True:
        message = await _receive(websocket)
        if not isinstance(message, SubscribeMessage):
            raise BadRequestError
        subscription.execution_id = message.execution_id


async def _send(websocket: WebSocket, subscription: Subscription) -> None:
    while True:
        await websocket.send_text(await subscription.next())
