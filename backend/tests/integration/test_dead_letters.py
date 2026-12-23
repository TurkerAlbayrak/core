"""The dead letter queue: what lands in it, and listing, requeuing and closing entries."""

import uuid
from collections.abc import AsyncIterator
from typing import Any, ClassVar

import pytest
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_session
from flowcore.core.errors import ConflictError
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import DeadLetter, User, Workspace, WorkspaceRole
from flowcore.modules.executions import repository, service
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.models import DeadLetterReason, DeadLetterStatus
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.executions.state import ExecutionStatus, NodeRunStatus
from flowcore.modules.nodes.base import (
    EmptyConfig,
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
)
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from flowcore.modules.nodes.registry import NodeRegistry
from flowcore.modules.workspaces.service import Access
from tests.engine import Sessions, edge, load, node
from tests.factories import make_execution, make_member, make_user, make_workflow, make_workspace

pytestmark = pytest.mark.integration

SETTINGS = Settings(_env_file=None, environment=Environment.TEST)
RETRY = {"max_attempts": 2, "backoff": "fixed", "delay_seconds": 0.01}


class OutageNode(Node[EmptyConfig]):
    """Fails with ``kind`` while ``down`` is set."""

    type = "data.test_outage"
    category = NodeCategory.DATA
    title = "Test"
    down: ClassVar[bool] = True
    kind: ClassVar[ErrorKind] = ErrorKind.TRANSIENT

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        if OutageNode.down:
            raise NodeError("service unavailable", kind=OutageNode.kind)
        return NodeResult.main(items)


def definition(retry: dict[str, Any] | None = RETRY) -> dict[str, Any]:
    extra = {"retry": retry} if retry else {}
    return {
        "nodes": [node("start", "trigger.manual"), node("call", "data.test_outage", **extra)],
        "edges": [edge("start", "call")],
    }


@pytest.fixture
def people_and_place(committing_sessions: Sessions) -> Any:
    async def create() -> tuple[Workspace, User, User, User]:
        async with committing_sessions() as session, session.begin():
            owner = await make_user(session)
            workspace = await make_workspace(session, owner=owner)
            admin = await make_member(session, workspace, WorkspaceRole.ADMIN)
            editor = await make_member(session, workspace, WorkspaceRole.EDITOR)
        return workspace, owner, admin, editor

    return create


@pytest.fixture
async def dispatcher(committing_sessions: Sessions) -> AsyncIterator[InProcessDispatcher]:
    OutageNode.down = True
    OutageNode.kind = ErrorKind.TRANSIENT
    registry = NodeRegistry()
    registry.register_all([*BUILTIN_NODES, OutageNode])
    dispatcher = InProcessDispatcher(Orchestrator(committing_sessions, registry))
    yield dispatcher
    await dispatcher.aclose()


async def run_to_the_end(
    sessions: Sessions,
    dispatcher: InProcessDispatcher,
    workspace: Workspace,
    workflow: dict[str, Any],
) -> uuid.UUID:
    async with sessions() as session, session.begin():
        _, version = await make_workflow(session, workspace, definition=workflow)
        execution = await make_execution(session, version, workspace)
    await dispatcher.submit(execution.id)
    await dispatcher.drain()
    return execution.id


async def dead_letters(sessions: Sessions, execution_id: uuid.UUID) -> list[DeadLetter]:
    async with sessions() as session:
        statement = select(DeadLetter).where(DeadLetter.execution_id == execution_id)
        return list((await session.scalars(statement)).all())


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


async def test_a_transient_error_that_outlasts_the_retries_is_dead_lettered(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher, people_and_place: Any
) -> None:
    workspace, *_ = await people_and_place()

    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())

    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    [letter] = await dead_letters(committing_sessions, execution_id)
    assert (letter.node_id, letter.attempt) == ("call", 2)
    assert letter.workspace_id == workspace.id
    assert letter.reason is DeadLetterReason.RETRIES_EXHAUSTED
    assert letter.status is DeadLetterStatus.OPEN
    assert letter.error == {"kind": "transient", "message": "service unavailable"}
    assert letter.worker_id == "in-process"
    assert [(a["attempt"], a["status"], a["error"]["kind"]) for a in letter.attempts] == [
        (1, "failed", "transient"),
        (2, "failed", "transient"),
    ]
    assert all(a["finished_at"] is not None for a in letter.attempts)


@pytest.mark.parametrize("kind", [ErrorKind.PERMANENT, ErrorKind.USER])
async def test_an_error_that_would_repeat_is_not_dead_lettered(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    people_and_place: Any,
    kind: ErrorKind,
) -> None:
    workspace, *_ = await people_and_place()
    OutageNode.kind = kind

    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())

    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED
    assert await dead_letters(committing_sessions, execution_id) == []


async def test_an_outcome_the_engine_could_not_record_is_dead_lettered(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher, people_and_place: Any
) -> None:
    workspace, *_ = await people_and_place()
    orchestrator = dispatcher.orchestrator
    async with committing_sessions() as session, session.begin():
        _, version = await make_workflow(session, workspace, definition=definition(None))
        execution = await make_execution(session, version, workspace)
    [trigger] = await orchestrator.start(execution.id)
    assert await orchestrator.begin(trigger, worker_id="worker-a") is not None

    await orchestrator.abort(execution.id, "Could not record the outcome", task=trigger)

    [letter] = await dead_letters(committing_sessions, execution.id)
    assert (letter.node_id, letter.reason) == ("start", DeadLetterReason.ENGINE_ERROR)
    assert letter.worker_id == "worker-a"
    assert letter.error == {"kind": "permanent", "message": "Could not record the outcome"}


async def test_dead_letters_are_listed_requeued_and_closed(
    client: AsyncClient,
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    people_and_place: Any,
) -> None:
    workspace, owner, admin, editor = await people_and_place()
    first = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())
    second = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())
    base = f"/api/v1/workspaces/{workspace.id}/dlq"

    assert (await client.get(base, headers=headers_for(editor))).status_code == 403
    listed = await client.get(base, headers=headers_for(admin))
    assert listed.status_code == 200, listed.text
    entries = listed.json()["data"]
    assert [entry["execution_id"] for entry in entries] == [str(second), str(first)]
    assert entries[0]["reason"] == "retries_exhausted"
    assert len(entries[0]["attempts"]) == 2

    OutageNode.down = False  # the outage is over
    by_execution = {entry["execution_id"]: entry["id"] for entry in entries}
    requeued = await client.post(
        f"{base}/{by_execution[str(first)]}/requeue", headers=headers_for(owner)
    )
    assert requeued.status_code == 202, requeued.text
    assert requeued.json()["data"]["status"] == "requeued"
    assert requeued.json()["data"]["resolved_at"] is not None
    await dispatcher.drain()
    execution, runs = await load(committing_sessions, first)
    assert execution.status is ExecutionStatus.SUCCEEDED
    assert [(r.node_id, r.attempt, r.status) for r in runs][-1] == (
        "call",
        3,
        NodeRunStatus.SUCCEEDED,
    )

    closed = await client.delete(f"{base}/{by_execution[str(second)]}", headers=headers_for(admin))
    assert closed.status_code == 200
    assert closed.json()["data"]["status"] == "closed"
    execution, _ = await load(committing_sessions, second)
    assert execution.status is ExecutionStatus.FAILED  # closing runs nothing

    assert (await client.get(base, headers=headers_for(owner))).json()["data"] == []
    history = await client.get(f"{base}?status=requeued", headers=headers_for(owner))
    assert [entry["execution_id"] for entry in history.json()["data"]] == [str(first)]
    again = await client.post(
        f"{base}/{by_execution[str(second)]}/requeue", headers=headers_for(owner)
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "dead_letter.resolved"


async def test_retrying_the_execution_requeues_its_entries(
    committing_sessions: Sessions, dispatcher: InProcessDispatcher, people_and_place: Any
) -> None:
    workspace, *_ = await people_and_place()
    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())

    await dispatcher.retry(execution_id, [])
    await dispatcher.drain()

    letters = await dead_letters(committing_sessions, execution_id)
    # The retry failed the same way and left an entry for its own attempt.
    assert sorted((letter.attempt, letter.status) for letter in letters) == [
        (2, DeadLetterStatus.REQUEUED),
        (3, DeadLetterStatus.OPEN),
    ]
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.FAILED


async def test_entries_of_another_workspace_are_not_found(
    client: AsyncClient,
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    people_and_place: Any,
) -> None:
    workspace, *_ = await people_and_place()
    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())
    [letter] = await dead_letters(committing_sessions, execution_id)
    elsewhere, stranger, *_ = await people_and_place()
    base = f"/api/v1/workspaces/{elsewhere.id}/dlq"

    assert (await client.get(base, headers=headers_for(stranger))).json()["data"] == []
    for method, url in [("POST", f"{base}/{letter.id}/requeue"), ("DELETE", f"{base}/{letter.id}")]:
        response = await client.request(method, url, headers=headers_for(stranger))
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "dead_letter.not_found"


async def test_a_requeue_that_could_not_publish_can_be_repeated(
    client: AsyncClient,
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    people_and_place: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, owner, *_ = await people_and_place()
    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())
    [letter] = await dead_letters(committing_sessions, execution_id)
    url = f"/api/v1/workspaces/{workspace.id}/dlq/{letter.id}/requeue"
    OutageNode.down = False

    async def unreachable(tasks: Any) -> None:
        raise ConnectionError("redis is down")

    with monkeypatch.context() as patch:
        patch.setattr(dispatcher, "dispatch", unreachable)
        with pytest.raises(ConnectionError):  # a 500 outside this test client
            await client.post(url, headers=headers_for(owner))
    [letter] = await dead_letters(committing_sessions, execution_id)
    execution, _ = await load(committing_sessions, execution_id)
    assert letter.status is DeadLetterStatus.REQUEUED  # no longer listed as open...
    assert execution.status is ExecutionStatus.RUNNING  # ...while nothing runs

    again = await client.post(url, headers=headers_for(owner))
    assert again.status_code == 202, again.text
    await dispatcher.drain()
    execution, _ = await load(committing_sessions, execution_id)
    assert execution.status is ExecutionStatus.SUCCEEDED

    done = await client.post(url, headers=headers_for(owner))
    assert done.status_code == 409
    assert done.json()["error"]["code"] == "dead_letter.resolved"


async def test_closing_loses_against_a_requeue_committed_meanwhile(
    committing_sessions: Sessions,
    dispatcher: InProcessDispatcher,
    people_and_place: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, owner, *_ = await people_and_place()
    execution_id = await run_to_the_end(committing_sessions, dispatcher, workspace, definition())
    [letter] = await dead_letters(committing_sessions, execution_id)
    close = repository.close_dead_letter

    async def close_too_late(*args: Any) -> bool:
        await dispatcher.orchestrator.retry(execution_id)  # after the entry was read
        return await close(*args)

    monkeypatch.setattr(repository, "close_dead_letter", close_too_late)
    async with committing_sessions() as session:
        access = Access(workspace=workspace, role=WorkspaceRole.OWNER, user=owner)
        with pytest.raises(ConflictError, match="already requeued"):
            await service.close_dead_letter(session, access, letter.id)

    [letter] = await dead_letters(committing_sessions, execution_id)
    assert letter.status is DeadLetterStatus.REQUEUED
