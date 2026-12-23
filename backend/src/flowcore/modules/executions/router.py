"""Running workflows and inspecting their executions inside a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response, status

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.executions import service
from flowcore.modules.executions.schemas import (
    ExecuteRequest,
    ExecutionOut,
    NodeRunDetailOut,
    NodeRunOut,
)
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["executions"])

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanRun = Annotated[Access, Depends(require(Permission.WORKFLOWS_WRITE))]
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
    """Run the active version in the background; poll the execution for its result."""
    execution, created = await service.execute_workflow(
        session,
        access,
        workflow_id,
        payload=body.input if body else {},
        idempotency_key=idempotency_key,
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
) -> Envelope[list[ExecutionOut]]:
    """Newest first."""
    result = await service.list_executions(
        session, access, page, workflow_id=workflow_id, status=status
    )
    return Envelope(
        data=[ExecutionOut.model_validate(e) for e in result.items],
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
