"""Schedules of a workflow (06-api.md, Trigger)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from flowcore.core.deps import SessionDep
from flowcore.core.responses import Envelope
from flowcore.modules.triggers import service
from flowcore.modules.triggers.schemas import ScheduleCreate, ScheduleOut, ScheduleUpdate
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
