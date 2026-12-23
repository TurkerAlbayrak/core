"""The worker side of the distributed engine (05-worker-queue.md, worker life cycle).

A worker reads node tasks as one consumer of its pool's group, runs up to
``concurrency`` of them at a time and publishes each outcome to the ``results`` stream
for an orchestrator to record. The default pool reads the high lane before the default
one; the long pool reads only the long lane. Before running a task the worker marks the
node run as running in the database; a task whose node run is no longer queued (a
duplicate delivery, a cancelled execution) is acked and skipped.

The message is acked once the result is published. While it runs, the worker beats in
the registry; if it dies mid-task, the message stays pending and the node run
``running``. Once its heartbeat has expired another worker of the pool claims the
message and runs the node again as the same attempt (at-least-once, ADR-0003). A task
whose workers keep dying is given up after :data:`MAX_DELIVERIES` and recorded as a
transient failure, so the node's retry policy and the DLQ take it from there.
"""

import asyncio
import contextlib
from enum import StrEnum

from flowcore import __version__
from flowcore.core.logging import get_logger
from flowcore.core.process import ResourceMeter
from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import WORKERS, WORKERS_LONG, MessageError, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.runner import NodeTypeLimits, execute_node
from flowcore.modules.executions.tasks import Lane, Task, TaskOutcome
from flowcore.modules.nodes.base import ErrorKind
from flowcore.modules.queue.base import Delivery, TaskQueue
from flowcore.modules.queue.consumer import Consumer, Recovery
from flowcore.modules.queue.registry import (
    HEARTBEAT_INTERVAL_SECONDS,
    Heartbeat,
    WorkerRegistry,
)

logger = get_logger(__name__)

# A task handed out this often was running on a worker that died each time.
MAX_DELIVERIES = 3
RECOVERY_INTERVAL_SECONDS = 5.0


class WorkerPool(StrEnum):
    DEFAULT = "default"
    LONG = "long"

    @property
    def lanes(self) -> tuple[Lane, ...]:
        """The lanes the pool's workers read, in the order they read them."""
        return (Lane.LONG,) if self is WorkerPool.LONG else (Lane.HIGH, Lane.DEFAULT)

    @property
    def group(self) -> str:
        return WORKERS_LONG if self is WorkerPool.LONG else WORKERS


class WorkerStoppedError(Exception):
    """A task was not started, or its node was interrupted, because the worker shut down."""


class Worker:
    def __init__(
        self,
        orchestrator: Orchestrator,
        queue: TaskQueue,
        *,
        worker_id: str,
        registry: WorkerRegistry,
        streams: Streams | None = None,
        pool: WorkerPool = WorkerPool.DEFAULT,
        concurrency: int = 10,
        block_ms: int = 2000,
        heartbeat_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
        recovery_seconds: float = RECOVERY_INTERVAL_SECONDS,
    ) -> None:
        self.orchestrator = orchestrator
        self.queue = queue
        self.worker_id = worker_id
        self.streams = streams or Streams()
        self.pool = pool
        self._concurrency = concurrency
        self._consumer = Consumer(
            queue,
            self._handle,
            streams=[self.streams.tasks_for(lane) for lane in pool.lanes],
            group=pool.group,
            name=worker_id,
            concurrency=concurrency,
            block_ms=block_ms,
            recovery=Recovery(
                registry.alive,
                # Long enough that the reader has beaten since it read the message.
                min_idle_ms=int(registry.ttl_seconds * 1000),
                interval_seconds=recovery_seconds,
            ),
        )
        self._meter = ResourceMeter()
        self._heartbeat = Heartbeat(
            registry, worker_id, self._status, interval_seconds=heartbeat_seconds
        )
        self._beating: asyncio.Task[None] | None = None
        self._limits = NodeTypeLimits(orchestrator.registry)
        self._nodes: set[asyncio.Task[TaskOutcome]] = set()  # what shutdown may interrupt
        self._stopping = False  # start no more tasks
        self._interrupting = False  # the grace period is over: start no more nodes

    async def run(self) -> None:
        """Take tasks until :meth:`stop`; tasks already taken may still be running.

        The heartbeat goes on until :meth:`aclose`, while the last nodes finish.
        """
        logger.info("worker_started", worker_id=self.worker_id, pool=self.pool)
        self._beating = asyncio.create_task(self._heartbeat.run())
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
        await self._heartbeat.stop()
        if self._beating is not None:
            await asyncio.wait({self._beating})
        logger.info("worker_stopped", worker_id=self.worker_id)

    def _status(self) -> dict[str, str]:
        status = {
            "role": "worker",
            "pool": self.pool.value,
            "version": __version__,
            "concurrency": str(self._concurrency),
            "in_flight": str(self._consumer.in_flight),
            "cpu_percent": str(self._meter.cpu_percent()),
        }
        memory = self._meter.memory_bytes()
        if memory is not None:
            status["memory_bytes"] = str(memory)
        return status

    async def _handle(self, delivery: Delivery) -> None:
        try:
            task = messages.read_task(delivery.message)
        except MessageError:
            logger.exception("task_message_dropped", delivery_id=delivery.id)
            return
        outcome: TaskOutcome | None
        if delivery.deliveries > MAX_DELIVERIES:
            # The workers may have died before they began, and only the outcome of a
            # running node run is recorded.
            if await self.orchestrator.begin(task, worker_id=self.worker_id, takeover=True) is None:
                return
            logger.error("task_given_up", node_id=task.node_id, deliveries=delivery.deliveries)
            outcome = TaskOutcome.failed(
                ErrorKind.TRANSIENT,
                f"The worker running {task.node_id!r} stopped "
                f"{delivery.deliveries - 1} times before it finished",
            )
        else:
            limit = self._limits.get(task)
            async with limit or contextlib.nullcontext():
                outcome = await self._run(task, takeover=delivery.deliveries > 1)
        if outcome is not None:
            await self.queue.publish(self.streams.results, messages.result_message(task, outcome))

    async def _run(self, task: Task, *, takeover: bool) -> TaskOutcome | None:
        """The node's outcome, or ``None`` if the task must not run (any more)."""
        if self._stopping:  # also after waiting for a slot
            raise WorkerStoppedError(f"{task.node_id!r} was not started before shutdown")
        started = await self.orchestrator.begin(task, worker_id=self.worker_id, takeover=takeover)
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
