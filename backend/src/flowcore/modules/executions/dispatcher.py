"""Runs node tasks inside the API process (docs/architecture/04-execution-engine.md §8).

The first engine: every task is an asyncio task, so independent nodes run concurrently
and their outcomes go straight back to the orchestrator. The queue-based dispatcher of
Phase 3 replaces this class; the orchestrator stays the same. Executions in flight are
lost if the process stops; recovering them is part of Phase 3.

Cancelling stops only what is safe to stop: a retry delay and the node's own code. The
orchestrator's transactions always run to the end. Cancelling one halfway, while it
holds the execution's row lock, can interrupt the driver as it closes the connection;
the connection then stays open with the lock held and the execution can never advance.
"""

import asyncio
import uuid
from collections.abc import Collection, Coroutine, Sequence
from typing import Any

from flowcore.core.logging import get_logger
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import NodeTypeLimits, execute_node
from flowcore.modules.executions.tasks import Decision, Task

logger = get_logger(__name__)


class _InterruptedError(Exception):
    """A delay or node run was stopped by :meth:`InProcessDispatcher.cancel` or ``aclose``."""


class InProcessDispatcher:
    def __init__(self, orchestrator: Orchestrator, *, worker_id: str = "in-process") -> None:
        self.orchestrator = orchestrator
        self.worker_id = worker_id
        self._running: dict[uuid.UUID, set[asyncio.Task[None]]] = {}
        # The parts of those tasks that cancel() and aclose() may stop.
        self._interruptible: dict[uuid.UUID, set[asyncio.Task[Any]]] = {}
        self._closing = False
        self._limits = NodeTypeLimits(orchestrator.registry)

    async def submit(self, execution_id: uuid.UUID) -> None:
        """Start a committed, pending execution in the background."""
        self._spawn(execution_id, self._start(execution_id))

    async def dispatch(self, tasks: Sequence[Task]) -> None:
        for task in tasks:
            self._spawn(task.execution_id, self._run(task))

    async def retry(self, execution_id: uuid.UUID, nodes: Collection[str]) -> None:
        """Give a failed execution new attempts and run them in the background."""
        await self.dispatch(await self.orchestrator.retry(execution_id, nodes))

    async def decide(
        self, execution_id: uuid.UUID, approval_id: uuid.UUID, decision: Decision
    ) -> None:
        """Answer an approval and run what follows in the background."""
        await self.dispatch(await self.orchestrator.decide(execution_id, approval_id, decision))

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        """Cancel in the database first, then stop the nodes still running."""
        cancelled = await self.orchestrator.cancel(execution_id)
        self._interrupt(execution_id)
        return cancelled

    async def drain(self) -> None:
        """Wait until every execution started here has nothing left to run."""
        while pending := [t for group in self._running.values() for t in group]:
            await asyncio.gather(*pending, return_exceptions=True)
            # Tasks forget themselves in a callback. Waiting for tasks that are all done does
            # not let the event loop run it, and this loop would never end.
            await asyncio.sleep(0)

    async def aclose(self) -> None:
        """Stop delays and running nodes, then let open transactions finish."""
        self._closing = True
        for execution_id in list(self._interruptible):
            self._interrupt(execution_id)
        await self.drain()

    def _interrupt(self, execution_id: uuid.UUID) -> None:
        for running in list(self._interruptible.get(execution_id, ())):
            running.cancel()

    async def _interruptibly[T](self, execution_id: uuid.UUID, work: Coroutine[Any, Any, T]) -> T:
        """Run ``work`` so that cancel() and aclose() can stop it; raises ``_InterruptedError``."""
        if self._closing:
            work.close()
            raise _InterruptedError
        inner = asyncio.create_task(work)
        group = self._interruptible.setdefault(execution_id, set())
        group.add(inner)
        try:
            return await inner
        except asyncio.CancelledError:
            inner.cancel()
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise  # this task itself is being cancelled, not only the work
            raise _InterruptedError from None
        finally:
            group.discard(inner)
            if not group and self._interruptible.get(execution_id) is group:
                del self._interruptible[execution_id]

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
            await self._abort(execution_id, f"Could not start the execution: {describe_error(exc)}")

    async def _run(self, task: Task) -> None:
        try:
            if task.delay_seconds:
                await self._interruptibly(task.execution_id, asyncio.sleep(task.delay_seconds))
            if self._closing:
                return
            limit = self._limits.get(task)
            if limit is not None:
                # Waiting for a slot holds nothing, so it may be interrupted too.
                await self._interruptibly(task.execution_id, limit.acquire())
            try:
                started = await self.orchestrator.begin(task, worker_id=self.worker_id)
                if started is None:
                    return
                outcome = await self._interruptibly(task.execution_id, execute_node(started, task))
            finally:
                if limit is not None:
                    limit.release()
            await self.dispatch(await self.orchestrator.complete(task, outcome))
        except _InterruptedError:
            # Cancelled: the database already says so. Shutting down: the node run stays
            # where it is until the recovery of Phase 3.
            return
        except Exception as exc:
            logger.exception(
                "node_task_failed", execution_id=str(task.execution_id), node_id=task.node_id
            )
            message = f"Could not record the outcome of {task.node_id!r}: {describe_error(exc)}"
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


def describe_error(exc: Exception) -> str:
    """A short, single-line summary of an engine error for an execution's error message."""
    # Driver errors can be long and quote the offending value; the log has the full text.
    text = str(exc).splitlines()[0] if str(exc) else ""
    return f"{type(exc).__name__}: {text[:200]}".rstrip(": ").replace("\x00", "\\u0000")
