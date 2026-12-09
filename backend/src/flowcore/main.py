"""ASGI application factory."""

from fastapi import FastAPI

from flowcore import __version__
from flowcore.config import Settings, get_settings
from flowcore.core.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the FastAPI application."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=settings.use_json_logs)

    app = FastAPI(title="FlowCore", version=__version__)
    app.state.settings = settings
    return app


app = create_app()
