"""What the dashboard shows: figures over a period and the latest activity."""

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.insights import repository
from flowcore.modules.insights.schemas import (
    ActivityOut,
    DayCounts,
    ExecutionActivity,
    ExecutionCounts,
    OverviewOut,
    VersionActivity,
    WorkflowCounts,
)
from flowcore.modules.workspaces.service import Access


async def overview(
    session: AsyncSession, access: Access, *, days: int, timezone: ZoneInfo
) -> OverviewOut:
    """Today and the ``days - 1`` days before it, as days are counted in ``timezone``."""
    today = datetime.now(timezone).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, time(), timezone).astimezone(UTC)

    total, active = await repository.count_workflows(session, access.workspace.id)
    rows = await repository.count_executions(session, access.workspace.id, since, timezone.key)
    by_status: Counter[ExecutionStatus] = Counter()
    by_day: Counter[tuple[date, ExecutionStatus]] = Counter()
    seconds = 0.0
    for day, status, count, run_time in rows:
        by_status[status] += count
        by_day[day, status] += count
        if status is ExecutionStatus.SUCCEEDED:
            seconds += run_time

    succeeded = by_status[ExecutionStatus.SUCCEEDED]
    failed = by_status[ExecutionStatus.FAILED]
    cancelled = by_status[ExecutionStatus.CANCELLED]
    return OverviewOut(
        days=days,
        workflows=WorkflowCounts(total=total, active=active),
        executions=ExecutionCounts(
            total=by_status.total(),
            succeeded=succeeded,
            failed=failed,
            cancelled=cancelled,
            unfinished=by_status.total() - succeeded - failed - cancelled,
            success_rate=succeeded / (succeeded + failed) if succeeded + failed else None,
            average_seconds=seconds / succeeded if succeeded else None,
        ),
        daily=[
            DayCounts(
                date=day,
                succeeded=by_day[day, ExecutionStatus.SUCCEEDED],
                failed=by_day[day, ExecutionStatus.FAILED],
            )
            for day in (first + timedelta(days=n) for n in range(days))
        ],
    )


async def activity(session: AsyncSession, access: Access, *, limit: int) -> list[ActivityOut]:
    """The latest executions and saved versions together, newest first."""
    executions = await repository.latest_executions(session, access.workspace.id, limit)
    versions = await repository.latest_versions(session, access.workspace.id, limit)
    entries: list[ActivityOut] = [
        ExecutionActivity(
            at=execution.created_at,
            workflow_id=execution.workflow_id,
            workflow_name=name,
            actor=actor,
            execution_id=execution.id,
            status=execution.status,
            trigger_type=execution.trigger_type,
        )
        for execution, name, actor in executions
    ]
    entries += [
        VersionActivity(
            at=created_at, workflow_id=workflow_id, workflow_name=name, actor=actor, number=number
        )
        for workflow_id, number, created_at, name, actor in versions
    ]
    return sorted(entries, key=lambda entry: entry.at, reverse=True)[:limit]
