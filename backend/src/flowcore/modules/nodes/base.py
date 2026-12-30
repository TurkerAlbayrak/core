"""The interface every node type implements.

A node type declares its config, input and output item schemas as Pydantic models (the
catalog publishes them as JSON Schema), validates its config, executes on a list of items
within a timeout and classifies its own errors so the engine knows whether to retry.
"""

import asyncio
import builtins
import uuid
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, ConfigDict

type Item = dict[str, Any]
"""One unit of data flowing between nodes: a JSON object."""

MAIN_PORT = "main"


class NodeCategory(StrEnum):
    TRIGGER = "trigger"
    LOGIC = "logic"
    DATA = "data"
    INTEGRATION = "integration"


class ErrorKind(StrEnum):
    """How the engine reacts to a failed attempt."""

    TRANSIENT = "transient"  # retry with backoff (timeouts, network, 5xx)
    PERMANENT = "permanent"  # retrying cannot help (bad request, 4xx)
    USER = "user"  # the workflow itself is wrong (missing field, bad config)


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """A problem found before execution. ``path`` points into the checked document."""

    code: str
    message: str
    path: tuple[str | int, ...] = ()
    node_id: str | None = None


class NodeError(Exception):
    """An error raised by a node with an explicit kind."""

    def __init__(self, message: str, *, kind: ErrorKind = ErrorKind.PERMANENT) -> None:
        super().__init__(message)
        self.kind = kind


class NodeTimeoutError(NodeError):
    def __init__(self, timeout_seconds: float) -> None:
        super().__init__(f"Node timed out after {timeout_seconds:g}s", kind=ErrorKind.TRANSIENT)


class EmptyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True, slots=True)
class NodeContext:
    """What a node may know about the run it is part of."""

    node_id: str
    execution_id: uuid.UUID | None = None
    attempt: int = 1
    # Items per input port. Filled for nodes with more than one input port; the items
    # passed to ``execute`` are then these lists joined in port order.
    inputs: Mapping[str, list[Item]] = field(default_factory=dict)
    logger: Any = field(default_factory=lambda: structlog.get_logger("flowcore.nodes"))

    @property
    def idempotency_key(self) -> str:
        """The same for every delivery of this attempt and different for every attempt.

        A task may run twice (ADR-0003); a node with side effects passes this key to
        services that deduplicate requests, so the second run has no effect there.
        """
        return f"{self.execution_id}:{self.node_id}:{self.attempt}"


type TimeoutPolicy = Literal["fail", "reject", "approve"]
"""What an approval nobody decided in time counts as."""


class ApprovalRequest(BaseModel):
    """A question for a person; the answer decides the port the node's items leave on."""

    title: str
    message: str = ""
    on_timeout: TimeoutPolicy = "fail"


class Wait(BaseModel):
    """Asks the engine to park the node, without a worker, instead of finishing it.

    Without ``approval`` the node succeeds with its outputs at ``until``. With one it ends
    when somebody decides, or at ``until`` (``None``: never) as ``on_timeout`` says.
    """

    until: datetime | None = None
    approval: ApprovalRequest | None = None


@dataclass(slots=True)
class NodeResult:
    """Output items per output port, plus free-form metadata about the run."""

    outputs: dict[str, list[Item]]
    metadata: dict[str, Any] = field(default_factory=dict)
    wait: Wait | None = None

    @classmethod
    def main(cls, items: list[Item], **metadata: Any) -> "NodeResult":
        return cls(outputs={MAIN_PORT: items}, metadata=metadata)


class Node[ConfigT: BaseModel](ABC):
    """Base class of every node type.

    Subclasses set the class attributes and implement :meth:`execute`. ``input_model`` and
    ``output_model`` describe one item; ``None`` means the shape is not known in advance
    (for example, a transform whose output depends on its config).
    """

    # Shadows the builtin inside the class body, hence ``builtins.type`` below.
    type: ClassVar[str]  # "<category>.<name>", e.g. "logic.if"
    category: ClassVar[NodeCategory]
    title: ClassVar[str]
    description: ClassVar[str] = ""
    config_model: ClassVar[builtins.type[BaseModel]] = EmptyConfig
    input_model: ClassVar[builtins.type[BaseModel] | None] = None
    output_model: ClassVar[builtins.type[BaseModel] | None] = None
    input_ports: ClassVar[tuple[str, ...]] = (MAIN_PORT,)
    output_ports: ClassVar[tuple[str, ...]] = (MAIN_PORT,)
    # Config fields the engine leaves unresolved: the node resolves their ``{{ }}``
    # expressions itself, against its own variables (a Loop, once per item).
    raw_config_fields: ClassVar[frozenset[str]] = frozenset()
    # True when the configured node decides its output ports (see :meth:`outputs`).
    dynamic_outputs: ClassVar[bool] = False
    default_timeout_seconds: ClassVar[float] = 60
    # How many runs of this node type one dispatcher executes at once; ``None`` means
    # no limit beyond the dispatcher's own. Protects slow or rate-limited services.
    max_concurrency: ClassVar[int | None] = None
    long_running: ClassVar[bool] = False  # routed to the long-running worker pool
    # True when a run may return ``wait``. Only the engine can park a node, so such a
    # node cannot be a step inside a Loop.
    can_wait: ClassVar[bool] = False

    def __init__(self, config: ConfigT) -> None:
        self.config = config

    @classmethod
    def from_config(cls, raw: dict[str, Any]) -> "Node[Any]":
        """Build a node from a raw config; raises ``pydantic.ValidationError`` if invalid."""
        config: Any = cls.config_model.model_validate(raw)
        return cls(config)

    def validate(self) -> list[ValidationIssue]:
        """Checks beyond the config schema (rules that span several fields)."""
        return []

    def outputs(self) -> tuple[str, ...]:
        """Output ports of this configured node.

        The class's ``output_ports`` unless ``dynamic_outputs`` is set, in which case the
        subclass derives them from its config (a Switch has one port per rule).
        """
        return self.output_ports

    @abstractmethod
    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult: ...

    def default_timeout(self) -> float:
        """Run time limit when the workflow sets none.

        A node whose config has its own time limit derives this from it, so the
        configured value is not cut short by the class default.
        """
        return self.default_timeout_seconds

    def classify_error(self, exc: Exception) -> ErrorKind:
        match exc:
            case NodeError():
                return exc.kind
            case TimeoutError() | ConnectionError():
                return ErrorKind.TRANSIENT
            case _:
                return ErrorKind.PERMANENT

    async def run(
        self, ctx: NodeContext, items: list[Item], *, timeout_seconds: float | None = None
    ) -> NodeResult:
        """Execute within a timeout (the node's default unless the workflow overrides it)."""
        limit = timeout_seconds or self.default_timeout()
        deadline = asyncio.timeout(limit)
        try:
            async with deadline:
                return await self.execute(ctx, items)
        except TimeoutError as exc:
            # A TimeoutError raised by the node itself (e.g. its own client) is left as is.
            if deadline.expired():
                raise NodeTimeoutError(limit) from exc
            raise
