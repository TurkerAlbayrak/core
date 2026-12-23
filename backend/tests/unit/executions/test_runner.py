import asyncio
import uuid
from typing import Any

from pydantic import BaseModel

from flowcore.modules.executions.data import NodeInput
from flowcore.modules.executions.runner import execute_node
from flowcore.modules.executions.tasks import StartedTask, Task
from flowcore.modules.nodes.base import (
    EmptyConfig,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
)
from flowcore.modules.nodes.builtin.data.transform import TransformNode
from flowcore.modules.nodes.builtin.logic.if_else import IfElseNode
from flowcore.modules.nodes.registry import NodeClass

TASK = Task(execution_id=uuid.uuid4(), node_id="n", attempt=1)


class SlowNode(Node[EmptyConfig]):
    type = "data.test_slow"
    category = NodeCategory.DATA
    title = "Slow"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        await asyncio.sleep(1)
        return NodeResult.main(items)


class WrongPortNode(SlowNode):
    type = "data.test_wrong_port"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult(outputs={"other": items})


class CrashingNode(SlowNode):
    type = "data.test_crash"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        raise RuntimeError


def started(
    node_class: NodeClass, config: dict[str, Any], items: list[Item], timeout: float | None = None
) -> StartedTask:
    return StartedTask(node_class, NodeInput(items=items, config=config), timeout)


async def test_success_is_stored_as_ports_and_metadata() -> None:
    outcome = await execute_node(started(TransformNode, {"set": {"x": 1}}, [{}]), TASK)
    assert outcome.error_kind is None
    assert outcome.output == {"ports": {"main": [{"x": 1}]}, "metadata": {}}


async def test_resolved_config_of_the_wrong_type_is_a_user_error() -> None:
    config = {"conditions": [{"field": "a", "operator": "bogus", "value": 1}]}
    outcome = await execute_node(started(IfElseNode, config, [{}]), TASK)
    assert outcome.error_kind is ErrorKind.USER
    assert "Resolved config is invalid" in outcome.error_message


async def test_timeout_is_transient() -> None:
    outcome = await execute_node(started(SlowNode, {}, [{}], timeout=0.01), TASK)
    assert outcome.error_kind is ErrorKind.TRANSIENT
    assert "timed out" in outcome.error_message


async def test_output_on_an_undeclared_port_fails() -> None:
    outcome = await execute_node(started(WrongPortNode, {}, [{}]), TASK)
    assert outcome.error_kind is ErrorKind.PERMANENT
    assert "undeclared port" in outcome.error_message


async def test_unexpected_exception_is_permanent_and_named() -> None:
    outcome = await execute_node(started(CrashingNode, {}, [{}]), TASK)
    assert outcome == outcome.failed(ErrorKind.PERMANENT, "RuntimeError")


class PortsConfig(BaseModel):
    ports: list[str]


class DynamicPortsNode(Node[PortsConfig]):
    """Puts each input port's items on the output port of the same name, if configured."""

    type = "data.test_dynamic_ports"
    category = NodeCategory.DATA
    title = "Dynamic ports"
    config_model = PortsConfig
    input_ports = ("x", "y")
    dynamic_outputs = True

    def outputs(self) -> tuple[str, ...]:
        return tuple(self.config.ports)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        return NodeResult(outputs=dict(ctx.inputs))


async def test_configured_output_ports_are_accepted() -> None:
    node_input = NodeInput(items=[{"a": 1}], config={"ports": ["x", "y"]}, ports={"x": [{"a": 1}]})
    outcome = await execute_node(StartedTask(DynamicPortsNode, node_input, None), TASK)
    assert outcome.output == {"ports": {"x": [{"a": 1}]}, "metadata": {}}


async def test_ports_missing_from_the_config_are_refused() -> None:
    node_input = NodeInput(items=[], config={"ports": ["x"]}, ports={"x": [], "y": [{"a": 1}]})
    outcome = await execute_node(StartedTask(DynamicPortsNode, node_input, None), TASK)
    assert outcome.error_kind is ErrorKind.PERMANENT
    assert "undeclared port(s): y" in outcome.error_message
