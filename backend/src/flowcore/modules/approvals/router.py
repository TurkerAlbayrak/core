"""The approvals of a workspace: what waits for a decision, and what was decided."""

import uuid
from collections.abc import Collection
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.approvals import repository, service
from flowcore.modules.approvals.schemas import ApprovalOut, DecisionRequest
from flowcore.modules.executions.models import Approval, ApprovalStatus
from flowcore.modules.executions.router import DispatcherDep
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/approvals", tags=["approvals"])

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanDecide = Annotated[Access, Depends(require(Permission.APPROVALS_DECIDE))]


async def _out(session: AsyncSession, approvals: Collection[Approval]) -> list[ApprovalOut]:
    names = await repository.names(session, approvals)
    out = []
    for approval in approvals:
        workflow_id, workflow_name = names.workflows[approval.execution_id]
        decided_by = approval.decided_by
        out.append(
            ApprovalOut(
                id=approval.id,
                execution_id=approval.execution_id,
                workflow_id=workflow_id,
                workflow_name=workflow_name,
                node_id=approval.node_id,
                attempt=approval.attempt,
                status=approval.status,
                title=approval.title,
                message=approval.message,
                expires_at=approval.expires_at,
                on_timeout=approval.on_timeout,
                decided_by=decided_by,
                decided_by_name=names.users.get(decided_by) if decided_by else None,
                comment=approval.comment,
                created_at=approval.created_at,
                decided_at=approval.decided_at,
            )
        )
    return out


@router.get("")
async def list_approvals(
    access: CanRead,
    session: SessionDep,
    page: CursorDep,
    status: Annotated[
        list[ApprovalStatus] | None, Query(description="Repeat it for several; default all")
    ] = None,
    execution_id: uuid.UUID | None = None,
) -> Envelope[list[ApprovalOut]]:
    """Newest first."""
    result = await service.list_approvals(
        session, access, page, statuses=status or [], execution_id=execution_id
    )
    return Envelope(
        data=await _out(session, result.items), meta=Meta(next_cursor=result.next_cursor)
    )


@router.post("/{approval_id}/approve")
async def approve(
    approval_id: uuid.UUID,
    access: CanDecide,
    session: SessionDep,
    dispatcher: DispatcherDep,
    body: DecisionRequest | None = None,
) -> Envelope[ApprovalOut]:
    """The execution goes on from the node's ``approved`` port."""
    approval = await service.decide(
        session,
        access,
        approval_id,
        approved=True,
        comment=body.comment if body else None,
        dispatcher=dispatcher,
    )
    return Envelope(data=(await _out(session, [approval]))[0])


@router.post("/{approval_id}/reject")
async def reject(
    approval_id: uuid.UUID,
    access: CanDecide,
    session: SessionDep,
    dispatcher: DispatcherDep,
    body: DecisionRequest | None = None,
) -> Envelope[ApprovalOut]:
    """The execution goes on from the ``rejected`` port, or fails if nothing is connected to it."""
    approval = await service.decide(
        session,
        access,
        approval_id,
        approved=False,
        comment=body.comment if body else None,
        dispatcher=dispatcher,
    )
    return Envelope(data=(await _out(session, [approval]))[0])
