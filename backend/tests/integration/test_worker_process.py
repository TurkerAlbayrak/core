"""The API in queue mode and the worker process, wired up as they are deployed."""

import asyncio

import pytest
from fastapi import FastAPI

from flowcore import main as main_module
from flowcore import worker as worker_module
from flowcore.config import Environment, ExecutionMode, Settings
from flowcore.core.process import process_name
from flowcore.main import create_app
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher
from flowcore.modules.executions.state import EXECUTION_TERMINAL, ExecutionStatus
from tests.engine import Sessions, create_execution, edge, load, node

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(database_url: str, key_prefix: str, monkeypatch: pytest.MonkeyPatch) -> Settings:
    # Short blocking reads, so both sides notice shutdown quickly.
    monkeypatch.setattr(main_module, "QUEUE_BLOCK_MS", 50)
    monkeypatch.setattr(worker_module, "QUEUE_BLOCK_MS", 50)
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_url=database_url,
        execution_mode=ExecutionMode.QUEUE,
        queue_prefix=key_prefix,
        worker_concurrency=2,
        worker_shutdown_grace_seconds=1,
    )


async def test_an_execution_started_by_the_api_runs_on_a_worker(
    settings: Settings, committing_sessions: Sessions
) -> None:
    app: FastAPI = create_app(settings)
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("shape", "data.transform", {"set": {"seen": True}}),
        ],
        "edges": [edge("start", "shape")],
    }
    execution_id = await create_execution(committing_sessions, definition, {"id": 1})
    stop = asyncio.Event()
    worker = asyncio.create_task(worker_module.serve(settings, stop))

    async with app.router.lifespan_context(app):
        dispatcher = app.state.dispatcher
        assert isinstance(dispatcher, QueueDispatcher)
        await dispatcher.submit(execution_id)
        for _ in range(250):
            execution, runs = await load(committing_sessions, execution_id)
            if execution.status in EXECUTION_TERMINAL:
                break
            await asyncio.sleep(0.02)

    stop.set()
    await asyncio.wait_for(worker, timeout=5)

    assert execution.status is ExecutionStatus.SUCCEEDED, execution.error
    shape = next(run for run in runs if run.node_id == "shape")
    assert shape.worker_id == process_name()  # recorded by the worker
    assert shape.output is not None
    assert shape.output["ports"]["main"] == [{"id": 1, "seen": True}]


async def test_the_worker_stops_cleanly_without_any_work(settings: Settings) -> None:
    stop = asyncio.Event()
    worker = asyncio.create_task(worker_module.serve(settings, stop))
    await asyncio.sleep(0.1)

    stop.set()

    await asyncio.wait_for(worker, timeout=5)
