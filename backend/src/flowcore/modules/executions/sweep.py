"""Publishes work that was committed but never reached the queue (05-worker-queue.md).

The database commits first and the queue is told afterwards, so a process that dies or
loses Redis in between leaves a ``pending`` execution no orchestrator starts, or a
``queued`` node run no worker takes. Those rows are the outbox (ADR-0007): the scheduler
runs this sweep, which publishes again whatever has waited longer than ``min_age``.

Waiting long is not proof of being lost, so it may publish a message twice. That does no
harm (a second delivery is skipped, ADR-0003) but must not feed a backlog: nothing is
published to a stream that still holds unread messages, and a node run is not looked at
again before another ``min_age`` has passed.
"""

from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.logging import get_logger
from flowcore.modules.executions import messages, repository
from flowcore.modules.executions.messages import ORCHESTRATORS, WORKERS, WORKERS_LONG, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.tasks import Lane
from flowcore.modules.queue.base import TaskQueue
from flowcore.modules.queue.stats import has_unread

logger = get_logger(__name__)

SWEEP_BATCH = 100
MIN_AGE = timedelta(seconds=60)


class UnpublishedSweep:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        orchestrator: Orchestrator,
        queue: TaskQueue,
        redis: Redis,
        streams: Streams,
        *,
        min_age: timedelta = MIN_AGE,
    ) -> None:
        self._sessions = sessions
        self._orchestrator = orchestrator
        self._queue = queue
        self._redis = redis
        self._streams = streams
        self._min_age = min_age

    async def run(self) -> int:
        """One pass; returns how many messages it published."""
        before = datetime.now(UTC) - self._min_age
        return await self._start_executions(before) + await self._send_tasks(before)

    async def _start_executions(self, before: datetime) -> int:
        if await has_unread(self._redis, self._streams.control, ORCHESTRATORS):
            return 0
        async with self._sessions() as session:
            found = await repository.list_unstarted(session, before, limit=SWEEP_BATCH)
        for execution_id in found:
            await self._queue.publish(self._streams.control, messages.start_message(execution_id))
            logger.warning("execution_start_resent", execution_id=str(execution_id))
        return len(found)

    async def _send_tasks(self, before: datetime) -> int:
        async with self._sessions() as session:
            found = await repository.list_with_stale_tasks(session, before, limit=SWEEP_BATCH)
        if not found:
            return 0
        busy = {
            lane
            for lane in Lane
            if await has_unread(
                self._redis,
                self._streams.tasks_for(lane),
                WORKERS_LONG if lane is Lane.LONG else WORKERS,
            )
        }
        sent = 0
        for execution_id in found:
            for task in await self._orchestrator.stale_tasks(execution_id, before):
                if task.lane in busy:
                    continue
                stream = self._streams.tasks_for(task.lane)
                await self._queue.publish(stream, messages.task_message(task))
                logger.warning(
                    "task_resent",
                    execution_id=str(execution_id),
                    node_id=task.node_id,
                    attempt=task.attempt,
                )
                sent += 1
        return sent
