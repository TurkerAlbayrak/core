"""Database access for executions. Listing and lookup queries are scoped to a workspace."""

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.pagination import CursorParams, Page, paginate
from flowcore.modules.executions.models import (
    DeadLetter,
    DeadLetterStatus,
    Execution,
    NodeRun,
)
from flowcore.modules.executions.state import ExecutionStatus


async def lock_execution(session: AsyncSession, execution_id: uuid.UUID) -> Execution | None:
    """Load an execution with ``SELECT … FOR UPDATE`` (ADR-0006).

    Whoever holds the lock is the only writer of that execution until its transaction
    ends; others wait, then see the committed state. ``populate_existing`` replaces any
    stale copy already in the session with the row as it is now.
    """
    statement = (
        select(Execution)
        .where(Execution.id == execution_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    execution: Execution | None = await session.scalar(statement)
    return execution


async def list_node_runs(session: AsyncSession, execution_id: uuid.UUID) -> list[NodeRun]:
    """Every attempt of every node, in creation order."""
    statement = select(NodeRun).where(NodeRun.execution_id == execution_id).order_by(NodeRun.id)
    return list((await session.scalars(statement)).all())


async def get_node_run(
    session: AsyncSession, execution_id: uuid.UUID, node_id: str, attempt: int
) -> NodeRun | None:
    run: NodeRun | None = await session.scalar(
        select(NodeRun).where(
            NodeRun.execution_id == execution_id,
            NodeRun.node_id == node_id,
            NodeRun.attempt == attempt,
        )
    )
    return run


async def get_execution(
    session: AsyncSession, workspace_id: uuid.UUID, execution_id: uuid.UUID
) -> Execution | None:
    execution: Execution | None = await session.scalar(
        select(Execution).where(
            Execution.workspace_id == workspace_id, Execution.id == execution_id
        )
    )
    return execution


async def get_by_idempotency_key(
    session: AsyncSession, workspace_id: uuid.UUID, key: str
) -> Execution | None:
    execution: Execution | None = await session.scalar(
        select(Execution).where(
            Execution.workspace_id == workspace_id, Execution.idempotency_key == key
        )
    )
    return execution


async def list_executions(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    params: CursorParams,
    *,
    workflow_id: uuid.UUID | None = None,
    status: ExecutionStatus | None = None,
) -> Page[Execution]:
    """Newest first."""
    statement = select(Execution).where(Execution.workspace_id == workspace_id)
    if workflow_id is not None:
        statement = statement.where(Execution.workflow_id == workflow_id)
    if status is not None:
        statement = statement.where(Execution.status == status)
    return await paginate(session, statement, key=Execution.id, params=params)


async def list_dead_letters(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    params: CursorParams,
    *,
    status: DeadLetterStatus,
) -> Page[DeadLetter]:
    """Newest first."""
    statement = select(DeadLetter).where(
        DeadLetter.workspace_id == workspace_id, DeadLetter.status == status
    )
    return await paginate(session, statement, key=DeadLetter.id, params=params)


async def get_dead_letter(
    session: AsyncSession, workspace_id: uuid.UUID, dead_letter_id: uuid.UUID
) -> DeadLetter | None:
    letter: DeadLetter | None = await session.scalar(
        select(DeadLetter).where(
            DeadLetter.workspace_id == workspace_id, DeadLetter.id == dead_letter_id
        )
    )
    return letter


async def close_dead_letter(
    session: AsyncSession, workspace_id: uuid.UUID, dead_letter_id: uuid.UUID, now: datetime
) -> bool:
    """Close an entry if it is still open; ``False`` if it was dealt with meanwhile."""
    closed = await session.scalar(
        update(DeadLetter)
        .where(
            DeadLetter.workspace_id == workspace_id,
            DeadLetter.id == dead_letter_id,
            DeadLetter.status == DeadLetterStatus.OPEN,
        )
        .values(status=DeadLetterStatus.CLOSED, resolved_at=now)
        .returning(DeadLetter.id)
    )
    return closed is not None


async def resolve_dead_letters(
    session: AsyncSession, execution_id: uuid.UUID, status: DeadLetterStatus, now: datetime
) -> None:
    """Mark every open entry of an execution as dealt with."""
    await session.execute(
        update(DeadLetter)
        .where(DeadLetter.execution_id == execution_id, DeadLetter.status == DeadLetterStatus.OPEN)
        .values(status=status, resolved_at=now)
    )
