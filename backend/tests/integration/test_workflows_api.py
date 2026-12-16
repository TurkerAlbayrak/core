"""Workflow endpoints: CRUD, validation, versions, roles and workspace isolation."""

from collections.abc import Callable
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User, Workspace, WorkspaceRole
from tests.factories import make_api_key, make_member, make_user, make_workspace
from tests.workflow_definitions import cyclic_definition, simple_definition

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


@pytest.fixture
def headers(owner: User, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(owner)


@pytest.fixture
def url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/workflows"


async def create(
    client: AsyncClient, url: str, headers: dict[str, str], **body: Any
) -> dict[str, Any]:
    payload = {"name": "Orders", "definition": simple_definition()} | body
    response = await client.post(url, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()["data"]
    return data


async def test_create_returns_the_workflow_with_version_one(
    api_client: AsyncClient, url: str, headers: dict[str, str], owner: User
) -> None:
    data = await create(api_client, url, headers, description="Sync orders", message="init")

    assert data["name"] == "Orders"
    assert data["description"] == "Sync orders"
    assert data["is_active"] is False
    version = data["active_version"]
    assert data["active_version_id"] == version["id"]
    assert version["number"] == 1
    assert version["message"] == "init"
    assert version["created_by"] == str(owner.id)
    assert version["definition"]["nodes"][0]["id"] == "start"


async def test_create_rejects_an_invalid_definition(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    response = await api_client.post(
        url, json={"name": "Loop", "definition": cyclic_definition()}, headers=headers
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "workflow.invalid_definition"
    assert error["details"][0]["type"] == "workflow.cycle"


@pytest.mark.parametrize(
    "body",
    [{"definition": simple_definition()}, {"name": " ", "definition": simple_definition()}],
)
async def test_create_validates_the_body(
    api_client: AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any]
) -> None:
    response = await api_client.post(url, json=body, headers=headers)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request.validation_failed"


async def test_validate_reports_issues_without_saving(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    invalid = await api_client.post(
        f"{url}/validate", json={"definition": cyclic_definition()}, headers=headers
    )
    malformed = await api_client.post(
        f"{url}/validate", json={"definition": "not an object"}, headers=headers
    )
    valid = await api_client.post(
        f"{url}/validate", json={"definition": simple_definition()}, headers=headers
    )

    assert invalid.status_code == 200
    assert invalid.json()["data"]["valid"] is False
    [issue] = invalid.json()["data"]["issues"]
    assert issue["code"] == "workflow.cycle"
    assert issue["path"] == ["edges"]
    assert malformed.json()["data"]["issues"][0]["code"] == "definition.invalid"
    assert valid.json()["data"] == {"valid": True, "issues": []}
    listed = await api_client.get(url, headers=headers)
    assert listed.json()["data"] == []


async def test_get_returns_the_active_definition(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    created = await create(api_client, url, headers)

    response = await api_client.get(f"{url}/{created['id']}", headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["active_version"] == created["active_version"]


async def test_list_filters_and_paginates(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    first = await create(api_client, url, headers, name="Invoice sync")
    await create(api_client, url, headers, name="Order 100%")
    third = await create(api_client, url, headers, name="Order export")
    await api_client.patch(f"{url}/{first['id']}", json={"is_active": True}, headers=headers)

    page = await api_client.get(f"{url}?limit=2", headers=headers)
    rest = await api_client.get(
        f"{url}?limit=2&cursor={page.json()['meta']['next_cursor']}", headers=headers
    )
    active = await api_client.get(f"{url}?is_active=true", headers=headers)
    search = await api_client.get(f"{url}?q=ORDER", headers=headers)
    wildcard = await api_client.get(f"{url}?q=%25", headers=headers)

    assert page.json()["data"][0]["id"] == third["id"]  # newest first
    assert [w["id"] for w in rest.json()["data"]] == [first["id"]]
    assert [w["name"] for w in active.json()["data"]] == ["Invoice sync"]
    assert [w["name"] for w in search.json()["data"]] == ["Order export", "Order 100%"]
    assert [w["name"] for w in wildcard.json()["data"]] == ["Order 100%"]
    assert "active_version" not in page.json()["data"][0]


async def test_update_metadata_and_definition(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    created = await create(api_client, url, headers)
    workflow_url = f"{url}/{created['id']}"

    response = await api_client.patch(
        workflow_url,
        json={
            "name": "Orders v2",
            "description": "now with x = 2",
            "definition": simple_definition(2),
            "message": "bump x",
            "base_version_id": created["active_version_id"],
        },
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["name"] == "Orders v2"
    assert data["description"] == "now with x = 2"
    assert data["active_version"]["number"] == 2
    assert data["active_version"]["parent_version_id"] == created["active_version_id"]
    assert data["updated_at"] >= created["updated_at"]


async def test_update_with_a_stale_base_version_is_409(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    created = await create(api_client, url, headers)
    workflow_url = f"{url}/{created['id']}"
    await api_client.patch(workflow_url, json={"definition": simple_definition(2)}, headers=headers)

    response = await api_client.patch(
        workflow_url,
        json={"definition": simple_definition(3), "base_version_id": created["active_version_id"]},
        headers=headers,
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workflow.version_conflict"


async def test_versions_history(api_client: AsyncClient, url: str, headers: dict[str, str]) -> None:
    created = await create(api_client, url, headers)
    workflow_url = f"{url}/{created['id']}"
    await api_client.patch(workflow_url, json={"definition": simple_definition(2)}, headers=headers)

    listed = await api_client.get(f"{workflow_url}/versions", headers=headers)
    other_branch = await api_client.get(f"{workflow_url}/versions?branch=dev", headers=headers)
    first = await api_client.get(
        f"{workflow_url}/versions/{created['active_version_id']}", headers=headers
    )

    assert [v["number"] for v in listed.json()["data"]] == [2, 1]
    assert "definition" not in listed.json()["data"][0]
    assert other_branch.json()["data"] == []
    assert first.json()["data"]["definition"] == created["active_version"]["definition"]


async def test_unknown_version_is_404(
    api_client: AsyncClient, url: str, headers: dict[str, str], workspace: Workspace
) -> None:
    created = await create(api_client, url, headers)
    other = await create(api_client, url, headers, name="Other")

    response = await api_client.get(
        f"{url}/{created['id']}/versions/{other['active_version_id']}", headers=headers
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "workflow_version.not_found"


async def test_delete_hides_the_workflow(
    api_client: AsyncClient, url: str, headers: dict[str, str]
) -> None:
    created = await create(api_client, url, headers)

    deleted = await api_client.delete(f"{url}/{created['id']}", headers=headers)
    fetched = await api_client.get(f"{url}/{created['id']}", headers=headers)
    versions = await api_client.get(f"{url}/{created['id']}/versions", headers=headers)
    listed = await api_client.get(url, headers=headers)

    assert deleted.status_code == 204
    assert fetched.status_code == 404
    assert fetched.json()["error"]["code"] == "workflow.not_found"
    assert versions.status_code == 404
    assert listed.json()["data"] == []


@pytest.mark.parametrize(
    ("role", "can_write"),
    [
        (WorkspaceRole.ADMIN, True),
        (WorkspaceRole.EDITOR, True),
        (WorkspaceRole.VIEWER, False),
        (WorkspaceRole.APPROVER, False),
    ],
)
async def test_roles(
    api_client: AsyncClient,
    session: AsyncSession,
    url: str,
    headers: dict[str, str],
    workspace: Workspace,
    auth_headers: AuthHeaders,
    role: WorkspaceRole,
    can_write: bool,
) -> None:
    created = await create(api_client, url, headers)
    member_headers = auth_headers(await make_member(session, workspace, role))

    read = await api_client.get(f"{url}/{created['id']}", headers=member_headers)
    write = await api_client.patch(
        f"{url}/{created['id']}", json={"name": "changed"}, headers=member_headers
    )
    validate = await api_client.post(
        f"{url}/validate", json={"definition": simple_definition()}, headers=member_headers
    )

    assert read.status_code == 200
    assert write.status_code == (200 if can_write else 403)
    assert validate.status_code == (200 if can_write else 403)


async def test_api_keys_act_within_their_role(
    api_client: AsyncClient, session: AsyncSession, url: str, workspace: Workspace
) -> None:
    _, editor_key = await make_api_key(session, workspace, WorkspaceRole.EDITOR)
    _, viewer_key = await make_api_key(session, workspace, WorkspaceRole.VIEWER)

    created = await create(api_client, url, {"X-API-Key": editor_key})
    read = await api_client.get(url, headers={"X-API-Key": viewer_key})
    write = await api_client.delete(f"{url}/{created['id']}", headers={"X-API-Key": viewer_key})

    assert created["active_version"]["created_by"] is None  # keys are not people
    assert len(read.json()["data"]) == 1
    assert write.status_code == 403


async def test_workflows_are_isolated_between_workspaces(
    api_client: AsyncClient,
    session: AsyncSession,
    url: str,
    headers: dict[str, str],
    auth_headers: AuthHeaders,
) -> None:
    created = await create(api_client, url, headers)
    stranger = await make_user(session)
    their_workspace = await make_workspace(session, owner=stranger)
    their_headers = auth_headers(stranger)
    their_url = f"/api/v1/workspaces/{their_workspace.id}/workflows"

    # Their own workspace does not contain it, and they are not a member of ours.
    through_theirs = await api_client.get(f"{their_url}/{created['id']}", headers=their_headers)
    through_ours = await api_client.get(f"{url}/{created['id']}", headers=their_headers)
    listed = await api_client.get(their_url, headers=their_headers)

    assert through_theirs.status_code == 404
    assert through_ours.status_code == 404
    assert through_ours.json()["error"]["code"] == "workspace.not_found"
    assert listed.json()["data"] == []
