"""Schema rules enforced by the database itself."""

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User, Workflow, WorkflowVersion, WorkspaceMember, WorkspaceRole
from tests.factories import make_user, make_workflow, make_workspace

pytestmark = pytest.mark.integration


async def test_ids_are_uuid7_and_timestamps_are_set(session: AsyncSession) -> None:
    user = await make_user(session)
    await session.refresh(user)

    assert user.id.version == 7
    assert user.created_at.tzinfo is not None
    assert user.updated_at == user.created_at
    assert user.is_active is True


async def test_email_is_unique_case_insensitively(session: AsyncSession) -> None:
    await make_user(session, email="ada@example.com")

    with pytest.raises(IntegrityError, match="uq_users_email"):
        await make_user(session, email="ADA@Example.com")


async def test_email_lookup_is_case_insensitive(session: AsyncSession) -> None:
    user = await make_user(session, email="grace@example.com")

    found = await session.scalar(select(User.id).where(User.email == "GRACE@EXAMPLE.COM"))

    assert found == user.id


async def test_membership_is_unique_per_workspace_and_user(session: AsyncSession) -> None:
    owner = await make_user(session)
    workspace = await make_workspace(session, owner=owner)

    session.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.VIEWER)
    )
    with pytest.raises(IntegrityError, match="pk_workspace_members"):
        await session.flush()


async def test_unknown_role_is_rejected(session: AsyncSession) -> None:
    user = await make_user(session)
    workspace = await make_workspace(session)

    with pytest.raises(IntegrityError, match="ck_workspace_members_role"):
        await session.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role) "
                "VALUES (:workspace_id, :user_id, 'superuser')"
            ),
            {"workspace_id": workspace.id, "user_id": user.id},
        )


async def test_role_round_trips_as_enum(session: AsyncSession) -> None:
    owner = await make_user(session)
    workspace = await make_workspace(session, owner=owner)
    session.expunge_all()

    member = await session.get(WorkspaceMember, (workspace.id, owner.id))

    assert member is not None
    assert member.role is WorkspaceRole.OWNER


async def test_deleting_workspace_removes_memberships(session: AsyncSession) -> None:
    owner = await make_user(session)
    workspace = await make_workspace(session, owner=owner)

    await session.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace.id})

    remaining = await session.scalar(
        text("SELECT count(*) FROM workspace_members WHERE workspace_id = :id"),
        {"id": workspace.id},
    )
    assert remaining == 0


async def test_concurrency_limit_must_be_positive(session: AsyncSession) -> None:
    with pytest.raises(IntegrityError, match="ck_workspaces_concurrency_limit_positive"):
        await make_workspace(session, concurrency_limit=0)


async def test_workflow_points_to_its_active_version(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    workflow, version = await make_workflow(session, workspace)
    session.expunge_all()

    loaded = await session.get(Workflow, workflow.id)

    assert loaded is not None
    assert loaded.active_version_id == version.id
    assert loaded.deleted_at is None
    assert loaded.is_deleted is False


async def test_workflow_without_active_version_is_allowed(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    workflow, _ = await make_workflow(session, workspace)

    # MATCH SIMPLE: a NULL active_version_id skips the composite FK check.
    workflow.active_version_id = None
    await session.flush()

    assert (
        await session.scalar(select(Workflow.active_version_id).where(Workflow.id == workflow.id))
        is None
    )


@pytest.mark.parametrize("same_workspace", [True, False], ids=["same-workspace", "other-workspace"])
async def test_active_version_must_belong_to_the_workflow(
    session: AsyncSession, same_workspace: bool
) -> None:
    workspace = await make_workspace(session)
    other_workspace = workspace if same_workspace else await make_workspace(session)
    workflow, _ = await make_workflow(session, workspace)
    _, foreign_version = await make_workflow(session, other_workspace)

    workflow.active_version_id = foreign_version.id
    with pytest.raises(IntegrityError, match="fk_workflows_active_version_id_workflow_versions"):
        await session.flush()


async def test_parent_version_must_belong_to_the_same_workflow(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    workflow, version = await make_workflow(session, workspace)
    other_workflow, _ = await make_workflow(session, workspace)

    session.add(
        WorkflowVersion(
            workflow_id=workflow.id,
            number=2,
            parent_version_id=version.id,
            definition={},
            checksum="x",
        )
    )
    await session.flush()

    session.add(
        WorkflowVersion(
            workflow_id=other_workflow.id,
            number=2,
            parent_version_id=version.id,
            definition={},
            checksum="x",
        )
    )
    with pytest.raises(
        IntegrityError, match="fk_workflow_versions_parent_version_id_workflow_versions"
    ):
        await session.flush()


async def test_version_number_is_unique_per_branch(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    workflow, _ = await make_workflow(session, workspace)

    session.add(
        WorkflowVersion(
            workflow_id=workflow.id, number=1, branch="experiment", definition={}, checksum="x"
        )
    )
    await session.flush()

    session.add(WorkflowVersion(workflow_id=workflow.id, number=1, definition={}, checksum="x"))
    with pytest.raises(IntegrityError, match="uq_workflow_versions_workflow_id_branch_number"):
        await session.flush()


async def test_versions_are_immutable(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    _, version = await make_workflow(session, workspace)

    with pytest.raises(DBAPIError, match="workflow_versions rows are immutable"):
        await session.execute(
            update(WorkflowVersion)
            .where(WorkflowVersion.id == version.id)
            .values(definition={"nodes": ["tampered"]})
        )


async def test_definition_is_stored_as_jsonb(session: AsyncSession) -> None:
    workspace = await make_workspace(session)
    definition = {"nodes": [{"id": "start", "type": "trigger.manual"}], "edges": []}
    _, version = await make_workflow(session, workspace, definition=definition)

    node_type = await session.scalar(
        text("SELECT definition #>> '{nodes,0,type}' FROM workflow_versions WHERE id = :id"),
        {"id": version.id},
    )

    assert node_type == "trigger.manual"
