"""Worker process: ``python -m flowcore.worker`` (docs/architecture/05-worker-queue.md).

Runs node tasks taken from the queue until SIGTERM or SIGINT, then stops taking tasks
and gives running nodes ``FLOWCORE_WORKER_SHUTDOWN_GRACE_SECONDS`` to finish. Start as
many as needed (``docker compose up --scale worker=3``); they share the work.
``FLOWCORE_WORKER_POOL=long`` makes a worker of the pool for long-running nodes. The API
must run with ``FLOWCORE_EXECUTION_MODE=queue`` for executions to reach them.
"""

import asyncio
import contextlib
import signal

from flowcore import __version__
from flowcore.config import Settings, get_settings
from flowcore.core.db import create_engine, create_sessionmaker
from flowcore.core.logging import configure_logging, get_logger
from flowcore.core.process import process_name
from flowcore.core.redis import create_redis
from flowcore.modules.events.bus import EventPublisher
from flowcore.modules.executions.messages import QUEUE_BLOCK_MS, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.worker import Worker, WorkerPool
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.queue.registry import WorkerRegistry

logger = get_logger(__name__)


async def serve(settings: Settings, stop: asyncio.Event) -> None:
    """Run a worker until ``stop`` is set, then shut it down gracefully."""
    timeout = settings.dependency_timeout_seconds
    engine = create_engine(settings.database_url, timeout_seconds=timeout)
    redis = create_redis(
        settings.redis_url, timeout_seconds=timeout, blocking_read_seconds=QUEUE_BLOCK_MS / 1000
    )
    worker = Worker(
        Orchestrator(
            create_sessionmaker(engine),
            get_registry(),
            EventPublisher(redis, prefix=settings.queue_prefix),
        ),
        RedisStreamsQueue(redis),
        worker_id=process_name(),
        registry=WorkerRegistry(redis, prefix=settings.queue_prefix),
        streams=Streams(settings.queue_prefix),
        pool=WorkerPool(settings.worker_pool),
        concurrency=settings.worker_concurrency,
        block_ms=QUEUE_BLOCK_MS,
    )
    logger.info(
        "worker_startup",
        version=__version__,
        pool=settings.worker_pool,
        concurrency=settings.worker_concurrency,
    )
    running = asyncio.create_task(worker.run())
    try:
        await stop.wait()
    finally:
        await worker.aclose(grace_seconds=settings.worker_shutdown_grace_seconds)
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
