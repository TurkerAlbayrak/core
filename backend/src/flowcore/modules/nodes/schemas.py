"""Response bodies of the node catalog."""

from typing import Any

from pydantic import BaseModel, Field

from flowcore.modules.nodes.base import NodeCategory
from flowcore.modules.nodes.registry import NodeClass


class NodeTypeOut(BaseModel):
    type: str
    category: NodeCategory
    title: str
    description: str
    input_ports: list[str]
    output_ports: list[str]
    dynamic_outputs: bool = Field(
        description="Output ports come from the config; output_ports lists the fixed ones"
    )
    config_schema: dict[str, Any]
    input_schema: dict[str, Any] | None
    output_schema: dict[str, Any] | None
    default_timeout_seconds: float
    max_concurrency: int | None
    long_running: bool

    @classmethod
    def from_node(cls, node: NodeClass) -> "NodeTypeOut":
        return cls(
            type=node.type,
            category=node.category,
            title=node.title,
            description=node.description,
            input_ports=list(node.input_ports),
            output_ports=list(node.output_ports),
            dynamic_outputs=node.dynamic_outputs,
            config_schema=node.config_model.model_json_schema(),
            input_schema=node.input_model.model_json_schema() if node.input_model else None,
            output_schema=node.output_model.model_json_schema() if node.output_model else None,
            default_timeout_seconds=node.default_timeout_seconds,
            max_concurrency=node.max_concurrency,
            long_running=node.long_running,
        )
