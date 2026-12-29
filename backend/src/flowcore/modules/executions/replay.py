"""Time travel: a new execution that starts from one node of a finished one.

The new execution runs the same workflow version with the same input. Results of nodes
that are not downstream of the chosen node are copied into it as succeeded node runs
marked ``reused``, in the transaction that creates it. The orchestrator then finds them
like any other finished node, so replayed nodes read exactly what they read before.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import ConflictError, NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.modules.executions import planner, repository
from flowcore.modules.executions.models import Execution, NodeRun, TriggerType
from flowcore.modules.executions.state import EXECUTION_TERMINAL, NodeRunStatus
from flowcore.modules.workflows.models import WorkflowVersion
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)


async def create_replay(
    session: AsyncSession, access: Access, execution_id: uuid.UUID, node_id: str
) -> Execution:
    """Commit a pending execution that runs ``node_id`` and everything after it again.

    Other nodes that did not succeed in the source, e.g. on a parallel branch, run too.
    """
    source = await repository.get_execution(session, access.workspace.id, execution_id)
    if source is None:
        raise NotFoundError("Execution not found", code="execution.not_found")
    # A retry could otherwise reopen the source while its results are being copied.
    await repository.lock_execution(session, source.id)
    if source.status not in EXECUTION_TERMINAL:
        raise ConflictError("Execution has not finished yet", code="execution.not_finished")

    version = await session.get(WorkflowVersion, source.workflow_version_id)
    if version is None:  # pragma: no cover - guaranteed by the foreign key
        raise LookupError(f"Version {source.workflow_version_id} not found")
    if node_id not in {node["id"] for node in version.definition["nodes"]}:
        raise UnprocessableError(f"Unknown node: {node_id}", code="execution.unknown_nodes")
    latest = planner.latest_attempts(await repository.list_node_runs(session, source.id))
    chosen = latest.get(node_id)
    if chosen is None or chosen.scheduled_at is None:
        # Never queued: what it would have received is unknown.
        raise ConflictError(
            "The node did not run in this execution", code="execution.node_not_reached"
        )

    execution = Execution(
        workspace_id=source.workspace_id,
        workflow_id=source.workflow_id,
        workflow_version_id=source.workflow_version_id,
        trigger_type=TriggerType.REPLAY,
        input=source.input,
        priority=source.priority,
        parent_execution_id=source.id,
        replay_from_node=node_id,
        created_by=access.actor_id,
    )
    session.add(execution)
    await session.flush()
    again = downstream(version.definition["edges"], node_id)
    session.add_all(
        _copy(run, execution.id)
        for run in latest.values()
        if run.node_id not in again and run.status is NodeRunStatus.SUCCEEDED
    )
    await session.commit()
    await session.refresh(execution)
    logger.info(
        "execution_replayed",
        execution_id=str(execution.id),
        source_id=str(source.id),
        node_id=node_id,
    )
    return execution


def downstream(edges: list[dict[str, Any]], node_id: str) -> set[str]:
    """``node_id`` and every node reachable from it."""
    found = {node_id}
    stack = [node_id]
    while stack:
        current = stack.pop()
        for edge in edges:
            if edge["from"] == current and edge["to"] not in found:
                found.add(edge["to"])
                stack.append(edge["to"])
    return found


def _copy(run: NodeRun, execution_id: uuid.UUID) -> NodeRun:
    """The times stay those of the original run: that is when the result was produced."""
    return NodeRun(
        execution_id=execution_id,
        node_id=run.node_id,
        attempt=1,
        status=NodeRunStatus.SUCCEEDED,
        reused=True,
        input=run.input,
        output=run.output,
        worker_id=run.worker_id,
        scheduled_at=run.scheduled_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        handled_at=run.handled_at,
    )
