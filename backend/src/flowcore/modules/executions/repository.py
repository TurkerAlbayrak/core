"""Database access for executions."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.modules.executions.models import Execution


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
