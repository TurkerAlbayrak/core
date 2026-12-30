"""Listing and deciding the approvals of a workspace.

The questions are asked, and the executions moved on, by the engine (orchestrator.py).
"""

import uuid
from collections.abc import Collection

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import NotFoundError
from flowcore.core.pagination import CursorParams, Page
from flowcore.modules.approvals import repository
from flowcore.modules.executions.models import Approval, ApprovalStatus
from flowcore.modules.executions.service import Dispatcher
from flowcore.modules.executions.tasks import Decision
from flowcore.modules.workspaces.service import Access


async def list_approvals(
    session: AsyncSession,
    access: Access,
    params: CursorParams,
    *,
    statuses: Collection[ApprovalStatus],
    execution_id: uuid.UUID | None,
) -> Page[Approval]:
    return await repository.list_approvals(
        session, access.workspace.id, params, statuses=statuses, execution_id=execution_id
    )


async def decide(
    session: AsyncSession,
    access: Access,
    approval_id: uuid.UUID,
    *,
    approved: bool,
    comment: str | None,
    dispatcher: Dispatcher,
) -> Approval:
    """Approve or reject; the execution goes on in the background."""
    approval = await repository.get_approval(session, access.workspace.id, approval_id)
    if approval is None:
        raise NotFoundError("Approval not found", code="approval.not_found")
    decision = Decision(approved=approved, actor_id=access.actor_id, comment=comment)
    await dispatcher.decide(approval.execution_id, approval.id, decision)
    await session.refresh(approval)
    return approval
