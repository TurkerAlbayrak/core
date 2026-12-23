"""HTTP events: one request starts every active workflow listening to the event.

A workflow listens with an ``trigger.event`` node whose ``event`` matches. Publishing
is fan-out: each listener gets its own execution with the same payload. With an
``Idempotency-Key`` a repeated publish returns the executions it started before.
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.logging import get_logger
from flowcore.modules.executions.models import Execution, TriggerType
from flowcore.modules.executions.service import record_execution
from flowcore.modules.workflows.models import Workflow, WorkflowVersion
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)


async def listeners(
    session: AsyncSession, workspace_id: uuid.UUID, event: str
) -> list[WorkflowVersion]:
    """Active versions of active workflows whose event trigger listens to ``event``."""
    listening = {"nodes": [{"type": "trigger.event", "config": {"event": event}}]}
    result = await session.scalars(
        select(WorkflowVersion)
        .join(Workflow, Workflow.active_version_id == WorkflowVersion.id)
        .where(
            Workflow.workspace_id == workspace_id,
            Workflow.is_active,
            Workflow.deleted_at.is_(None),
            # jsonb containment, so the definition is matched inside PostgreSQL.
            WorkflowVersion.definition.contains(listening),
        )
        .order_by(Workflow.id)
    )
    return list(result.all())


async def publish(
    session: AsyncSession,
    access: Access,
    event: str,
    *,
    payload: dict[str, Any],
    idempotency_key: str | None,
) -> list[tuple[Execution, bool]]:
    """Record an execution per listener; each with ``True`` if it is new.

    One transaction: an error, e.g. a key used for another payload, starts none of them.
    """
    versions = await listeners(session, access.workspace.id, event)
    started = []
    for version in versions:
        key = (
            f"event:{event}:{idempotency_key}:{version.workflow_id}"
            if idempotency_key is not None
            else None
        )
        started.append(
            await record_execution(
                session,
                version,
                workspace_id=access.workspace.id,
                trigger_type=TriggerType.EVENT,
                payload=payload,
                idempotency_key=key,
                created_by=access.actor_id,
                commit=False,
            )
        )
    await session.commit()
    logger.info("event_published", event_name=event, listeners=len(started))
    return started
