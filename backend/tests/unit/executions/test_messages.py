"""Queue messages survive the trip through a stream, and bad ones are refused."""

import uuid

import pytest

from flowcore.modules.executions import messages
from flowcore.modules.executions.messages import MessageError, Streams
from flowcore.modules.executions.tasks import Task, TaskOutcome
from flowcore.modules.nodes.base import ErrorKind

EXECUTION = uuid.uuid4()
TASK = Task(EXECUTION, "fetch", 2, node_type="integration.http_request")


def test_stream_names_share_a_prefix() -> None:
    streams = Streams("fc-test:1")
    assert (streams.control, streams.tasks, streams.results) == (
        "fc-test:1:control",
        "fc-test:1:tasks:default",
        "fc-test:1:results",
    )


def test_start_message_round_trip() -> None:
    assert messages.read_start(messages.start_message(EXECUTION)) == EXECUTION


def test_task_round_trip_without_the_delay() -> None:
    delayed = Task(EXECUTION, "fetch", 2, delay_seconds=5, node_type="integration.http_request")
    message = messages.task_message(delayed)

    assert all(isinstance(value, str) for value in message.values())
    assert messages.read_task(message) == TASK  # published once the delay has passed


def test_task_without_a_node_type() -> None:
    task = Task(EXECUTION, "start", 1)
    assert messages.read_task(messages.task_message(task)) == task


@pytest.mark.parametrize(
    "outcome",
    [
        TaskOutcome.succeeded({"main": [{"id": 1, "name": "Ada"}]}),
        TaskOutcome.failed(ErrorKind.TRANSIENT, "timed out"),
    ],
)
def test_result_round_trip(outcome: TaskOutcome) -> None:
    assert messages.read_result(messages.result_message(TASK, outcome)) == (TASK, outcome)


@pytest.mark.parametrize(
    "message",
    [
        {"type": "execution.resume", "execution_id": str(EXECUTION)},
        {"type": "execution.start", "execution_id": "not-a-uuid"},
        {"type": "execution.start"},
    ],
)
def test_bad_start_messages_are_refused(message: dict[str, str]) -> None:
    with pytest.raises(MessageError):
        messages.read_start(message)


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": "two"},
        {"attempt": "0"},
        {"node_id": None},
        {"execution_id": "x"},
    ],
)
def test_bad_task_messages_are_refused(change: dict[str, str | None]) -> None:
    merged = {**messages.task_message(TASK), **change}
    message = {key: value for key, value in merged.items() if value is not None}
    with pytest.raises(MessageError):
        messages.read_task(message)


@pytest.mark.parametrize(
    "outcome",
    [
        "not json",
        "[]",
        '{"output": [1]}',
        '{"error_kind": "sometimes", "error_message": "x"}',
        '{"error_kind": "transient"}',
    ],
)
def test_bad_results_are_refused(outcome: str) -> None:
    with pytest.raises(MessageError):
        messages.read_result({**messages.task_message(TASK), "outcome": outcome})
