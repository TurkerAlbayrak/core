"""Starting, listing, inspecting, retrying and cancelling executions inside a workspace,
and the dead letters their failures leave."""

import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import ConflictError, NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.core.pagination import CursorParams, Page
from flowcore.modules.executions import repository
from flowcore.modules.executions.diff import NodeDiff, compare
from flowcore.modules.executions.models import (
    DeadLetter,
    DeadLetterStatus,
    Execution,
    NodeRun,
    TriggerType,
)
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.executions.tasks import Decision
from flowcore.modules.workflows import service as workflows
from flowcore.modules.workflows.models import WorkflowEnv, WorkflowVersion
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)


class Dispatcher(Protocol):
    async def submit(self, execution_id: uuid.UUID) -> None: ...

    async def retry(self, execution_id: uuid.UUID, nodes: Collection[str]) -> None: ...

    async def decide(
        self, execution_id: uuid.UUID, approval_id: uuid.UUID, decision: Decision
    ) -> None: ...

    async def cancel(self, execution_id: uuid.UUID) -> bool: ...


def _not_found() -> NotFoundError:
    return NotFoundError("Execution not found", code="execution.not_found")


async def execute_workflow(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    *,
    payload: dict[str, Any],
    idempotency_key: str | None,
    env: WorkflowEnv | None = None,
    version_id: uuid.UUID | None = None,
) -> tuple[Execution, bool]:
    """Record a pending execution of ``version_id``, of the version of ``env`` or else of the
    active version; ``True`` if it is new."""
    version: WorkflowVersion | None
    if version_id is not None:
        version = await workflows.get_version(session, access, workflow_id, version_id)
    elif env is not None:
        version = await workflows.environment_version(session, access, workflow_id, env)
    else:
        _, version = await workflows.get_workflow(session, access, workflow_id)
    if version is None:  # pragma: no cover - every workflow is created with a version
        raise ConflictError("Workflow has no version to run", code="workflow.no_version")
    execution, created = await record_execution(
        session,
        version,
        workspace_id=access.workspace.id,
        trigger_type=TriggerType.MANUAL,
        payload=payload,
        idempotency_key=idempotency_key,
        created_by=access.actor_id,
    )
    # The active version and an environment's may have moved on since the first request, so
    # only a version named by the caller makes the request a different one.
    if version_id is not None and execution.workflow_version_id != version_id:
        raise _key_reused()
    return execution, created


def _key_reused() -> ConflictError:
    return ConflictError(
        "Idempotency key was already used for a different request", code="conflict.idempotency"
    )


async def record_execution(
    session: AsyncSession,
    version: WorkflowVersion,
    *,
    workspace_id: uuid.UUID,
    trigger_type: TriggerType,
    payload: dict[str, Any],
    idempotency_key: str | None,
    created_by: uuid.UUID | None = None,
    commit: bool = True,
) -> tuple[Execution, bool]:
    """Commit a pending execution of ``version``; ``True`` if it is new.

    The same idempotency key with the same request returns the earlier execution, so a
    client may safely retry; reusing a key for a different request is a conflict. With
    ``commit=False`` the caller commits, to record several executions together.
    """
    if idempotency_key is not None:
        existing = await repository.get_by_idempotency_key(session, workspace_id, idempotency_key)
        if existing is not None:
            return _replayed(existing, version.workflow_id, payload), False

    execution = new_execution(
        version,
        workspace_id=workspace_id,
        trigger_type=trigger_type,
        payload=payload,
        idempotency_key=idempotency_key,
        created_by=created_by,
    )
    try:
        # A savepoint: undoing it keeps the caller's objects loaded and its transaction open.
        async with session.begin_nested():
            session.add(execution)
    except IntegrityError:
        # A concurrent request with the same key won the race.
        if idempotency_key is None:  # pragma: no cover - the only unique key a row can break
            raise
        existing = await repository.get_by_idempotency_key(session, workspace_id, idempotency_key)
        if existing is None:  # pragma: no cover - the winner has committed
            raise
        return _replayed(existing, version.workflow_id, payload), False
    if commit:
        await session.commit()
    await session.refresh(execution)
    logger.info(
        "execution_created",
        execution_id=str(execution.id),
        version=version.number,
        trigger=trigger_type,
    )
    return execution, True


def new_execution(
    version: WorkflowVersion,
    *,
    workspace_id: uuid.UUID,
    trigger_type: TriggerType,
    payload: dict[str, Any],
    idempotency_key: str | None = None,
    created_by: uuid.UUID | None = None,
) -> Execution:
    """A pending execution of ``version``, not yet added to a session."""
    return Execution(
        workspace_id=workspace_id,
        workflow_id=version.workflow_id,
        workflow_version_id=version.id,
        status=ExecutionStatus.PENDING,
        trigger_type=trigger_type,
        idempotency_key=idempotency_key,
        input=payload,
        created_by=created_by,
    )


def _replayed(existing: Execution, workflow_id: uuid.UUID, payload: dict[str, Any]) -> Execution:
    if existing.workflow_id != workflow_id or existing.input != payload:
        raise _key_reused()
    return existing


async def list_executions(
    session: AsyncSession,
    access: Access,
    params: CursorParams,
    *,
    workflow_id: uuid.UUID | None,
    status: ExecutionStatus | None,
) -> Page[Execution]:
    return await repository.list_executions(
        session, access.workspace.id, params, workflow_id=workflow_id, status=status
    )


async def get_execution(
    session: AsyncSession, access: Access, execution_id: uuid.UUID
) -> Execution:
    execution = await repository.get_execution(session, access.workspace.id, execution_id)
    if execution is None:
        raise _not_found()
    return execution


async def list_node_runs(
    session: AsyncSession, access: Access, execution_id: uuid.UUID, *, node_id: str | None = None
) -> list[NodeRun]:
    """Every attempt, in creation order; only one node's attempts if ``node_id`` is given."""
    await get_execution(session, access, execution_id)
    runs = await repository.list_node_runs(session, execution_id)
    if node_id is None:
        return runs
    runs = [run for run in runs if run.node_id == node_id]
    if not runs:
        raise NotFoundError("Node has not run in this execution", code="node_run.not_found")
    return runs


async def workflow_names(
    session: AsyncSession, executions: Collection[Execution]
) -> dict[uuid.UUID, str]:
    return await repository.workflow_names(session, {e.workflow_id for e in executions})


async def diff_executions(
    session: AsyncSession, access: Access, left_id: uuid.UUID, right_id: uuid.UUID
) -> tuple[Execution, Execution, list[NodeDiff]]:
    """Compare two executions of the same workflow, possibly of different versions."""
    left = await get_execution(session, access, left_id)
    right = await get_execution(session, access, right_id)
    if left.workflow_id != right.workflow_id:
        raise UnprocessableError(
            "Only executions of the same workflow can be compared",
            code="execution.different_workflows",
        )
    nodes = compare(
        await repository.list_node_runs(session, left.id),
        await repository.list_node_runs(session, right.id),
    )
    return left, right, nodes


async def retry_execution(
    session: AsyncSession,
    access: Access,
    execution_id: uuid.UUID,
    nodes: Collection[str],
    dispatcher: Dispatcher,
) -> Execution:
    """Run a failed execution again: its failed nodes, ``nodes`` and what follows them."""
    execution = await get_execution(session, access, execution_id)
    await dispatcher.retry(execution.id, nodes)
    await session.refresh(execution)
    return execution


async def cancel_execution(
    session: AsyncSession, access: Access, execution_id: uuid.UUID, dispatcher: Dispatcher
) -> Execution:
    execution = await get_execution(session, access, execution_id)
    if not await dispatcher.cancel(execution.id):
        raise ConflictError("Execution has already finished", code="execution.finished")
    await session.refresh(execution)
    logger.info("execution_cancel_requested", execution_id=str(execution_id))
    return execution


async def list_dead_letters(
    session: AsyncSession, access: Access, params: CursorParams, *, status: DeadLetterStatus
) -> Page[DeadLetter]:
    return await repository.list_dead_letters(session, access.workspace.id, params, status=status)


async def _dead_letter(
    session: AsyncSession, access: Access, dead_letter_id: uuid.UUID
) -> DeadLetter:
    letter = await repository.get_dead_letter(session, access.workspace.id, dead_letter_id)
    if letter is None:
        raise NotFoundError("Dead letter not found", code="dead_letter.not_found")
    return letter


def _resolved(letter: DeadLetter) -> ConflictError:
    return ConflictError(f"Dead letter is already {letter.status}", code="dead_letter.resolved")


async def requeue_dead_letter(
    session: AsyncSession, access: Access, dead_letter_id: uuid.UUID, dispatcher: Dispatcher
) -> DeadLetter:
    """Retry the execution the entry belongs to; the retry marks its entries requeued.

    An entry requeued earlier is accepted while its execution still has queued tasks:
    publishing them may have failed, and requeuing again publishes them once more.
    """
    letter = await _dead_letter(session, access, dead_letter_id)
    if letter.status is DeadLetterStatus.REQUEUED:
        execution = await get_execution(session, access, letter.execution_id)
        if execution.status is not ExecutionStatus.RUNNING:
            raise _resolved(letter)
        try:
            await dispatcher.retry(letter.execution_id, [])
        except ConflictError as exc:  # nothing is queued: the requeue did its work
            raise _resolved(letter) from exc
    elif letter.status is DeadLetterStatus.OPEN:
        await dispatcher.retry(letter.execution_id, [])
    else:
        raise _resolved(letter)
    await session.refresh(letter)
    logger.info("dead_letter_requeued", dead_letter_id=str(letter.id))
    return letter


async def close_dead_letter(
    session: AsyncSession, access: Access, dead_letter_id: uuid.UUID
) -> DeadLetter:
    """Dismiss an entry without running anything; the execution stays failed."""
    letter = await _dead_letter(session, access, dead_letter_id)
    # Decided by the database: a requeue may have committed since the entry was read.
    closed = await repository.close_dead_letter(
        session, access.workspace.id, dead_letter_id, datetime.now(UTC)
    )
    await session.commit()
    await session.refresh(letter)
    if not closed:
        raise _resolved(letter)
    logger.info("dead_letter_closed", dead_letter_id=str(letter.id))
    return letter
