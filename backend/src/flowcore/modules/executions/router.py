"""Running workflows and inspecting their executions inside a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.executions import replay, service
from flowcore.modules.executions.models import DeadLetterStatus
from flowcore.modules.executions.schemas import (
    DeadLetterOut,
    ExecuteRequest,
    ExecutionDiffOut,
    ExecutionListOut,
    ExecutionOut,
    NodeDiffOut,
    NodeRunDetailOut,
    NodeRunOut,
    ReplayRequest,
    RetryRequest,
)
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["executions"])

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanRun = Annotated[Access, Depends(require(Permission.WORKFLOWS_WRITE))]
CanManageDeadLetters = Annotated[Access, Depends(require(Permission.DEAD_LETTERS_MANAGE))]
NodeIdPath = Annotated[str, Path(max_length=64)]


def get_dispatcher(request: Request) -> service.Dispatcher:
    """The engine that runs executions started by this process."""
    dispatcher: service.Dispatcher = request.app.state.dispatcher
    return dispatcher


DispatcherDep = Annotated[service.Dispatcher, Depends(get_dispatcher)]


@router.post("/workflows/{workflow_id}/execute", status_code=status.HTTP_202_ACCEPTED)
async def execute_workflow(
    workflow_id: uuid.UUID,
    access: CanRun,
    session: SessionDep,
    dispatcher: DispatcherDep,
    response: Response,
    body: ExecuteRequest | None = None,
    idempotency_key: Annotated[
        str | None,
        Header(
            min_length=1,
            max_length=255,
            description="Retrying with the same key and body returns the same execution",
        ),
    ] = None,
) -> Envelope[ExecutionOut]:
    """Run a version in the background, by default the active one; poll for the result."""
    execution, created = await service.execute_workflow(
        session,
        access,
        workflow_id,
        payload=body.input if body else {},
        idempotency_key=idempotency_key,
        env=body.env if body else None,
        version_id=body.version_id if body else None,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    if created or execution.status is ExecutionStatus.PENDING:
        # A retry submits again: the first submit may have failed after the execution
        # was committed (queue down). Starting is idempotent, so a duplicate is harmless.
        await dispatcher.submit(execution.id)
    return Envelope(data=ExecutionOut.model_validate(execution))


@router.get("/executions")
async def list_executions(
    access: CanRead,
    session: SessionDep,
    page: CursorDep,
    workflow_id: uuid.UUID | None = None,
    status: ExecutionStatus | None = None,
) -> Envelope[list[ExecutionListOut]]:
    """Newest first."""
    result = await service.list_executions(
        session, access, page, workflow_id=workflow_id, status=status
    )
    names = await service.workflow_names(session, result.items)
    return Envelope(
        data=[
            ExecutionListOut(
                **ExecutionOut.model_validate(e).model_dump(), workflow_name=names[e.workflow_id]
            )
            for e in result.items
        ],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.get("/executions/{execution_id}")
async def get_execution(
    execution_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[ExecutionOut]:
    execution = await service.get_execution(session, access, execution_id)
    return Envelope(data=ExecutionOut.model_validate(execution))


@router.get("/executions/{execution_id}/nodes")
async def list_node_runs(
    execution_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[list[NodeRunOut]]:
    """Every attempt of every node, in the order they were created, without data."""
    runs = await service.list_node_runs(session, access, execution_id)
    return Envelope(data=[NodeRunOut.model_validate(run) for run in runs])


@router.get("/executions/{execution_id}/nodes/{node_id}")
async def get_node_runs(
    execution_id: uuid.UUID, node_id: NodeIdPath, access: CanRead, session: SessionDep
) -> Envelope[list[NodeRunDetailOut]]:
    """Every attempt of one node with its input, output and error."""
    runs = await service.list_node_runs(session, access, execution_id, node_id=node_id)
    return Envelope(data=[NodeRunDetailOut.model_validate(run) for run in runs])


@router.post("/executions/{execution_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_execution(
    execution_id: uuid.UUID,
    access: CanRun,
    session: SessionDep,
    dispatcher: DispatcherDep,
    body: RetryRequest | None = None,
) -> Envelope[ExecutionOut]:
    """Run a failed execution again from where it failed, in the background.

    Each node runs again as a new attempt, so the failed attempts stay in the history.
    Succeeded nodes keep their output unless they are listed in ``nodes``.
    """
    nodes = body.nodes if body else []
    execution = await service.retry_execution(session, access, execution_id, nodes, dispatcher)
    return Envelope(data=ExecutionOut.model_validate(execution))


@router.post("/executions/{execution_id}/replay", status_code=status.HTTP_202_ACCEPTED)
async def replay_execution(
    execution_id: uuid.UUID,
    body: ReplayRequest,
    access: CanRun,
    session: SessionDep,
    dispatcher: DispatcherDep,
) -> Envelope[ExecutionOut]:
    """Start a new execution from one node of a finished one, in the background.

    It runs the same workflow version with the same input. Nodes that are not downstream
    of ``node_id`` keep their earlier results. Replayed nodes repeat their side effects.
    """
    execution = await replay.create_replay(session, access, execution_id, body.node_id)
    await dispatcher.submit(execution.id)
    return Envelope(data=ExecutionOut.model_validate(execution))


@router.get("/executions/{left_id}/diff/{right_id}")
async def diff_executions(
    left_id: uuid.UUID, right_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[ExecutionDiffOut]:
    """Compare two executions of a workflow by the latest attempt of each node.

    Says which parts differ, not how; read the data itself from ``/nodes/{node_id}``.
    """
    left, right, nodes = await service.diff_executions(session, access, left_id, right_id)
    return Envelope(
        data=ExecutionDiffOut(
            left=ExecutionOut.model_validate(left),
            right=ExecutionOut.model_validate(right),
            nodes=[NodeDiffOut.model_validate(node) for node in nodes],
        )
    )


@router.post("/executions/{execution_id}/cancel")
async def cancel_execution(
    execution_id: uuid.UUID, access: CanRun, session: SessionDep, dispatcher: DispatcherDep
) -> Envelope[ExecutionOut]:
    """Stop an unfinished execution; its waiting and queued nodes are cancelled.

    Nodes already running are interrupted only by the in-process engine. In queue mode
    a worker runs them to the end and their results are ignored.
    """
    execution = await service.cancel_execution(session, access, execution_id, dispatcher)
    return Envelope(data=ExecutionOut.model_validate(execution))


@router.get("/dlq")
async def list_dead_letters(
    access: CanManageDeadLetters,
    session: SessionDep,
    page: CursorDep,
    status: DeadLetterStatus = DeadLetterStatus.OPEN,
) -> Envelope[list[DeadLetterOut]]:
    """Node attempts that failed for a reason that may pass, newest first; open ones by default."""
    result = await service.list_dead_letters(session, access, page, status=status)
    return Envelope(
        data=[DeadLetterOut.model_validate(letter) for letter in result.items],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.post("/dlq/{dead_letter_id}/requeue", status_code=status.HTTP_202_ACCEPTED)
async def requeue_dead_letter(
    dead_letter_id: uuid.UUID,
    access: CanManageDeadLetters,
    session: SessionDep,
    dispatcher: DispatcherDep,
) -> Envelope[DeadLetterOut]:
    """Retry the failed execution in the background, as ``POST /executions/{id}/retry`` does."""
    letter = await service.requeue_dead_letter(session, access, dead_letter_id, dispatcher)
    return Envelope(data=DeadLetterOut.model_validate(letter))


@router.delete("/dlq/{dead_letter_id}")
async def close_dead_letter(
    dead_letter_id: uuid.UUID, access: CanManageDeadLetters, session: SessionDep
) -> Envelope[DeadLetterOut]:
    """Close an entry without running anything; it stays listed under ``status=closed``."""
    letter = await service.close_dead_letter(session, access, dead_letter_id)
    return Envelope(data=DeadLetterOut.model_validate(letter))
