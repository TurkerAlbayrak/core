"""Workflow saving rules: validation and immutable version snapshots."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import ConflictError, NotFoundError, UnprocessableError
from flowcore.models import User, WorkflowVersion, Workspace, WorkspaceRole
from flowcore.modules.workflows import service
from flowcore.modules.workspaces.service import Access
from tests.factories import make_user, make_workspace
from tests.workflow_definitions import cyclic_definition, simple_definition

pytestmark = pytest.mark.integration


@pytest.fixture
async def user(session: AsyncSession) -> User:
    return await make_user(session)


@pytest.fixture
async def access(session: AsyncSession, user: User) -> Access:
    workspace = await make_workspace(session, owner=user)
    return Access(workspace=workspace, role=WorkspaceRole.OWNER, user=user)


async def count_versions(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(WorkflowVersion)) or 0


async def test_create_stores_the_first_version(
    session: AsyncSession, access: Access, user: User
) -> None:
    workflow, version = await service.create_workflow(
        session,
        access,
        name="Orders",
        description="",
        definition=simple_definition(),
        message="first",
    )

    assert workflow.active_version_id == version.id
    assert (version.number, version.branch, version.parent_version_id) == (1, "main", None)
    assert version.created_by == user.id
    assert version.message == "first"
    assert version.checksum == service.checksum(version.definition)
    # Stored in canonical form, with defaults filled in.
    assert version.definition["schema_version"] == 1
    assert version.definition["edges"][0]["from_port"] == "main"


async def test_invalid_definitions_are_not_saved(session: AsyncSession, access: Access) -> None:
    before = await count_versions(session)

    with pytest.raises(UnprocessableError) as caught:
        await service.create_workflow(
            session, access, name="x", description="", definition=cyclic_definition(), message=""
        )

    assert caught.value.code == "workflow.invalid_definition"
    assert [d.type for d in caught.value.details] == ["workflow.cycle"]
    assert caught.value.details[0].loc == ["definition", "edges"]
    assert await count_versions(session) == before


async def test_each_changed_definition_becomes_a_new_version(
    session: AsyncSession, access: Access
) -> None:
    workflow, first = await service.create_workflow(
        session, access, name="x", description="", definition=simple_definition(1), message=""
    )

    _, second = await service.update_workflow(
        session, access, workflow.id, definition=simple_definition(2), message="x = 2"
    )
    _, third = await service.update_workflow(
        session, access, workflow.id, definition=simple_definition(3)
    )

    assert second is not None
    assert third is not None
    assert [second.number, third.number] == [2, 3]
    assert second.parent_version_id == first.id
    assert third.parent_version_id == second.id
    assert workflow.active_version_id == third.id
    # Earlier snapshots are untouched.
    await session.refresh(first)
    assert first.definition["nodes"][1]["config"]["set"] == {"x": 1}


async def test_saving_an_identical_definition_keeps_the_version(
    session: AsyncSession, access: Access
) -> None:
    workflow, first = await service.create_workflow(
        session, access, name="x", description="", definition=simple_definition(), message=""
    )

    _, active = await service.update_workflow(
        session, access, workflow.id, name="Renamed", definition=simple_definition()
    )

    assert active is not None
    assert active.id == first.id
    assert workflow.name == "Renamed"
    assert await count_versions(session) == 1


async def test_stale_base_version_is_a_conflict(session: AsyncSession, access: Access) -> None:
    workflow, first = await service.create_workflow(
        session, access, name="x", description="", definition=simple_definition(1), message=""
    )
    await service.update_workflow(session, access, workflow.id, definition=simple_definition(2))

    with pytest.raises(ConflictError) as caught:
        await service.update_workflow(
            session,
            access,
            workflow.id,
            definition=simple_definition(3),
            base_version_id=first.id,
        )

    assert caught.value.code == "workflow.version_conflict"


async def test_deleted_workflows_are_hidden_but_keep_their_versions(
    session: AsyncSession, access: Access
) -> None:
    workflow, _ = await service.create_workflow(
        session, access, name="x", description="", definition=simple_definition(), message=""
    )
    await service.update_workflow(session, access, workflow.id, is_active=True)

    await service.delete_workflow(session, access, workflow.id)

    assert workflow.is_deleted
    assert not workflow.is_active
    assert await count_versions(session) == 1
    with pytest.raises(NotFoundError):
        await service.get_workflow(session, access, workflow.id)
    with pytest.raises(NotFoundError):
        await service.delete_workflow(session, access, workflow.id)


async def test_workflows_of_other_workspaces_are_not_found(
    session: AsyncSession, access: Access, user: User
) -> None:
    workflow, version = await service.create_workflow(
        session, access, name="x", description="", definition=simple_definition(), message=""
    )
    other_workspace: Workspace = await make_workspace(session, owner=user)
    other = Access(workspace=other_workspace, role=WorkspaceRole.OWNER, user=user)

    with pytest.raises(NotFoundError):
        await service.get_workflow(session, other, workflow.id)
    with pytest.raises(NotFoundError):
        await service.update_workflow(session, other, workflow.id, name="stolen")
    with pytest.raises(NotFoundError):
        await service.get_version(session, other, workflow.id, version.id)
