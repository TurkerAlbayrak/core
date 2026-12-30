r"""The messages between the orchestrator and whatever runs nodes (a dispatcher).

The orchestrator hands out :class:`Task`\ s, a dispatcher runs each one and reports a
:class:`TaskOutcome`. In Phase 3 these become queue messages between processes.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from flowcore.modules.executions.data import NodeInput
from flowcore.modules.nodes.base import ErrorKind, Wait
from flowcore.modules.nodes.registry import NodeClass


class Lane(StrEnum):
    """Which queue a task waits in (05-worker-queue.md, priority and fair distribution)."""

    HIGH = "high"  # tasks of high-priority executions, read before the default lane
    DEFAULT = "default"
    LONG = "long"  # long-running node types, run by their own worker pool


# Executions with this priority or above queue their tasks in the high lane.
HIGH_PRIORITY = 5


@dataclass(frozen=True, slots=True)
class Task:
    """One attempt of one node, ready to run after ``delay_seconds``."""

    execution_id: uuid.UUID
    node_id: str
    attempt: int
    delay_seconds: float = 0
    # Lets a dispatcher apply per-type limits before it loads anything for the task.
    node_type: str | None = None
    lane: Lane = Lane.DEFAULT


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
    wait: Wait | None = None  # the node is not finished: park it

    @classmethod
    def succeeded(cls, output: dict[str, Any], wait: Wait | None = None) -> "TaskOutcome":
        return cls(output=output, wait=wait)

    @classmethod
    def failed(cls, kind: ErrorKind, message: str) -> "TaskOutcome":
        # The message ends up in jsonb, which cannot hold NUL characters.
        return cls(error_kind=kind, error_message=message.replace("\x00", "\\u0000"))


@dataclass(frozen=True, slots=True)
class Decision:
    """A person's answer to an approval."""

    approved: bool
    actor_id: uuid.UUID | None = None
    comment: str | None = None
