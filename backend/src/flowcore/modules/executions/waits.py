"""Wakes node runs whose wait is over (docs/architecture/04-execution-engine.md §7).

A waiting node run holds no worker and no timer, only its ``resume_at`` in the database,
so a wait outlives restarts and a loss of Redis. Something has to look for the ones that
are due: the scheduler in queue mode, the API process itself when it runs the nodes.
"""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.logging import get_logger
from flowcore.modules.executions import repository
from flowcore.modules.executions.dag import InvalidWorkflowError
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.tasks import Task

logger = get_logger(__name__)

RESUME_BATCH = 100
RESUME_INTERVAL_SECONDS = 1.0


class DueWaits:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        orchestrator: Orchestrator,
        dispatch: Callable[[Sequence[Task]], Awaitable[None]],
    ) -> None:
        self._sessions = sessions
        self._orchestrator = orchestrator
        self._dispatch = dispatch

    async def run(self) -> int:
        """One pass; returns how many executions had a wait that was over."""
        async with self._sessions() as session:
            found = await repository.list_with_due_waits(
                session, datetime.now(UTC), limit=RESUME_BATCH
            )
        for execution_id in found:
            try:
                tasks = await self._orchestrator.resume_due(execution_id)
                await self._dispatch(tasks)
            except InvalidWorkflowError as exc:
                # A node type was removed while the execution waited: it can never go on.
                await self._orchestrator.abort(execution_id, f"Could not resume: {exc}")
            except Exception:
                # Still due, so the next pass tries again; the others must not wait for it.
                logger.exception("execution_resume_failed", execution_id=str(execution_id))
        return len(found)

    async def poll(
        self, stop: asyncio.Event, *, interval_seconds: float = RESUME_INTERVAL_SECONDS
    ) -> None:
        """Run a pass every ``interval_seconds`` until ``stop`` is set."""
        while not stop.is_set():
            try:
                await self.run()
            except Exception:
                logger.exception("due_waits_failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), interval_seconds)
