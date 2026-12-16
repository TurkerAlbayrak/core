"""Node types shipped with FlowCore."""

from typing import Any

from flowcore.modules.nodes.base import Node
from flowcore.modules.nodes.builtin.data.transform import TransformNode
from flowcore.modules.nodes.builtin.integration.http_request import HttpRequestNode
from flowcore.modules.nodes.builtin.logic.if_else import IfElseNode
from flowcore.modules.nodes.builtin.trigger.manual import ManualTriggerNode

BUILTIN_NODES: tuple[type[Node[Any]], ...] = (
    ManualTriggerNode,
    IfElseNode,
    TransformNode,
    HttpRequestNode,
)
