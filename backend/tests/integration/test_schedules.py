"""Schedules: the API, and the scheduler starting the ones that are due."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import (
    Execution,
    Schedule,
    User,
    Workflow,
    WorkflowVersion,
    Workspace,
    WorkspaceRole,
)
from flowcore.modules.executions.models import TriggerType
from flowcore.modules.executions.service import new_execution
from flowcore.modules.triggers.service import record_due_schedules, start_due_schedules
from tests.engine import Sessions
from tests.factories import make_member, make_user, make_workflow, make_workspace
from tests.workflow_definitions import simple_definition

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


@pytest.fixture
def headers(owner: User, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(owner)


@pytest.fixture
async def base(session: AsyncSession, workspace: Workspace) -> str:
    workflow, _ = await make_workflow(session, workspace, definition=simple_definition())
    return f"/api/v1/workspaces/{workspace.id}/workflows/{workflow.id}/schedules"


async def test_create_list_update_and_delete_a_schedule(
    api_client: AsyncClient, headers: dict[str, str], base: str
) -> None:
    created = await api_client.post(
        base,
        json={"cron": "0 9 * * 1-5", "timezone": "Europe/Istanbul", "input": {"report": "daily"}},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    schedule = created.json()["data"]
    assert (schedule["cron"], schedule["timezone"], schedule["enabled"]) == (
        "0 9 * * 1-5",
        "Europe/Istanbul",
        True,
    )
    next_run = datetime.fromisoformat(schedule["next_run_at"])
    assert datetime.now(UTC) < next_run <= datetime.now(UTC) + timedelta(days=4)
    assert next_run.astimezone(UTC).hour == 6  # 09:00 in Istanbul
    url = f"{base}/{schedule['id']}"

    listed = await api_client.get(base, headers=headers)
    fetched = await api_client.get(url, headers=headers)
    assert [s["id"] for s in listed.json()["data"]] == [schedule["id"]]
    assert fetched.json()["data"] == schedule

    updated = await api_client.patch(url, json={"cron": "30 * * * *"}, headers=headers)
    assert updated.status_code == 200
    assert datetime.fromisoformat(updated.json()["data"]["next_run_at"]).minute == 30
    assert updated.json()["data"]["input"] == {"report": "daily"}

    assert (await api_client.delete(url, headers=headers)).status_code == 204
    assert (await api_client.get(url, headers=headers)).status_code == 404


@pytest.mark.parametrize(
    "body",
    [{"cron": "61 * * * * *"}, {"cron": "0 9 * * *", "timezone": "Nowhere/City"}],
)
async def test_an_invalid_schedule_is_rejected(
    api_client: AsyncClient, headers: dict[str, str], base: str, body: dict[str, str]
) -> None:
    response = await api_client.post(base, json=body, headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "schedule.invalid"


async def test_switching_a_schedule_back_on_starts_from_now(
    api_client: AsyncClient,
    headers: dict[str, str],
    base: str,
    session: AsyncSession,
) -> None:
    created = await api_client.post(
        base, json={"cron": "*/5 * * * *", "enabled": False}, headers=headers
    )
    schedule = await session.get(Schedule, uuid.UUID(created.json()["data"]["id"]))
    assert schedule is not None
    schedule.next_run_at = datetime(2020, 1, 1, tzinfo=UTC)  # long overdue
    await session.flush()

    response = await api_client.patch(
        f"{base}/{schedule.id}", json={"enabled": True}, headers=headers
    )

    assert datetime.fromisoformat(response.json()["data"]["next_run_at"]) > datetime.now(UTC)


async def test_viewers_may_look_but_not_change(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    base: str,
) -> None:
    viewer = auth_headers(await make_member(session, workspace, WorkspaceRole.VIEWER))

    assert (await api_client.get(base, headers=viewer)).status_code == 200
    created = await api_client.post(base, json={"cron": "0 9 * * *"}, headers=viewer)
    assert created.status_code == 403


async def test_a_schedule_of_another_workflow_is_not_found(
    api_client: AsyncClient,
    headers: dict[str, str],
    session: AsyncSession,
    workspace: Workspace,
    base: str,
) -> None:
    other, _ = await make_workflow(session, workspace, definition=simple_definition())
    created = await api_client.post(base, json={"cron": "0 9 * * *"}, headers=headers)
    schedule_id = created.json()["data"]["id"]

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}/workflows/{other.id}/schedules/{schedule_id}",
        headers=headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "schedule.not_found"


async def make_schedule(
    sessions: Sessions, *, is_active: bool = True, **values: object
) -> Schedule:
    async with sessions() as session, session.begin():
        workspace = await make_workspace(session)
        workflow, _ = await make_workflow(
            session, workspace, definition=simple_definition(), is_active=is_active
        )
        schedule = Schedule(
            **{
                "workspace_id": workspace.id,
                "workflow_id": workflow.id,
                "cron": "0 * * * *",
                "next_run_at": datetime(2026, 12, 22, 9, 0, tzinfo=UTC),
                "input": {"source": "cron"},
            }
            | values
        )
        session.add(schedule)
    return schedule


NOW = datetime(2026, 12, 22, 9, 0, 30, tzinfo=UTC)


async def test_a_due_schedule_starts_its_workflow_and_moves_on(
    committing_sessions: Sessions,
) -> None:
    schedule = await make_schedule(committing_sessions)

    [execution_id] = await record_due_schedules(committing_sessions, now=NOW)

    async with committing_sessions() as session:
        execution = await session.get(Execution, execution_id)
        stored = await session.get(Schedule, schedule.id)
    assert execution is not None
    assert stored is not None
    assert execution.trigger_type is TriggerType.SCHEDULE
    assert execution.workflow_id == schedule.workflow_id
    assert execution.input == {"source": "cron", "scheduled_at": "2026-12-22T09:00:00+00:00"}
    assert execution.idempotency_key == f"schedule:{schedule.id}:2026-12-22T09:00:00+00:00"
    assert stored.last_run_at == datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    assert stored.next_run_at == datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    assert await record_due_schedules(committing_sessions, now=NOW) == []  # not due again


async def test_a_run_that_already_exists_does_not_hold_up_other_schedules(
    committing_sessions: Sessions,
) -> None:
    taken = await make_schedule(committing_sessions)
    other = await make_schedule(committing_sessions)
    async with committing_sessions() as session, session.begin():
        workflow = await session.get(Workflow, taken.workflow_id)
        assert workflow is not None
        version = await session.get(WorkflowVersion, workflow.active_version_id)
        assert version is not None
        session.add(  # e.g. started by hand with the same Idempotency-Key
            new_execution(
                version,
                workspace_id=taken.workspace_id,
                trigger_type=TriggerType.MANUAL,
                payload={},
                idempotency_key=f"schedule:{taken.id}:2026-12-22T09:00:00+00:00",
            )
        )

    [execution_id] = await record_due_schedules(committing_sessions, now=NOW)

    async with committing_sessions() as session:
        execution = await session.get(Execution, execution_id)
        stored = [await session.get(Schedule, s.id) for s in (taken, other)]
    assert execution is not None
    assert execution.workflow_id == other.workflow_id
    ten = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    assert [s.next_run_at for s in stored if s is not None] == [ten, ten]  # neither is stuck


async def test_missed_runs_are_not_replayed(committing_sessions: Sessions) -> None:
    schedule = await make_schedule(
        committing_sessions, next_run_at=datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
    )

    started = await record_due_schedules(committing_sessions, now=NOW)

    assert len(started) == 1  # one run for the whole outage
    async with committing_sessions() as session:
        stored = await session.get(Schedule, schedule.id)
    assert stored is not None
    assert stored.next_run_at == datetime(2026, 12, 22, 10, 0, tzinfo=UTC)


async def test_inactive_workflows_and_disabled_schedules_do_not_run(
    committing_sessions: Sessions,
) -> None:
    inactive = await make_schedule(committing_sessions, is_active=False)
    disabled = await make_schedule(committing_sessions, enabled=False)

    assert await record_due_schedules(committing_sessions, now=NOW) == []

    async with committing_sessions() as session:
        skipped = await session.get(Schedule, inactive.id)
        untouched = await session.get(Schedule, disabled.id)
        executions = (await session.scalars(select(Execution))).all()
    assert skipped is not None
    assert untouched is not None
    assert skipped.next_run_at == datetime(2026, 12, 22, 10, 0, tzinfo=UTC)  # skipped this run
    assert untouched.next_run_at == datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    assert executions == []


async def test_a_schedule_that_became_invalid_is_switched_off(
    committing_sessions: Sessions,
) -> None:
    broken = await make_schedule(committing_sessions, timezone="Gone/Zone")

    assert await record_due_schedules(committing_sessions, now=NOW) == []

    async with committing_sessions() as session:
        stored = await session.get(Schedule, broken.id)
    assert stored is not None
    assert not stored.enabled


async def test_started_executions_are_handed_to_the_engine(
    committing_sessions: Sessions,
) -> None:
    await make_schedule(committing_sessions, next_run_at=datetime(2020, 1, 1, tzinfo=UTC))
    submitted: list[uuid.UUID] = []

    async def submit(execution_id: uuid.UUID) -> None:
        submitted.append(execution_id)

    assert await start_due_schedules(committing_sessions, submit) == 1
    assert len(submitted) == 1
