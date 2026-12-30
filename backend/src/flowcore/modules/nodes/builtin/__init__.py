"""Node types shipped with FlowCore."""

from typing import Any

from flowcore.modules.nodes.base import Node
from flowcore.modules.nodes.builtin.data.csv_parse import CsvParseNode
from flowcore.modules.nodes.builtin.data.data_mapper import DataMapperNode
from flowcore.modules.nodes.builtin.data.data_validator import DataValidatorNode
from flowcore.modules.nodes.builtin.data.json_parse import JsonParseNode
from flowcore.modules.nodes.builtin.data.transform import TransformNode
from flowcore.modules.nodes.builtin.integration.http_request import HttpRequestNode
from flowcore.modules.nodes.builtin.integration.postgres import PostgresNode
from flowcore.modules.nodes.builtin.integration.redis_node import RedisNode
from flowcore.modules.nodes.builtin.integration.smtp_email import SmtpEmailNode
from flowcore.modules.nodes.builtin.logic.approval import ApprovalNode
from flowcore.modules.nodes.builtin.logic.filter import FilterNode
from flowcore.modules.nodes.builtin.logic.if_else import IfElseNode
from flowcore.modules.nodes.builtin.logic.loop import LoopNode, ParallelNode
from flowcore.modules.nodes.builtin.logic.merge import MergeNode
from flowcore.modules.nodes.builtin.logic.switch import SwitchNode
from flowcore.modules.nodes.builtin.logic.wait import WaitNode
from flowcore.modules.nodes.builtin.trigger.event import EventTriggerNode
from flowcore.modules.nodes.builtin.trigger.manual import ManualTriggerNode

BUILTIN_NODES: tuple[type[Node[Any]], ...] = (
    ManualTriggerNode,
    EventTriggerNode,
    IfElseNode,
    SwitchNode,
    FilterNode,
    MergeNode,
    LoopNode,
    ParallelNode,
    ApprovalNode,
    WaitNode,
    TransformNode,
    JsonParseNode,
    CsvParseNode,
    DataMapperNode,
    DataValidatorNode,
    HttpRequestNode,
    PostgresNode,
    RedisNode,
    SmtpEmailNode,
)
