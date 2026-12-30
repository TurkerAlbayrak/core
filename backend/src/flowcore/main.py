"""ASGI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from functools import partial

from fastapi import FastAPI

from flowcore import __version__
from flowcore.config import ExecutionMode, Settings, get_settings
from flowcore.core.db import create_engine, create_sessionmaker, ping_database
from flowcore.core.errors import ERROR_RESPONSES, register_exception_handlers
from flowcore.core.logging import configure_logging, get_logger
from flowcore.core.middleware import RequestIdMiddleware
from flowcore.core.process import process_name
from flowcore.core.redis import create_redis, ping_redis
from flowcore.modules.approvals.router import router as approvals_router
from flowcore.modules.auth.router import router as auth_router
from flowcore.modules.events.bus import EventHub, EventPublisher
from flowcore.modules.events.router import router as live_router
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.messages import QUEUE_BLOCK_MS, Streams
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher
from flowcore.modules.executions.router import router as executions_router
from flowcore.modules.executions.waits import DueWaits
from flowcore.modules.insights.router import router as insights_router
from flowcore.modules.monitoring.router import router as monitoring_router
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.nodes.router import router as nodes_router
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.queue.registry import WorkerRegistry
from flowcore.modules.system.router import router as system_router
from flowcore.modules.triggers.router import events_router, hooks_router
from flowcore.modules.triggers.router import router as triggers_router
from flowcore.modules.workflows.router import router as workflows_router
from flowcore.modules.workspaces.router import router as workspaces_router

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    timeout = settings.dependency_timeout_seconds
    engine = create_engine(settings.database_url, timeout_seconds=timeout)
    redis = create_redis(settings.redis_url, timeout_seconds=timeout)

    app.state.engine = engine
    app.state.sessionmaker = create_sessionmaker(engine)
    app.state.redis = redis
    app.state.readiness_checks = {
        "database": partial(ping_database, engine),
        "redis": partial(ping_redis, redis),
    }
    app.state.event_hub = EventHub(redis, prefix=settings.queue_prefix)
    orchestrator = Orchestrator(
        app.state.sessionmaker,
        get_registry(),
        EventPublisher(redis, prefix=settings.queue_prefix),
    )
    logger.info(
        "startup",
        version=__version__,
        environment=settings.environment,
        execution_mode=settings.execution_mode,
    )
    async with AsyncExitStack() as stack:
        stack.push_async_callback(engine.dispose)
        stack.push_async_callback(redis.aclose)
        listening = asyncio.create_task(app.state.event_hub.run())
        stack.push_async_callback(_cancel, listening)
        if settings.execution_mode is ExecutionMode.QUEUE:
            # Its own client: blocking reads must not hold up readiness pings.
            queue_redis = create_redis(
                settings.redis_url,
                timeout_seconds=timeout,
                blocking_read_seconds=QUEUE_BLOCK_MS / 1000,
            )
            stack.push_async_callback(queue_redis.aclose)
            dispatcher = QueueDispatcher(
                orchestrator,
                RedisStreamsQueue(queue_redis),
                name=process_name(),
                streams=Streams(settings.queue_prefix),
                block_ms=QUEUE_BLOCK_MS,
                registry=WorkerRegistry(queue_redis, prefix=settings.queue_prefix),
            )
            consuming = asyncio.create_task(dispatcher.run())
            stack.push_async_callback(_stop_consuming, dispatcher, consuming)
            app.state.dispatcher = dispatcher
        else:
            in_process = InProcessDispatcher(orchestrator)
            stack.push_async_callback(in_process.aclose)  # before the engine goes away
            app.state.dispatcher = in_process
            waits = DueWaits(app.state.sessionmaker, orchestrator, in_process.dispatch)
            stop = asyncio.Event()
            polling = asyncio.create_task(waits.poll(stop))
            stack.push_async_callback(_stop_polling, stop, polling)
        yield
    logger.info("shutdown")


async def _cancel(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def _stop_polling(stop: asyncio.Event, polling: asyncio.Task[None]) -> None:
    stop.set()
    await polling


async def _stop_consuming(dispatcher: QueueDispatcher, consuming: asyncio.Task[None]) -> None:
    await dispatcher.aclose()
    await consuming


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.use_json_logs)

    app = FastAPI(
        title="FlowCore", version=__version__, lifespan=lifespan, responses=ERROR_RESPONSES
    )
    app.state.settings = settings
    app.add_middleware(RequestIdMiddleware)
    register_exception_handlers(app)
    app.include_router(monitoring_router)
    app.include_router(auth_router)
    app.include_router(workspaces_router)
    app.include_router(nodes_router)
    app.include_router(workflows_router)
    app.include_router(executions_router)
    app.include_router(approvals_router)
    app.include_router(triggers_router)
    app.include_router(hooks_router)
    app.include_router(events_router)
    app.include_router(system_router)
    app.include_router(insights_router)
    app.include_router(live_router)
    return app


app = create_app()
