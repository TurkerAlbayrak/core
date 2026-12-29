"""Execution endpoints, end to end: requests commit and the engine runs in the test loop."""

import contextlib
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient

from flowcore.config import Environment, Settings
from flowcore.core.deps import get_session
from flowcore.core.security import create_access_token
from flowcore.main import create_app
from flowcore.models import User, Workspace, WorkspaceRole
from flowcore.modules.executions.dispatcher import InProcessDispatcher
from flowcore.modules.executions.orchestrator import Orchestrator
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.nodes.registry import get_registry
from tests.engine import Sessions
from tests.factories import make_member, make_user, make_workspace
from tests.workflow_definitions import simple_definition

pytestmark = pytest.mark.integration

SETTINGS = Settings(_env_file=None, environment=Environment.TEST)


def headers_for(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user.id,
        secret=SETTINGS.jwt_secret.get_secret_value(),
        ttl_seconds=SETTINGS.access_token_ttl_seconds,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def dispatcher(committing_sessions: Sessions) -> AsyncIterator[InProcessDispatcher]:
    dispatcher = InProcessDispatcher(Orchestrator(committing_sessions, get_registry()))
    yield dispatcher
    await dispatcher.aclose()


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
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest.fixture
async def people(committing_sessions: Sessions) -> tuple[Workspace, User, User]:
    """A workspace with an owner and a viewer."""
    async with committing_sessions() as session, session.begin():
        owner = await make_user(session)
        workspace = await make_workspace(session, owner=owner)
        viewer = await make_member(session, workspace, WorkspaceRole.VIEWER)
    return workspace, owner, viewer


@pytest.fixture
def base(people: tuple[Workspace, User, User]) -> str:
    return f"/api/v1/workspaces/{people[0].id}"


@pytest.fixture
def owner(people: tuple[Workspace, User, User]) -> dict[str, str]:
    return headers_for(people[1])


@pytest.fixture
def viewer(people: tuple[Workspace, User, User]) -> dict[str, str]:
    return headers_for(people[2])


@pytest.fixture
async def workflow_id(client: AsyncClient, base: str, owner: dict[str, str]) -> str:
    response = await client.post(
        f"{base}/workflows",
        json={"name": "Orders", "definition": simple_definition(7)},
        headers=owner,
    )
    assert response.status_code == 201, response.text
    workflow_id: str = response.json()["data"]["id"]
    return workflow_id


async def execute(
    client: AsyncClient, base: str, workflow_id: str, headers: dict[str, str], **kwargs: Any
) -> Any:
    return await client.post(f"{base}/workflows/{workflow_id}/execute", headers=headers, **kwargs)


async def test_execute_runs_the_workflow_in_the_background(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
    people: tuple[Workspace, User, User],
) -> None:
    response = await execute(client, base, workflow_id, owner, json={"input": {"order": 1}})
    assert response.status_code == 202, response.text
    started = response.json()["data"]
    assert started["status"] == "pending"
    assert started["trigger_type"] == "manual"
    assert started["created_by"] == str(people[1].id)

    await dispatcher.drain()
    execution = (await client.get(f"{base}/executions/{started['id']}", headers=owner)).json()
    assert execution["data"]["status"] == "succeeded"
    assert execution["data"]["finished_at"] is not None

    nodes = (await client.get(f"{base}/executions/{started['id']}/nodes", headers=owner)).json()
    assert [(n["node_id"], n["status"]) for n in nodes["data"]] == [
        ("start", "succeeded"),
        ("shape", "succeeded"),
    ]
    assert "output" not in nodes["data"][0]

    shape = await client.get(f"{base}/executions/{started['id']}/nodes/shape", headers=owner)
    (attempt,) = shape.json()["data"]
    assert attempt["input"]["items"] == [{"order": 1}]
    assert attempt["output"]["ports"]["main"] == [{"order": 1, "x": 7}]


async def test_execute_without_a_body_uses_an_empty_payload(
    client: AsyncClient, base: str, owner: dict[str, str], workflow_id: str
) -> None:
    response = await execute(client, base, workflow_id, owner)
    assert response.status_code == 202
    assert response.json()["data"]["input"] == {}


async def test_input_with_a_nul_character_is_a_validation_error(
    client: AsyncClient, base: str, owner: dict[str, str], workflow_id: str
) -> None:
    response = await execute(client, base, workflow_id, owner, json={"input": {"a": "x\u0000"}})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "request.validation_failed"
    assert error["details"][0]["loc"] == ["body", "input"]
    assert "NUL" in error["details"][0]["message"]


async def test_nul_in_any_stored_text_is_a_client_error(
    client: AsyncClient, base: str, owner: dict[str, str]
) -> None:
    # Not every field has its own check: the database refuses the value, and the API
    # turns that into a 422 rather than a 500.
    response = await client.post(
        f"{base}/workflows",
        json={"name": "Orders\u0000", "definition": simple_definition(7)},
        headers=owner,
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request.nul_character"


async def test_idempotency_key_returns_the_same_execution(
    client: AsyncClient, base: str, owner: dict[str, str], workflow_id: str
) -> None:
    keyed = owner | {"Idempotency-Key": "order-1042"}
    first = await execute(client, base, workflow_id, keyed, json={"input": {"id": 1}})
    again = await execute(client, base, workflow_id, keyed, json={"input": {"id": 1}})
    other = await execute(client, base, workflow_id, keyed, json={"input": {"id": 2}})

    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["data"]["id"] == first.json()["data"]["id"]
    assert other.status_code == 409
    assert other.json()["error"]["code"] == "conflict.idempotency"
    listed = (await client.get(f"{base}/executions", headers=owner)).json()["data"]
    assert len(listed) == 1


async def test_retry_submits_an_execution_left_pending_by_a_failed_submit(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_submit = dispatcher.submit
    submitted: list[uuid.UUID] = []

    async def submit_after_an_outage(execution_id: uuid.UUID) -> None:
        submitted.append(execution_id)
        if len(submitted) == 1:
            raise ConnectionError("queue unreachable")
        await real_submit(execution_id)

    monkeypatch.setattr(dispatcher, "submit", submit_after_an_outage)
    keyed = owner | {"Idempotency-Key": "order-7"}

    with contextlib.suppress(ConnectionError):  # the API answers 500
        await execute(client, base, workflow_id, keyed)
    [pending] = (await client.get(f"{base}/executions", headers=owner)).json()["data"]
    assert pending["status"] == "pending"

    retried = await execute(client, base, workflow_id, keyed)
    await dispatcher.drain()
    assert retried.status_code == 200
    assert retried.json()["data"]["id"] == pending["id"]
    url = f"{base}/executions/{pending['id']}"
    assert (await client.get(url, headers=owner)).json()["data"]["status"] == "succeeded"

    await execute(client, base, workflow_id, keyed)
    assert len(submitted) == 2  # a started execution is not submitted again


async def test_list_filters_by_workflow_and_status(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
) -> None:
    first = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    second = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    await dispatcher.drain()

    url = f"{base}/executions"
    newest_first = (await client.get(url, headers=owner)).json()["data"]
    assert [e["id"] for e in newest_first] == [second, first]
    page = (await client.get(url, params={"limit": 1}, headers=owner)).json()
    assert page["meta"]["next_cursor"] is not None
    by_workflow = await client.get(url, params={"workflow_id": workflow_id}, headers=owner)
    assert len(by_workflow.json()["data"]) == 2
    failed = await client.get(url, params={"status": "failed"}, headers=owner)
    assert failed.json()["data"] == []


async def test_viewer_can_read_but_not_run_or_cancel(
    client: AsyncClient,
    base: str,
    owner: dict[str, str],
    viewer: dict[str, str],
    workflow_id: str,
) -> None:
    execution_id = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]

    assert (await execute(client, base, workflow_id, viewer)).status_code == 403
    cancel = await client.post(f"{base}/executions/{execution_id}/cancel", headers=viewer)
    assert cancel.status_code == 403
    read = await client.get(f"{base}/executions/{execution_id}", headers=viewer)
    assert read.status_code == 200


async def test_cancel_a_pending_execution_then_a_finished_one(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def hold_pending(execution_id: uuid.UUID) -> None:
        pass

    monkeypatch.setattr(dispatcher, "submit", hold_pending)
    execution_id = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]

    url = f"{base}/executions/{execution_id}/cancel"
    cancelled = await client.post(url, headers=owner)
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "cancelled"
    again = await client.post(url, headers=owner)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "execution.finished"


async def test_retry_runs_a_failed_execution_again(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    viewer: dict[str, str],
    workflow_id: str,
) -> None:
    definition = {
        "nodes": [
            {"id": "start", "type": "trigger.manual"},
            {"id": "parse", "type": "data.json_parse", "config": {"field": "raw"}},
        ],
        "edges": [{"from": "start", "to": "parse"}],
    }
    created = await client.post(
        f"{base}/workflows", json={"name": "Parse", "definition": definition}, headers=owner
    )
    parse_workflow = created.json()["data"]["id"]
    payload = {"input": {"raw": "{bad"}}
    execution_id = (await execute(client, base, parse_workflow, owner, json=payload)).json()[
        "data"
    ]["id"]
    await dispatcher.drain()
    url = f"{base}/executions/{execution_id}/retry"

    assert (await client.post(url, headers=viewer)).status_code == 403
    unknown = await client.post(url, json={"nodes": ["ghost"]}, headers=owner)
    assert unknown.status_code == 422
    assert unknown.json()["error"]["code"] == "execution.unknown_nodes"

    retried = await client.post(url, headers=owner)
    assert retried.status_code == 202, retried.text
    await dispatcher.drain()

    nodes = (await client.get(f"{base}/executions/{execution_id}/nodes", headers=owner)).json()
    assert [(n["node_id"], n["attempt"], n["status"]) for n in nodes["data"]] == [
        ("start", 1, "succeeded"),
        ("parse", 1, "failed"),
        ("parse", 2, "failed"),  # the same input fails the same way
    ]

    succeeded = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    await dispatcher.drain()
    conflict = await client.post(f"{base}/executions/{succeeded}/retry", headers=owner)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "execution.not_retryable"


async def test_executions_of_another_workspace_are_not_found(
    client: AsyncClient,
    committing_sessions: Sessions,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
) -> None:
    execution_id = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    async with committing_sessions() as session, session.begin():
        stranger = await make_user(session)
        elsewhere = await make_workspace(session, owner=stranger)
    other = f"/api/v1/workspaces/{elsewhere.id}/executions/{execution_id}"

    response = await client.get(other, headers=headers_for(stranger))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "execution.not_found"
    nodes = await client.get(f"{other}/nodes", headers=headers_for(stranger))
    assert nodes.status_code == 404


async def test_unknown_node_is_not_found(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
) -> None:
    execution_id = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    await dispatcher.drain()

    response = await client.get(f"{base}/executions/{execution_id}/nodes/nope", headers=owner)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_run.not_found"


# start ─┬─ first ── second
#        └─ parse (fails unless "raw" is JSON)
BRANCHES = {
    "nodes": [
        {"id": "start", "type": "trigger.manual"},
        {"id": "first", "type": "data.transform", "config": {"set": {"a": 1}}},
        {
            "id": "second",
            "type": "data.transform",
            "config": {"set": {"run": "{{ $execution.id }}", "a": "{{ $node.first.output.a }}"}},
        },
        {"id": "parse", "type": "data.json_parse", "config": {"field": "raw"}},
    ],
    "edges": [
        {"from": "start", "to": "first"},
        {"from": "first", "to": "second"},
        {"from": "start", "to": "parse"},
    ],
}


async def finished_run(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    raw: str = "{}",
) -> str:
    created = await client.post(
        f"{base}/workflows", json={"name": "Branches", "definition": BRANCHES}, headers=owner
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["data"]["id"]
    started = await execute(client, base, workflow_id, owner, json={"input": {"raw": raw}})
    await dispatcher.drain()
    execution_id: str = started.json()["data"]["id"]
    return execution_id


async def test_replay_runs_a_node_and_what_follows_with_the_earlier_results(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    viewer: dict[str, str],
) -> None:
    source = await finished_run(client, dispatcher, base, owner)
    url = f"{base}/executions/{source}"
    before = (await client.get(f"{url}/nodes", headers=owner)).json()
    assert (
        await client.post(f"{url}/replay", json={"node_id": "second"}, headers=viewer)
    ).status_code == 403

    response = await client.post(f"{url}/replay", json={"node_id": "second"}, headers=owner)
    assert response.status_code == 202, response.text
    replay = response.json()["data"]
    assert replay["trigger_type"] == "replay"
    assert (replay["parent_execution_id"], replay["replay_from_node"]) == (source, "second")
    await dispatcher.drain()

    replayed = f"{base}/executions/{replay['id']}"
    assert (await client.get(replayed, headers=owner)).json()["data"]["status"] == "succeeded"
    nodes = (await client.get(f"{replayed}/nodes", headers=owner)).json()["data"]
    assert {n["node_id"]: n["reused"] for n in nodes} == {
        "start": True,
        "first": True,
        "parse": True,
        "second": False,
    }
    [second] = (await client.get(f"{replayed}/nodes/second", headers=owner)).json()["data"]
    assert second["output"]["ports"]["main"] == [{"raw": "{}", "a": 1, "run": replay["id"]}]
    # The execution replayed stays as it was.
    assert (await client.get(f"{url}/nodes", headers=owner)).json() == before

    diff = await client.get(f"{url}/diff/{replay['id']}", headers=viewer)
    assert diff.status_code == 200, diff.text
    changed = {n["node_id"]: n["changed"] for n in diff.json()["data"]["nodes"]}
    # The resolved config holds the execution id, so the input differs as well.
    assert changed == {"start": [], "first": [], "parse": [], "second": ["input", "output"]}
    side = diff.json()["data"]["nodes"][0]["right"]
    assert side["reused"] is True
    assert side["duration_seconds"] >= 0


async def test_replaying_the_trigger_runs_everything_again(
    client: AsyncClient, dispatcher: InProcessDispatcher, base: str, owner: dict[str, str]
) -> None:
    source = await finished_run(client, dispatcher, base, owner)

    response = await client.post(
        f"{base}/executions/{source}/replay", json={"node_id": "start"}, headers=owner
    )
    await dispatcher.drain()

    url = f"{base}/executions/{response.json()['data']['id']}/nodes"
    nodes = (await client.get(url, headers=owner)).json()["data"]
    assert [(n["status"], n["reused"]) for n in nodes] == [("succeeded", False)] * 4


async def test_nodes_that_failed_elsewhere_run_again_in_a_replay(
    client: AsyncClient, dispatcher: InProcessDispatcher, base: str, owner: dict[str, str]
) -> None:
    source = await finished_run(client, dispatcher, base, owner, raw="{bad")

    response = await client.post(
        f"{base}/executions/{source}/replay", json={"node_id": "first"}, headers=owner
    )
    assert response.status_code == 202, response.text
    await dispatcher.drain()

    replayed = f"{base}/executions/{response.json()['data']['id']}"
    assert (await client.get(replayed, headers=owner)).json()["data"]["status"] == "failed"
    [parse] = (await client.get(f"{replayed}/nodes/parse", headers=owner)).json()["data"]
    assert (parse["status"], parse["reused"]) == ("failed", False)


async def test_replay_needs_a_finished_execution_and_a_node_that_ran(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    definition = {
        "nodes": [
            {"id": "start", "type": "trigger.manual"},
            {"id": "parse", "type": "data.json_parse", "config": {"field": "raw"}},
            {"id": "after", "type": "data.transform", "config": {"set": {"a": 1}}},
        ],
        "edges": [{"from": "start", "to": "parse"}, {"from": "parse", "to": "after"}],
    }
    created = await client.post(
        f"{base}/workflows", json={"name": "Chain", "definition": definition}, headers=owner
    )
    workflow_id = created.json()["data"]["id"]
    payload = {"input": {"raw": "{bad"}}
    failed = (await execute(client, base, workflow_id, owner, json=payload)).json()["data"]["id"]
    await dispatcher.drain()

    async def replay(execution_id: str, node_id: str) -> tuple[int, str]:
        response = await client.post(
            f"{base}/executions/{execution_id}/replay", json={"node_id": node_id}, headers=owner
        )
        return response.status_code, response.json()["error"]["code"]

    assert await replay(failed, "after") == (409, "execution.node_not_reached")
    assert await replay(failed, "ghost") == (422, "execution.unknown_nodes")
    assert await replay(str(uuid.uuid4()), "start") == (404, "execution.not_found")

    async def hold_pending(execution_id: uuid.UUID) -> None:
        pass

    monkeypatch.setattr(dispatcher, "submit", hold_pending)
    pending = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    assert await replay(pending, "start") == (409, "execution.not_finished")


async def test_executions_are_listed_with_their_workflow_and_compared_within_it(
    client: AsyncClient,
    dispatcher: InProcessDispatcher,
    base: str,
    owner: dict[str, str],
    workflow_id: str,
) -> None:
    left = await finished_run(client, dispatcher, base, owner)
    right = (await execute(client, base, workflow_id, owner)).json()["data"]["id"]
    await dispatcher.drain()

    listed = (await client.get(f"{base}/executions", headers=owner)).json()["data"]
    assert [e["workflow_name"] for e in listed] == ["Orders", "Branches"]

    response = await client.get(f"{base}/executions/{left}/diff/{right}", headers=owner)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "execution.different_workflows"
