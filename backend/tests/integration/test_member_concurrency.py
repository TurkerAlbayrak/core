"""Two owners changing each other's membership at the same time, on two connections.

The shared ``session`` fixture runs everything in one transaction, where row locks never
conflict. These tests use ``committing_sessions`` so each request holds its own locks.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from flowcore.config import Settings
from flowcore.core.errors import ForbiddenError, NotFoundError
from flowcore.core.security import create_access_token
from flowcore.models import WorkspaceMember, WorkspaceRole
from flowcore.modules.workspaces import repository, service
from flowcore.modules.workspaces.permissions import Permission
from tests.factories import make_member, make_user, make_workspace
from tests.integration.conftest import wait_until_blocked

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]
Action = Callable[[AsyncSession, service.Access, uuid.UUID], Awaitable[Any]]


async def _two_owners(sessions: Sessions) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    async with sessions() as session, session.begin():
        alice, bob = await make_user(session), await make_user(session)
        workspace = await make_workspace(session, owner=alice)
        await make_member(session, workspace, WorkspaceRole.OWNER, bob)
        return workspace.id, alice.id, bob.id


async def _act(
    sessions: Sessions,
    settings: Settings,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    target_id: uuid.UUID,
    action: Action,
) -> Any:
    """One request: authenticate ``actor_id`` as the router does, then run ``action``."""
    token, _ = create_access_token(
        actor_id, secret=settings.jwt_secret.get_secret_value(), ttl_seconds=60
    )
    async with sessions() as session:
        access = await service.resolve_access(
            session,
            settings,
            workspace_id=workspace_id,
            permission=Permission.MEMBERS_MANAGE,
            bearer_token=token,
            api_key=None,
        )
        return await action(session, access, target_id)


async def _race(
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    first: Callable[[], Coroutine[Any, Any, Any]],
    second: Callable[[], Coroutine[Any, Any, Any]],
) -> list[Any]:
    """Pause ``first`` right after it locks its target member, start ``second`` and resume
    ``first`` once ``second`` waits for a lock: the interleaving that used to deadlock."""
    holding, release = asyncio.Event(), asyncio.Event()
    original = repository.get_member_for_update

    async def pause_first(*args: Any, **kwargs: Any) -> WorkspaceMember | None:
        member = await original(*args, **kwargs)
        if not holding.is_set():
            holding.set()
            await release.wait()
        return member

    monkeypatch.setattr(repository, "get_member_for_update", pause_first)
    first_task = asyncio.create_task(first())
    await holding.wait()
    second_task = asyncio.create_task(second())
    await wait_until_blocked(engine)
    release.set()
    return list(await asyncio.gather(first_task, second_task, return_exceptions=True))


async def _roles(sessions: Sessions, workspace_id: uuid.UUID) -> dict[uuid.UUID, WorkspaceRole]:
    async with sessions() as session:
        rows = await session.execute(
            select(WorkspaceMember.user_id, WorkspaceMember.role).where(
                WorkspaceMember.workspace_id == workspace_id
            )
        )
    return dict(rows.all())


async def _demote(session: AsyncSession, access: service.Access, target: uuid.UUID) -> Any:
    return await service.change_member_role(
        session, access, user_id=target, role=WorkspaceRole.VIEWER
    )


async def _remove(session: AsyncSession, access: service.Access, target: uuid.UUID) -> Any:
    return await service.remove_member(session, access, user_id=target)


async def test_owners_demoting_each_other_leave_one_owner(
    committing_sessions: Sessions,
    engine: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, alice, bob = await _two_owners(committing_sessions)

    first, second = await _race(
        engine,
        monkeypatch,
        lambda: _act(committing_sessions, settings, workspace_id, alice, bob, _demote),
        lambda: _act(committing_sessions, settings, workspace_id, bob, alice, _demote),
    )

    assert isinstance(first, service.Member)
    # Bob lost the owner role while waiting; his request is rechecked with the new role.
    assert isinstance(second, ForbiddenError)
    assert second.code == "auth.forbidden"
    assert await _roles(committing_sessions, workspace_id) == {
        alice: WorkspaceRole.OWNER,
        bob: WorkspaceRole.VIEWER,
    }


async def test_owners_removing_each_other_leave_one_owner(
    committing_sessions: Sessions,
    engine: AsyncEngine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id, alice, bob = await _two_owners(committing_sessions)

    first, second = await _race(
        engine,
        monkeypatch,
        lambda: _act(committing_sessions, settings, workspace_id, alice, bob, _remove),
        lambda: _act(committing_sessions, settings, workspace_id, bob, alice, _remove),
    )

    assert first is None
    # Bob is no longer a member, so the workspace is invisible to him.
    assert isinstance(second, NotFoundError)
    assert second.code == "workspace.not_found"
    assert await _roles(committing_sessions, workspace_id) == {alice: WorkspaceRole.OWNER}
