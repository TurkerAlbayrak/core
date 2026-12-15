"""Schema rules of the execution and node run tables."""

import uuid
from typing import Any

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.db import new_id
from flowcore.models import Execution, NodeRun, WorkflowVersion
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from tests.factories import (
    make_execution,
    make_node_run,
    make_workflow,
    make_workspace,
)

pytestmark = pytest.mark.integration


async def test_defaults(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)

    execution = await make_execution(session, version, workspace)
    run = await make_node_run(session, execution)
    await session.refresh(execution)
    await session.refresh(run)

    assert execution.status is ExecutionStatus.PENDING
    assert execution.input == {}
    assert execution.priority == 0
    assert execution.id.version == 7
    assert run.status is NodeRunStatus.PENDING
    assert run.attempt == 1
    assert run.input is None


async def test_version_must_belong_to_the_workflow(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    workflow, _ = await make_workflow(session, workspace)
    _, other_version = await make_workflow(session, workspace)

    with pytest.raises(IntegrityError, match="fk_executions_workflow_version_id"):
        await make_execution(session, other_version, workspace, workflow_id=workflow.id)


async def test_idempotency_key_is_unique_per_workspace(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    other_workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)
    await make_execution(session, version, workspace, idempotency_key="order-1")
    await make_execution(session, version, other_workspace, idempotency_key="order-1")
    await make_execution(session, version, workspace)  # no key: never deduplicated
    await make_execution(session, version, workspace)

    with pytest.raises(IntegrityError, match="uq_executions_workspace_id_idempotency_key"):
        await make_execution(session, version, workspace, idempotency_key="order-1")


async def test_each_attempt_is_unique(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)
    execution = await make_execution(session, version, workspace)
    await make_node_run(session, execution, "fetch", attempt=1)
    await make_node_run(session, execution, "fetch", attempt=2)

    with pytest.raises(IntegrityError, match="uq_node_runs_execution_id_node_id_attempt"):
        await make_node_run(session, execution, "fetch", attempt=2)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"priority": 10}, "ck_executions_priority_range"),
        ({"status": "paused"}, "ck_executions_execution_status"),
        ({"trigger_type": "email"}, "ck_executions_trigger_type"),
    ],
)
async def test_execution_check_constraints(
    session: AsyncSession, overrides: dict[str, Any], constraint: str
) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)

    with pytest.raises(IntegrityError, match=constraint):
        await insert(session, "executions", _execution_row(workspace.id, version) | overrides)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"attempt": 0}, "ck_node_runs_attempt_positive"),
        ({"status": "retrying"}, "ck_node_runs_node_run_status"),
    ],
)
async def test_node_run_check_constraints(
    session: AsyncSession, overrides: dict[str, Any], constraint: str
) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)
    execution = await make_execution(session, version, workspace)
    row = {"id": new_id(), "execution_id": execution.id, "node_id": "a", "attempt": 1}

    with pytest.raises(IntegrityError, match=constraint):
        await insert(session, "node_runs", row | {"status": "pending"} | overrides)


def _execution_row(workspace_id: uuid.UUID, version: WorkflowVersion) -> dict[str, Any]:
    return {
        "id": new_id(),
        "workspace_id": workspace_id,
        "workflow_id": version.workflow_id,
        "workflow_version_id": version.id,
        "status": "pending",
        "trigger_type": "manual",
    }


async def insert(session: AsyncSession, table: str, row: dict[str, Any]) -> None:
    """Raw insert: the ORM would reject unknown enum values before the database sees them."""
    columns = ", ".join(row)
    values = ", ".join(f":{name}" for name in row)
    await session.execute(text(f"INSERT INTO {table} ({columns}) VALUES ({values})"), row)  # noqa: S608


async def test_deleting_an_execution_deletes_its_runs(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)
    execution = await make_execution(session, version, workspace)
    await make_node_run(session, execution)

    await session.execute(delete(Execution).where(Execution.id == execution.id))

    assert await session.scalar(select(NodeRun.id)) is None
