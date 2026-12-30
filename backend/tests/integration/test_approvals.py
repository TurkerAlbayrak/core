"""Executions that wait: approvals, their timeouts, the Wait node and the approvals API."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import select, update

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_session
from flowcore.core.errors import ConflictError, NotFoundError
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import Approval, NodeRun, User, WorkspaceRole
from flowcore.modules.executions import messages
from flowcore.modules.executions.dag import InvalidWorkflowError
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.messages import WORKERS, Streams
from flowcore.modules.executions.models import ApprovalStatus
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.queue_dispatcher import QueueDispatcher, publish_tasks
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.executions.tasks import Decision, Task, TaskOutcome
from flowcore.modules.executions.waits import DueWaits
from flowcore.modules.executions.worker import Worker
from flowcore.modules.nodes.base import ApprovalRequest, Wait
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.queue.redis_streams import RedisStreamsQueue
from flowcore.modules.queue.registry import WorkerRegistry
from tests.engine import Sessions, create_execution, edge, load, node, statuses
from tests.factories import make_execution, make_member, make_user, make_workflow, make_workspace

pytestmark = pytest.mark.integration

SETTINGS = Settings(_env_file=None, environment=Environment.TEST)
APPROVE = Decision(approved=True)
REJECT = Decision(approved=False, comment="too expensive")


def payment(*, rejected_branch: bool = True, **config: Any) -> dict[str, Any]:
    """start -> ask -approved-> pay, and -rejected-> refuse if asked for."""
    nodes = [
        node("start", "trigger.manual"),
        node("ask", "logic.approval", {"title": "Pay {{ $input.item.total }} TL?", **config}),
        node("pay", "data.transform", {"set": {"paid": True}}),
    ]
    edges = [edge("start", "ask"), edge("ask", "pay", "approved")]
    if rejected_branch:
        nodes.append(node("refuse", "data.transform", {"set": {"paid": False}}))
        edges.append(edge("ask", "refuse", "rejected"))
    return {"nodes": nodes, "edges": edges}


@pytest.fixture
async def dispatcher(committing_sessions: Sessions) -> AsyncIterator[InProcessDispatcher]:
    dispatcher = InProcessDispatcher(Orchestrator(committing_sessions, get_registry()))
    yield dispatcher
    await dispatcher.aclose()


@pytest.fixture
def waits(committing_sessions: Sessions, dispatcher: InProcessDispatcher) -> DueWaits:
    return DueWaits(committing_sessions, dispatcher.orchestrator, dispatcher.dispatch)


async def run(
    sessions: Sessions, dispatcher: InProcessDispatcher, definition: dict[str, Any]
) -> uuid.UUID:
    """Run until nothing is left to do without a decision or the passing of time."""
    execution_id = await create_execution(sessions, definition, {"total": 5})
    await dispatcher.submit(execution_id)
    await dispatcher.drain()
    return execution_id


async def approval_of(sessions: Sessions, execution_id: uuid.UUID) -> Approval:
    async with sessions() as session:
        statement = select(Approval).where(Approval.execution_id == execution_id)
        approval = (await session.scalars(statement.order_by(Approval.id.desc()))).first()
        assert approval is not None
        return approval


async def make_due(sessions: Sessions, execution_id: uuid.UUID) -> None:
    then = datetime.now(UTC) - timedelta(seconds=1)
    async with sessions() as session, session.begin():
        await session.execute(
            update(NodeRun)
            .where(NodeRun.execution_id == execution_id, NodeRun.resume_at.is_not(None))
            .values(resume_at=then)
        )
        await session.execute(
            update(Approval)
            .where(Approval.execution_id == execution_id, Approval.expires_at.is_not(None))
            .values(expires_at=then)
        )


async def reaches(sessions: Sessions, execution_id: uuid.UUID, status: ExecutionStatus) -> None:
    for _ in range(500):
        execution, _runs = await load(sessions, execution_id)
        if execution.status is status:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"{execution_id} did not become {status}")


# --- Deciding -----------------------------------------------------------------------


async def test_an_approval_parks_the_execution(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    execution_id = await run(committing_sessions, dispatcher, payment())

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.WAITING
    assert execution.finished_at is None
    assert statuses(runs) == {
        "start": NodeRunStatus.SUCCEEDED,
        "ask": NodeRunStatus.WAITING,
        "pay": NodeRunStatus.PENDING,
        "refuse": NodeRunStatus.PENDING,
    }
    approval = await approval_of(committing_sessions, execution_id)
    assert (approval.status, approval.title) == (ApprovalStatus.PENDING, "Pay 5 TL?")


@pytest.mark.parametrize(
    ("decision", "ran", "skipped", "status"),
    [
        (APPROVE, "pay", "refuse", ApprovalStatus.APPROVED),
        (REJECT, "refuse", "pay", ApprovalStatus.REJECTED),
    ],
)
async def test_the_decision_chooses_the_branch(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    decision: Decision,
    ran: str,
    skipped: str,
    status: ApprovalStatus,
) -> None:
    execution_id = await run(committing_sessions, dispatcher, payment())
    approval = await approval_of(committing_sessions, execution_id)

    await dispatcher.decide(execution_id, approval.id, decision)
    await dispatcher.drain()

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert statuses(runs)[ran] is NodeRunStatus.SUCCEEDED
    assert statuses(runs)[skipped] is NodeRunStatus.SKIPPED
    output = {r.node_id: r.output or {} for r in runs}
    assert output[ran]["ports"]["main"] == [{"total": 5, "paid": decision.approved}]
    assert output["ask"]["metadata"]["comment"] == decision.comment
    assert (await approval_of(committing_sessions, execution_id)).status is status


async def test_a_rejection_without_a_branch_fails_the_execution_and_a_retry_asks_again(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    execution_id = await run(committing_sessions, dispatcher, payment(rejected_branch=False))
    first = await approval_of(committing_sessions, execution_id)
    await dispatcher.decide(execution_id, first.id, REJECT)

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert execution.error is not None
    assert execution.error["message"] == "Rejected: too expensive"
    assert statuses(runs)["pay"] is NodeRunStatus.SKIPPED

    await dispatcher.retry(execution_id, [])
    await dispatcher.drain()
    second = await approval_of(committing_sessions, execution_id)
    assert (second.attempt, second.status) == (2, ApprovalStatus.PENDING)
    await dispatcher.decide(execution_id, second.id, APPROVE)
    await dispatcher.drain()

    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED


async def test_of_two_people_deciding_at_once_only_one_succeeds(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    execution_id = await run(committing_sessions, dispatcher, payment())
    approval = await approval_of(committing_sessions, execution_id)

    results = await asyncio.gather(
        dispatcher.decide(execution_id, approval.id, APPROVE),
        dispatcher.decide(execution_id, approval.id, REJECT),
        return_exceptions=True,
    )

    [refused] = [result for result in results if result is not None]
    assert isinstance(refused, ConflictError)
    assert refused.code == "approval.already_decided"


async def test_an_approval_of_another_execution_is_not_found(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    first = await run(committing_sessions, dispatcher, payment())
    second = await run(committing_sessions, dispatcher, payment())
    approval = await approval_of(committing_sessions, first)

    with pytest.raises(NotFoundError):
        await dispatcher.decide(second, approval.id, APPROVE)


async def test_cancelling_withdraws_the_question(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    execution_id = await run(committing_sessions, dispatcher, payment())

    assert await dispatcher.cancel(execution_id)

    approval = await approval_of(committing_sessions, execution_id)
    assert approval.status is ApprovalStatus.CANCELLED
    with pytest.raises(ConflictError):
        await dispatcher.decide(execution_id, approval.id, APPROVE)


async def test_other_branches_run_while_one_waits(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    """Two approvals side by side: a rejection that fails the run withdraws the other."""
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("one", "logic.approval", {"title": "One?"}),
            node("two", "logic.approval", {"title": "Two?"}),
            node("side", "data.transform", {"set": {"x": 1}}),
        ],
        "edges": [edge("start", "one"), edge("start", "two"), edge("start", "side")],
    }
    execution_id = await run(committing_sessions, dispatcher, definition)
    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.WAITING
    assert statuses(runs)["side"] is NodeRunStatus.SUCCEEDED

    async with committing_sessions() as session:
        found = await session.scalars(select(Approval).where(Approval.execution_id == execution_id))
        approvals = {approval.node_id: approval.id for approval in found}
    await dispatcher.decide(execution_id, approvals["one"], APPROVE)
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.WAITING

    await dispatcher.decide(execution_id, approvals["two"], REJECT)
    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED

    await dispatcher.retry(execution_id, [])
    await dispatcher.drain()
    _, runs = await load(committing_sessions, execution_id)
    assert statuses(runs)["one"] is NodeRunStatus.SUCCEEDED  # not asked again


async def test_a_failure_elsewhere_withdraws_the_question(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("one", "logic.approval", {"title": "One?"}),
            node("two", "logic.approval", {"title": "Two?"}),
        ],
        "edges": [edge("start", "one"), edge("start", "two")],
    }
    execution_id = await run(committing_sessions, dispatcher, definition)
    last = await approval_of(committing_sessions, execution_id)

    await dispatcher.decide(execution_id, last.id, REJECT)

    async with committing_sessions() as session:
        found = await session.scalars(
            select(Approval.status).where(Approval.execution_id == execution_id)
        )
        assert set(found) == {ApprovalStatus.REJECTED, ApprovalStatus.CANCELLED}


# --- Time ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("policy", "rejected_branch", "status", "ran"),
    [
        ("approve", True, ExecutionStatus.SUCCEEDED, "pay"),
        ("reject", True, ExecutionStatus.SUCCEEDED, "refuse"),
        ("reject", False, ExecutionStatus.FAILED, None),
        ("fail", True, ExecutionStatus.FAILED, None),
    ],
)
async def test_an_undecided_approval_follows_its_timeout_policy(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    waits: DueWaits,
    policy: str,
    rejected_branch: bool,
    status: ExecutionStatus,
    ran: str | None,
) -> None:
    definition = payment(rejected_branch=rejected_branch, timeout_minutes=5, on_timeout=policy)
    execution_id = await run(committing_sessions, dispatcher, definition)
    assert await waits.run() == 0  # not yet
    await make_due(committing_sessions, execution_id)
    approval = await approval_of(committing_sessions, execution_id)
    with pytest.raises(ConflictError) as late:
        await dispatcher.decide(execution_id, approval.id, APPROVE)
    assert late.value.code == "approval.expired"

    assert await waits.run() == 1
    await dispatcher.drain()

    execution, runs = await load(committing_sessions, execution_id)
    assert execution.status is status
    done = {r.node_id for r in runs if r.status is NodeRunStatus.SUCCEEDED}
    assert done & {"pay", "refuse"} == ({ran} if ran else set())
    approval = await approval_of(committing_sessions, execution_id)
    assert approval.status is ApprovalStatus.EXPIRED
    assert await waits.run() == 0


async def test_a_wait_node_lets_the_execution_go_on_when_its_time_has_come(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher, waits: DueWaits
) -> None:
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node("pause", "logic.wait", {"amount": 1, "unit": "hours"}),
            node("after", "data.transform", {"set": {"late": True}}),
        ],
        "edges": [edge("start", "pause"), edge("pause", "after")],
    }
    execution_id = await run(committing_sessions, dispatcher, definition)
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.WAITING
    assert await dispatcher.orchestrator.resume_due(execution_id) == []

    await make_due(committing_sessions, execution_id)
    stop = asyncio.Event()
    polling = asyncio.create_task(waits.poll(stop, interval_seconds=0.01))
    await reaches(committing_sessions, execution_id, ExecutionStatus.SUCCEEDED)
    stop.set()
    await polling

    _, runs = await load(committing_sessions, execution_id)
    output = {r.node_id: r.output for r in runs}["after"]
    assert output is not None
    assert output["ports"]["main"] == [{"total": 5, "late": True}]


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (RuntimeError("database went away"), ExecutionStatus.WAITING),
        (InvalidWorkflowError("node type removed"), ExecutionStatus.FAILED),
    ],
)
async def test_an_execution_that_cannot_resume_does_not_stop_the_others(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    waits: DueWaits,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    status: ExecutionStatus,
) -> None:
    definition = payment(timeout_minutes=5, on_timeout="approve")
    broken = await run(committing_sessions, dispatcher, definition)
    await make_due(committing_sessions, broken)
    healthy = await run(committing_sessions, dispatcher, definition)
    await make_due(committing_sessions, healthy)
    resume = dispatcher.orchestrator.resume_due

    async def failing(execution_id: uuid.UUID) -> Any:
        if execution_id == broken:
            raise error
        return await resume(execution_id)

    monkeypatch.setattr(dispatcher.orchestrator, "resume_due", failing)
    await waits.run()
    await dispatcher.drain()

    execution, _ = await load(committing_sessions, healthy)
    assert execution.status is ExecutionStatus.SUCCEEDED
    execution, _ = await load(committing_sessions, broken)
    assert execution.status is status


# --- Queue mode ---------------------------------------------------------------------


async def test_a_waiting_execution_holds_no_worker(
    committing_sessions: Sessions, redis: Redis, key_prefix: str
) -> None:
    streams = Streams(key_prefix)
    queue = RedisStreamsQueue(redis)
    orchestrator = Orchestrator(committing_sessions, get_registry())
    registry = WorkerRegistry(redis, prefix=key_prefix)
    dispatcher = QueueDispatcher(orchestrator, queue, name="o", streams=streams, block_ms=50)
    worker = Worker(
        orchestrator,
        queue,
        worker_id="w",
        registry=registry,
        streams=streams,
        concurrency=1,
        block_ms=50,
    )
    loops = [asyncio.create_task(dispatcher.run()), asyncio.create_task(worker.run())]

    try:
        definition = payment(timeout_minutes=5, on_timeout="reject")
        waiting = [
            await create_execution(committing_sessions, definition, {"total": n}) for n in (1, 2)
        ]
        for execution_id in waiting:  # the only slot of the only worker is free again
            await dispatcher.submit(execution_id)
            await reaches(committing_sessions, execution_id, ExecutionStatus.WAITING)
        pending = await redis.xpending(streams.tasks, WORKERS)
        assert pending["pending"] == 0

        approval = await approval_of(committing_sessions, waiting[0])
        await dispatcher.decide(waiting[0], approval.id, APPROVE)
        await reaches(committing_sessions, waiting[0], ExecutionStatus.SUCCEEDED)

        await make_due(committing_sessions, waiting[1])

        async def publish(tasks: Any) -> None:
            await publish_tasks(queue, streams, tasks)

        assert await DueWaits(committing_sessions, orchestrator, publish).run() == 1
        await reaches(committing_sessions, waiting[1], ExecutionStatus.SUCCEEDED)
    finally:
        await worker.aclose()
        await dispatcher.aclose()
        await asyncio.gather(*loops)


def test_a_wait_survives_the_trip_through_the_queue() -> None:
    task = Task(uuid.uuid4(), "ask", 1)
    wait = Wait(until=datetime.now(UTC), approval=ApprovalRequest(title="Pay?"))
    outcome = TaskOutcome.succeeded({"ports": {}, "metadata": {}}, wait)

    assert messages.read_result(messages.result_message(task, outcome)) == (task, outcome)


# --- API ----------------------------------------------------------------------------


def headers_for(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user.id,
        secret=SETTINGS.jwt_secret.get_secret_value(),
        ttl_seconds=SETTINGS.access_token_ttl_seconds,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def client(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher
) -> AsyncIterator[AsyncClient]:
    app = create_app(SETTINGS)

    async def session() -> AsyncIterator[Any]:
        async with committing_sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_dispatcher] = lambda: dispatcher
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


type Place = tuple[str, Callable[[WorkspaceRole], dict[str, str]], uuid.UUID]


@pytest.fixture
async def place(committing_sessions: Sessions, dispatcher: InProcessDispatcher) -> Place:
    """The approvals URL of a workspace with one waiting payment, and headers by role."""
    async with committing_sessions() as session, session.begin():
        owner = await make_user(session)
        workspace = await make_workspace(session, owner=owner)
        users = {
            role: await make_member(session, workspace, role)
            for role in (WorkspaceRole.APPROVER, WorkspaceRole.EDITOR, WorkspaceRole.VIEWER)
        }
        _, version = await make_workflow(session, workspace, definition=payment())
        execution = await make_execution(session, version, workspace, input={"total": 5})
    await dispatcher.submit(execution.id)
    await dispatcher.drain()
    url = f"/api/v1/workspaces/{workspace.id}/approvals"
    return url, lambda role: headers_for(users[role]), execution.id


async def test_an_approver_sees_and_decides(
    client: AsyncClient, place: Place, dispatcher: InProcessDispatcher
) -> None:
    url, headers, execution_id = place
    approver = headers(WorkspaceRole.APPROVER)

    [pending] = (await client.get(f"{url}?status=pending", headers=approver)).json()["data"]
    assert pending["title"] == "Pay 5 TL?"
    assert pending["execution_id"] == str(execution_id)

    decided = await client.post(
        f"{url}/{pending['id']}/approve", json={"comment": "  fine "}, headers=approver
    )
    await dispatcher.drain()

    assert decided.status_code == 200
    body = decided.json()["data"]
    assert (body["status"], body["comment"]) == ("approved", "fine")
    assert body["decided_by_name"]
    assert (await client.get(f"{url}?status=pending", headers=approver)).json()["data"] == []
    history = await client.get(
        url,
        params={"status": ["approved", "rejected"], "execution_id": str(execution_id)},
        headers=approver,
    )
    assert [entry["id"] for entry in history.json()["data"]] == [pending["id"]]

    again = await client.post(f"{url}/{pending['id']}/reject", headers=approver)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "approval.already_decided"


async def test_only_some_roles_may_decide(client: AsyncClient, place: Place) -> None:
    url, headers, _ = place
    viewer = headers(WorkspaceRole.VIEWER)
    [pending] = (await client.get(url, headers=viewer)).json()["data"]

    for role in (WorkspaceRole.VIEWER, WorkspaceRole.EDITOR):
        response = await client.post(f"{url}/{pending['id']}/approve", headers=headers(role))
        assert response.status_code == 403


async def test_an_approval_of_another_workspace_is_not_found(
    client: AsyncClient, place: Place, committing_sessions: Sessions
) -> None:
    url, headers, _ = place
    approver = headers(WorkspaceRole.APPROVER)
    [pending] = (await client.get(url, headers=approver)).json()["data"]
    async with committing_sessions() as session, session.begin():
        stranger = await make_user(session)
        other = await make_workspace(session, owner=stranger)

    response = await client.post(
        f"/api/v1/workspaces/{other.id}/approvals/{pending['id']}/approve",
        headers=headers_for(stranger),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "approval.not_found"


async def test_a_comment_that_cannot_be_stored_is_refused(
    client: AsyncClient, place: Place
) -> None:
    url, headers, _ = place
    approver = headers(WorkspaceRole.APPROVER)
    [pending] = (await client.get(url, headers=approver)).json()["data"]

    response = await client.post(
        f"{url}/{pending['id']}/reject", json={"comment": "a\x00b"}, headers=approver
    )

    assert response.status_code == 422
