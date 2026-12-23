"""Execution and node run state machines (docs/architecture/04-execution-engine.md §2).

The transition tables below are the only definition of which status changes are legal;
nothing else assigns ``status`` directly. Every retry is a new node run row, so a failed
run stays failed and the history of attempts is complete.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol

from flowcore.core.errors import ConflictError


class ExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class NodeRunStatus(StrEnum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


_E = ExecutionStatus
_N = NodeRunStatus

EXECUTION_TRANSITIONS: Mapping[ExecutionStatus, frozenset[ExecutionStatus]] = {
    _E.PENDING: frozenset({_E.RUNNING, _E.CANCELLED}),
    _E.RUNNING: frozenset({_E.WAITING, _E.SUCCEEDED, _E.FAILED, _E.CANCELLED}),
    # A waiting execution fails when an approval expires under the "fail" policy.
    _E.WAITING: frozenset({_E.RUNNING, _E.FAILED, _E.CANCELLED}),
    _E.SUCCEEDED: frozenset(),
    _E.FAILED: frozenset(),
    _E.CANCELLED: frozenset(),
}

NODE_RUN_TRANSITIONS: Mapping[NodeRunStatus, frozenset[NodeRunStatus]] = {
    # Skipped: an unselected branch or a failed upstream node. Cancelled: the execution was.
    _N.PENDING: frozenset({_N.QUEUED, _N.SKIPPED, _N.CANCELLED}),
    _N.QUEUED: frozenset({_N.RUNNING, _N.CANCELLED}),
    _N.RUNNING: frozenset({_N.SUCCEEDED, _N.FAILED, _N.WAITING, _N.CANCELLED}),
    _N.WAITING: frozenset({_N.SUCCEEDED, _N.FAILED, _N.CANCELLED}),
    _N.SUCCEEDED: frozenset(),
    _N.FAILED: frozenset(),
    _N.SKIPPED: frozenset(),
    _N.CANCELLED: frozenset(),
}

EXECUTION_TERMINAL = frozenset(s for s, targets in EXECUTION_TRANSITIONS.items() if not targets)
NODE_RUN_TERMINAL = frozenset(s for s, targets in NODE_RUN_TRANSITIONS.items() if not targets)


class IllegalTransitionError(ConflictError):
    code = "execution.illegal_transition"
    message = "Illegal status transition"

    def __init__(self, entity: str, current: StrEnum, target: StrEnum) -> None:
        super().__init__(f"Cannot move {entity} from {current} to {target}")
        self.current = current
        self.target = target


class _Stateful[S: StrEnum](Protocol):
    status: S
    started_at: datetime | None
    finished_at: datetime | None


def can_transition_execution(current: ExecutionStatus, target: ExecutionStatus) -> bool:
    return target in EXECUTION_TRANSITIONS[current]


def can_transition_node_run(current: NodeRunStatus, target: NodeRunStatus) -> bool:
    return target in NODE_RUN_TRANSITIONS[current]


def _apply[S: StrEnum](
    entity: _Stateful[S],
    target: S,
    table: Mapping[S, frozenset[S]],
    name: str,
    now: datetime | None,
) -> None:
    if target not in table[entity.status]:
        raise IllegalTransitionError(name, entity.status, target)
    now = now or datetime.now(UTC)
    if target.value == "running" and entity.started_at is None:
        entity.started_at = now
    if not table[target]:
        entity.finished_at = now
    entity.status = target


def transition_execution(
    execution: _Stateful[ExecutionStatus], target: ExecutionStatus, *, now: datetime | None = None
) -> None:
    """Move to ``target``, stamping ``started_at`` on first run and ``finished_at`` at the end."""
    _apply(execution, target, EXECUTION_TRANSITIONS, "execution", now)


def transition_node_run(
    run: _Stateful[NodeRunStatus], target: NodeRunStatus, *, now: datetime | None = None
) -> None:
    """Move to ``target``, stamping ``started_at`` on first run and ``finished_at`` at the end."""
    _apply(run, target, NODE_RUN_TRANSITIONS, "node run", now)


def reopen_execution(execution: _Stateful[ExecutionStatus]) -> None:
    """Move a failed execution back to running, for a retry: the one way out of the end.

    Kept apart from the transition table so that ``failed`` stays terminal everywhere
    else: late results and cancels still treat a failed execution as finished. The
    failed node runs stay as they are; the retry adds new attempts.
    """
    if execution.status is not ExecutionStatus.FAILED:
        raise IllegalTransitionError("execution", execution.status, ExecutionStatus.RUNNING)
    execution.status = ExecutionStatus.RUNNING
    execution.finished_at = None
