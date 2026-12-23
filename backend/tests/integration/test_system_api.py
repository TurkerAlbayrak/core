"""System endpoints: workers and queues of the whole installation."""

from collections.abc import Callable

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_app_settings, get_redis
from flowcore.models import User
from flowcore.modules.executions.messages import ORCHESTRATORS, WORKERS, Streams
from flowcore.modules.executions.tasks import Lane
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.queue.registry import WorkerRegistry
from tests.factories import make_user

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture(autouse=True)
def use_test_keys(db_app: FastAPI, redis: Redis, key_prefix: str) -> None:
    settings = Settings(_env_file=None, environment=Environment.TEST, queue_prefix=key_prefix)
    db_app.dependency_overrides[get_redis] = lambda: redis
    db_app.dependency_overrides[get_app_settings] = lambda: settings


@pytest.fixture
async def admin(session: AsyncSession, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(session, is_platform_admin=True))


async def test_lists_workers_with_their_status(
    api_client: AsyncClient, admin: dict[str, str], redis: Redis, key_prefix: str
) -> None:
    registry = WorkerRegistry(redis, prefix=key_prefix)
    await registry.beat(
        "host:1",
        {
            "role": "worker",
            "pool": "default",
            "concurrency": "10",
            "in_flight": "3",
            "cpu_percent": "12.5",
            "memory_bytes": "oops",
        },
    )
    await redis.zadd(f"{key_prefix}:workers", {"host:2": 1_000})  # beat long ago

    response = await api_client.get("/api/v1/system/workers", headers=admin)

    assert response.status_code == 200
    online, offline = response.json()["data"]
    assert online["id"] == "host:1"
    assert (online["status"], online["role"], online["pool"]) == ("online", "worker", "default")
    assert (online["concurrency"], online["in_flight"], online["cpu_percent"]) == (10, 3, 12.5)
    assert online["memory_bytes"] is None  # unreadable values are left out
    assert (offline["id"], offline["status"], offline["role"]) == ("host:2", "offline", None)


async def test_lists_every_stream_with_its_backlog(
    api_client: AsyncClient, admin: dict[str, str], redis: Redis, key_prefix: str
) -> None:
    streams = Streams(key_prefix)
    queue = RedisStreamsQueue(redis)
    await queue.ensure_group(streams.tasks, WORKERS)
    for n in range(3):
        await queue.publish(streams.tasks, {"n": str(n)})
    await queue.consume(streams.tasks, WORKERS, "w1", count=1, block_ms=100)
    await queue.ensure_group(streams.results, ORCHESTRATORS)
    await queue.schedule(streams.delayed, streams.tasks, {"n": "later"}, delay_seconds=60)

    response = await api_client.get("/api/v1/system/queues", headers=admin)

    assert response.status_code == 200
    data = response.json()["data"]
    by_name = {stream["stream"]: stream for stream in data["streams"]}
    assert list(by_name) == [
        streams.control,
        streams.tasks_for(Lane.HIGH),
        streams.tasks,
        streams.tasks_for(Lane.LONG),
        streams.results,
    ]
    tasks = by_name[streams.tasks]
    assert tasks["length"] == 3
    (group,) = tasks["groups"]
    assert (group["name"], group["consumers"], group["pending"], group["waiting"]) == (
        WORKERS,
        1,
        1,
        2,
    )
    assert group["oldest_pending_age_ms"] >= 0
    assert group["oldest_waiting_age_ms"] >= 0
    (results_group,) = by_name[streams.results]["groups"]
    assert results_group["oldest_pending_age_ms"] is None
    assert results_group["oldest_waiting_age_ms"] is None
    assert by_name[streams.control] == {"stream": streams.control, "length": 0, "groups": []}
    assert data["delayed"]["size"] == 1
    assert 50_000 < data["delayed"]["next_due_in_ms"] <= 60_000


async def test_an_empty_delayed_set_has_no_next_due_time(
    api_client: AsyncClient, admin: dict[str, str]
) -> None:
    response = await api_client.get("/api/v1/system/queues", headers=admin)

    assert response.json()["data"]["delayed"]["size"] == 0
    assert response.json()["data"]["delayed"]["next_due_in_ms"] is None


@pytest.mark.parametrize("path", ["/api/v1/system/workers", "/api/v1/system/queues"])
async def test_only_platform_admins_may_look(
    api_client: AsyncClient, session: AsyncSession, auth_headers: AuthHeaders, path: str
) -> None:
    user = auth_headers(await make_user(session))

    forbidden = await api_client.get(path, headers=user)
    anonymous = await api_client.get(path)

    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "auth.not_platform_admin"
    assert anonymous.status_code == 401
