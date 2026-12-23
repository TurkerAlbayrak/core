"""Webhooks: managing them and starting workflows with signed requests."""

import json
import time
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.security import sign
from flowcore.models import Execution, User, Workflow, Workspace, WorkspaceRole
from flowcore.modules.executions.models import TriggerType
from flowcore.modules.executions.router import get_dispatcher
from flowcore.modules.triggers import webhooks
from tests.factories import make_member, make_user, make_workflow, make_workspace
from tests.workflow_definitions import simple_definition

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


class RecordingDispatcher:
    def __init__(self) -> None:
        self.submitted: list[uuid.UUID] = []

    async def submit(self, execution_id: uuid.UUID) -> None:
        self.submitted.append(execution_id)


@pytest.fixture
def dispatcher(db_app: FastAPI) -> RecordingDispatcher:
    dispatcher = RecordingDispatcher()
    db_app.dependency_overrides[get_dispatcher] = lambda: dispatcher
    return dispatcher


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


@pytest.fixture
async def workflow(session: AsyncSession, workspace: Workspace) -> Workflow:
    workflow, _ = await make_workflow(
        session, workspace, definition=simple_definition(), is_active=True
    )
    return workflow


@pytest.fixture
def headers(owner: User, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(owner)


@pytest.fixture
def base(workspace: Workspace, workflow: Workflow) -> str:
    return f"/api/v1/workspaces/{workspace.id}/workflows/{workflow.id}/webhooks"


@pytest.fixture
async def hook(api_client: AsyncClient, headers: dict[str, str], base: str) -> dict[str, Any]:
    response = await api_client.post(base, headers=headers)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


def signed(secret: str, body: bytes, *, age: int = 0) -> dict[str, str]:
    timestamp = int(time.time()) - age
    return {
        "X-FlowCore-Timestamp": str(timestamp),
        "X-FlowCore-Signature": sign(secret, body, timestamp),
    }


async def call(
    api_client: AsyncClient,
    hook: dict[str, Any],
    payload: object,
    *,
    secret: str | None = None,
    extra: dict[str, str] | None = None,
) -> Any:
    body = json.dumps(payload).encode()
    return await api_client.post(
        hook["path"],
        content=body,
        headers={"Content-Type": "application/json"}
        | signed(secret or hook["secret"], body)
        | (extra or {}),
    )


async def test_the_secret_is_shown_only_when_created(
    api_client: AsyncClient, headers: dict[str, str], base: str, hook: dict[str, Any]
) -> None:
    assert hook["path"].startswith("/hooks/")
    assert len(hook["secret"]) >= 40

    listed = await api_client.get(base, headers=headers)

    (entry,) = listed.json()["data"]
    assert entry["id"] == hook["id"]
    assert "secret" not in entry


async def test_a_signed_request_starts_the_workflow(
    api_client: AsyncClient,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
    session: AsyncSession,
    workflow: Workflow,
) -> None:
    response = await call(api_client, hook, {"order": 42})

    assert response.status_code == 202, response.text
    execution_id = uuid.UUID(response.json()["data"]["execution_id"])
    assert dispatcher.submitted == [execution_id]
    execution = await session.get(Execution, execution_id)
    assert execution is not None
    assert execution.trigger_type is TriggerType.WEBHOOK
    assert (execution.workflow_id, execution.input) == (workflow.id, {"order": 42})


async def test_an_empty_body_is_an_empty_payload(
    api_client: AsyncClient, hook: dict[str, Any], dispatcher: RecordingDispatcher
) -> None:
    response = await api_client.post(hook["path"], headers=signed(hook["secret"], b""))

    assert response.status_code == 202


async def test_a_redelivery_with_the_same_key_returns_the_first_execution(
    api_client: AsyncClient, hook: dict[str, Any], dispatcher: RecordingDispatcher
) -> None:
    key = {"Idempotency-Key": "evt_1"}
    first = await call(api_client, hook, {"n": 1}, extra=key)
    again = await call(api_client, hook, {"n": 1}, extra=key)
    different = await call(api_client, hook, {"n": 2}, extra=key)

    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json()["data"] == first.json()["data"]
    assert different.status_code == 409


@pytest.mark.parametrize("signature", [None, "sha256=00", "garbage"])
async def test_a_missing_or_wrong_signature_is_refused(
    api_client: AsyncClient,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
    signature: str | None,
) -> None:
    headers = {"X-FlowCore-Timestamp": str(int(time.time()))}
    if signature is not None:
        headers["X-FlowCore-Signature"] = signature

    response = await api_client.post(hook["path"], content=b'{"a": 1}', headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "webhook.invalid_signature"
    assert "WWW-Authenticate" not in response.headers
    assert dispatcher.submitted == []


@pytest.mark.parametrize("age", [301, -330])
async def test_a_request_signed_too_long_ago_is_refused(
    api_client: AsyncClient, hook: dict[str, Any], dispatcher: RecordingDispatcher, age: int
) -> None:
    old = signed(hook["secret"], b"{}", age=age)

    response = await api_client.post(hook["path"], content=b"{}", headers=old)

    assert response.status_code == 401
    assert dispatcher.submitted == []


@pytest.mark.parametrize("timestamp", [None, "", "yesterday", "-1", "9" * 5000])
async def test_the_timestamp_is_part_of_the_signature(
    api_client: AsyncClient,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
    timestamp: str | None,
) -> None:
    old = signed(hook["secret"], b"{}", age=3600)
    fresh = signed(hook["secret"], b"{}")
    # A captured request with a new timestamp no longer matches its signature.
    moved = old | {"X-FlowCore-Timestamp": fresh["X-FlowCore-Timestamp"]}
    assert (await api_client.post(hook["path"], headers=moved)).status_code == 401

    headers = {k: v for k, v in fresh.items() if k != "X-FlowCore-Timestamp"}
    if timestamp is not None:
        headers["X-FlowCore-Timestamp"] = timestamp
    response = await api_client.post(hook["path"], content=b"{}", headers=headers)
    assert response.status_code == 401


async def test_a_signature_with_another_secret_is_refused(
    api_client: AsyncClient, hook: dict[str, Any], dispatcher: RecordingDispatcher
) -> None:
    response = await call(api_client, hook, {"a": 1}, secret="not-the-secret")

    assert response.status_code == 401


@pytest.mark.parametrize("body", [b"[1, 2]", b"not json", b'{"a": "\\u0000"}'])
async def test_a_body_that_is_not_a_json_object_is_refused(
    api_client: AsyncClient, hook: dict[str, Any], dispatcher: RecordingDispatcher, body: bytes
) -> None:
    response = await api_client.post(
        hook["path"], content=body, headers=signed(hook["secret"], body)
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "webhook.invalid_body"


async def test_a_body_over_the_limit_is_refused(
    api_client: AsyncClient,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(webhooks, "MAX_BODY_BYTES", 10)

    response = await call(api_client, hook, {"long": "x" * 20})

    assert response.status_code == 413


async def test_an_inactive_workflow_is_not_started(
    api_client: AsyncClient,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
    session: AsyncSession,
    workflow: Workflow,
) -> None:
    workflow.is_active = False
    await session.flush()

    response = await call(api_client, hook, {})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workflow.inactive"


async def test_unknown_and_deleted_webhooks_are_not_found(
    api_client: AsyncClient,
    headers: dict[str, str],
    base: str,
    hook: dict[str, Any],
    dispatcher: RecordingDispatcher,
) -> None:
    unknown = await api_client.post("/hooks/nope", content=b"{}")
    assert unknown.status_code == 404

    deleted = await api_client.delete(f"{base}/{hook['id']}", headers=headers)
    assert deleted.status_code == 204
    assert (await call(api_client, hook, {})).status_code == 404
    again = await api_client.delete(f"{base}/{hook['id']}", headers=headers)
    assert again.status_code == 404


async def test_viewers_cannot_create_webhooks(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    base: str,
) -> None:
    viewer = auth_headers(await make_member(session, workspace, WorkspaceRole.VIEWER))

    assert (await api_client.post(base, headers=viewer)).status_code == 403
    assert (await api_client.get(base, headers=viewer)).status_code == 200
