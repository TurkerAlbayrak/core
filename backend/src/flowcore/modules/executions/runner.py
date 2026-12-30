"""Runs one node task: the part of the engine that executes user-defined work.

Shared by every dispatcher, so a node behaves the same in-process and in a worker.
"""

import asyncio
from typing import Any

from pydantic import ValidationError

from flowcore.modules.executions.data import dump_result
from flowcore.modules.executions.tasks import StartedTask, Task, TaskOutcome
from flowcore.modules.nodes.base import ErrorKind, Node, NodeContext, NodeError
from flowcore.modules.nodes.registry import NodeRegistry


async def execute_node(started: StartedTask, task: Task) -> TaskOutcome:
    """Build the node from its resolved config and run it; every error becomes an outcome."""
    node: Node[Any] | None = None
    try:
        try:
            node = started.node_class.from_config(started.input.config)
        except ValidationError as exc:
            # The saved config was valid, so an expression produced a value of the wrong type.
            raise NodeError(f"Resolved config is invalid: {exc}", kind=ErrorKind.USER) from exc
        context = NodeContext(
            node_id=task.node_id,
            execution_id=task.execution_id,
            attempt=task.attempt,
            inputs=started.input.ports or {},
        )
        result = await node.run(
            context, started.input.items, timeout_seconds=started.timeout_seconds
        )
        return TaskOutcome.succeeded(dump_result(result, node.outputs()), result.wait)
    except Exception as exc:
        if node is not None:
            kind = node.classify_error(exc)
        else:
            kind = exc.kind if isinstance(exc, NodeError) else ErrorKind.PERMANENT
        return TaskOutcome.failed(kind, str(exc) or type(exc).__name__)


class NodeTypeLimits:
    """One semaphore per node type with ``max_concurrency``, shared by a process's tasks.

    A task waits for a slot while still queued, so its timeout only starts once it
    actually runs. Limits apply per process: N workers run up to N times the limit.
    """

    def __init__(self, registry: NodeRegistry) -> None:
        self._registry = registry
        self._limits: dict[str, asyncio.Semaphore] = {}

    def get(self, task: Task) -> asyncio.Semaphore | None:
        if task.node_type is None:
            return None
        node_class = self._registry.get(task.node_type)
        if node_class is None or node_class.max_concurrency is None:
            return None
        limit = self._limits.get(task.node_type)
        if limit is None:
            limit = self._limits[task.node_type] = asyncio.Semaphore(node_class.max_concurrency)
        return limit
