"""Scheduler process: ``python -m flowcore.scheduler`` (05-worker-queue.md, Scheduler).

Moves delayed messages (retry backoffs) to their streams once they are due, starts the
workflows whose schedules are due, resumes executions whose wait or approval time is over
and publishes work that never reached the queue. Run two for availability: one leads, the
other takes over within the lock's TTL when it dies.
Stops on SIGTERM or SIGINT and hands leadership over at once.
"""

import asyncio
import contextlib
import signal
import uuid
from functools import partial

from flowcore import __version__
from flowcore.config import Settings, get_settings
from flowcore.core.db import create_engine, create_sessionmaker
from flowcore.core.logging import configure_logging, get_logger
from flowcore.core.process import process_name
from flowcore.core.redis import create_redis
from flowcore.modules.events.bus import EventPublisher
from flowcore.modules.executions.messages import Streams, start_message
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import publish_tasks
from flowcore.modules.executions.sweep import UnpublishedSweep
from flowcore.modules.executions.waits import RESUME_INTERVAL_SECONDS, DueWaits
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.scheduler.leader import LeaderLock
from flowcore.modules.scheduler.service import Job, Scheduler, publish_due
from flowcore.modules.triggers.service import start_due_schedules

logger = get_logger(__name__)

DELAYED_INTERVAL_SECONDS = 0.5
SCHEDULES_INTERVAL_SECONDS = 1.0
SWEEP_INTERVAL_SECONDS = 30.0


async def serve(settings: Settings, stop: asyncio.Event) -> None:
    """Run a scheduler until ``stop`` is set."""
    timeout = settings.dependency_timeout_seconds
    engine = create_engine(settings.database_url, timeout_seconds=timeout)
    redis = create_redis(settings.redis_url, timeout_seconds=timeout)
    streams = Streams(settings.queue_prefix)
    queue = RedisStreamsQueue(redis)
    sessions = create_sessionmaker(engine)
    orchestrator = Orchestrator(
        sessions, get_registry(), EventPublisher(redis, prefix=settings.queue_prefix)
    )
    sweep = UnpublishedSweep(sessions, orchestrator, queue, redis, streams)
    waits = DueWaits(sessions, orchestrator, partial(publish_tasks, queue, streams))

    async def submit(execution_id: uuid.UUID) -> None:
        await queue.publish(streams.control, start_message(execution_id))

    scheduler = Scheduler(
        LeaderLock(redis, f"{settings.queue_prefix}:lock:scheduler", process_name()),
        [
            Job(
                "delayed",
                partial(publish_due, queue, streams.delayed),
                DELAYED_INTERVAL_SECONDS,
            ),
            Job(
                "schedules",
                partial(start_due_schedules, sessions, submit),
                SCHEDULES_INTERVAL_SECONDS,
            ),
            Job("waits", waits.run, RESUME_INTERVAL_SECONDS),
            Job("unpublished", sweep.run, SWEEP_INTERVAL_SECONDS),
        ],
    )
    logger.info("scheduler_startup", version=__version__)
    running = asyncio.create_task(scheduler.run())
    try:
        await stop.wait()
    finally:
        await scheduler.aclose()
        await running
        await redis.aclose()
        await engine.dispose()


async def _main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.use_json_logs)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        # Not available on Windows; Ctrl+C then ends the run via KeyboardInterrupt.
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(signum, stop.set)
    await serve(settings, stop)


def main() -> None:  # pragma: no cover - exercised by running the process
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_main())


if __name__ == "__main__":  # pragma: no cover
    main()
