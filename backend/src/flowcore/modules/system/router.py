"""The installation as a whole: workers and queues (06-api.md, Queue, worker, DLQ).

Workers and streams serve every workspace, so these endpoints are not scoped to one;
only platform admins may call them.
"""

from collections.abc import Callable, Mapping
from dataclasses import asdict

from fastapi import APIRouter

from flowcore.core.deps import RedisDep, SettingsDep
from flowcore.core.responses import Envelope
from flowcore.modules.auth.deps import PlatformAdmin
from flowcore.modules.executions.messages import Streams
from flowcore.modules.executions.tasks import Lane
from flowcore.modules.queue.registry import WorkerRegistry
from flowcore.modules.queue.stats import delayed_stats, stream_stats
from flowcore.modules.system.schemas import (
    DelayedOut,
    QueuesOut,
    StreamOut,
    WorkerOut,
)

router = APIRouter(prefix="/api/v1/system", tags=["system"])


def _number[N: (int, float)](
    info: Mapping[str, str], key: str, kind: Callable[[str], N]
) -> N | None:
    value = info.get(key)
    try:
        return kind(value) if value is not None else None
    except ValueError:
        return None


@router.get("/workers")
async def list_workers(
    _: PlatformAdmin, redis: RedisDep, settings: SettingsDep
) -> Envelope[list[WorkerOut]]:
    """Worker and orchestrator processes seen in the last day, most recently seen first."""
    registry = WorkerRegistry(redis, prefix=settings.queue_prefix)
    return Envelope(
        data=[
            WorkerOut(
                id=state.id,
                role=state.info.get("role"),
                pool=state.info.get("pool"),
                status="online" if state.online else "offline",
                last_seen=state.last_seen,
                version=state.info.get("version"),
                concurrency=_number(state.info, "concurrency", int),
                in_flight=_number(state.info, "in_flight", int),
                cpu_percent=_number(state.info, "cpu_percent", float),
                memory_bytes=_number(state.info, "memory_bytes", int),
            )
            for state in await registry.list()
        ]
    )


@router.get("/queues")
async def list_queues(
    _: PlatformAdmin, redis: RedisDep, settings: SettingsDep
) -> Envelope[QueuesOut]:
    """Length, unacked and unread messages and the oldest wait of every stream."""
    streams = Streams(settings.queue_prefix)
    names = [streams.control, *(streams.tasks_for(lane) for lane in Lane), streams.results]
    return Envelope(
        data=QueuesOut(
            streams=[
                StreamOut.model_validate(asdict(await stream_stats(redis, name))) for name in names
            ],
            delayed=DelayedOut.model_validate(asdict(await delayed_stats(redis, streams.delayed))),
        )
    )
