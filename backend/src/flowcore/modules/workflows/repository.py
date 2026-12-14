"""Workflow and version queries. Every workflow query is scoped to one workspace."""

import uuid

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.pagination import CursorParams, Page, paginate
from flowcore.modules.workflows.models import Workflow, WorkflowVersion


def _live_workflows(workspace_id: uuid.UUID) -> Select[Workflow]:
    return select(Workflow).where(
        Workflow.workspace_id == workspace_id, Workflow.deleted_at.is_(None)
    )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_workflows(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    params: CursorParams,
    *,
    is_active: bool | None = None,
    query: str | None = None,
) -> Page[Workflow]:
    statement = _live_workflows(workspace_id)
    if is_active is not None:
        statement = statement.where(Workflow.is_active.is_(is_active))
    if query:
        statement = statement.where(Workflow.name.ilike(f"%{_escape_like(query)}%", escape="\\"))
    return await paginate(session, statement, key=Workflow.id, params=params)


async def get_workflow(
    session: AsyncSession, workspace_id: uuid.UUID, workflow_id: uuid.UUID, *, for_update: bool
) -> Workflow | None:
    statement = _live_workflows(workspace_id).where(Workflow.id == workflow_id)
    if for_update:
        # Serializes saves of one workflow, so version numbers cannot collide.
        statement = statement.with_for_update()
    return await session.scalar(statement)


async def get_version(
    session: AsyncSession, workflow_id: uuid.UUID, version_id: uuid.UUID
) -> WorkflowVersion | None:
    return await session.scalar(
        select(WorkflowVersion).where(
            WorkflowVersion.workflow_id == workflow_id, WorkflowVersion.id == version_id
        )
    )


async def latest_version_number(session: AsyncSession, workflow_id: uuid.UUID, branch: str) -> int:
    number = await session.scalar(
        select(func.max(WorkflowVersion.number)).where(
            WorkflowVersion.workflow_id == workflow_id, WorkflowVersion.branch == branch
        )
    )
    return number or 0


async def list_versions(
    session: AsyncSession, workflow_id: uuid.UUID, params: CursorParams, *, branch: str | None
) -> Page[WorkflowVersion]:
    statement = select(WorkflowVersion).where(WorkflowVersion.workflow_id == workflow_id)
    if branch is not None:
        statement = statement.where(WorkflowVersion.branch == branch)
    return await paginate(session, statement, key=WorkflowVersion.id, params=params)
