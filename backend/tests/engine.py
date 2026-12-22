"""Helpers for tests that run workflows through the engine."""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.models import Execution, NodeRun
from flowcore.modules.executions.repository import list_node_runs
from flowcore.modules.executions.state import NodeRunStatus
from tests.factories import make_execution, make_workflow, make_workspace

type Sessions = async_sessionmaker[AsyncSession]


def node(node_id: str, type_: str, config: dict[str, Any] | None = None, **extra: Any) -> Any:
    return {"id": node_id, "type": type_, "config": config or {}, **extra}


def edge(source: str, target: str, port: str = "main") -> dict[str, str]:
    return {"from": source, "from_port": port, "to": target}


async def create_execution(
    sessions: Sessions,
    definition: dict[str, Any],
    payload: dict[str, Any] | None = None,
    *,
    priority: int = 0,
) -> uuid.UUID:
    async with sessions() as session, session.begin():
        workspace = await make_workspace(session)
        _, version = await make_workflow(session, workspace, definition=definition)
        execution = await make_execution(
            session, version, workspace, input=payload or {}, priority=priority
        )
    return execution.id


async def load(sessions: Sessions, execution_id: uuid.UUID) -> tuple[Execution, list[NodeRun]]:
    async with sessions() as session:
        execution = await session.get(Execution, execution_id)
        assert execution is not None
        return execution, await list_node_runs(session, execution_id)


def statuses(runs: list[NodeRun]) -> dict[str, NodeRunStatus]:
    return {run.node_id: run.status for run in runs}  # later attempts win
