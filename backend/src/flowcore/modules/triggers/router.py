"""Schedules and webhooks of a workflow, and the endpoint webhooks call (06-api.md, Trigger)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status

from flowcore.core.deps import SessionDep
from flowcore.core.errors import AppError
from flowcore.core.responses import Envelope
from flowcore.modules.executions.router import DispatcherDep
from flowcore.modules.executions.schemas import ExecuteRequest, ExecutionOut
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.nodes.builtin.trigger.event import EVENT_NAME_PATTERN
from flowcore.modules.triggers import events, service, webhooks
from flowcore.modules.triggers.models import Webhook
from flowcore.modules.triggers.schemas import (
    ScheduleCreate,
    ScheduleOut,
    ScheduleUpdate,
    WebhookAccepted,
    WebhookCreatedOut,
    WebhookOut,
)
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(
    prefix="/api/v1/workspaces/{workspace_id}/workflows/{workflow_id}", tags=["triggers"]
)

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanWrite = Annotated[Access, Depends(require(Permission.WORKFLOWS_WRITE))]


@router.get("/schedules")
async def list_schedules(
    workflow_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[list[ScheduleOut]]:
    schedules = await service.list_schedules(session, access, workflow_id)
    return Envelope(data=[ScheduleOut.model_validate(schedule) for schedule in schedules])


@router.post("/schedules", status_code=status.HTTP_201_CREATED)
async def create_schedule(
    workflow_id: uuid.UUID, body: ScheduleCreate, access: CanWrite, session: SessionDep
) -> Envelope[ScheduleOut]:
    """Run the workflow on a cron schedule; it runs only while the workflow is active."""
    schedule = await service.create_schedule(session, access, workflow_id, body)
    return Envelope(data=ScheduleOut.model_validate(schedule))


@router.get("/schedules/{schedule_id}")
async def get_schedule(
    workflow_id: uuid.UUID, schedule_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[ScheduleOut]:
    schedule = await service.get_schedule(session, access, workflow_id, schedule_id)
    return Envelope(data=ScheduleOut.model_validate(schedule))


@router.patch("/schedules/{schedule_id}")
async def update_schedule(
    workflow_id: uuid.UUID,
    schedule_id: uuid.UUID,
    body: ScheduleUpdate,
    access: CanWrite,
    session: SessionDep,
) -> Envelope[ScheduleOut]:
    schedule = await service.update_schedule(session, access, workflow_id, schedule_id, body)
    return Envelope(data=ScheduleOut.model_validate(schedule))


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    workflow_id: uuid.UUID, schedule_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> None:
    await service.delete_schedule(session, access, workflow_id, schedule_id)


def _webhook_out[T: WebhookOut](webhook: Webhook, model: type[T]) -> T:
    return model.model_validate(
        {
            "id": webhook.id,
            "workflow_id": webhook.workflow_id,
            "path": f"/hooks/{webhook.path_token}",
            "enabled": webhook.enabled,
            "last_triggered_at": webhook.last_triggered_at,
            "created_at": webhook.created_at,
            "secret": webhook.secret,
        }
    )


@router.get("/webhooks")
async def list_webhooks(
    workflow_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[list[WebhookOut]]:
    found = await webhooks.list_webhooks(session, access, workflow_id)
    return Envelope(data=[_webhook_out(webhook, WebhookOut) for webhook in found])


@router.post("/webhooks", status_code=status.HTTP_201_CREATED)
async def create_webhook(
    workflow_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> Envelope[WebhookCreatedOut]:
    """A URL that starts the workflow; the response holds its signing secret, once."""
    webhook = await webhooks.create_webhook(session, access, workflow_id)
    return Envelope(data=_webhook_out(webhook, WebhookCreatedOut))


@router.delete("/webhooks/{webhook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(
    workflow_id: uuid.UUID, webhook_id: uuid.UUID, access: CanWrite, session: SessionDep
) -> None:
    await webhooks.delete_webhook(session, access, workflow_id, webhook_id)


class PayloadTooLargeError(AppError):
    status_code = status.HTTP_413_CONTENT_TOO_LARGE
    code = "request.too_large"
    message = "Body is larger than 1 MiB"


hooks_router = APIRouter(tags=["triggers"])


@hooks_router.post(
    "/hooks/{path_token}",
    status_code=status.HTTP_202_ACCEPTED,
    openapi_extra={
        "requestBody": {"content": {"application/json": {"schema": {"type": "object"}}}}
    },
)
async def receive_webhook(
    path_token: Annotated[str, Path(max_length=64)],
    request: Request,
    response: Response,
    session: SessionDep,
    dispatcher: DispatcherDep,
    signature: Annotated[
        str | None,
        Header(
            alias="X-FlowCore-Signature",
            description='sha256=<hex HMAC-SHA256 of "{timestamp}.{body}">',
        ),
    ] = None,
    timestamp: Annotated[
        str | None,
        Header(
            alias="X-FlowCore-Timestamp",
            description="Epoch seconds when the request was signed; at most 5 minutes off",
        ),
    ] = None,
    idempotency_key: Annotated[
        str | None,
        Header(
            min_length=1,
            max_length=200,
            description="A redelivery with the same key returns the first execution",
        ),
    ] = None,
) -> Envelope[WebhookAccepted]:
    """Start the workflow with the JSON body as its payload. Needs no login, only the signature."""
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > webhooks.MAX_BODY_BYTES:
        raise PayloadTooLargeError
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > webhooks.MAX_BODY_BYTES:
            raise PayloadTooLargeError
    execution, created = await webhooks.receive(
        session,
        path_token,
        bytes(body),
        timestamp=timestamp,
        signature=signature,
        idempotency_key=idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    if created or execution.status is ExecutionStatus.PENDING:
        await dispatcher.submit(execution.id)
    return Envelope(data=WebhookAccepted(execution_id=execution.id))


events_router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["triggers"])


@events_router.post("/events/{event}", status_code=status.HTTP_202_ACCEPTED)
async def publish_event(
    event: Annotated[str, Path(pattern=EVENT_NAME_PATTERN)],
    access: CanWrite,
    session: SessionDep,
    dispatcher: DispatcherDep,
    body: ExecuteRequest | None = None,
    idempotency_key: Annotated[
        str | None,
        Header(
            min_length=1,
            max_length=200,
            description="Publishing again with the same key returns the same executions",
        ),
    ] = None,
) -> Envelope[list[ExecutionOut]]:
    """Start every active workflow whose Event Trigger listens to ``event``.

    ``input`` is each run's payload. No listener means an empty list, not an error.
    """
    started = await events.publish(
        session,
        access,
        event,
        payload=body.input if body else {},
        idempotency_key=idempotency_key,
    )
    for execution, created in started:
        if created or execution.status is ExecutionStatus.PENDING:
            await dispatcher.submit(execution.id)
    return Envelope(data=[ExecutionOut.model_validate(execution) for execution, _ in started])
