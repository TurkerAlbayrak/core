"""The request session dependency against the application's real engine."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from flowcore.config import Environment, Settings
from flowcore.core.deps import SessionDep
from flowcore.main import create_app

pytestmark = pytest.mark.integration


def test_each_request_gets_a_working_session(database_url: str) -> None:
    app = create_app(
        Settings(_env_file=None, environment=Environment.TEST, database_url=database_url)
    )

    @app.get("/test/tables")
    async def tables(session: SessionDep) -> list[str]:
        result = await session.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1")
        )
        return list(result)

    with TestClient(app) as client:
        response = client.get("/test/tables")

    assert response.status_code == 200
    assert response.json() == [
        "alembic_version",
        "api_keys",
        "approvals",
        "dead_letters",
        "executions",
        "node_runs",
        "refresh_tokens",
        "schedules",
        "users",
        "webhooks",
        "workflow_environments",
        "workflow_versions",
        "workflows",
        "workspace_members",
        "workspaces",
    ]
