"""Live events on their way from the orchestrator to the subscriptions of an API process."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from redis.asyncio import Redis

from flowcore.core.redis import create_redis
from flowcore.modules.events.bus import (
    RESYNC,
    SUBSCRIPTION_BUFFER,
    EventHub,
    EventPublisher,
    LiveEvent,
    Subscription,
)
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.state import ExecutionStatus
from flowcore.modules.nodes.registry import get_registry
from tests.engine import Sessions, create_execution, load
from tests.workflow_definitions import simple_definition

pytestmark = pytest.mark.integration


async def workspace_of(sessions: Sessions, execution_id: uuid.UUID) -> uuid.UUID:
    execution, _ = await load(sessions, execution_id)
    return execution.workspace_id


async def receive(subscription: Subscription) -> dict[str, Any]:
    async with asyncio.timeout(5):
        message: dict[str, Any] = json.loads(await subscription.next())
        return message


@pytest.fixture
async def hub(redis: Redis, key_prefix: str) -> AsyncIterator[EventHub]:
    hub = EventHub(redis, prefix=key_prefix)
    running = asyncio.create_task(hub.run())
    async with asyncio.timeout(5):
        await hub.listening.wait()
    yield hub
    running.cancel()
    await asyncio.gather(running, return_exceptions=True)


async def test_every_status_change_of_an_execution_is_published(
    committing_sessions: Sessions, redis: Redis, key_prefix: str, hub: EventHub
) -> None:
    execution_id = await create_execution(committing_sessions, simple_definition(7))
    dispatcher = InProcessDispatcher(
        Orchestrator(committing_sessions, get_registry(), EventPublisher(redis, prefix=key_prefix))
    )
    with hub.subscribe(await workspace_of(committing_sessions, execution_id)) as subscription:
        await dispatcher.submit(execution_id)
        events: list[dict[str, Any]] = []
        while not events or events[-1]["type"] != "execution.succeeded":
            events.append(await receive(subscription))
    await dispatcher.aclose()

    assert {event["execution_id"] for event in events} == {str(execution_id)}
    # Within one transaction the order is not significant.
    assert {(event["type"], event.get("node_id")) for event in events} == {
        ("execution.running", None),
        ("node.queued", "start"),
        ("node.running", "start"),
        ("node.succeeded", "start"),
        ("node.queued", "shape"),
        ("node.running", "shape"),
        ("node.succeeded", "shape"),
        ("execution.succeeded", None),
    }


async def test_nothing_is_published_when_the_transaction_rolls_back(
    committing_sessions: Sessions,
    redis: Redis,
    key_prefix: str,
    hub: EventHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    execution_id = await create_execution(committing_sessions, simple_definition(7))
    orchestrator = Orchestrator(
        committing_sessions, get_registry(), EventPublisher(redis, prefix=key_prefix)
    )

    def broken(*_: Any) -> Any:
        raise RuntimeError("planner failed")

    with hub.subscribe(await workspace_of(committing_sessions, execution_id)) as subscription:
        monkeypatch.setattr(Orchestrator, "_advance", staticmethod(broken))
        with pytest.raises(RuntimeError):
            await orchestrator.start(execution_id)
        assert await orchestrator.cancel(execution_id)
        assert (await receive(subscription))["type"] == "execution.cancelled"


async def test_executions_run_without_redis(committing_sessions: Sessions) -> None:
    unreachable = create_redis("redis://127.0.0.1:1/0", timeout_seconds=0.2)
    execution_id = await create_execution(committing_sessions, simple_definition(7))
    dispatcher = InProcessDispatcher(
        Orchestrator(committing_sessions, get_registry(), EventPublisher(unreachable, prefix="x"))
    )
    await dispatcher.submit(execution_id)
    await dispatcher.drain()
    await dispatcher.aclose()
    await unreachable.aclose()

    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED


async def test_hub_survives_a_lost_connection_and_malformed_messages(
    redis: Redis, key_prefix: str, hub: EventHub
) -> None:
    workspace_id = uuid.uuid4()
    channel = f"{key_prefix}:events:{workspace_id}"
    with hub.subscribe(workspace_id) as subscription:
        await redis.publish(channel, "not json")
        await redis.client_kill_filter(_type="pubsub")
        assert await receive(subscription) == {"type": "resync"}

        event = LiveEvent(
            type="execution.running",
            execution_id=uuid.uuid4(),
            workflow_id=uuid.uuid4(),
            at="2026-12-28T09:00:00Z",
        )
        await EventPublisher(redis, prefix=key_prefix).publish(workspace_id, [event])
        assert (await receive(subscription))["execution_id"] == str(event.execution_id)


async def test_a_slow_reader_is_told_to_resync() -> None:
    subscription = Subscription()
    for n in range(SUBSCRIPTION_BUFFER + 1):
        subscription.offer(str(n))
    assert await subscription.next() == RESYNC
