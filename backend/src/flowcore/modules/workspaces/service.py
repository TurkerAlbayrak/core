"""Workspaces, memberships, API keys and the access check every scoped request passes.

The only entry point into the workspaces module for routers and other modules.
"""

import re
import secrets
import unicodedata
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from flowcore.config import Settings
from flowcore.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
)
from flowcore.core.logging import get_logger
from flowcore.core.pagination import CursorParams, Page
from flowcore.core.security import generate_secret, hash_secret, secrets_match
from flowcore.modules.auth import service as auth_service
from flowcore.modules.auth.models import User
from flowcore.modules.workspaces import repository
from flowcore.modules.workspaces.models import ApiKey, Workspace, WorkspaceMember, WorkspaceRole
from flowcore.modules.workspaces.permissions import Permission, has_permission

logger = get_logger(__name__)

API_KEY_PREFIX = "fc"
# 64 random bits: a prefix collision needs billions of keys before it becomes likely.
_API_KEY_PREFIX_BYTES = 8
_API_KEY_ATTEMPTS = 3
# last_used_at is informational; writing it on every request would cost a row update each.
_API_KEY_TOUCH_INTERVAL = timedelta(minutes=1)


def _now() -> datetime:
    return datetime.now(UTC)


# --- Access ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Access:
    """Who is acting in which workspace, with which role. Exactly one of user / api_key."""

    workspace: Workspace
    role: WorkspaceRole
    user: User | None = None
    api_key: ApiKey | None = None

    @property
    def actor_id(self) -> uuid.UUID | None:
        return self.user.id if self.user else None


def _workspace_not_found() -> NotFoundError:
    return NotFoundError("Workspace not found", code="workspace.not_found")


def _forbidden(permission: Permission) -> ForbiddenError:
    return ForbiddenError(f"Your role cannot perform {permission}", code="auth.forbidden")


async def authenticate_api_key(session: AsyncSession, raw_key: str) -> ApiKey:
    """Resolve ``fc_<prefix>_<secret>`` to an active key or raise 401."""
    invalid = UnauthorizedError("Invalid API key", code="auth.invalid_api_key")
    parts = raw_key.split("_", 2)
    if len(parts) != 3 or parts[0] != API_KEY_PREFIX:
        raise invalid

    key = await repository.get_api_key_by_prefix(session, parts[1])
    now = _now()
    if (
        key is None
        or not secrets_match(raw_key, key.key_hash)
        or key.revoked_at is not None
        or (key.expires_at is not None and key.expires_at <= now)
    ):
        raise invalid

    if key.last_used_at is None or now - key.last_used_at > _API_KEY_TOUCH_INTERVAL:
        await _record_api_key_use(session, key, now)
    return key


async def _record_api_key_use(session: AsyncSession, key: ApiKey, now: datetime) -> None:
    """Write ``last_used_at`` in a short transaction of its own.

    Committing the request's session here would also commit whatever the request had
    pending by then, in the middle of its access check.
    """
    async with AsyncSession(bind=session.bind) as own, own.begin():
        await repository.touch_api_key(own, key.id, now)
    # The request's copy is updated without marking it dirty, so it is not written twice.
    set_committed_value(key, "last_used_at", now)


async def resolve_access(
    session: AsyncSession,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    permission: Permission,
    bearer_token: str | None,
    api_key: str | None,
    allow_api_key: bool = True,
) -> Access:
    """Authenticate the caller and check its role in ``workspace_id``.

    A workspace the caller cannot see answers 404, not 403, so ids of other tenants'
    workspaces cannot be probed. 403 is only for members whose role lacks the permission.
    A request carrying both a bearer token and an API key is refused rather than one of
    them silently winning.
    """
    if api_key is not None and bearer_token is not None:
        raise BadRequestError(
            "Send either a bearer token or an API key, not both",
            code="auth.ambiguous_credentials",
        )
    if api_key is not None:
        key = await authenticate_api_key(session, api_key)
        if not allow_api_key:
            raise ForbiddenError("This endpoint requires a user session", code="auth.user_required")
        workspace = await repository.get_workspace(session, workspace_id)
        if workspace is None or key.workspace_id != workspace_id:
            raise _workspace_not_found()
        access = Access(workspace=workspace, role=key.role, api_key=key)
    elif bearer_token is not None:
        user = await auth_service.authenticate_access_token(session, settings, bearer_token)
        membership = await repository.get_membership(session, workspace_id, user.id)
        workspace = await repository.get_workspace(session, workspace_id) if membership else None
        if membership is None or workspace is None:
            raise _workspace_not_found()
        access = Access(workspace=workspace, role=membership.role, user=user)
    else:
        raise UnauthorizedError

    if not has_permission(access.role, permission):
        raise _forbidden(permission)
    return access


# --- Workspaces ------------------------------------------------------------------------


def _slugify(name: str) -> str:
    # Fold accents to ASCII ("Güzel" -> "guzel"). Turkish dotless i has no decomposition.
    ascii_name = (
        unicodedata.normalize("NFKD", name.replace("\u0131", "i"))
        .encode("ascii", "ignore")
        .decode()
    )
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40].strip("-") or "workspace"
    # A random suffix keeps generated slugs unique without a retry loop.
    return f"{base}-{secrets.token_hex(3)}"


async def create_workspace(
    session: AsyncSession, user: User, *, name: str, slug: str | None
) -> Workspace:
    """Create a workspace with ``user`` as its owner."""
    slug = slug or _slugify(name)
    if await repository.slug_exists(session, slug):
        raise ConflictError("Slug is already taken", code="workspace.slug_taken")

    workspace = Workspace(name=name, slug=slug)
    session.add(workspace)
    try:
        await session.flush()
        session.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
        )
        await session.commit()
    except IntegrityError as exc:  # lost a race for the same slug
        await session.rollback()
        raise ConflictError("Slug is already taken", code="workspace.slug_taken") from exc
    logger.info("workspace_created", workspace_id=str(workspace.id), user_id=str(user.id))
    return workspace


async def list_workspaces(
    session: AsyncSession, user: User, params: CursorParams
) -> Page[tuple[Workspace, WorkspaceRole]]:
    """The caller's workspaces, newest first, with the caller's role in each."""
    return await repository.list_user_workspaces(session, user.id, params)


async def list_memberships(
    session: AsyncSession, user: User
) -> list[tuple[Workspace, WorkspaceRole]]:
    return await repository.list_user_memberships(session, user.id)


async def update_workspace(
    session: AsyncSession, access: Access, *, name: str | None, concurrency_limit: int | None
) -> Workspace:
    workspace = access.workspace
    if name is not None:
        workspace.name = name
    if concurrency_limit is not None:
        workspace.concurrency_limit = concurrency_limit
    await session.commit()
    await session.refresh(workspace)
    return workspace


async def delete_workspace(session: AsyncSession, access: Access) -> None:
    """Soft delete: the workspace disappears for everyone, its history is kept."""
    access.workspace.deleted_at = _now()
    await session.commit()
    logger.info(
        "workspace_deleted", workspace_id=str(access.workspace.id), user_id=str(access.actor_id)
    )


# --- Members ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Member:
    user: User
    role: WorkspaceRole
    joined_at: datetime


async def list_members(
    session: AsyncSession, access: Access, params: CursorParams
) -> tuple[list[Member], str | None]:
    page = await repository.list_members(session, access.workspace.id, params)
    users = await auth_service.get_users(session, (m.user_id for m in page.items))
    members = [Member(users[m.user_id], m.role, m.created_at) for m in page.items]
    return members, page.next_cursor


def _check_owner_change(access: Access, *roles: WorkspaceRole | None) -> None:
    """Only owners may grant the owner role or change another owner's membership."""
    if WorkspaceRole.OWNER in roles and access.role is not WorkspaceRole.OWNER:
        raise ForbiddenError(
            "Only an owner can grant or change the owner role", code="member.owner_required"
        )


async def _lock_members(session: AsyncSession, access: Access) -> Access:
    """Serialize membership changes in the workspace and recheck the caller's role.

    Each change used to lock its target member row first and every owner row second.
    Two owners demoting each other therefore each held the row the other one needed:
    PostgreSQL broke the deadlock by aborting one request, which surfaced as a 500.
    Locking the workspace row first makes the changes run one after the other.

    The caller's role was read before the lock and may be stale by now: the change that
    ran first may have demoted or removed the caller. It is read again under the lock.
    """
    await repository.lock_workspace(session, access.workspace.id)
    if access.user is None:  # the member endpoints already refuse API keys
        raise ForbiddenError("This endpoint requires a user session", code="auth.user_required")
    membership = await repository.get_membership(session, access.workspace.id, access.user.id)
    if membership is None:
        raise _workspace_not_found()
    if not has_permission(membership.role, Permission.MEMBERS_MANAGE):
        raise _forbidden(Permission.MEMBERS_MANAGE)
    return replace(access, role=membership.role)


async def _ensure_not_last_owner(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    if await repository.get_owner_ids(session, workspace_id) == [user_id]:
        raise ConflictError("A workspace must keep at least one owner", code="workspace.last_owner")


async def add_member(
    session: AsyncSession, access: Access, *, email: str, role: WorkspaceRole
) -> Member:
    access = await _lock_members(session, access)
    _check_owner_change(access, role)
    user = await auth_service.get_user_by_email(session, email)
    if user is None or not user.is_active:
        raise NotFoundError("No active user with this email", code="user.not_found")
    workspace_id = access.workspace.id
    if await repository.get_membership(session, workspace_id, user.id) is not None:
        raise ConflictError("User is already a member", code="member.exists")

    member = WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role=role)
    session.add(member)
    try:
        await session.commit()
    except IntegrityError as exc:  # concurrent add of the same user
        await session.rollback()
        raise ConflictError("User is already a member", code="member.exists") from exc
    await session.refresh(member)
    logger.info("member_added", workspace_id=str(workspace_id), user_id=str(user.id), role=role)
    return Member(user, member.role, member.created_at)


async def _get_member_for_update(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceMember:
    member = await repository.get_member_for_update(session, workspace_id, user_id)
    if member is None:
        raise NotFoundError("Member not found", code="member.not_found")
    return member


async def change_member_role(
    session: AsyncSession, access: Access, *, user_id: uuid.UUID, role: WorkspaceRole
) -> Member:
    access = await _lock_members(session, access)
    workspace_id = access.workspace.id
    member = await _get_member_for_update(session, workspace_id, user_id)
    _check_owner_change(access, member.role, role)
    if member.role is WorkspaceRole.OWNER and role is not WorkspaceRole.OWNER:
        await _ensure_not_last_owner(session, workspace_id, user_id)

    member.role = role
    await session.commit()
    await session.refresh(member)
    users = await auth_service.get_users(session, [user_id])
    logger.info(
        "member_role_changed", workspace_id=str(workspace_id), user_id=str(user_id), role=role
    )
    return Member(users[user_id], member.role, member.created_at)


async def remove_member(session: AsyncSession, access: Access, *, user_id: uuid.UUID) -> None:
    access = await _lock_members(session, access)
    workspace_id = access.workspace.id
    member = await _get_member_for_update(session, workspace_id, user_id)
    _check_owner_change(access, member.role)
    if member.role is WorkspaceRole.OWNER:
        await _ensure_not_last_owner(session, workspace_id, user_id)

    await session.delete(member)
    await session.commit()
    logger.info("member_removed", workspace_id=str(workspace_id), user_id=str(user_id))


# --- API keys --------------------------------------------------------------------------


async def create_api_key(
    session: AsyncSession,
    access: Access,
    *,
    name: str,
    role: WorkspaceRole,
    expires_at: datetime | None,
) -> tuple[ApiKey, str]:
    """Return the stored key and the full secret, which is never retrievable again."""
    if role is WorkspaceRole.OWNER:
        raise ForbiddenError("API keys cannot have the owner role", code="api_key.invalid_role")
    attempt = 1
    while True:
        prefix = secrets.token_hex(_API_KEY_PREFIX_BYTES)
        raw_key = f"{API_KEY_PREFIX}_{prefix}_{generate_secret()}"
        key = ApiKey(
            workspace_id=access.workspace.id,
            created_by=access.actor_id,
            name=name,
            prefix=prefix,
            key_hash=hash_secret(raw_key),
            role=role,
            expires_at=expires_at,
        )
        try:
            # A savepoint per attempt: a duplicate prefix undoes only this insert.
            async with session.begin_nested():
                session.add(key)
            break
        except IntegrityError:
            if attempt == _API_KEY_ATTEMPTS:
                raise
            logger.warning("api_key_prefix_collision", attempt=attempt)
            attempt += 1
    await session.commit()
    await session.refresh(key)
    logger.info("api_key_created", workspace_id=str(access.workspace.id), api_key_id=str(key.id))
    return key, raw_key


async def list_api_keys(
    session: AsyncSession, access: Access, params: CursorParams
) -> Page[ApiKey]:
    return await repository.list_api_keys(session, access.workspace.id, params)


async def revoke_api_key(session: AsyncSession, access: Access, *, key_id: uuid.UUID) -> None:
    key = await repository.get_api_key(session, access.workspace.id, key_id)
    if key is None:
        raise NotFoundError("API key not found", code="api_key.not_found")
    if key.revoked_at is None:
        key.revoked_at = _now()
        await session.commit()
        logger.info(
            "api_key_revoked", workspace_id=str(access.workspace.id), api_key_id=str(key_id)
        )
