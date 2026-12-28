"""What the in-process dispatcher may interrupt, with a stand-in orchestrator."""

import asyncio
import uuid
from typing import Any, cast

from flowcore.modules.executions.data import NodeInput
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.tasks import StartedTask, Task, TaskOutcome
from flowcore.modules.nodes.base import (
    EmptyConfig,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
)
from flowcore.modules.nodes.registry import NodeRegistry

EXECUTION = uuid.uuid4()
TASK = Task(EXECUTION, "node", 1)


class WaitingNode(Node[EmptyConfig]):
    type = "data.test_waiting"
    category = NodeCategory.DATA
    title = "Waiting"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        await asyncio.Event().wait()  # until cancelled
        raise AssertionError  # pragma: no cover


class FakeOrchestrator:
    """Each call stands for one transaction; it records whether it ran to the end."""

    registry = NodeRegistry()

    def __init__(self) -> None:
        self.finished: list[str] = []
        self.inside = asyncio.Event()
        self.begun = asyncio.Event()

    async def _transaction(self, name: str) -> None:
        self.inside.set()
        await asyncio.sleep(0.05)  # holding the execution's row lock
        self.finished.append(name)

    async def start(self, execution_id: uuid.UUID) -> list[Task]:
        await self._transaction("start")
        return [TASK]

    async def begin(self, task: Task, *, worker_id: str) -> StartedTask | None:
        await self._transaction("begin")
        self.begun.set()
        return StartedTask(WaitingNode, NodeInput(items=[], config={}), None)

    async def complete(self, task: Task, outcome: TaskOutcome) -> list[Task]:
        await self._transaction("complete")  # pragma: no cover - the node never finishes
        return []  # pragma: no cover

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        await self._transaction("cancel")
        return True

    async def abort(self, execution_id: uuid.UUID, message: str, **kwargs: Any) -> None:
        self.finished.append(f"abort: {message}")  # pragma: no cover


def make() -> tuple[InProcessDispatcher, FakeOrchestrator]:
    fake = FakeOrchestrator()
    return InProcessDispatcher(cast(Orchestrator, fake)), fake


async def test_closing_lets_a_transaction_finish_and_starts_nothing_new() -> None:
    dispatcher, fake = make()
    await dispatcher.submit(EXECUTION)
    await fake.inside.wait()  # inside start()

    await dispatcher.aclose()

    assert fake.finished == ["start"]  # not cut short, and the queued node never began


async def test_cancel_stops_the_node_but_not_the_transactions() -> None:
    dispatcher, fake = make()
    await dispatcher.submit(EXECUTION)
    await fake.begun.wait()
    await asyncio.sleep(0)  # the node is now waiting

    assert await dispatcher.cancel(EXECUTION) is True
    await asyncio.wait_for(dispatcher.drain(), timeout=1)

    assert fake.finished == ["start", "begin", "cancel"]  # no complete(): result ignored


async def test_closing_stops_a_retry_delay() -> None:
    dispatcher, fake = make()
    await dispatcher.dispatch([Task(EXECUTION, "node", 2, delay_seconds=60)])
    await asyncio.sleep(0)

    await asyncio.wait_for(dispatcher.aclose(), timeout=1)

    assert fake.finished == []


async def test_draining_right_after_the_last_step_ends() -> None:
    # Whoever the last step wakes up runs before the dispatcher has forgotten its task.
    dispatcher, _ = make()
    last_step = asyncio.Event()

    async def step() -> None:
        last_step.set()

    dispatcher._spawn(EXECUTION, step())
    await last_step.wait()

    await dispatcher.drain()  # used to spin forever without letting the loop run

    assert dispatcher._running == {}
