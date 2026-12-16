"""Queries on workspaces, memberships and API keys.

Isolation rule: every query on workspace-owned rows filters by ``workspace_id`` here,
so a caller can never reach another tenant's rows by guessing an id. Soft-deleted
workspaces are treated as absent.
"""

import uuid
from datetime import datetime

from sqlalchemy import Select, exists, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.pagination import CursorParams, Page, paginate
from flowcore.modules.workspaces.models import ApiKey, Workspace, WorkspaceMember, WorkspaceRole


def _live_workspaces() -> Select[Workspace]:
    return select(Workspace).where(Workspace.deleted_at.is_(None))


async def get_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> Workspace | None:
    return await session.scalar(_live_workspaces().where(Workspace.id == workspace_id))


async def slug_exists(session: AsyncSession, slug: str) -> bool:
    # Deleted workspaces keep their slug: the unique constraint spans every row.
    return bool(await session.scalar(select(exists().where(Workspace.slug == slug))))


async def get_membership(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceMember | None:
    """The membership of a user in a live workspace, as last committed.

    ``populate_existing`` overwrites a copy already loaded in the session, so a role
    read again under a lock is the current one.
    """
    return await session.scalar(
        select(WorkspaceMember)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            Workspace.deleted_at.is_(None),
        )
        .execution_options(populate_existing=True)
    )


async def list_user_workspaces(
    session: AsyncSession, user_id: uuid.UUID, params: CursorParams
) -> Page[Workspace]:
    statement = _live_workspaces().where(
        exists().where(
            WorkspaceMember.workspace_id == Workspace.id, WorkspaceMember.user_id == user_id
        )
    )
    return await paginate(session, statement, key=Workspace.id, params=params)


async def list_user_memberships(
    session: AsyncSession, user_id: uuid.UUID
) -> list[tuple[Workspace, WorkspaceRole]]:
    rows = await session.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user_id, Workspace.deleted_at.is_(None))
        .order_by(Workspace.id)
    )
    return [(workspace, role) for workspace, role in rows]


async def get_roles(
    session: AsyncSession, user_id: uuid.UUID, workspace_ids: list[uuid.UUID]
) -> dict[uuid.UUID, WorkspaceRole]:
    rows = await session.execute(
        select(WorkspaceMember.workspace_id, WorkspaceMember.role).where(
            WorkspaceMember.user_id == user_id, WorkspaceMember.workspace_id.in_(workspace_ids)
        )
    )
    return dict(rows.all())


async def list_members(
    session: AsyncSession, workspace_id: uuid.UUID, params: CursorParams
) -> Page[WorkspaceMember]:
    statement = select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace_id)
    # User ids are UUIDv7 as well: newest accounts first, stable keyset cursor.
    return await paginate(session, statement, key=WorkspaceMember.user_id, params=params)


async def lock_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Lock the workspace row until the transaction ends.

    Membership changes take this lock first, so changes in one workspace run one at a
    time and never wait for each other's member rows in opposite orders.
    """
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )


async def get_member_for_update(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID
) -> WorkspaceMember | None:
    return await session.scalar(
        select(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def get_owner_ids(session: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    """Owners as last committed; call it under ``lock_workspace`` to rely on the answer."""
    rows = await session.scalars(
        select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.role == WorkspaceRole.OWNER,
        )
    )
    return list(rows.all())


async def list_api_keys(
    session: AsyncSession, workspace_id: uuid.UUID, params: CursorParams
) -> Page[ApiKey]:
    statement = select(ApiKey).where(ApiKey.workspace_id == workspace_id)
    return await paginate(session, statement, key=ApiKey.id, params=params)


async def get_api_key(
    session: AsyncSession, workspace_id: uuid.UUID, key_id: uuid.UUID
) -> ApiKey | None:
    return await session.scalar(
        select(ApiKey).where(ApiKey.workspace_id == workspace_id, ApiKey.id == key_id)
    )


async def touch_api_key(session: AsyncSession, key_id: uuid.UUID, now: datetime) -> None:
    await session.execute(update(ApiKey).where(ApiKey.id == key_id).values(last_used_at=now))


async def get_api_key_by_prefix(session: AsyncSession, prefix: str) -> ApiKey | None:
    """Authentication lookup: the key itself names its workspace."""
    return await session.scalar(select(ApiKey).where(ApiKey.prefix == prefix))
