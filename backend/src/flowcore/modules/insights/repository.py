"""Read-only queries across workflows and executions, always inside one workspace."""

import uuid
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.modules.auth.models import User
from flowcore.modules.executions.models import Execution
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.workflows.models import Workflow, WorkflowVersion


async def count_workflows(session: AsyncSession, workspace_id: uuid.UUID) -> tuple[int, int]:
    """All workflows and the active ones among them."""
    statement = select(func.count(), func.count().filter(Workflow.is_active)).where(
        Workflow.workspace_id == workspace_id, Workflow.deleted_at.is_(None)
    )
    total, active = (await session.execute(statement)).one()
    return total, active


async def count_executions(
    session: AsyncSession, workspace_id: uuid.UUID, since: datetime, timezone: str
) -> list[tuple[date, ExecutionStatus, int, float]]:
    """``(day, status, count, seconds)`` of the executions created from ``since`` on.

    ``seconds`` is the summed run time of those that have finished.
    """
    day = func.date(func.timezone(timezone, Execution.created_at)).label("day")
    seconds = func.sum(func.extract("epoch", Execution.finished_at - Execution.started_at))
    statement = (
        select(day, Execution.status, func.count(), func.coalesce(seconds, 0))
        .where(Execution.workspace_id == workspace_id, Execution.created_at >= since)
        .group_by(day, Execution.status)
    )
    rows = await session.execute(statement)
    return [(day, status, count, float(total)) for day, status, count, total in rows]


async def latest_executions(
    session: AsyncSession, workspace_id: uuid.UUID, limit: int
) -> list[tuple[Execution, str, str | None]]:
    statement = (
        select(Execution, Workflow.name, User.display_name)
        .join(Workflow, Workflow.id == Execution.workflow_id)
        .outerjoin(User, User.id == Execution.created_by)
        .where(Execution.workspace_id == workspace_id)
        .order_by(Execution.id.desc())
        .limit(limit)
    )
    rows = await session.execute(statement)
    return [(execution, name, actor) for execution, name, actor in rows]


async def latest_versions(
    session: AsyncSession, workspace_id: uuid.UUID, limit: int
) -> list[tuple[uuid.UUID, int, datetime, str, str | None]]:
    statement = (
        select(
            WorkflowVersion.workflow_id,
            WorkflowVersion.number,
            WorkflowVersion.created_at,
            Workflow.name,
            User.display_name,
        )
        .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
        .outerjoin(User, User.id == WorkflowVersion.created_by)
        .where(Workflow.workspace_id == workspace_id, Workflow.deleted_at.is_(None))
        .order_by(WorkflowVersion.id.desc())
        .limit(limit)
    )
    rows = await session.execute(statement)
    return [(workflow_id, number, at, name, actor) for workflow_id, number, at, name, actor in rows]
