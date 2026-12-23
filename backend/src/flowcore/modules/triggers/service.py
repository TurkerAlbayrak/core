"""Schedules: cron definitions of a workflow, and starting the ones that are due.

Only an active workflow (``is_active``) is started by its triggers; a manual run works
either way. A schedule that was due several times while nothing ran (the scheduler was
down) runs once, then continues from the present: missed runs are not replayed.
"""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.errors import NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.modules.executions.models import Execution, TriggerType
from flowcore.modules.executions.service import new_execution
from flowcore.modules.triggers.cron import InvalidScheduleError, next_run
from flowcore.modules.triggers.models import Schedule
from flowcore.modules.triggers.schemas import ScheduleCreate, ScheduleUpdate
from flowcore.modules.workflows import service as workflows
from flowcore.modules.workflows.models import Workflow, WorkflowVersion
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)

# Schedules started per scheduler pass; the rest wait for the next one.
DUE_BATCH = 100


def _now() -> datetime:
    return datetime.now(UTC)


def _first_run(cron: str, timezone: str) -> datetime:
    try:
        return next_run(cron, timezone, _now())
    except InvalidScheduleError as exc:
        raise UnprocessableError(str(exc), code="schedule.invalid") from exc


async def list_schedules(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID
) -> Sequence[Schedule]:
    await workflows.get_workflow(session, access, workflow_id)
    result = await session.scalars(
        select(Schedule).where(Schedule.workflow_id == workflow_id).order_by(Schedule.id)
    )
    return result.all()


async def create_schedule(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, body: ScheduleCreate
) -> Schedule:
    await workflows.get_workflow(session, access, workflow_id)
    schedule = Schedule(
        workspace_id=access.workspace.id,
        workflow_id=workflow_id,
        cron=body.cron,
        timezone=body.timezone,
        input=body.input,
        enabled=body.enabled,
        next_run_at=_first_run(body.cron, body.timezone),
        created_by=access.actor_id,
    )
    session.add(schedule)
    await session.commit()
    await session.refresh(schedule)
    logger.info("schedule_created", schedule_id=str(schedule.id), workflow_id=str(workflow_id))
    return schedule


async def get_schedule(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, schedule_id: uuid.UUID
) -> Schedule:
    await workflows.get_workflow(session, access, workflow_id)
    schedule = await session.get(Schedule, schedule_id)
    if schedule is None or schedule.workflow_id != workflow_id:
        raise NotFoundError("Schedule not found", code="schedule.not_found")
    return schedule


async def update_schedule(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    schedule_id: uuid.UUID,
    body: ScheduleUpdate,
) -> Schedule:
    schedule = await get_schedule(session, access, workflow_id, schedule_id)
    timing_changed = (body.cron is not None and body.cron != schedule.cron) or (
        body.timezone is not None and body.timezone != schedule.timezone
    )
    enabled_now = body.enabled is True and not schedule.enabled
    if body.cron is not None:
        schedule.cron = body.cron
    if body.timezone is not None:
        schedule.timezone = body.timezone
    if body.input is not None:
        schedule.input = body.input
    if body.enabled is not None:
        schedule.enabled = body.enabled
    if timing_changed or enabled_now:
        # From now on: a schedule switched back on does not catch up on missed runs.
        schedule.next_run_at = _first_run(schedule.cron, schedule.timezone)
    await session.commit()
    await session.refresh(schedule)
    return schedule


async def delete_schedule(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, schedule_id: uuid.UUID
) -> None:
    schedule = await get_schedule(session, access, workflow_id, schedule_id)
    await session.delete(schedule)
    await session.commit()
    logger.info("schedule_deleted", schedule_id=str(schedule_id))


async def record_due_schedules(
    sessions: async_sessionmaker[AsyncSession], *, now: datetime | None = None
) -> list[uuid.UUID]:
    """Record a pending execution for every due schedule; returns their ids.

    Due rows are locked with SKIP LOCKED, so two schedulers that overlap while the
    leadership changes never take the same schedule; the idempotency key
    ``schedule:{id}:{time}`` would also refuse a second execution of the same run. Such a
    run is skipped on its own: it must not hold up the other due schedules.
    """
    now = now or _now()
    started: list[Execution] = []
    async with sessions() as session, session.begin():
        due = await session.scalars(
            select(Schedule)
            .where(Schedule.enabled, Schedule.next_run_at <= now)
            .order_by(Schedule.next_run_at)
            .limit(DUE_BATCH)
            .with_for_update(skip_locked=True)
        )
        for schedule in due.all():
            fire_at = schedule.next_run_at
            schedule.last_run_at = fire_at
            try:
                schedule.next_run_at = next_run(schedule.cron, schedule.timezone, max(now, fire_at))
            except InvalidScheduleError:
                # Valid when saved; e.g. its time zone left the tz database since.
                logger.exception("schedule_disabled", schedule_id=str(schedule.id))
                schedule.enabled = False
                continue
            version = await runnable_version(session, schedule.workflow_id)
            if version is None:
                logger.info("schedule_skipped_inactive", schedule_id=str(schedule.id))
                continue
            execution = new_execution(
                version,
                workspace_id=schedule.workspace_id,
                trigger_type=TriggerType.SCHEDULE,
                payload={**schedule.input, "scheduled_at": fire_at.isoformat()},
                idempotency_key=f"schedule:{schedule.id}:{fire_at.isoformat()}",
            )
            try:
                async with session.begin_nested():
                    session.add(execution)
            except IntegrityError:
                logger.warning("schedule_run_exists", schedule_id=str(schedule.id))
                continue
            started.append(execution)
            logger.info("schedule_fired", execution_id=str(execution.id))
    return [execution.id for execution in started]


async def start_due_schedules(
    sessions: async_sessionmaker[AsyncSession],
    submit: Callable[[uuid.UUID], Awaitable[object]],
) -> int:
    """Record the due schedules' executions, then hand each to the engine."""
    started = await record_due_schedules(sessions)
    for execution_id in started:
        await submit(execution_id)
    return len(started)


async def runnable_version(session: AsyncSession, workflow_id: uuid.UUID) -> WorkflowVersion | None:
    """The active version of an active, not deleted workflow."""
    workflow = await session.get(Workflow, workflow_id)
    if (
        workflow is None
        or workflow.is_deleted
        or not workflow.is_active
        or workflow.active_version_id is None
    ):
        return None
    return await session.get(WorkflowVersion, workflow.active_version_id)
