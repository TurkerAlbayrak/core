import asyncio
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, ValidationError

from flowcore.modules.nodes.base import (
    EmptyConfig,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    NodeTimeoutError,
)


class SleepConfig(BaseModel):
    seconds: float = 0


class SleepNode(Node[SleepConfig]):
    type = "logic.sleep"
    category = NodeCategory.LOGIC
    title = "Sleep"
    config_model = SleepConfig
    default_timeout_seconds: ClassVar[float] = 0.05

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        await asyncio.sleep(self.config.seconds)
        return NodeResult.main(items, slept=self.config.seconds)


class OwnTimeoutNode(Node[EmptyConfig]):
    type = "logic.own_timeout"
    category = NodeCategory.LOGIC
    title = "Raises its own timeout"

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        raise TimeoutError("upstream client gave up")


CTX = NodeContext(node_id="n1")


async def test_run_returns_the_result_within_the_timeout() -> None:
    result = await SleepNode(SleepConfig()).run(CTX, [{"a": 1}])

    assert result.outputs == {"main": [{"a": 1}]}
    assert result.metadata == {"slept": 0}


async def test_run_raises_a_transient_timeout_after_the_default_limit() -> None:
    node = SleepNode(SleepConfig(seconds=1))

    with pytest.raises(NodeTimeoutError) as caught:
        await node.run(CTX, [])

    assert caught.value.kind is ErrorKind.TRANSIENT
    assert node.classify_error(caught.value) is ErrorKind.TRANSIENT


async def test_run_timeout_can_be_overridden_per_workflow() -> None:
    node = SleepNode(SleepConfig(seconds=0.1))

    result = await node.run(CTX, [], timeout_seconds=1)

    assert result.metadata == {"slept": 0.1}


async def test_a_timeout_raised_by_the_node_itself_is_not_rewritten() -> None:
    with pytest.raises(TimeoutError, match="upstream client gave up"):
        await OwnTimeoutNode(EmptyConfig()).run(CTX, [])


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (NodeError("bad field", kind=ErrorKind.USER), ErrorKind.USER),
        (TimeoutError(), ErrorKind.TRANSIENT),
        (ConnectionResetError(), ErrorKind.TRANSIENT),
        (ValueError(), ErrorKind.PERMANENT),
    ],
)
def test_classify_error(exc: Exception, kind: ErrorKind) -> None:
    assert SleepNode(SleepConfig()).classify_error(exc) is kind


def test_from_config_validates_against_the_config_model() -> None:
    node: Any = SleepNode.from_config({"seconds": 2})
    assert node.config.seconds == 2

    with pytest.raises(ValidationError):
        SleepNode.from_config({"seconds": "soon"})


def test_empty_config_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        OwnTimeoutNode.from_config({"unexpected": True})


def test_defaults_describe_a_single_main_port() -> None:
    assert SleepNode.input_ports == ("main",)
    assert SleepNode.output_ports == ("main",)
    assert SleepNode(SleepConfig()).validate() == []
