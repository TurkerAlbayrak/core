"""The scheduler: periodic jobs that must run in exactly one process (05 §Scheduler).

Several scheduler processes may run; they compete for a :class:`LeaderLock` and only
the holder runs the jobs. The lock is renewed every ``renew_seconds``, also while a job
runs, and expires after its TTL, so a standby takes over within that time when the leader
dies. Each job is
also safe to run twice (moving delayed messages is atomic, schedules are locked rows
with an idempotency key), so a short overlap while leadership changes does no harm.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from flowcore.core.logging import get_logger
from flowcore.modules.queue.base import TaskQueue
from flowcore.modules.scheduler.leader import LeaderLock

logger = get_logger(__name__)

# How often the loop wakes up to see whether a job is due.
_TICK_SECONDS = 0.05


@dataclass(frozen=True, slots=True)
class Job:
    name: str
    run: Callable[[], Awaitable[object]]
    interval_seconds: float


class Scheduler:
    def __init__(
        self, lock: LeaderLock, jobs: Sequence[Job], *, renew_seconds: float = 3.0
    ) -> None:
        self.lock = lock
        self.jobs = tuple(jobs)
        self._renew_seconds = renew_seconds
        self._stopping = asyncio.Event()
        self._lock_in_use = asyncio.Lock()  # a renewal in progress must not undo a release
        self.is_leader = False

    async def run(self) -> None:
        """Renew leadership and run due jobs until :meth:`aclose`."""
        await self._renew_unless_stopping()
        renewing = asyncio.create_task(self._keep_leadership())
        next_run = {job.name: 0.0 for job in self.jobs}
        try:
            while not self._stopping.is_set():
                for job in self.jobs:
                    # Asked before every job: the one before may have taken long.
                    if not self.is_leader or self._stopping.is_set():
                        break
                    now = time.monotonic()
                    if now >= next_run[job.name]:
                        next_run[job.name] = now + job.interval_seconds
                        await self._run_job(job)
                await self._pause(_TICK_SECONDS)
        finally:
            self._stopping.set()
            await renewing

    async def aclose(self) -> None:
        """Stop and hand leadership over at once."""
        self._stopping.set()
        async with self._lock_in_use:
            if self.is_leader:
                try:
                    await self.lock.release()
                except Exception:
                    logger.exception("scheduler_release_failed")
                self.is_leader = False

    async def _pause(self, seconds: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._stopping.wait(), seconds)

    async def _keep_leadership(self) -> None:
        while not self._stopping.is_set():
            await self._pause(self._renew_seconds)
            await self._renew_unless_stopping()

    async def _renew_unless_stopping(self) -> None:
        async with self._lock_in_use:
            if not self._stopping.is_set():
                await self._renew()

    async def _renew(self) -> None:
        try:
            leader = await self.lock.acquire_or_renew()
        except Exception:
            # Redis is down: stop working, a lock we cannot renew may already be lost.
            logger.exception("scheduler_lock_failed")
            leader = False
        if leader != self.is_leader:
            logger.info("scheduler_leadership", leader=leader, owner=self.lock.owner)
        self.is_leader = leader

    @staticmethod
    async def _run_job(job: Job) -> None:
        try:
            await job.run()
        except Exception:
            # The next interval tries again; one failure must not stop the others.
            logger.exception("scheduler_job_failed", job=job.name)


DUE_BATCH = 100
MAX_DUE_BATCHES = 50  # per run, so a large backlog does not keep the other jobs waiting


async def publish_due(queue: TaskQueue, delayed: str) -> int:
    """Move the due messages of ``delayed`` to their streams; returns how many.

    What is left after :data:`MAX_DUE_BATCHES` waits for the next run.
    """
    moved = 0
    for _ in range(MAX_DUE_BATCHES):
        batch = await queue.publish_due(delayed, limit=DUE_BATCH)
        moved += batch
        if batch < DUE_BATCH:
            break
    return moved
