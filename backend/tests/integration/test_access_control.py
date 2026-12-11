"""RBAC matrix and workspace isolation, checked end to end over HTTP."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User, Workspace, WorkspaceRole
from tests.factories import make_api_key, make_member, make_user, make_workspace

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]
ALL_ROLES = set(WorkspaceRole)
MANAGERS = {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}


@dataclass(frozen=True)
class Call:
    method: str
    path: str  # {ws} is replaced by the workspace id
    json: dict[str, Any] | None = None
    scoped_by_header: bool = False

    async def send(
        self, client: AsyncClient, workspace_id: uuid.UUID, headers: dict[str, str]
    ) -> Any:
        if self.scoped_by_header:
            headers = headers | {"X-Workspace-Id": str(workspace_id)}
        return await client.request(
            self.method,
            self.path.format(ws=workspace_id),
            json=self.json,
            headers=headers,
        )


# (call, roles allowed). Mirrors the role matrix in docs/architecture/06-api.md.
MATRIX = [
    (Call("GET", "/api/v1/workspaces/{ws}"), ALL_ROLES),
    (Call("GET", "/api/v1/workspaces/{ws}/members"), ALL_ROLES),
    (Call("PATCH", "/api/v1/workspaces/{ws}", {"name": "Renamed"}), {WorkspaceRole.OWNER}),
    (
        Call(
            "POST", "/api/v1/workspaces/{ws}/members", {"email": "x@example.com", "role": "viewer"}
        ),
        MANAGERS,
    ),
    (Call("GET", "/api/v1/api-keys", scoped_by_header=True), MANAGERS),
    (Call("POST", "/api/v1/api-keys", {"name": "ci"}, scoped_by_header=True), MANAGERS),
]


@pytest.mark.parametrize("role", list(WorkspaceRole))
@pytest.mark.parametrize(
    ("call", "allowed"), MATRIX, ids=[f"{c.method} {c.path}" for c, _ in MATRIX]
)
async def test_role_matrix(
    api_client: AsyncClient,
    session: AsyncSession,
    auth_headers: AuthHeaders,
    role: WorkspaceRole,
    call: Call,
    allowed: set[WorkspaceRole],
) -> None:
    workspace = await make_workspace(session, owner=await make_user(session))
    actor = await make_member(session, workspace, role)
    await make_user(session, email="x@example.com")

    response = await call.send(api_client, workspace.id, auth_headers(actor))

    if role in allowed:
        assert response.status_code in {200, 201}, response.text
    else:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "auth.forbidden"


# --- Isolation -------------------------------------------------------------------------


@dataclass
class Tenants:
    """Alice owns workspace A; Bob owns workspace B. Neither belongs to the other's."""

    alice: User
    bob: User
    a: Workspace
    b: Workspace


@pytest.fixture
async def tenants(session: AsyncSession) -> Tenants:
    alice, bob = await make_user(session), await make_user(session)
    return Tenants(
        alice=alice,
        bob=bob,
        a=await make_workspace(session, owner=alice),
        b=await make_workspace(session, owner=bob),
    )


FOREIGN_CALLS = [
    Call("GET", "/api/v1/workspaces/{ws}"),
    Call("PATCH", "/api/v1/workspaces/{ws}", {"name": "pwned"}),
    Call("DELETE", "/api/v1/workspaces/{ws}"),
    Call("GET", "/api/v1/workspaces/{ws}/members"),
    Call("POST", "/api/v1/workspaces/{ws}/members", {"email": "x@example.com", "role": "owner"}),
    Call("GET", "/api/v1/api-keys", scoped_by_header=True),
    Call("POST", "/api/v1/api-keys", {"name": "x"}, scoped_by_header=True),
]


@pytest.mark.parametrize("call", FOREIGN_CALLS, ids=[f"{c.method} {c.path}" for c in FOREIGN_CALLS])
async def test_other_tenants_workspace_looks_nonexistent(
    api_client: AsyncClient, tenants: Tenants, auth_headers: AuthHeaders, call: Call
) -> None:
    response = await call.send(api_client, tenants.b.id, auth_headers(tenants.alice))

    # 404, not 403: an outsider cannot even tell that the workspace exists.
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "workspace.not_found"


async def test_foreign_and_missing_workspaces_answer_the_same(
    api_client: AsyncClient, tenants: Tenants, auth_headers: AuthHeaders
) -> None:
    foreign = await api_client.get(
        f"/api/v1/workspaces/{tenants.b.id}", headers=auth_headers(tenants.alice)
    )
    missing = await api_client.get(
        f"/api/v1/workspaces/{uuid.uuid4()}", headers=auth_headers(tenants.alice)
    )

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json()["error"]["code"] == missing.json()["error"]["code"]


async def test_member_routes_cannot_reach_across_workspaces(
    api_client: AsyncClient, tenants: Tenants, auth_headers: AuthHeaders
) -> None:
    # Alice manages A, and names Bob (a member of B only) through A's URL.
    url = f"/api/v1/workspaces/{tenants.a.id}/members/{tenants.bob.id}"

    patch = await api_client.patch(
        url, json={"role": "viewer"}, headers=auth_headers(tenants.alice)
    )
    delete = await api_client.delete(url, headers=auth_headers(tenants.alice))

    assert patch.status_code == delete.status_code == 404
    assert patch.json()["error"]["code"] == "member.not_found"


async def test_api_key_cannot_be_revoked_from_another_workspace(
    api_client: AsyncClient, session: AsyncSession, tenants: Tenants, auth_headers: AuthHeaders
) -> None:
    key_of_b, raw_key = await make_api_key(session, tenants.b)

    response = await api_client.delete(
        f"/api/v1/api-keys/{key_of_b.id}",
        headers=auth_headers(tenants.alice) | {"X-Workspace-Id": str(tenants.a.id)},
    )
    still_works = await api_client.get(
        f"/api/v1/workspaces/{tenants.b.id}/members", headers={"X-API-Key": raw_key}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "api_key.not_found"
    assert still_works.status_code == 200


async def test_api_key_is_bound_to_its_workspace(
    api_client: AsyncClient, session: AsyncSession, tenants: Tenants
) -> None:
    _, raw_key = await make_api_key(session, tenants.a)

    own = await api_client.get(f"/api/v1/workspaces/{tenants.a.id}", headers={"X-API-Key": raw_key})
    other = await api_client.get(
        f"/api/v1/workspaces/{tenants.b.id}", headers={"X-API-Key": raw_key}
    )

    assert own.status_code == 200
    assert other.status_code == 404


async def test_api_key_listing_is_scoped(
    api_client: AsyncClient, session: AsyncSession, tenants: Tenants, auth_headers: AuthHeaders
) -> None:
    own_key, _ = await make_api_key(session, tenants.a)
    await make_api_key(session, tenants.b)

    response = await api_client.get(
        "/api/v1/api-keys",
        headers=auth_headers(tenants.alice) | {"X-Workspace-Id": str(tenants.a.id)},
    )

    assert [key["id"] for key in response.json()["data"]] == [str(own_key.id)]


async def test_scoped_route_requires_workspace_header(
    api_client: AsyncClient, tenants: Tenants, auth_headers: AuthHeaders
) -> None:
    response = await api_client.get("/api/v1/api-keys", headers=auth_headers(tenants.alice))

    assert response.status_code == 422


async def test_scoped_route_requires_authentication(
    api_client: AsyncClient, tenants: Tenants
) -> None:
    response = await api_client.get(f"/api/v1/workspaces/{tenants.a.id}")

    assert response.status_code == 401
