"""The workflow definition document stored in ``workflow_versions.definition``.

Format described in docs/implementation_plan.md §6. Parsing checks the shape of the
document; :mod:`flowcore.modules.workflows.validation` checks that it makes sense.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from flowcore.modules.nodes.base import MAIN_PORT

MAX_NODES = 500
MAX_EDGES = 2000

# No dots or dashes: ids appear in expressions as ``$node.<id>.output``.
NodeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
PortName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,31}$")]


class RetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(default=1, ge=1, le=10)
    backoff: Literal["fixed", "exponential"] = "exponential"
    delay_seconds: float = Field(default=1, ge=0, le=3600)


class NodeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: NodeId
    type: str = Field(min_length=1, max_length=100)
    name: str | None = Field(default=None, max_length=100)
    config: dict[str, Any] = Field(default_factory=dict)
    retry: RetryPolicy | None = None
    timeout_seconds: float | None = Field(default=None, gt=0, le=3600)


class EdgeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source: NodeId = Field(alias="from")
    source_port: PortName = Field(default=MAIN_PORT, alias="from_port")
    target: NodeId = Field(alias="to")
    target_port: PortName = Field(default=MAIN_PORT, alias="to_port")


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    nodes: list[NodeSpec] = Field(max_length=MAX_NODES)
    edges: list[EdgeSpec] = Field(default_factory=list, max_length=MAX_EDGES)
    ui: dict[str, Any] = Field(default_factory=dict, description="Editor-only data")

    def to_document(self) -> dict[str, Any]:
        """The canonical JSON stored in a version (edge keys as in the documented format)."""
        return self.model_dump(mode="json", by_alias=True)
