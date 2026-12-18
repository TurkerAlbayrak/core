"""The orchestrator side of the distributed engine (05-worker-queue.md).

:class:`QueueDispatcher` takes the in-process dispatcher's place in the API: it puts
executions to start on the ``control`` stream and node tasks on the ``tasks`` stream,
where workers pick them up. It also reads ``control`` and ``results`` as one consumer
of the ``orchestrators`` group, hands each message to the :class:`Orchestrator` and
queues whatever that decides to run next. Several API processes share the work; the
execution row lock keeps one writer per execution (ADR-0006).

A message is acked only after its transaction committed and the tasks it produced
were published. If the process stops between the two, the node runs stay ``queued``
in the database; re-queuing those is part of crash recovery (day 11). Retry delays
are still timers in this process and are lost the same way until the delayed queue
of day 10 replaces them.
"""

import asyncio
import uuid
from collections.abc import Sequence

from flowcore.core.logging import get_logger
from flowcore.modules.executions import messages
from flowcore.modules.executions.dispatcher import describe_error
from flowcore.modules.executions.messages import ORCHESTRATORS, MessageError, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.tasks import Task
from flowcore.modules.queue.base import Delivery, TaskQueue
from flowcore.modules.queue.consumer import Consumer

logger = get_logger(__name__)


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
    ) -> None:
        self.orchestrator = orchestrator
        self.queue = queue
        self.streams = streams or Streams()
        self._consumers = [
            Consumer(
                queue,
                handler,
                stream=stream,
                group=ORCHESTRATORS,
                name=name,
                concurrency=concurrency,
                block_ms=block_ms,
            )
            for stream, handler in (
                (self.streams.control, self._on_control),
                (self.streams.results, self._on_result),
            )
        ]
        self._delayed: set[asyncio.Task[None]] = set()

    async def submit(self, execution_id: uuid.UUID) -> None:
        """Queue a committed, pending execution; any orchestrator may start it."""
        await self.queue.publish(self.streams.control, messages.start_message(execution_id))

    async def dispatch(self, tasks: Sequence[Task]) -> None:
        for task in tasks:
            if task.delay_seconds > 0:
                delayed = asyncio.create_task(self._publish_later(task))
                self._delayed.add(delayed)
                delayed.add_done_callback(self._delayed.discard)
            else:
                await self.queue.publish(self.streams.tasks, messages.task_message(task))

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        """Cancel in the database; a worker's late result is then ignored."""
        return await self.orchestrator.cancel(execution_id)

    async def run(self) -> None:
        """Read control messages and results until :meth:`aclose`."""
        await asyncio.gather(*(consumer.run() for consumer in self._consumers))

    async def aclose(self) -> None:
        """Stop reading and let the messages being handled finish their transactions."""
        for consumer in self._consumers:
            consumer.stop()
        for delayed in list(self._delayed):
            delayed.cancel()
        for consumer in self._consumers:
            await consumer.drain()

    async def _publish_later(self, task: Task) -> None:
        await asyncio.sleep(task.delay_seconds)
        try:
            await self.queue.publish(self.streams.tasks, messages.task_message(task))
        except Exception:
            logger.exception(
                "task_publish_failed", execution_id=str(task.execution_id), node_id=task.node_id
            )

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
