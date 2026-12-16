"""Runs node tasks inside the API process (docs/architecture/04-execution-engine.md §8).

The first engine: every task is an asyncio task, so independent nodes run concurrently
and their outcomes go straight back to the orchestrator. The queue-based dispatcher of
Phase 3 replaces this class; the orchestrator stays the same. Executions in flight are
lost if the process stops; recovering them is part of Phase 3.
"""

import asyncio
import uuid
from collections.abc import Coroutine, Sequence
from typing import Any

from flowcore.core.logging import get_logger
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.tasks import Task

logger = get_logger(__name__)


class InProcessDispatcher:
    def __init__(self, orchestrator: Orchestrator, *, worker_id: str = "in-process") -> None:
        self.orchestrator = orchestrator
        self.worker_id = worker_id
        self._running: dict[uuid.UUID, set[asyncio.Task[None]]] = {}

    def submit(self, execution_id: uuid.UUID) -> None:
        """Start a committed, pending execution in the background."""
        self._spawn(execution_id, self._start(execution_id))

    async def dispatch(self, tasks: Sequence[Task]) -> None:
        for task in tasks:
            self._spawn(task.execution_id, self._run(task))

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        """Cancel in the database first, then stop the nodes still running."""
        cancelled = await self.orchestrator.cancel(execution_id)
        for running in list(self._running.get(execution_id, ())):
            running.cancel()
        return cancelled

    async def drain(self) -> None:
        """Wait until every execution started here has nothing left to run."""
        while pending := [t for group in self._running.values() for t in group]:
            await asyncio.gather(*pending, return_exceptions=True)

    async def aclose(self) -> None:
        for group in self._running.values():
            for running in group:
                running.cancel()
        await self.drain()

    def _spawn(self, execution_id: uuid.UUID, work: Coroutine[Any, Any, None]) -> None:
        group = self._running.setdefault(execution_id, set())
        running = asyncio.create_task(work)
        group.add(running)

        def forget(done: asyncio.Task[None]) -> None:
            group.discard(done)
            if not group and self._running.get(execution_id) is group:
                del self._running[execution_id]

        running.add_done_callback(forget)

    async def _start(self, execution_id: uuid.UUID) -> None:
        try:
            await self.dispatch(await self.orchestrator.start(execution_id))
        except Exception as exc:
            logger.exception("execution_start_failed", execution_id=str(execution_id))
            await self._abort(execution_id, f"Could not start the execution: {_describe(exc)}")

    async def _run(self, task: Task) -> None:
        try:
            if task.delay_seconds:
                await asyncio.sleep(task.delay_seconds)
            started = await self.orchestrator.begin(task, worker_id=self.worker_id)
            if started is None:
                return
            outcome = await execute_node(started, task)
            await self.dispatch(await self.orchestrator.complete(task, outcome))
        except Exception as exc:
            logger.exception(
                "node_task_failed", execution_id=str(task.execution_id), node_id=task.node_id
            )
            message = f"Could not record the outcome of {task.node_id!r}: {_describe(exc)}"
            await self._abort(task.execution_id, message, task=task)

    async def _abort(
        self, execution_id: uuid.UUID, message: str, *, task: Task | None = None
    ) -> None:
        """Fail the execution rather than leave it running forever.

        If the database cannot be reached at all, this fails too and the execution stays
        where it is until the recovery of Phase 3.
        """
        try:
            await self.orchestrator.abort(execution_id, message, task=task)
        except Exception:
            logger.exception("execution_abort_failed", execution_id=str(execution_id))


def _describe(exc: Exception) -> str:
    # Driver errors can be long and quote the offending value; the log has the full text.
    text = str(exc).splitlines()[0] if str(exc) else ""
    return f"{type(exc).__name__}: {text[:200]}".rstrip(": ").replace("\x00", "\\u0000")
