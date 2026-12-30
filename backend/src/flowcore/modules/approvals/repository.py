"""Database access for approvals, always scoped to a workspace."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.pagination import CursorParams, Page, paginate
from flowcore.modules.auth.models import User
from flowcore.modules.executions.models import Approval, ApprovalStatus, Execution
from flowcore.modules.workflows.models import Workflow


@dataclass(frozen=True, slots=True)
class Names:
    """What a list of approvals shows instead of ids."""

    workflows: dict[uuid.UUID, tuple[uuid.UUID, str]]  # by execution: workflow id and name
    users: dict[uuid.UUID, str]


async def list_approvals(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    params: CursorParams,
    *,
    statuses: Collection[ApprovalStatus],
    execution_id: uuid.UUID | None,
) -> Page[Approval]:
    """Newest first; every status if ``statuses`` is empty."""
    statement = select(Approval).where(Approval.workspace_id == workspace_id)
    if statuses:
        statement = statement.where(Approval.status.in_(statuses))
    if execution_id is not None:
        statement = statement.where(Approval.execution_id == execution_id)
    return await paginate(session, statement, key=Approval.id, params=params)


async def get_approval(
    session: AsyncSession, workspace_id: uuid.UUID, approval_id: uuid.UUID
) -> Approval | None:
    approval: Approval | None = await session.scalar(
        select(Approval).where(Approval.workspace_id == workspace_id, Approval.id == approval_id)
    )
    return approval


async def names(session: AsyncSession, approvals: Collection[Approval]) -> Names:
    workflows = await session.execute(
        select(Execution.id, Workflow.id, Workflow.name)
        .join(Workflow, Workflow.id == Execution.workflow_id)
        .where(Execution.id.in_({approval.execution_id for approval in approvals}))
    )
    users = await session.execute(
        select(User.id, User.display_name).where(
            User.id.in_({a.decided_by for a in approvals if a.decided_by is not None})
        )
    )
    return Names(
        workflows={execution: (workflow, name) for execution, workflow, name in workflows},
        users={row.id: row.display_name for row in users},
    )
