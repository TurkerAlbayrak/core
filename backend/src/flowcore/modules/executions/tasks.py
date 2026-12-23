r"""The messages between the orchestrator and whatever runs nodes (a dispatcher).

The orchestrator hands out :class:`Task`\ s, a dispatcher runs each one and reports a
:class:`TaskOutcome`. In Phase 3 these become queue messages between processes.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from flowcore.modules.executions.data import NodeInput
from flowcore.modules.nodes.base import ErrorKind
from flowcore.modules.nodes.registry import NodeClass


@dataclass(frozen=True, slots=True)
class Task:
    """One attempt of one node, ready to run after ``delay_seconds``."""

    execution_id: uuid.UUID
    node_id: str
    attempt: int
    delay_seconds: float = 0
    # Lets a dispatcher apply per-type limits before it loads anything for the task.
    node_type: str | None = None


@dataclass(frozen=True, slots=True)
class StartedTask:
    """What a dispatcher needs to run a task it was allowed to start."""

    node_class: NodeClass
    input: NodeInput
    timeout_seconds: float | None


@dataclass(frozen=True, slots=True)
class TaskOutcome:
    output: dict[str, Any] | None = None
    error_kind: ErrorKind | None = None
    error_message: str = ""

    @classmethod
    def succeeded(cls, output: dict[str, Any]) -> "TaskOutcome":
        return cls(output=output)

    @classmethod
    def failed(cls, kind: ErrorKind, message: str) -> "TaskOutcome":
        # The message ends up in jsonb, which cannot hold NUL characters.
        return cls(error_kind=kind, error_message=message.replace("\x00", "\\u0000"))
