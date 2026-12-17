"""ASGI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from fastapi import FastAPI

from flowcore import __version__
from flowcore.config import Settings, get_settings
from flowcore.core.db import create_engine, create_sessionmaker, ping_database
from flowcore.core.errors import ERROR_RESPONSES, register_exception_handlers
from flowcore.core.logging import configure_logging, get_logger
from flowcore.core.middleware import RequestIdMiddleware
from flowcore.core.redis import create_redis, ping_redis
from flowcore.modules.auth.router import router as auth_router
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.router import router as executions_router
from flowcore.modules.monitoring.router import router as monitoring_router
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.nodes.router import router as nodes_router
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
    dispatcher = InProcessDispatcher(Orchestrator(app.state.sessionmaker, get_registry()))
    app.state.dispatcher = dispatcher
    app.state.redis = redis
    app.state.readiness_checks = {
        "database": partial(ping_database, engine),
        "redis": partial(ping_redis, redis),
    }
    logger.info("startup", version=__version__, environment=settings.environment)
    try:
        yield
    finally:
        await dispatcher.aclose()  # before the engine goes away
        await redis.aclose()
        await engine.dispose()
        logger.info("shutdown")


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
    return app


app = create_app()
