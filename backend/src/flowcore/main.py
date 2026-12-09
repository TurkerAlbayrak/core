"""ASGI application factory."""

from fastapi import FastAPI

from flowcore import __version__


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    return FastAPI(title="FlowCore", version=__version__)


app = create_app()
