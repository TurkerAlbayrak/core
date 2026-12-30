"""Advances executions: decides which nodes run next and records every step (04 §4).

Each public method is one transaction that starts by locking the execution row, so an
execution has exactly one writer at a time while different executions move in parallel
(ADR-0006). The orchestrator never runs nodes: it returns the tasks to run, a dispatcher
runs them and reports each outcome back. Decisions read only the state in the database,
so outcomes may arrive in any order, late (after a cancel) or twice.
"""

import uuid
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.errors import ConflictError, NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.modules.events.bus import EventPublisher
from flowcore.modules.executions import planner, repository
from flowcore.modules.executions.dag import CompiledDag, DagCache, InvalidWorkflowError
from flowcore.modules.executions.data import (
    ExecutionContext,
    NodeInput,
    dump_result,
    prepare_input,
)
from flowcore.modules.executions.live import StatusChanges
from flowcore.modules.executions.models import (
    Approval,
    ApprovalStatus,
    DeadLetter,
    DeadLetterReason,
    DeadLetterStatus,
    Execution,
    NodeRun,
)
from flowcore.modules.executions.state import (
    EXECUTION_TERMINAL,
    NODE_RUN_TERMINAL,
    ExecutionStatus,
    NodeRunStatus,
    reopen_execution,
    transition_execution,
    transition_node_run,
)
from flowcore.modules.executions.tasks import (
    HIGH_PRIORITY,
    Decision,
    Lane,
    StartedTask,
    Task,
    TaskOutcome,
)
from flowcore.modules.nodes.base import ErrorKind, NodeError, NodeResult, Wait
from flowcore.modules.nodes.builtin.logic.approval import APPROVED_PORT, REJECTED_PORT
from flowcore.modules.nodes.registry import NodeRegistry
from flowcore.modules.workflows.models import WorkflowVersion

logger = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


class Orchestrator:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        registry: NodeRegistry,
        events: EventPublisher | None = None,
    ) -> None:
        self._sessions = sessions
        self.registry = registry
        self._events = events
        self._dags = DagCache(registry)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[AsyncSession]:
        """One transaction; its status changes are announced once it has committed."""
        async with self._sessions() as session:
            changes = StatusChanges(session)
            async with session.begin():
                yield session
        if self._events is not None:
            for workspace_id, events in changes.events().items():
                await self._events.publish(workspace_id, events)

    async def start(self, execution_id: uuid.UUID) -> list[Task]:
        """Move a pending execution to running and queue its trigger."""
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is None or execution.status is not ExecutionStatus.PENDING:
                return []  # cancelled before it started, or started twice
            transition_execution(execution, ExecutionStatus.RUNNING)
            try:
                dag = await self._dag(session, execution)
            except InvalidWorkflowError as exc:
                # The version was valid when saved; a node type may have been removed since.
                execution.error = {"kind": ErrorKind.USER, "message": str(exc)}
                transition_execution(execution, ExecutionStatus.FAILED)
                return []
            # A replay was created with the results it reuses (replay.py); the rest runs.
            replay = execution.parent_execution_id is not None
            reused = await self._latest(session, execution.id) if replay else {}
            runs = {
                node_id: reused.get(node_id)
                or NodeRun(
                    execution_id=execution.id,
                    node_id=node_id,
                    attempt=1,
                    status=NodeRunStatus.PENDING,
                )
                for node_id in dag.order
            }
            session.add_all(runs.values())
            logger.info("execution_started", execution_id=str(execution.id))
            return await self._advance(session, execution, dag, runs)

    async def begin(
        self, task: Task, *, worker_id: str, takeover: bool = False
    ) -> StartedTask | None:
        """Mark a queued task as running; ``None`` means it must not run (any more).

        With ``takeover`` the task was claimed from a worker that stopped while it ran:
        a run that is still ``running`` starts again, on this worker, as the same
        attempt. Without it, a running node run means a duplicate delivery.
        """
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, task.execution_id)
            if execution is None or execution.status in EXECUTION_TERMINAL:
                return None
            run = await repository.get_node_run(
                session, task.execution_id, task.node_id, task.attempt
            )
            if run is None or run.input is None:
                return None
            if run.status is NodeRunStatus.QUEUED:
                transition_node_run(run, NodeRunStatus.RUNNING)
            elif takeover and run.status is NodeRunStatus.RUNNING:
                logger.warning(
                    "node_run_taken_over",
                    execution_id=str(task.execution_id),
                    node_id=task.node_id,
                    attempt=task.attempt,
                    previous_worker=run.worker_id,
                )
                run.started_at = _now()
            else:
                return None  # delivered twice, or finished meanwhile
            dag = await self._dag(session, execution)
            run.worker_id = worker_id
            node = dag.nodes[task.node_id]
            return StartedTask(
                node_class=node.node_class,
                input=NodeInput.load(run.input),
                timeout_seconds=node.spec.timeout_seconds,
            )

    async def complete(self, task: Task, outcome: TaskOutcome) -> list[Task]:
        """Record a task's outcome, then retry it, fail the execution or move on."""
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, task.execution_id)
            if execution is None or execution.status in EXECUTION_TERMINAL:
                return []  # e.g. cancelled while the node ran: the result is ignored
            run = await repository.get_node_run(
                session, task.execution_id, task.node_id, task.attempt
            )
            if run is None or run.handled_at is not None or run.status is not NodeRunStatus.RUNNING:
                return []  # duplicate delivery
            dag = await self._dag(session, execution)
            now = _now()
            run.handled_at = now
            if outcome.error_kind is None:
                if outcome.wait is None:
                    run.output = outcome.output
                    transition_node_run(run, NodeRunStatus.SUCCEEDED, now=now)
                else:
                    _park(session, execution, run, outcome.wait, outcome.output)
                latest = await self._latest(session, execution.id)
                return await self._advance(session, execution, dag, latest)

            _record_failure(run, outcome.error_kind, outcome.error_message, now)
            policy = dag.nodes[run.node_id].spec.retry
            if policy is not None and planner.should_retry(policy, run.attempt, outcome.error_kind):
                retry = NodeRun(
                    execution_id=execution.id,
                    node_id=run.node_id,
                    attempt=run.attempt + 1,
                    status=NodeRunStatus.PENDING,
                    input=run.input,  # same ancestors, so the same resolved input
                )
                transition_node_run(retry, NodeRunStatus.QUEUED, now=now)
                delay = planner.retry_delay(policy, run.attempt)
                retry.scheduled_at = now + timedelta(seconds=delay)
                session.add(retry)
                logger.info("node_retry_scheduled", node_id=run.node_id, attempt=retry.attempt)
                return [_task(execution, dag, run.node_id, retry.attempt, delay)]

            runs = await repository.list_node_runs(session, execution.id)
            if outcome.error_kind is ErrorKind.TRANSIENT:
                session.add(_dead_letter(execution, runs, run, DeadLetterReason.RETRIES_EXHAUSTED))
            await _fail(session, execution, planner.latest_attempts(runs), run)
            return []

    async def decide(
        self, execution_id: uuid.UUID, approval_id: uuid.UUID, decision: Decision
    ) -> list[Task]:
        """Record a person's answer to an approval and let the execution go on.

        If publishing the returned tasks fails, their node runs stay queued and the
        sweep publishes them again (sweep.py).
        """
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            # Read after locking: of two people deciding at once, the second sees the first.
            approval = await session.get(Approval, approval_id, populate_existing=True)
            if execution is None or approval is None or approval.execution_id != execution_id:
                raise NotFoundError("Approval not found", code="approval.not_found")
            if approval.status is not ApprovalStatus.PENDING:
                raise ConflictError(
                    f"Approval is already {approval.status}", code="approval.already_decided"
                )
            now = _now()
            if approval.expires_at is not None and approval.expires_at <= now:
                raise ConflictError("The time to decide is over", code="approval.expired")
            dag = await self._dag(session, execution)
            latest = await self._latest(session, execution.id)
            approval.status = (
                ApprovalStatus.APPROVED if decision.approved else ApprovalStatus.REJECTED
            )
            approval.decided_by = decision.actor_id
            approval.comment = decision.comment
            approval.decided_at = now
            run = latest[approval.node_id]
            if decision.approved or _is_connected(dag, run.node_id, REJECTED_PORT):
                _answer(dag, run, approval, approved=decision.approved, now=now)
            else:
                reason = f": {decision.comment}" if decision.comment else ""
                _record_failure(run, ErrorKind.PERMANENT, f"Rejected{reason}", now)
            logger.info(
                "approval_decided",
                execution_id=str(execution.id),
                node_id=run.node_id,
                approved=decision.approved,
            )
            return await self._resume(session, execution, dag, latest, [run])

    async def resume_due(self, execution_id: uuid.UUID) -> list[Task]:
        """End the waits of an execution whose time is over."""
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is None or execution.status in EXECUTION_TERMINAL:
                return []
            now = _now()
            latest = await self._latest(session, execution.id)
            due = [
                run
                for run in latest.values()
                if run.status is NodeRunStatus.WAITING
                and run.resume_at is not None
                and run.resume_at <= now
            ]
            if not due:
                return []  # decided meanwhile
            dag = await self._dag(session, execution)
            approvals = {
                approval.node_id: approval
                for approval in await repository.list_pending_approvals(session, execution.id)
            }
            for run in due:
                approval = approvals.get(run.node_id)
                if approval is None:
                    transition_node_run(run, NodeRunStatus.SUCCEEDED, now=now)
                else:
                    _expire(dag, run, approval, now)
            logger.info(
                "execution_resumed",
                execution_id=str(execution.id),
                nodes=[run.node_id for run in due],
            )
            return await self._resume(session, execution, dag, latest, due)

    async def retry(self, execution_id: uuid.UUID, nodes: Collection[str] = ()) -> list[Task]:
        """Run a failed execution again from where it failed.

        Every node whose latest attempt did not succeed gets a new attempt, and so do
        ``nodes`` and everything downstream of them even if they succeeded. Succeeded
        nodes outside that set keep their output, which the new attempts read. A node
        skipped only because its branch was not taken is planned again and skipped
        again, so the retry follows the same branches unless an output changes.

        A retry policy's ``max_attempts`` counts every attempt of a node, so a node that
        used up its automatic retries gets one attempt per manual retry.

        If publishing the returned tasks fails, the execution is already running again
        with node runs nobody was told about. Retrying it once more returns the tasks of
        its queued node runs, to publish them again; :meth:`begin` ignores a duplicate.
        """
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is not None and execution.status is ExecutionStatus.RUNNING:
                queued = await self._queued_tasks(session, execution)
                if queued:
                    logger.info(
                        "execution_tasks_resent", execution_id=str(execution.id), count=len(queued)
                    )
                    return queued
            if execution is None or execution.status is not ExecutionStatus.FAILED:
                raise ConflictError(
                    "Only a failed execution can be retried", code="execution.not_retryable"
                )
            try:
                dag = await self._dag(session, execution)
            except InvalidWorkflowError as exc:
                raise ConflictError(str(exc), code="execution.not_retryable") from exc
            unknown = sorted(set(nodes) - dag.nodes.keys())
            if unknown:
                raise UnprocessableError(
                    f"Unknown nodes: {', '.join(unknown)}", code="execution.unknown_nodes"
                )

            latest = await self._latest(session, execution.id)
            forced = _downstream(dag, nodes)
            for node_id in dag.order:
                previous = latest.get(node_id)
                succeeded = previous is not None and previous.status is NodeRunStatus.SUCCEEDED
                if succeeded and node_id not in forced:
                    continue  # its output stays and is read by the new attempts
                run = NodeRun(
                    execution_id=execution.id,
                    node_id=node_id,
                    attempt=previous.attempt + 1 if previous is not None else 1,
                    status=NodeRunStatus.PENDING,
                )
                session.add(run)
                latest[node_id] = run
            reopen_execution(execution)
            execution.error = None
            await repository.resolve_dead_letters(
                session, execution.id, DeadLetterStatus.REQUEUED, _now()
            )
            logger.info(
                "execution_retried", execution_id=str(execution.id), nodes=sorted(set(nodes))
            )
            return await self._advance(session, execution, dag, latest)

    async def stale_tasks(self, execution_id: uuid.UUID, before: datetime) -> list[Task]:
        """The tasks of node runs queued since before ``before``, to publish them again.

        Their ``scheduled_at`` moves to now, so they are not stale again at once.
        """
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is None or execution.status is not ExecutionStatus.RUNNING:
                return []
            latest = await self._latest(session, execution.id)
            stale = [
                run
                for run in latest.values()
                if run.status is NodeRunStatus.QUEUED
                and run.scheduled_at is not None
                and run.scheduled_at < before
            ]
            if not stale:
                return []
            dag = await self._dag(session, execution)
            now = _now()
            for run in stale:
                run.scheduled_at = now
            return [_task(execution, dag, run.node_id, run.attempt) for run in stale]

    async def cancel(self, execution_id: uuid.UUID) -> bool:
        """Cancel an unfinished execution and every unfinished node run; ``False`` if finished."""
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is None or execution.status in EXECUTION_TERMINAL:
                return False
            now = _now()
            for run in (await self._latest(session, execution_id)).values():
                if run.status not in NODE_RUN_TERMINAL:
                    transition_node_run(run, NodeRunStatus.CANCELLED, now=now)
            transition_execution(execution, ExecutionStatus.CANCELLED, now=now)
            await repository.cancel_approvals(session, execution.id, now)
            logger.info("execution_cancelled", execution_id=str(execution_id))
            return True

    async def abort(
        self, execution_id: uuid.UUID, message: str, *, task: Task | None = None
    ) -> None:
        """Fail an execution whose last step could not be recorded.

        Called by a dispatcher when ``start`` or ``complete`` raised, e.g. because the
        database refused a value. Runs in a fresh transaction, so it works whenever the
        database is still reachable; the failed step's changes were rolled back. Does
        nothing if the execution has finished meanwhile.
        """
        async with self._transaction() as session:
            execution = await repository.lock_execution(session, execution_id)
            if execution is None or execution.status in EXECUTION_TERMINAL:
                return
            now = _now()
            if execution.status is ExecutionStatus.PENDING:
                transition_execution(execution, ExecutionStatus.RUNNING, now=now)
            runs = await repository.list_node_runs(session, execution_id)
            latest = planner.latest_attempts(runs)
            run = latest.get(task.node_id) if task is not None else None
            if (
                task is not None
                and run is not None
                and run.attempt == task.attempt
                and run.status is NodeRunStatus.RUNNING
            ):
                run.handled_at = now
                _record_failure(run, ErrorKind.PERMANENT, message, now)
                session.add(_dead_letter(execution, runs, run, DeadLetterReason.ENGINE_ERROR))
                await _fail(session, execution, latest, run)
                return
            for other in latest.values():
                if other.status not in NODE_RUN_TERMINAL:
                    transition_node_run(other, NodeRunStatus.CANCELLED, now=now)
            execution.error = {"kind": ErrorKind.PERMANENT, "message": message}
            transition_execution(execution, ExecutionStatus.FAILED, now=now)
            await repository.cancel_approvals(session, execution.id, now)
            logger.warning("execution_aborted", execution_id=str(execution_id))

    async def _dag(self, session: AsyncSession, execution: Execution) -> CompiledDag:
        version = await session.get(WorkflowVersion, execution.workflow_version_id)
        if version is None:  # pragma: no cover - guaranteed by the foreign key
            raise LookupError(f"Version {execution.workflow_version_id} not found")
        return self._dags.get(version.checksum, version.definition)

    async def _queued_tasks(self, session: AsyncSession, execution: Execution) -> list[Task]:
        """The tasks of every queued node run; one waiting for its backoff keeps the rest of it."""
        latest = await self._latest(session, execution.id)
        queued = [run for run in latest.values() if run.status is NodeRunStatus.QUEUED]
        if not queued:
            return []
        dag = await self._dag(session, execution)
        now = _now()
        return [
            _task(
                execution,
                dag,
                run.node_id,
                run.attempt,
                max(0.0, (run.scheduled_at - now).total_seconds()) if run.scheduled_at else 0,
            )
            for run in queued
        ]

    @staticmethod
    async def _latest(session: AsyncSession, execution_id: uuid.UUID) -> dict[str, NodeRun]:
        return planner.latest_attempts(await repository.list_node_runs(session, execution_id))

    async def _resume(
        self,
        session: AsyncSession,
        execution: Execution,
        dag: CompiledDag,
        latest: Mapping[str, NodeRun],
        ended: Collection[NodeRun],
    ) -> list[Task]:
        """Go on after the waits of ``ended`` are over, each succeeded or failed."""
        if execution.status is ExecutionStatus.WAITING:
            transition_execution(execution, ExecutionStatus.RUNNING)
        for run in ended:
            if run.status is NodeRunStatus.FAILED:
                await _fail(session, execution, latest, run)
                return []
        return await self._advance(session, execution, dag, latest)

    @staticmethod
    async def _advance(
        session: AsyncSession,
        execution: Execution,
        dag: CompiledDag,
        latest: Mapping[str, NodeRun],
    ) -> list[Task]:
        """Skip what can no longer run, queue what can, finish when nothing is left.

        An execution in which nothing is queued or running but something waits is itself
        waiting.
        """
        now = _now()
        results = planner.succeeded_results(latest)
        decided = planner.plan(dag, {node: run.status for node, run in latest.items()}, results)
        for node_id in decided.skip:
            transition_node_run(latest[node_id], NodeRunStatus.SKIPPED, now=now)

        context = ExecutionContext(id=execution.id, input=execution.input)
        tasks: list[Task] = []
        for node_id in decided.ready:
            run = latest[node_id]
            transition_node_run(run, NodeRunStatus.QUEUED, now=now)
            run.scheduled_at = now
            try:
                run.input = prepare_input(dag, node_id, results, context).dump()
            except NodeError as exc:
                # The config cannot be resolved: the node fails without running.
                transition_node_run(run, NodeRunStatus.RUNNING, now=now)
                run.handled_at = now
                _record_failure(run, exc.kind, str(exc), now)
                await _fail(session, execution, latest, run)
                return []
            tasks.append(_task(execution, dag, node_id, run.attempt))

        statuses = {run.status for run in latest.values()}
        if statuses <= NODE_RUN_TERMINAL:
            transition_execution(execution, ExecutionStatus.SUCCEEDED, now=now)
            logger.info("execution_succeeded", execution_id=str(execution.id))
        elif statuses.isdisjoint({NodeRunStatus.QUEUED, NodeRunStatus.RUNNING}):
            transition_execution(execution, ExecutionStatus.WAITING, now=now)
            logger.info("execution_waiting", execution_id=str(execution.id))
        return tasks


def _task(
    execution: Execution, dag: CompiledDag, node_id: str, attempt: int, delay: float = 0
) -> Task:
    node = dag.nodes[node_id]
    if node.node_class.long_running:
        lane = Lane.LONG
    elif execution.priority >= HIGH_PRIORITY:
        lane = Lane.HIGH
    else:
        lane = Lane.DEFAULT
    return Task(execution.id, node_id, attempt, delay, node.spec.type, lane)


def _downstream(dag: CompiledDag, nodes: Collection[str]) -> set[str]:
    """``nodes`` and every node reachable from them."""
    found = set(nodes)
    stack = list(found)
    while stack:
        for child in dag.children(stack.pop()):
            if child not in found:
                found.add(child)
                stack.append(child)
    return found


def _is_connected(dag: CompiledDag, node_id: str, port: str) -> bool:
    return any(edge.source_port == port for edge in dag.outgoing[node_id])


def _park(
    session: AsyncSession,
    execution: Execution,
    run: NodeRun,
    wait: Wait,
    output: dict[str, Any] | None,
) -> None:
    """Leave a node run waiting: for ``wait.until``, a decision or whichever comes first."""
    transition_node_run(run, NodeRunStatus.WAITING)
    run.resume_at = wait.until
    if wait.approval is None:
        run.output = output  # already known; read once the run has succeeded
        return
    session.add(
        Approval(
            workspace_id=execution.workspace_id,
            execution_id=execution.id,
            node_id=run.node_id,
            attempt=run.attempt,
            title=wait.approval.title,
            message=wait.approval.message,
            expires_at=wait.until,
            on_timeout=wait.approval.on_timeout,
        )
    )


def _answer(
    dag: CompiledDag, run: NodeRun, approval: Approval, *, approved: bool, now: datetime
) -> None:
    """Finish an Approval node: its input items leave on the port of the answer."""
    items = NodeInput.load(run.input or {}).items
    result = NodeResult(
        outputs={APPROVED_PORT if approved else REJECTED_PORT: items},
        metadata={
            "approved": approved,
            "expired": approval.status is ApprovalStatus.EXPIRED,
            "decided_by": str(approval.decided_by) if approval.decided_by else None,
            "comment": approval.comment,
        },
    )
    run.output = dump_result(result, dag.nodes[run.node_id].node_class.output_ports)
    transition_node_run(run, NodeRunStatus.SUCCEEDED, now=now)


def _expire(dag: CompiledDag, run: NodeRun, approval: Approval, now: datetime) -> None:
    """Nobody decided in time: do what the approval's timeout policy says."""
    approval.status = ApprovalStatus.EXPIRED
    approval.decided_at = now
    approved = approval.on_timeout == "approve"
    if approved or (
        approval.on_timeout == "reject" and _is_connected(dag, run.node_id, REJECTED_PORT)
    ):
        _answer(dag, run, approval, approved=approved, now=now)
    else:
        _record_failure(run, ErrorKind.PERMANENT, "Nobody decided in time", now)


def _dead_letter(
    execution: Execution, runs: list[NodeRun], failed: NodeRun, reason: DeadLetterReason
) -> DeadLetter:
    return DeadLetter(
        workspace_id=execution.workspace_id,
        execution_id=execution.id,
        node_id=failed.node_id,
        attempt=failed.attempt,
        reason=reason,
        error=failed.error or {},
        worker_id=failed.worker_id,
        attempts=[
            {
                "attempt": run.attempt,
                "status": run.status.value,
                "error": run.error,
                "worker_id": run.worker_id,
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            }
            for run in runs
            if run.node_id == failed.node_id
        ],
    )


def _record_failure(run: NodeRun, kind: ErrorKind, message: str, now: datetime) -> None:
    run.error = {"kind": kind, "message": message}
    transition_node_run(run, NodeRunStatus.FAILED, now=now)


async def _fail(
    session: AsyncSession, execution: Execution, latest: Mapping[str, NodeRun], failed: NodeRun
) -> None:
    """A node failed for good: nothing else runs (``continue_on_fail`` comes later)."""
    now = _now()
    for run in latest.values():
        if run.status is NodeRunStatus.PENDING:
            transition_node_run(run, NodeRunStatus.SKIPPED, now=now)
        elif run.status not in NODE_RUN_TERMINAL:
            transition_node_run(run, NodeRunStatus.CANCELLED, now=now)
    execution.error = {"node_id": failed.node_id, "attempt": failed.attempt, **(failed.error or {})}
    transition_execution(execution, ExecutionStatus.FAILED, now=now)
    await repository.cancel_approvals(session, execution.id, now)
    logger.info("execution_failed", execution_id=str(execution.id), node_id=failed.node_id)
