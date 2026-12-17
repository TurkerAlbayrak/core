"""Runs one node task: the part of the engine that executes user-defined work.

Shared by every dispatcher, so a node behaves the same in-process and in a worker.
"""

from typing import Any

from pydantic import ValidationError

from flowcore.modules.executions.data import dump_result
from flowcore.modules.executions.tasks import StartedTask, Task, TaskOutcome
from flowcore.modules.nodes.base import ErrorKind, Node, NodeContext, NodeError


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
        return TaskOutcome.succeeded(dump_result(result, node.outputs()))
    except Exception as exc:
        if node is not None:
            kind = node.classify_error(exc)
        else:
            kind = exc.kind if isinstance(exc, NodeError) else ErrorKind.PERMANENT
        return TaskOutcome.failed(kind, str(exc) or type(exc).__name__)
