"""Dashboard figures and recent activity."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User, Workspace
from flowcore.modules.executions.state import ExecutionStatus
from tests.factories import make_execution, make_user, make_workflow, make_workspace

pytestmark = pytest.mark.integration

type Headers = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session, display_name="Ada")


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


async def get(
    client: AsyncClient, workspace: Workspace, path: str, headers: dict[str, str], **params: Any
) -> Any:
    response = await client.get(
        f"/api/v1/workspaces/{workspace.id}/{path}", headers=headers, params=params
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


async def test_an_empty_workspace_has_no_rates(
    api_client: AsyncClient, workspace: Workspace, owner: User, auth_headers: Headers
) -> None:
    data = await get(api_client, workspace, "stats/overview", auth_headers(owner), days=3)

    assert data["workflows"] == {"total": 0, "active": 0}
    assert data["executions"]["total"] == 0
    assert data["executions"]["success_rate"] is None
    assert data["executions"]["average_seconds"] is None
    assert [(day["succeeded"], day["failed"]) for day in data["daily"]] == [(0, 0)] * 3


async def test_overview_counts_the_period_of_this_workspace_only(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    owner: User,
    auth_headers: Headers,
) -> None:
    now = datetime.now(UTC)
    _, version = await make_workflow(session, workspace, is_active=True)
    await make_workflow(session, workspace)
    await make_workflow(session, workspace, deleted_at=now)

    async def run(status: ExecutionStatus, days_ago: int, seconds: int = 1) -> None:
        at = now - timedelta(days=days_ago)
        await make_execution(
            session,
            version,
            workspace,
            status=status,
            created_at=at,
            started_at=at,
            finished_at=at + timedelta(seconds=seconds),
        )

    await run(ExecutionStatus.SUCCEEDED, 0, seconds=2)
    await run(ExecutionStatus.SUCCEEDED, 1, seconds=4)
    await run(ExecutionStatus.SUCCEEDED, 1, seconds=6)
    await run(ExecutionStatus.FAILED, 1, seconds=100)
    await run(ExecutionStatus.CANCELLED, 0)
    await run(ExecutionStatus.FAILED, 2)  # before the period
    await make_execution(session, version, workspace, status=ExecutionStatus.RUNNING)
    foreign = await make_workspace(session)
    _, foreign_version = await make_workflow(session, foreign, is_active=True)
    await make_execution(session, foreign_version, foreign)

    data = await get(api_client, workspace, "stats/overview", auth_headers(owner), days=2)

    assert data["workflows"] == {"total": 2, "active": 1}
    assert data["executions"] == {
        "total": 6,
        "succeeded": 3,
        "failed": 1,
        "cancelled": 1,
        "unfinished": 1,
        "success_rate": 0.75,
        "average_seconds": 4.0,
    }
    today = now.date()
    assert data["daily"] == [
        {"date": str(today - timedelta(days=1)), "succeeded": 2, "failed": 1},
        {"date": str(today), "succeeded": 1, "failed": 0},
    ]


async def test_days_start_at_midnight_of_the_given_time_zone(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    owner: User,
    auth_headers: Headers,
) -> None:
    _, version = await make_workflow(session, workspace)
    # The same instant is one day later in Kiritimati (UTC+14) than in Niue (UTC-11).
    await make_execution(session, version, workspace, status=ExecutionStatus.SUCCEEDED)

    async def day(timezone: str) -> str:
        data = await get(
            api_client, workspace, "stats/overview", auth_headers(owner), timezone=timezone
        )
        (found,) = [entry["date"] for entry in data["daily"] if entry["succeeded"]]
        assert found == data["daily"][-1]["date"]  # today, wherever that is
        return str(found)

    assert await day("Pacific/Kiritimati") > await day("Pacific/Niue")


@pytest.mark.parametrize("name", ["Mars/Olympus", "../etc/passwd", ""])
async def test_an_unknown_time_zone_is_refused(
    api_client: AsyncClient,
    workspace: Workspace,
    owner: User,
    auth_headers: Headers,
    name: str,
) -> None:
    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}/stats/overview",
        headers=auth_headers(owner),
        params={"timezone": name},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request.unknown_timezone"


async def test_activity_merges_executions_and_versions(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    owner: User,
    auth_headers: Headers,
) -> None:
    workflow, version = await make_workflow(session, workspace, name="Orders")
    later = version.created_at + timedelta(minutes=1)
    execution = await make_execution(
        session, version, workspace, created_at=later, created_by=owner.id
    )
    foreign = await make_workspace(session)
    await make_workflow(session, foreign)

    entries = await get(api_client, workspace, "activity", auth_headers(owner))

    assert [entry["kind"] for entry in entries] == ["execution", "version"]
    assert entries[0]["execution_id"] == str(execution.id)
    assert (entries[0]["status"], entries[0]["trigger_type"]) == ("pending", "manual")
    assert (entries[0]["actor"], entries[1]["actor"]) == ("Ada", None)
    assert {entry["workflow_name"] for entry in entries} == {"Orders"}
    assert {entry["workflow_id"] for entry in entries} == {str(workflow.id)}
    assert entries[1]["number"] == 1

    assert len(await get(api_client, workspace, "activity", auth_headers(owner), limit=1)) == 1


async def test_other_workspaces_are_not_found(
    api_client: AsyncClient, session: AsyncSession, owner: User, auth_headers: Headers
) -> None:
    foreign = await make_workspace(session)
    for path in ("stats/overview", "activity"):
        response = await api_client.get(
            f"/api/v1/workspaces/{foreign.id}/{path}", headers=auth_headers(owner)
        )
        assert response.status_code == 404
