"""Queue messages between orchestrators and workers, and the streams they travel on.

Three streams (05-worker-queue.md):

- ``control``: work for orchestrators that does not come from a node, so far only
  ``execution.start``;
- ``tasks``: one message per node attempt, read by workers;
- ``results``: one message per finished attempt, read by orchestrators.

Messages carry identifiers and the outcome only. Everything else (the resolved input,
the node's settings, the current state) is read from the database, which stays the
single record of an execution.
"""

import json
import uuid
from dataclasses import dataclass
from typing import Any

from flowcore.modules.executions.tasks import Lane, Task, TaskOutcome
from flowcore.modules.nodes.base import ErrorKind, Wait
from flowcore.modules.queue.base import Message

WORKERS = "workers"
WORKERS_LONG = "workers-long"
ORCHESTRATORS = "orchestrators"
EXECUTION_START = "execution.start"
# How long a blocking read waits before a consumer checks whether it should stop.
QUEUE_BLOCK_MS = 2000


@dataclass(frozen=True, slots=True)
class Streams:
    """Stream names under one prefix; tests use their own prefix to stay apart."""

    prefix: str = "fc"

    @property
    def control(self) -> str:
        return f"{self.prefix}:control"

    @property
    def tasks(self) -> str:
        return self.tasks_for(Lane.DEFAULT)

    def tasks_for(self, lane: Lane) -> str:
        return f"{self.prefix}:tasks:{lane}"

    @property
    def results(self) -> str:
        return f"{self.prefix}:results"

    @property
    def delayed(self) -> str:
        """Sorted set of messages waiting for their time, e.g. a retry after its backoff."""
        return f"{self.prefix}:delayed"


class MessageError(ValueError):
    """A message that cannot be read; it is dropped instead of crashing the reader."""


def start_message(execution_id: uuid.UUID) -> Message:
    return {"type": EXECUTION_START, "execution_id": str(execution_id)}


def read_start(message: Message) -> uuid.UUID:
    if message.get("type") != EXECUTION_START:
        raise MessageError(f"Unknown control message type {message.get('type')!r}")
    return _uuid(message, "execution_id")


def task_message(task: Task) -> Message:
    """A task as queued; its retry delay has already passed when it is published."""
    message = {
        "execution_id": str(task.execution_id),
        "node_id": task.node_id,
        "attempt": str(task.attempt),
    }
    if task.node_type is not None:
        message["node_type"] = task.node_type
    return message


def read_task(message: Message) -> Task:
    try:
        node_id = message["node_id"]
        attempt = int(message["attempt"])
    except (KeyError, ValueError) as exc:
        raise MessageError(f"Invalid task message: {exc!r}") from exc
    if attempt < 1:
        raise MessageError(f"Invalid attempt {attempt}")
    return Task(
        _uuid(message, "execution_id"), node_id, attempt, node_type=message.get("node_type")
    )


def result_message(task: Task, outcome: TaskOutcome) -> Message:
    body: dict[str, Any] = (
        {"output": outcome.output}
        if outcome.error_kind is None
        else {"error_kind": outcome.error_kind.value, "error_message": outcome.error_message}
    )
    if outcome.wait is not None:
        body["wait"] = outcome.wait.model_dump(mode="json")
    return {**task_message(task), "outcome": json.dumps(body, separators=(",", ":"))}


def read_result(message: Message) -> tuple[Task, TaskOutcome]:
    task = read_task(message)
    try:
        body = json.loads(message["outcome"])
        if "error_kind" in body:
            kind = ErrorKind(body["error_kind"])
            return task, TaskOutcome.failed(kind, str(body["error_message"]))
        output = body.get("output")
        wait = Wait.model_validate(body["wait"]) if "wait" in body else None
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise MessageError(f"Invalid result message: {exc!r}") from exc
    if not isinstance(output, dict):
        raise MessageError("Result has neither an output nor an error")
    return task, TaskOutcome.succeeded(output, wait)


def _uuid(message: Message, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(message[field])
    except (KeyError, ValueError) as exc:
        raise MessageError(f"Invalid {field}: {exc!r}") from exc
