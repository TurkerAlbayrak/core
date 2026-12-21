import itertools
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from flowcore.modules.executions.state import (
    EXECUTION_TERMINAL,
    NODE_RUN_TERMINAL,
    ExecutionStatus,
    IllegalTransitionError,
    NodeRunStatus,
    can_transition_execution,
    can_transition_node_run,
    reopen_execution,
    transition_execution,
    transition_node_run,
)

# Written out independently of the tables under test (docs/architecture/04 §2).
LEGAL_EXECUTION = {
    ("pending", "running"),
    ("pending", "cancelled"),
    ("running", "waiting"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "cancelled"),
    ("waiting", "running"),
    ("waiting", "failed"),
    ("waiting", "cancelled"),
}

LEGAL_NODE_RUN = {
    ("pending", "queued"),
    ("pending", "skipped"),
    ("pending", "cancelled"),
    ("queued", "running"),
    ("queued", "cancelled"),
    ("running", "succeeded"),
    ("running", "failed"),
    ("running", "waiting"),
    ("running", "cancelled"),
    ("waiting", "succeeded"),
    ("waiting", "failed"),
    ("waiting", "cancelled"),
}

T0 = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


@dataclass
class Execution:
    status: ExecutionStatus = ExecutionStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass
class Run:
    status: NodeRunStatus = NodeRunStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None


@pytest.mark.parametrize(
    ("current", "target"), list(itertools.product(ExecutionStatus, ExecutionStatus))
)
def test_execution_transition_table(current: ExecutionStatus, target: ExecutionStatus) -> None:
    legal = (current.value, target.value) in LEGAL_EXECUTION
    execution = Execution(status=current)

    assert can_transition_execution(current, target) is legal
    if legal:
        transition_execution(execution, target, now=T0)
        assert execution.status is target
    else:
        with pytest.raises(IllegalTransitionError):
            transition_execution(execution, target, now=T0)
        assert execution.status is current


@pytest.mark.parametrize(
    ("current", "target"), list(itertools.product(NodeRunStatus, NodeRunStatus))
)
def test_node_run_transition_table(current: NodeRunStatus, target: NodeRunStatus) -> None:
    legal = (current.value, target.value) in LEGAL_NODE_RUN
    run = Run(status=current)

    assert can_transition_node_run(current, target) is legal
    if legal:
        transition_node_run(run, target, now=T0)
        assert run.status is target
    else:
        with pytest.raises(IllegalTransitionError):
            transition_node_run(run, target, now=T0)
        assert run.status is current


def test_terminal_states() -> None:
    assert {s.value for s in EXECUTION_TERMINAL} == {"succeeded", "failed", "cancelled"}
    assert {s.value for s in NODE_RUN_TERMINAL} == {"succeeded", "failed", "skipped", "cancelled"}


def test_timestamps_follow_the_lifecycle() -> None:
    execution = Execution()

    transition_execution(execution, ExecutionStatus.RUNNING, now=T0)
    transition_execution(execution, ExecutionStatus.WAITING, now=T0 + timedelta(seconds=1))
    transition_execution(execution, ExecutionStatus.RUNNING, now=T0 + timedelta(seconds=2))
    assert execution.started_at == T0  # resuming does not restart the clock
    assert execution.finished_at is None

    transition_execution(execution, ExecutionStatus.SUCCEEDED, now=T0 + timedelta(seconds=3))
    assert execution.finished_at == T0 + timedelta(seconds=3)


def test_skipped_run_finishes_without_starting() -> None:
    run = Run()

    transition_node_run(run, NodeRunStatus.SKIPPED, now=T0)

    assert run.started_at is None
    assert run.finished_at == T0


def test_time_defaults_to_now() -> None:
    run = Run(status=NodeRunStatus.QUEUED)

    transition_node_run(run, NodeRunStatus.RUNNING)

    assert run.started_at is not None
    assert run.started_at.tzinfo is UTC


def test_illegal_transition_is_a_conflict_with_a_clear_message() -> None:
    with pytest.raises(IllegalTransitionError) as info:
        transition_node_run(Run(status=NodeRunStatus.FAILED), NodeRunStatus.RUNNING)

    assert info.value.code == "execution.illegal_transition"
    assert info.value.status_code == 409
    assert info.value.message == "Cannot move node run from failed to running"
    assert (info.value.current, info.value.target) == ("failed", "running")


def test_reopen_moves_a_failed_execution_back_to_running() -> None:
    execution = Execution(status=ExecutionStatus.FAILED, started_at=T0, finished_at=T0)

    reopen_execution(execution)

    assert execution.status is ExecutionStatus.RUNNING
    assert execution.started_at == T0  # the first start stays
    assert execution.finished_at is None
    assert ExecutionStatus.FAILED in EXECUTION_TERMINAL  # still the end everywhere else


@pytest.mark.parametrize("status", [s for s in ExecutionStatus if s is not ExecutionStatus.FAILED])
def test_reopen_refuses_anything_but_failed(status: ExecutionStatus) -> None:
    with pytest.raises(IllegalTransitionError):
        reopen_execution(Execution(status=status))
