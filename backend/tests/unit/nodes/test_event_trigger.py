"""The event trigger node."""

import uuid

import pytest
from pydantic import ValidationError

from flowcore.modules.nodes.base import NodeCategory, NodeContext
from flowcore.modules.nodes.builtin.trigger.event import EventTriggerConfig, EventTriggerNode


def context() -> NodeContext:
    return NodeContext(execution_id=uuid.uuid4(), node_id="start", attempt=1)


async def test_passes_the_payload_on() -> None:
    node = EventTriggerNode(EventTriggerConfig(event="order.created"))

    result = await node.execute(context(), [{"id": 7}])

    assert EventTriggerNode.category is NodeCategory.TRIGGER
    assert result.outputs["main"] == [{"id": 7}]
    assert result.metadata == {"event": "order.created"}


async def test_an_empty_payload_is_one_empty_item() -> None:
    node = EventTriggerNode(EventTriggerConfig(event="tick"))

    assert (await node.execute(context(), [])).outputs["main"] == [{}]


@pytest.mark.parametrize("name", ["", "Order.Created", "has space", "-leading", "x" * 101])
def test_rejects_bad_event_names(name: str) -> None:
    with pytest.raises(ValidationError):
        EventTriggerConfig(event=name)
