"""Scheduler process: ``python -m flowcore.scheduler`` (05-worker-queue.md, Scheduler).

Moves delayed messages (retry backoffs) to their streams once they are due. Run two
for availability: one leads, the other takes over within the lock's TTL when it dies.
Stops on SIGTERM or SIGINT and hands leadership over at once.
"""

import asyncio
import contextlib
import signal
from functools import partial

from flowcore import __version__
from flowcore.config import Settings, get_settings
from flowcore.core.logging import configure_logging, get_logger
from flowcore.core.process import process_name
from flowcore.core.redis import create_redis
from flowcore.modules.executions.messages import Streams
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.scheduler.leader import LeaderLock
from flowcore.modules.scheduler.service import Job, Scheduler, publish_due

logger = get_logger(__name__)

DELAYED_INTERVAL_SECONDS = 0.5


async def serve(settings: Settings, stop: asyncio.Event) -> None:
    """Run a scheduler until ``stop`` is set."""
    redis = create_redis(settings.redis_url, timeout_seconds=settings.dependency_timeout_seconds)
    streams = Streams(settings.queue_prefix)
    queue = RedisStreamsQueue(redis)
    scheduler = Scheduler(
        LeaderLock(redis, f"{settings.queue_prefix}:lock:scheduler", process_name()),
        [
            Job(
                "delayed",
                partial(publish_due, queue, streams.delayed),
                DELAYED_INTERVAL_SECONDS,
            ),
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
