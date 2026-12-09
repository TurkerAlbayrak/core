"""Readiness against real PostgreSQL and Redis (docker compose or CI services)."""

import pytest
from fastapi.testclient import TestClient

from flowcore.config import Environment, Settings
from flowcore.main import create_app

pytestmark = pytest.mark.integration


def test_ready_with_real_dependencies() -> None:
    settings = Settings(environment=Environment.TEST)

    with TestClient(create_app(settings)) as client:
        response = client.get("/ready")

    assert response.status_code == 200, response.text
    assert response.json()["checks"] == {"database": "ok", "redis": "ok"}


def test_ready_reports_unreachable_database() -> None:
    settings = Settings(
        environment=Environment.TEST,
        database_url="postgresql+asyncpg://flowcore:flowcore@127.0.0.1:1/flowcore",
        dependency_timeout_seconds=1,
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "error"
