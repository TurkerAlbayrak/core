"""Concurrent access to one execution, with real transactions on separate connections."""

import asyncio
import uuid

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from flowcore.models import Execution, NodeRun
from flowcore.modules.executions.repository import lock_execution
from flowcore.modules.executions.state import ExecutionStatus, transition_execution
from tests.factories import make_execution, make_workflow, make_workspace
from tests.integration.conftest import wait_until_blocked

pytestmark = pytest.mark.integration

type Sessions = async_sessionmaker[AsyncSession]


async def committed_execution(sessions: Sessions) -> uuid.UUID:
    async with sessions() as session, session.begin():
        workspace = await make_workspace(session)
        _, version = await make_workflow(session, workspace)
        execution = await make_execution(session, version, workspace)
    return execution.id


async def test_second_locker_waits_and_sees_the_committed_state(
    committing_sessions: Sessions, engine: AsyncEngine
) -> None:
    execution_id = await committed_execution(committing_sessions)

    async def lock_and_start() -> ExecutionStatus:
        async with committing_sessions() as session, session.begin():
            execution = await lock_execution(session, execution_id)
            assert execution is not None
            return execution.status

    async with committing_sessions() as first:
        async with first.begin():
            execution = await lock_execution(first, execution_id)
            assert execution is not None
            second = asyncio.create_task(lock_and_start())
            await wait_until_blocked(engine)  # the second session is queued on the row lock
            transition_execution(execution, ExecutionStatus.RUNNING)
        status = await asyncio.wait_for(second, timeout=5)

    assert status is ExecutionStatus.RUNNING


async def test_lock_refreshes_a_stale_copy(committing_sessions: Sessions) -> None:
    execution_id = await committed_execution(committing_sessions)

    async with committing_sessions() as reader, committing_sessions() as writer:
        stale = await reader.get(Execution, execution_id)
        assert stale is not None
        await reader.rollback()
        async with writer.begin():
            fresh = await lock_execution(writer, execution_id)
            assert fresh is not None
            transition_execution(fresh, ExecutionStatus.RUNNING)

        async with reader.begin():
            locked = await lock_execution(reader, execution_id)

    assert locked is stale
    assert locked.status is ExecutionStatus.RUNNING


async def test_missing_execution(committing_sessions: Sessions) -> None:
    async with committing_sessions() as session, session.begin():
        assert await lock_execution(session, uuid.uuid4()) is None


async def test_duplicate_attempt_from_a_concurrent_writer_is_rejected(
    committing_sessions: Sessions, engine: AsyncEngine
) -> None:
    execution_id = await committed_execution(committing_sessions)

    async def record(session: AsyncSession) -> None:
        session.add(NodeRun(execution_id=execution_id, node_id="fetch", attempt=1))
        await session.flush()

    async with committing_sessions() as first, committing_sessions() as second:
        async with first.begin():
            await record(first)
            # The second insert waits on the unique index until the first one commits.
            duplicate = asyncio.create_task(record(second))
            await wait_until_blocked(engine)
        with pytest.raises(IntegrityError, match="uq_node_runs_execution_id_node_id_attempt"):
            await asyncio.wait_for(duplicate, timeout=5)
