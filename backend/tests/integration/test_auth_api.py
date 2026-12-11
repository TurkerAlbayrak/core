"""Registration, login, token refresh with rotation and logout over HTTP."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.config import Settings
from flowcore.core.security import create_access_token, hash_password
from flowcore.models import RefreshToken, User, WorkspaceRole
from tests.factories import make_user, make_workspace

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"
REFRESH_COOKIE = "flowcore_refresh"


async def _user_with_password(session: AsyncSession, **overrides: object) -> User:
    return await make_user(session, password_hash=hash_password(PASSWORD), **overrides)


async def _login(
    client: AsyncClient, email: str, password: str = PASSWORD
) -> tuple[dict[str, str], str]:
    """Log in; returns the response data and the refresh token from the cookie."""
    response = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    data: dict[str, str] = response.json()["data"]
    return data, response.cookies[REFRESH_COOKIE]


async def _post_with_cookie(client: AsyncClient, path: str, refresh_token: str | None) -> Response:
    """POST to an auth endpoint as a browser holding exactly this refresh cookie."""
    client.cookies.clear()
    if refresh_token is not None:
        client.cookies.set(REFRESH_COOKIE, refresh_token)
    return await client.post(path)


async def _refresh(client: AsyncClient, refresh_token: str | None) -> Response:
    return await _post_with_cookie(client, "/api/v1/auth/refresh", refresh_token)


async def _logout(client: AsyncClient, refresh_token: str | None) -> Response:
    return await _post_with_cookie(client, "/api/v1/auth/logout", refresh_token)


# --- Register --------------------------------------------------------------------------


async def test_register_creates_user_with_hashed_password(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    response = await api_client.post(
        "/api/v1/auth/register",
        json={"email": "Ada@Example.com", "password": PASSWORD, "display_name": " Ada "},
    )

    assert response.status_code == 201
    data = response.json()["data"]
    assert data["email"] == "Ada@example.com"  # domain part normalized
    assert data["display_name"] == "Ada"
    assert "password" not in str(data)

    user = await session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")


async def test_register_rejects_taken_email_case_insensitively(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    await make_user(session, email="taken@example.com")

    response = await api_client.post(
        "/api/v1/auth/register",
        json={"email": "TAKEN@example.com", "password": PASSWORD, "display_name": "X"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "user.email_taken"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            {"email": "not-an-email", "password": PASSWORD, "display_name": "X"}, id="email"
        ),
        pytest.param({"email": "a@example.com", "password": "short", "display_name": "X"}, id="pw"),
        pytest.param(
            {"email": "a@example.com", "password": PASSWORD, "display_name": " "}, id="name"
        ),
    ],
)
async def test_register_validates_input(api_client: AsyncClient, body: dict[str, str]) -> None:
    response = await api_client.post("/api/v1/auth/register", json=body)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request.validation_failed"


# --- Login -----------------------------------------------------------------------------


async def test_login_returns_tokens_and_sets_refresh_cookie(
    api_client: AsyncClient, session: AsyncSession, db_app: FastAPI
) -> None:
    user = await _user_with_password(session)
    settings: Settings = db_app.state.settings

    response = await api_client.post(
        "/api/v1/auth/login", json={"email": user.email.upper(), "password": PASSWORD}
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["token_type"] == "bearer"
    assert 0 < data["expires_in"] <= settings.access_token_ttl_seconds
    # The refresh token never appears in the body, only in the httpOnly cookie (ADR-0009).
    assert "refresh_token" not in data
    assert 0 < data["refresh_expires_in"] <= settings.refresh_token_ttl_seconds
    cookie = response.headers["set-cookie"]
    assert "flowcore_refresh=" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/api/v1/auth" in cookie


@pytest.mark.parametrize(
    ("email", "password"),
    [
        pytest.param("known@example.com", "wrong password", id="wrong-password"),
        pytest.param("unknown@example.com", PASSWORD, id="unknown-email"),
    ],
)
async def test_login_failures_look_identical(
    api_client: AsyncClient, session: AsyncSession, email: str, password: str
) -> None:
    await _user_with_password(session, email="known@example.com")

    response = await api_client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_credentials"
    assert response.json()["error"]["message"] == "Invalid email or password"


async def test_inactive_user_cannot_log_in(api_client: AsyncClient, session: AsyncSession) -> None:
    user = await _user_with_password(session, is_active=False)

    response = await api_client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": PASSWORD}
    )

    assert response.status_code == 401


# --- Access tokens and /me -------------------------------------------------------------


async def test_me_returns_user_and_memberships(
    api_client: AsyncClient,
    session: AsyncSession,
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    user = await make_user(session)
    workspace = await make_workspace(session, owner=user)
    await make_workspace(session)  # someone else's

    response = await api_client.get("/api/v1/me", headers=auth_headers(user))

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["id"] == str(user.id)
    assert [(m["workspace"]["id"], m["role"]) for m in data["memberships"]] == [
        (str(workspace.id), WorkspaceRole.OWNER.value)
    ]


async def test_login_token_works_on_me(api_client: AsyncClient, session: AsyncSession) -> None:
    user = await _user_with_password(session)
    tokens, _ = await _login(api_client, user.email)

    response = await api_client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"}
    )

    assert response.status_code == 200


async def test_me_requires_a_token(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/me")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "auth.invalid_credentials"


async def test_expired_access_token(
    api_client: AsyncClient, session: AsyncSession, db_app: FastAPI
) -> None:
    user = await make_user(session)
    settings: Settings = db_app.state.settings
    token, _ = create_access_token(
        user.id,
        secret=settings.jwt_secret.get_secret_value(),
        ttl_seconds=60,
        now=datetime.now(UTC) - timedelta(hours=1),
    )

    response = await api_client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.token_expired"


async def test_token_of_deactivated_user_is_rejected(
    api_client: AsyncClient,
    session: AsyncSession,
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    user = await make_user(session)
    headers = auth_headers(user)
    user.is_active = False
    await session.flush()

    response = await api_client.get("/api/v1/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_token"


async def test_garbage_bearer_token(api_client: AsyncClient) -> None:
    response = await api_client.get("/api/v1/me", headers={"Authorization": "Bearer nope"})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_token"


# --- Refresh rotation ------------------------------------------------------------------


async def test_refresh_rotates_the_refresh_token(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    first, first_refresh = await _login(api_client, user.email)

    response = await _refresh(api_client, first_refresh)

    assert response.status_code == 200
    second = response.json()["data"]
    assert "refresh_token" not in second
    assert response.cookies[REFRESH_COOKIE] != first_refresh
    assert second["access_token"] != first["access_token"]
    families = await session.scalar(select(func.count(func.distinct(RefreshToken.family_id))))
    assert families == 1


async def test_reused_refresh_token_revokes_the_whole_family(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    _, stolen = await _login(api_client, user.email)
    rotated = (await _refresh(api_client, stolen)).cookies[REFRESH_COOKIE]

    reuse = await _refresh(api_client, stolen)
    after = await _refresh(api_client, rotated)

    assert reuse.status_code == 401
    assert reuse.json()["error"]["code"] == "auth.token_reused"
    # The legitimate holder is logged out too: the attacker's copy may be the newer one.
    assert after.status_code == 401
    assert after.json()["error"]["code"] == "auth.token_reused"


async def test_other_sessions_survive_a_revoked_family(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    _, laptop = await _login(api_client, user.email)
    _, phone = await _login(api_client, user.email)

    await _logout(api_client, laptop)
    response = await _refresh(api_client, phone)

    assert response.status_code == 200


async def test_refresh_uses_the_cookie_from_login(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    await _login(api_client, user.email)

    # The login response stored the cookie in the client's jar.
    response = await api_client.post("/api/v1/auth/refresh")

    assert response.status_code == 200


async def test_refresh_token_in_the_body_is_ignored(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    _, refresh_token = await _login(api_client, user.email)
    api_client.cookies.clear()

    response = await api_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_token"


async def test_expired_refresh_token(api_client: AsyncClient, session: AsyncSession) -> None:
    user = await _user_with_password(session)
    _, refresh_token = await _login(api_client, user.email)
    stored = await session.scalar(select(RefreshToken).where(RefreshToken.user_id == user.id))
    assert stored is not None
    stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()

    response = await _refresh(api_client, refresh_token)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.token_expired"


@pytest.mark.parametrize("refresh_token", [None, "unknown"], ids=["missing", "unknown"])
async def test_refresh_without_a_valid_token(
    api_client: AsyncClient, refresh_token: str | None
) -> None:
    response = await _refresh(api_client, refresh_token)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_token"


# --- Logout ----------------------------------------------------------------------------


async def test_logout_revokes_the_refresh_token(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    _, refresh_token = await _login(api_client, user.email)

    logout = await _logout(api_client, refresh_token)
    refresh = await _refresh(api_client, refresh_token)

    assert logout.status_code == 204
    assert 'flowcore_refresh=""' in logout.headers["set-cookie"]
    assert refresh.status_code == 401


async def test_logout_is_idempotent(api_client: AsyncClient) -> None:
    first = await _logout(api_client, "unknown")
    second = await _logout(api_client, None)

    assert first.status_code == second.status_code == 204


async def test_deactivated_user_cannot_refresh(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    user = await _user_with_password(session)
    _, refresh_token = await _login(api_client, user.email)
    user.is_active = False
    await session.flush()

    response = await _refresh(api_client, refresh_token)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "auth.invalid_token"
