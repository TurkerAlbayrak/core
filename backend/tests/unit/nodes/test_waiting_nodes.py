"""The nodes that ask the engine to wait: Approval and Wait."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from flowcore.modules.nodes.base import ErrorKind, NodeContext, NodeError
from flowcore.modules.nodes.builtin.logic.approval import ApprovalNode
from flowcore.modules.nodes.builtin.logic.loop import LoopNode
from flowcore.modules.nodes.builtin.logic.wait import WaitNode

CTX = NodeContext(node_id="n")
ITEMS = [{"total": 5}]


async def test_an_approval_asks_its_question_and_holds_the_items_back() -> None:
    node = ApprovalNode.from_config(
        {"title": "Pay?", "message": "5 TL", "timeout_minutes": 10, "on_timeout": "reject"}
    )

    before = datetime.now(UTC)
    result = await node.execute(CTX, ITEMS)

    assert result.outputs == {}
    assert result.wait is not None
    assert result.wait.approval is not None
    assert result.wait.approval.model_dump() == {
        "title": "Pay?",
        "message": "5 TL",
        "on_timeout": "reject",
    }
    assert result.wait.until is not None
    assert result.wait.until - before >= timedelta(minutes=10)


async def test_an_approval_without_a_timeout_waits_for_ever() -> None:
    result = await ApprovalNode.from_config({"title": "Pay?"}).execute(CTX, ITEMS)

    assert result.wait is not None
    assert result.wait.until is None


async def test_wait_passes_its_items_on_later() -> None:
    before = datetime.now(UTC)
    result = await WaitNode.from_config({"amount": 2, "unit": "hours"}).execute(CTX, ITEMS)

    assert result.outputs == {"main": ITEMS}
    assert result.wait is not None
    assert result.wait.approval is None
    assert result.wait.until is not None
    assert timedelta(hours=2) <= result.wait.until - before < timedelta(hours=2, minutes=1)


async def test_a_wait_longer_than_the_limit_is_refused() -> None:
    node = WaitNode.from_config({"amount": 31, "unit": "days"})

    assert [issue.code for issue in node.validate()] == ["config.wait_too_long"]
    with pytest.raises(NodeError) as raised:
        await node.execute(CTX, ITEMS)
    assert raised.value.kind is ErrorKind.USER


@pytest.mark.parametrize("amount", [0, -1, float("inf"), float("nan")])
def test_a_wait_needs_a_positive_amount(amount: float) -> None:
    with pytest.raises(ValidationError):
        WaitNode.from_config({"amount": amount})


@pytest.mark.parametrize(
    "step",
    [
        {"type": "logic.wait", "config": {"amount": 1}},
        {"type": "logic.approval", "config": {"title": "Pay?"}},
    ],
)
def test_a_loop_cannot_wait(step: dict[str, Any]) -> None:
    [issue] = LoopNode.from_config({"steps": [step]}).validate()

    assert issue.code == "config.invalid_step"
