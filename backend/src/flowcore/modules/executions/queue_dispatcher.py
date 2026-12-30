"""The orchestrator side of the distributed engine (05-worker-queue.md).

:class:`QueueDispatcher` takes the in-process dispatcher's place in the API: it puts
executions to start on the ``control`` stream and node tasks on the ``tasks`` stream,
where workers pick them up. It also reads ``control`` and ``results`` as one consumer
of the ``orchestrators`` group, hands each message to the :class:`Orchestrator` and
queues whatever that decides to run next. Several API processes share the work; the
execution row lock keeps one writer per execution (ADR-0006).

A message is acked only after its transaction committed and the tasks it produced
were published. With a registry, the dispatcher beats like a worker does, and another
API process takes over the messages it left pending when it stopped; handling one
again is safe, as the orchestrator ignores what it already recorded.

A retry waits for its backoff in the ``delayed`` sorted set, not in this process, so it
survives a restart; the scheduler service moves it to its stream once it is due.
"""

import asyncio
import uuid
from collections.abc import Collection, Sequence

from flowcore import __version__
from flowcore.core.logging import get_logger
from flowcore.modules.executions import messages
from flowcore.modules.executions.dispatcher import describe_error
from flowcore.modules.executions.messages import ORCHESTRATORS, MessageError, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.tasks import Decision, Task
from flowcore.modules.queue.base import Delivery, TaskQueue
from flowcore.modules.queue.consumer import Consumer, Recovery
from flowcore.modules.queue.registry import HEARTBEAT_INTERVAL_SECONDS, Heartbeat, WorkerRegistry

logger = get_logger(__name__)

RECOVERY_INTERVAL_SECONDS = 5.0


async def publish_tasks(queue: TaskQueue, streams: Streams, tasks: Sequence[Task]) -> None:
    """Queue each task in its lane, or in the delayed set until its delay has passed."""
    for task in tasks:
        message = messages.task_message(task)
        if task.delay_seconds > 0:
            await queue.schedule(
                streams.delayed,
                streams.tasks_for(task.lane),
                message,
                delay_seconds=task.delay_seconds,
            )
        else:
            await queue.publish(streams.tasks_for(task.lane), message)


class QueueDispatcher:
    def __init__(
        self,
        orchestrator: Orchestrator,
        queue: TaskQueue,
        *,
        name: str,
        streams: Streams | None = None,
        concurrency: int = 10,
        block_ms: int = 2000,
        registry: WorkerRegistry | None = None,
        heartbeat_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
        recovery_seconds: float = RECOVERY_INTERVAL_SECONDS,
    ) -> None:
        self.orchestrator = orchestrator
        self.queue = queue
        self.name = name
        self.streams = streams or Streams()
        recovery = (
            Recovery(
                registry.alive,
                min_idle_ms=int(registry.ttl_seconds * 1000),
                interval_seconds=recovery_seconds,
            )
            if registry is not None
            else None
        )
        self._heartbeat = (
            Heartbeat(registry, name, self._status, interval_seconds=heartbeat_seconds)
            if registry is not None
            else None
        )
        self._consumers = [
            Consumer(
                queue,
                handler,
                streams=(stream,),
                group=ORCHESTRATORS,
                name=name,
                concurrency=concurrency,
                block_ms=block_ms,
                recovery=recovery,
            )
            for stream, handler in (
                (self.streams.control, self._on_control),
                (self.streams.results, self._on_result),
            )
        ]

    async def submit(self, execution_id: uuid.UUID) -> None:
        """Queue a committed, pending execution; any orchestrator may start it."""
        await self.queue.publish(self.streams.control, messages.start_message(execution_id))

    async def dispatch(self, tasks: Sequence[Task]) -> None:
        await publish_tasks(self.queue, self.streams, tasks)

    async def retry(self, execution_id: uuid.UUID, nodes: Collection[str]) -> None:
        """Give a failed execution new attempts and queue the ones that can run now."""
        await self.dispatch(await self.orchestrator.retry(execution_id, nodes))

    async def decide(
        self, execution_id: uuid.UUID, approval_id: uuid.UUID, decision: Decision
    ) -> None:
        """Answer an approval and queue what follows."""
        await self.dispatch(await self.orchestrator.decide(execution_id, approval_id, decision))

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        """Cancel in the database; a worker's late result is then ignored."""
        return await self.orchestrator.cancel(execution_id)

    async def run(self) -> None:
        """Read control messages and results until :meth:`aclose`."""
        loops = [consumer.run() for consumer in self._consumers]
        if self._heartbeat is not None:
            loops.append(self._heartbeat.run())
        await asyncio.gather(*loops)

    async def aclose(self) -> None:
        """Stop reading and let the messages being handled finish their transactions."""
        for consumer in self._consumers:
            consumer.stop()
        for consumer in self._consumers:
            await consumer.drain()
        if self._heartbeat is not None:
            await self._heartbeat.stop()

    def _status(self) -> dict[str, str]:
        return {
            "role": "orchestrator",
            "version": __version__,
            "in_flight": str(sum(consumer.in_flight for consumer in self._consumers)),
        }

    async def _on_control(self, delivery: Delivery) -> None:
        try:
            execution_id = messages.read_start(delivery.message)
        except MessageError:
            logger.exception("control_message_dropped", delivery_id=delivery.id)
            return
        try:
            tasks = await self.orchestrator.start(execution_id)
        except Exception as exc:
            logger.exception("execution_start_failed", execution_id=str(execution_id))
            # Raises if the database is unreachable: the message then stays pending.
            await self.orchestrator.abort(
                execution_id, f"Could not start the execution: {describe_error(exc)}"
            )
            return
        await self.dispatch(tasks)

    async def _on_result(self, delivery: Delivery) -> None:
        try:
            task, outcome = messages.read_result(delivery.message)
        except MessageError:
            logger.exception("result_message_dropped", delivery_id=delivery.id)
            return
        try:
            tasks = await self.orchestrator.complete(task, outcome)
        except Exception as exc:
            logger.exception(
                "node_task_failed", execution_id=str(task.execution_id), node_id=task.node_id
            )
            message = f"Could not record the outcome of {task.node_id!r}: {describe_error(exc)}"
            await self.orchestrator.abort(task.execution_id, message, task=task)
            return
        await self.dispatch(tasks)
