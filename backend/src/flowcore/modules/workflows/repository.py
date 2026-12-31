"""Workflow and version queries. Every workflow query is scoped to one workspace."""

import uuid

from sqlalchemy import Select, and_, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.pagination import CursorParams, Page, paginate
from flowcore.modules.workflows.models import (
    Workflow,
    WorkflowEnv,
    WorkflowEnvironment,
    WorkflowVersion,
)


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


async def branch_head(
    session: AsyncSession, workflow_id: uuid.UUID, branch: str
) -> WorkflowVersion | None:
    """The newest version of a branch; ``None`` if there is no such branch."""
    return await session.scalar(
        select(WorkflowVersion)
        .where(WorkflowVersion.workflow_id == workflow_id, WorkflowVersion.branch == branch)
        .order_by(WorkflowVersion.number.desc())
        .limit(1)
    )


async def list_branch_heads(session: AsyncSession, workflow_id: uuid.UUID) -> list[WorkflowVersion]:
    """The newest version of every branch, by branch name."""
    result = await session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.workflow_id == workflow_id)
        .ext(distinct_on(WorkflowVersion.branch))
        .order_by(WorkflowVersion.branch, WorkflowVersion.number.desc())
    )
    return list(result.all())


async def list_environments(
    session: AsyncSession, workflow_id: uuid.UUID
) -> dict[WorkflowEnv, tuple[WorkflowEnvironment, WorkflowVersion]]:
    """The environments that have a version."""
    rows = await session.execute(
        select(WorkflowEnvironment, WorkflowVersion)
        .join(WorkflowVersion, WorkflowVersion.id == WorkflowEnvironment.version_id)
        .where(WorkflowEnvironment.workflow_id == workflow_id)
    )
    return {environment.env: (environment, version) for environment, version in rows}


def live_versions() -> Select[WorkflowVersion]:
    """What triggers run: for each active workflow, its production version, or its active
    version while nothing is assigned to production."""
    return (
        select(WorkflowVersion)
        .join(Workflow, Workflow.id == WorkflowVersion.workflow_id)
        .outerjoin(
            WorkflowEnvironment,
            and_(
                WorkflowEnvironment.workflow_id == Workflow.id,
                WorkflowEnvironment.env == WorkflowEnv.PRODUCTION,
            ),
        )
        .where(
            Workflow.is_active,
            Workflow.deleted_at.is_(None),
            WorkflowVersion.id
            == func.coalesce(WorkflowEnvironment.version_id, Workflow.active_version_id),
        )
    )


async def list_versions(
    session: AsyncSession, workflow_id: uuid.UUID, params: CursorParams, *, branch: str | None
) -> Page[WorkflowVersion]:
    statement = select(WorkflowVersion).where(WorkflowVersion.workflow_id == workflow_id)
    if branch is not None:
        statement = statement.where(WorkflowVersion.branch == branch)
    return await paginate(session, statement, key=WorkflowVersion.id, params=params)
