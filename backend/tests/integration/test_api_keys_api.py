"""API key lifecycle and authentication with X-API-Key."""

import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from httpx2 import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from flowcore.core.security import hash_secret
from flowcore.models import ApiKey, User, Workspace, WorkspaceRole
from flowcore.modules.workspaces import service
from tests.factories import make_api_key, make_user, make_workspace

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def owner(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def workspace(session: AsyncSession, owner: User) -> Workspace:
    return await make_workspace(session, owner=owner)


@pytest.fixture
def owner_headers(owner: User, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(owner)


@pytest.fixture
def keys_url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/api-keys"


async def test_create_returns_the_key_once_and_stores_only_its_hash(
    api_client: AsyncClient,
    session: AsyncSession,
    owner: User,
    owner_headers: dict[str, str],
    keys_url: str,
) -> None:
    response = await api_client.post(
        keys_url, json={"name": "CI", "role": "viewer"}, headers=owner_headers
    )

    assert response.status_code == 201
    data = response.json()["data"]
    raw_key = data["key"]
    assert raw_key.startswith(f"fc_{data['prefix']}_")
    assert data["role"] == "viewer"
    assert data["created_by"] == str(owner.id)

    stored = await session.scalar(select(ApiKey).where(ApiKey.prefix == data["prefix"]))
    assert stored is not None
    assert stored.key_hash == hash_secret(raw_key)
    assert raw_key not in stored.key_hash
    assert len(data["prefix"]) == 16  # 64 random bits

    listed = await api_client.get(keys_url, headers=owner_headers)
    assert "key" not in listed.json()["data"][0]


@pytest.fixture
async def taken_prefix(session: AsyncSession, workspace: Workspace) -> str:
    taken = "a" * 16
    await make_api_key(session, workspace, prefix=taken)
    return taken


def draw_prefixes(monkeypatch: pytest.MonkeyPatch, *prefixes: str) -> None:
    drawn = iter(prefixes)
    monkeypatch.setattr(secrets, "token_hex", lambda _: next(drawn))


async def test_create_retries_a_prefix_that_is_already_taken(
    api_client: AsyncClient,
    owner_headers: dict[str, str],
    keys_url: str,
    taken_prefix: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    draw_prefixes(monkeypatch, taken_prefix, "b" * 16)

    response = await api_client.post(keys_url, json={"name": "CI"}, headers=owner_headers)

    assert response.status_code == 201
    assert response.json()["data"]["prefix"] == "b" * 16


async def test_create_gives_up_after_three_taken_prefixes(
    session: AsyncSession,
    owner: User,
    workspace: Workspace,
    taken_prefix: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Three collisions in a row cannot happen by chance with 64-bit prefixes.
    draw_prefixes(monkeypatch, taken_prefix, taken_prefix, taken_prefix, "b" * 16)
    access = service.Access(workspace=workspace, role=WorkspaceRole.OWNER, user=owner)

    with pytest.raises(IntegrityError):
        await service.create_api_key(
            session, access, name="CI", role=WorkspaceRole.EDITOR, expires_at=None
        )


async def test_created_key_authenticates(
    api_client: AsyncClient, workspace: Workspace, owner_headers: dict[str, str], keys_url: str
) -> None:
    created = await api_client.post(keys_url, json={"name": "CI"}, headers=owner_headers)
    raw_key = created.json()["data"]["key"]

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}", headers={"X-API-Key": raw_key}
    )

    assert response.status_code == 200
    assert response.json()["data"]["role"] == "editor"  # the default key role


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"name": "x", "role": "owner"}, id="owner-role"),
        pytest.param({"name": ""}, id="empty-name"),
        pytest.param({"name": "x", "expires_at": "2020-01-01T00:00:00Z"}, id="past-expiry"),
        pytest.param({"name": "x", "expires_at": "2099-01-01T00:00:00"}, id="naive-expiry"),
    ],
)
async def test_create_validates_input(
    api_client: AsyncClient, owner_headers: dict[str, str], keys_url: str, body: dict[str, str]
) -> None:
    response = await api_client.post(keys_url, json=body, headers=owner_headers)

    assert response.status_code == 422


async def test_revoked_key_stops_working(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    owner_headers: dict[str, str],
    keys_url: str,
) -> None:
    key, raw_key = await make_api_key(session, workspace)

    revoke = await api_client.delete(f"{keys_url}/{key.id}", headers=owner_headers)
    again = await api_client.delete(f"{keys_url}/{key.id}", headers=owner_headers)
    use = await api_client.get(f"/api/v1/workspaces/{workspace.id}", headers={"X-API-Key": raw_key})

    assert revoke.status_code == again.status_code == 204
    assert use.status_code == 401
    assert use.json()["error"]["code"] == "auth.invalid_api_key"


@pytest.mark.parametrize(
    "make_bad_key",
    [
        pytest.param(lambda raw: raw[:-1] + ("A" if raw[-1] != "A" else "B"), id="wrong-secret"),
        pytest.param(lambda raw: "fc_00000000_" + raw.split("_", 2)[2], id="unknown-prefix"),
        pytest.param(lambda raw: "garbage", id="malformed"),
        pytest.param(lambda raw: "xx" + raw[2:], id="wrong-scheme"),
    ],
)
async def test_invalid_keys(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    make_bad_key: Callable[[str], str],
) -> None:
    _, raw_key = await make_api_key(session, workspace)

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}", headers={"X-API-Key": make_bad_key(raw_key)}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_api_key"


async def test_expired_key(
    api_client: AsyncClient, session: AsyncSession, workspace: Workspace
) -> None:
    _, raw_key = await make_api_key(
        session, workspace, expires_at=datetime.now(UTC) - timedelta(seconds=1)
    )

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}", headers={"X-API-Key": raw_key}
    )

    assert response.status_code == 401


async def test_use_records_last_used_at(
    api_client: AsyncClient, session: AsyncSession, workspace: Workspace
) -> None:
    key, raw_key = await make_api_key(session, workspace)

    await api_client.get(f"/api/v1/workspaces/{workspace.id}", headers={"X-API-Key": raw_key})

    await session.refresh(key)
    assert key.last_used_at is not None


async def test_recording_use_does_not_commit_the_request_session(
    committing_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with committing_sessions() as setup, setup.begin():
        workspace = await make_workspace(setup)
        key, raw_key = await make_api_key(setup, workspace)

    async with committing_sessions() as session:
        pending = await session.get_one(Workspace, workspace.id)
        pending.name = "Not committed"
        await service.authenticate_api_key(session, raw_key)
        await session.rollback()

    async with committing_sessions() as check:
        assert (await check.get_one(Workspace, workspace.id)).name == workspace.name
        assert (await check.get_one(ApiKey, key.id)).last_used_at is not None


async def test_key_role_is_enforced(
    api_client: AsyncClient, session: AsyncSession, workspace: Workspace
) -> None:
    _, raw_key = await make_api_key(session, workspace, role=WorkspaceRole.VIEWER)

    response = await api_client.patch(
        f"/api/v1/workspaces/{workspace.id}", json={"name": "x"}, headers={"X-API-Key": raw_key}
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        pytest.param("POST", "/api/v1/workspaces/{ws}/api-keys", {"name": "child"}, id="mint-keys"),
        pytest.param("GET", "/api/v1/workspaces/{ws}/api-keys", None, id="list-keys"),
        pytest.param(
            "POST",
            "/api/v1/workspaces/{ws}/members",
            {"email": "x@example.com", "role": "viewer"},
            id="add-member",
        ),
    ],
)
async def test_admin_key_cannot_manage_people_or_keys(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    _, raw_key = await make_api_key(session, workspace, role=WorkspaceRole.ADMIN)

    response = await api_client.request(
        method,
        path.format(ws=workspace.id),
        json=body,
        headers={"X-API-Key": raw_key},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "auth.user_required"


async def test_key_does_not_work_on_user_routes(
    api_client: AsyncClient, session: AsyncSession, workspace: Workspace
) -> None:
    _, raw_key = await make_api_key(session, workspace)

    response = await api_client.get("/api/v1/me", headers={"X-API-Key": raw_key})

    assert response.status_code == 401


async def test_bearer_token_and_api_key_together_are_refused(
    api_client: AsyncClient,
    session: AsyncSession,
    workspace: Workspace,
    owner_headers: dict[str, str],
) -> None:
    _, raw_key = await make_api_key(session, workspace)

    response = await api_client.get(
        f"/api/v1/workspaces/{workspace.id}", headers=owner_headers | {"X-API-Key": raw_key}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "auth.ambiguous_credentials"
