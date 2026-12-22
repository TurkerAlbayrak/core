"""The worker side of the distributed engine (05-worker-queue.md, worker life cycle).

A worker reads node tasks as one consumer of the ``workers`` group, runs up to
``concurrency`` of them at a time and publishes each outcome to the ``results`` stream
for an orchestrator to record. Before running a task it marks the node run as running
in the database; a task whose node run is no longer queued (a duplicate delivery, a
cancelled execution) is acked and skipped.

The message is acked once the result is published. A worker that stops mid-task leaves
the message pending and the node run ``running``; taking those over is the lease and
``XAUTOCLAIM`` recovery of day 11.
"""

import asyncio
import contextlib

from flowcore.core.logging import get_logger
from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import WORKERS, MessageError, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import NodeTypeLimits, execute_node
from flowcore.modules.executions.tasks import Task, TaskOutcome
from flowcore.modules.queue.base import Delivery, TaskQueue
from flowcore.modules.queue.consumer import Consumer

logger = get_logger(__name__)


class WorkerStoppedError(Exception):
    """A task was not started, or its node was interrupted, because the worker shut down."""


class Worker:
    def __init__(
        self,
        orchestrator: Orchestrator,
        queue: TaskQueue,
        *,
        worker_id: str,
        streams: Streams | None = None,
        concurrency: int = 10,
        block_ms: int = 2000,
    ) -> None:
        self.orchestrator = orchestrator
        self.queue = queue
        self.worker_id = worker_id
        self.streams = streams or Streams()
        self._consumer = Consumer(
            queue,
            self._handle,
            streams=(self.streams.tasks,),
            group=WORKERS,
            name=worker_id,
            concurrency=concurrency,
            block_ms=block_ms,
        )
        self._limits = NodeTypeLimits(orchestrator.registry)
        self._nodes: set[asyncio.Task[TaskOutcome]] = set()  # what shutdown may interrupt
        self._stopping = False  # start no more tasks
        self._interrupting = False  # the grace period is over: start no more nodes

    async def run(self) -> None:
        """Take tasks until :meth:`stop`; tasks already taken may still be running."""
        logger.info("worker_started", worker_id=self.worker_id)
        await self._consumer.run()

    def stop(self) -> None:
        """Take and start no more tasks; one waiting for a node type's slot stays pending."""
        self._stopping = True
        self._consumer.stop()

    async def aclose(self, *, grace_seconds: float = 30) -> None:
        """Stop taking tasks, give running nodes ``grace_seconds`` to finish, then stop them.

        Only node code is interrupted; the worker's own transactions always run to the
        end (see the in-process dispatcher for why).
        """
        self.stop()
        try:
            await asyncio.wait_for(asyncio.shield(self._consumer.drain()), grace_seconds)
        except TimeoutError:
            logger.warning("worker_interrupting_nodes", count=len(self._nodes))
            self._interrupting = True
            for node in list(self._nodes):
                node.cancel()
            await self._consumer.drain()
        logger.info("worker_stopped", worker_id=self.worker_id)

    async def _handle(self, delivery: Delivery) -> None:
        try:
            task = messages.read_task(delivery.message)
        except MessageError:
            logger.exception("task_message_dropped", delivery_id=delivery.id)
            return
        limit = self._limits.get(task)
        async with limit or contextlib.nullcontext():
            outcome = await self._run(task)
        if outcome is not None:
            await self.queue.publish(self.streams.results, messages.result_message(task, outcome))

    async def _run(self, task: Task) -> TaskOutcome | None:
        """The node's outcome, or ``None`` if the task must not run (any more)."""
        if self._stopping:  # also after waiting for a slot
            raise WorkerStoppedError(f"{task.node_id!r} was not started before shutdown")
        started = await self.orchestrator.begin(task, worker_id=self.worker_id)
        if started is None:
            return None
        if self._interrupting:
            raise WorkerStoppedError(f"{task.node_id!r} was interrupted by shutdown")
        node = asyncio.create_task(execute_node(started, task))
        self._nodes.add(node)
        node.add_done_callback(self._nodes.discard)
        try:
            return await node
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            raise WorkerStoppedError(f"{task.node_id!r} was interrupted by shutdown") from None
