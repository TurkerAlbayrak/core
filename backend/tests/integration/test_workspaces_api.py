"""Workspace and membership management over HTTP."""

import uuid
from collections.abc import Callable

import pytest
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User, Workspace, WorkspaceRole
from tests.factories import make_member, make_user, make_workspace

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


# --- Workspaces ------------------------------------------------------------------------


async def test_create_workspace_makes_caller_owner(
    api_client: AsyncClient, owner: User, auth_headers: AuthHeaders
) -> None:
    response = await api_client.post(
        "/api/v1/workspaces", json={"name": "Acme Ops!"}, headers=auth_headers(owner)
    )

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["role"] == "owner"
    assert data["workspace"]["name"] == "Acme Ops!"
    assert data["workspace"]["slug"].startswith("acme-ops-")

    me = await api_client.get("/api/v1/me", headers=auth_headers(owner))
    assert [m["workspace"]["id"] for m in me.json()["data"]["memberships"]] == [
        data["workspace"]["id"]
    ]


async def test_create_workspace_with_taken_slug(
    api_client: AsyncClient, owner: User, workspace: Workspace, auth_headers: AuthHeaders
) -> None:
    response = await api_client.post(
        "/api/v1/workspaces",
        json={"name": "Copy", "slug": workspace.slug},
        headers=auth_headers(owner),
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workspace.slug_taken"


@pytest.mark.parametrize("slug", ["Upper", "-dash", "dash-", "spa ce", "x" * 51])
async def test_create_workspace_rejects_bad_slug(
    api_client: AsyncClient, owner: User, auth_headers: AuthHeaders, slug: str
) -> None:
    response = await api_client.post(
        "/api/v1/workspaces", json={"name": "X", "slug": slug}, headers=auth_headers(owner)
    )

    assert response.status_code == 422


async def test_list_workspaces_shows_only_memberships(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    viewer_of = await make_workspace(session)
    await make_member(session, viewer_of, WorkspaceRole.VIEWER, user=owner)
    await make_workspace(session)  # not a member

    response = await api_client.get(
        "/api/v1/workspaces", params={"limit": 1}, headers=auth_headers(owner)
    )
    next_page = await api_client.get(
        "/api/v1/workspaces",
        params={"limit": 1, "cursor": response.json()["meta"]["next_cursor"]},
        headers=auth_headers(owner),
    )

    assert [(m["workspace"]["id"], m["role"]) for m in response.json()["data"]] == [
        (str(viewer_of.id), "viewer")
    ]
    assert [(m["workspace"]["id"], m["role"]) for m in next_page.json()["data"]] == [
        (str(workspace.id), "owner")
    ]
    assert next_page.json()["meta"]["next_cursor"] is None


async def test_owner_updates_workspace(
    api_client: AsyncClient, owner: User, workspace: Workspace, auth_headers: AuthHeaders
) -> None:
    response = await api_client.patch(
        f"/api/v1/workspaces/{workspace.id}",
        json={"name": "Renamed", "concurrency_limit": 25},
        headers=auth_headers(owner),
    )

    assert response.status_code == 200
    assert response.json()["data"]["name"] == "Renamed"
    assert response.json()["data"]["concurrency_limit"] == 25


async def test_deleted_workspace_disappears(
    api_client: AsyncClient, owner: User, workspace: Workspace, auth_headers: AuthHeaders
) -> None:
    delete = await api_client.delete(
        f"/api/v1/workspaces/{workspace.id}", headers=auth_headers(owner)
    )
    get = await api_client.get(f"/api/v1/workspaces/{workspace.id}", headers=auth_headers(owner))
    listed = await api_client.get("/api/v1/workspaces", headers=auth_headers(owner))

    assert delete.status_code == 204
    assert get.status_code == 404
    assert listed.json()["data"] == []


# --- Members ---------------------------------------------------------------------------


async def test_admin_adds_member_by_email(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    admin = await make_member(session, workspace, WorkspaceRole.ADMIN)
    newcomer = await make_user(session, email="new@example.com")

    response = await api_client.post(
        f"/api/v1/workspaces/{workspace.id}/members",
        json={"email": "NEW@example.com", "role": "editor"},
        headers=auth_headers(admin),
    )

    assert response.status_code == 201
    assert response.json()["data"]["user_id"] == str(newcomer.id)
    assert response.json()["data"]["role"] == "editor"
    # The new member can now see the workspace.
    seen = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}", headers=auth_headers(newcomer)
    )
    assert seen.json()["data"]["role"] == "editor"


async def test_add_member_errors(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    member = await make_member(session, workspace, WorkspaceRole.VIEWER)
    url = f"/api/v1/workspaces/{workspace.id}/members"

    unknown = await api_client.post(
        url, json={"email": "nobody@example.com", "role": "viewer"}, headers=auth_headers(owner)
    )
    duplicate = await api_client.post(
        url, json={"email": member.email, "role": "viewer"}, headers=auth_headers(owner)
    )

    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "user.not_found"
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "member.exists"


async def test_list_members(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    viewer = await make_member(session, workspace, WorkspaceRole.VIEWER)

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}/members", headers=auth_headers(viewer)
    )

    assert response.status_code == 200
    assert [(m["email"], m["role"]) for m in response.json()["data"]] == [
        (viewer.email, "viewer"),
        (owner.email, "owner"),
    ]


async def test_change_member_role(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    editor = await make_member(session, workspace, WorkspaceRole.EDITOR)

    response = await api_client.patch(
        f"/api/v1/workspaces/{workspace.id}/members/{editor.id}",
        json={"role": "approver"},
        headers=auth_headers(owner),
    )

    assert response.status_code == 200
    assert response.json()["data"]["role"] == "approver"


async def test_role_change_takes_effect_immediately(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    admin = await make_member(session, workspace, WorkspaceRole.ADMIN)
    headers = auth_headers(admin)  # issued while still admin
    members_url = f"/api/v1/workspaces/{workspace.id}/members"

    await api_client.patch(
        f"{members_url}/{admin.id}", json={"role": "viewer"}, headers=auth_headers(owner)
    )
    response = await api_client.post(
        members_url, json={"email": owner.email, "role": "viewer"}, headers=headers
    )

    assert response.status_code == 403


async def test_remove_member(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    editor = await make_member(session, workspace, WorkspaceRole.EDITOR)

    response = await api_client.delete(
        f"/api/v1/workspaces/{workspace.id}/members/{editor.id}", headers=auth_headers(owner)
    )
    after = await api_client.get(f"/api/v1/workspaces/{workspace.id}", headers=auth_headers(editor))

    assert response.status_code == 204
    assert after.status_code == 404


async def test_unknown_member(
    api_client: AsyncClient, owner: User, workspace: Workspace, auth_headers: AuthHeaders
) -> None:
    response = await api_client.delete(
        f"/api/v1/workspaces/{workspace.id}/members/{uuid.uuid4()}",
        headers=auth_headers(owner),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "member.not_found"


# --- Owner rules -----------------------------------------------------------------------


@pytest.mark.parametrize("method", ["patch", "delete"])
async def test_last_owner_cannot_leave_or_be_demoted(
    api_client: AsyncClient,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    method: str,
) -> None:
    response = await api_client.request(
        method,
        f"/api/v1/workspaces/{workspace.id}/members/{owner.id}",
        json={"role": "admin"} if method == "patch" else None,
        headers=auth_headers(owner),
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "workspace.last_owner"


async def test_owner_can_step_down_when_another_owner_exists(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    auth_headers: AuthHeaders,
) -> None:
    await make_member(session, workspace, WorkspaceRole.OWNER)

    response = await api_client.patch(
        f"/api/v1/workspaces/{workspace.id}/members/{owner.id}",
        json={"role": "admin"},
        headers=auth_headers(owner),
    )

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("method", "target_role", "body"),
    [
        pytest.param("post", None, {"role": "owner"}, id="add-owner"),
        pytest.param("patch", WorkspaceRole.EDITOR, {"role": "owner"}, id="promote-to-owner"),
        pytest.param("patch", WorkspaceRole.OWNER, {"role": "viewer"}, id="demote-owner"),
        pytest.param("delete", WorkspaceRole.OWNER, None, id="remove-owner"),
    ],
)
async def test_admin_cannot_touch_ownership(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    auth_headers: AuthHeaders,
    method: str,
    target_role: WorkspaceRole | None,
    body: dict[str, str] | None,
) -> None:
    admin = await make_member(session, workspace, WorkspaceRole.ADMIN)
    url = f"/api/v1/workspaces/{workspace.id}/members"
    if target_role is None:
        outsider = await make_user(session)
        body = {"email": outsider.email, **(body or {})}
    else:
        target = await make_member(session, workspace, target_role)
        url = f"{url}/{target.id}"

    response = await api_client.request(method, url, json=body, headers=auth_headers(admin))

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "member.owner_required"
