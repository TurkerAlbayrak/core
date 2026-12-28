"""Figures and recent activity of a workspace, for its dashboard."""

from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query

from flowcore.core.deps import SessionDep
from flowcore.core.errors import UnprocessableError
from flowcore.core.responses import Envelope
from flowcore.modules.insights import service
from flowcore.modules.insights.schemas import ActivityOut, OverviewOut
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["insights"])

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]


def get_timezone(
    timezone: Annotated[
        str, Query(max_length=64, description="IANA name; decides where a day starts")
    ] = "UTC",
) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise UnprocessableError("Unknown time zone", code="request.unknown_timezone") from exc


@router.get("/stats/overview")
async def get_overview(
    access: CanRead,
    session: SessionDep,
    timezone: Annotated[ZoneInfo, Depends(get_timezone)],
    days: Annotated[int, Query(ge=1, le=90)] = 7,
) -> Envelope[OverviewOut]:
    """Workflow and execution figures of the last ``days`` days, today included."""
    return Envelope(data=await service.overview(session, access, days=days, timezone=timezone))


@router.get("/activity")
async def list_activity(
    access: CanRead, session: SessionDep, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> Envelope[list[ActivityOut]]:
    """The latest executions and saved workflow versions, newest first."""
    return Envelope(data=await service.activity(session, access, limit=limit))
