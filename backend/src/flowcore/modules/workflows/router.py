"""Workflow CRUD, validation, versions, branches and environments inside a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.workflows import service
from flowcore.modules.workflows.models import Workflow, WorkflowEnv, WorkflowVersion
from flowcore.modules.workflows.schemas import (
    BranchCreate,
    BranchOut,
    EdgeChangeOut,
    EnvironmentAssign,
    EnvironmentOut,
    IssueOut,
    NodeChangeOut,
    RollbackRequest,
    ValidationOut,
    VersionCreate,
    VersionDiffOut,
    VersionOut,
    VersionSummaryOut,
    WorkflowCreate,
    WorkflowDetailOut,
    WorkflowOut,
    WorkflowUpdate,
    WorkflowValidate,
)
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/workflows", tags=["workflows"])

CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanWrite = Annotated[Access, Depends(require(Permission.WORKFLOWS_WRITE))]


def _detail(workflow: Workflow, version: WorkflowVersion | None) -> WorkflowDetailOut:
    return WorkflowDetailOut(
        **WorkflowOut.model_validate(workflow).model_dump(),
        active_version=VersionOut.model_validate(version) if version else None,
    )


@router.get("")
async def list_workflows(
    access: CanRead,
    session: SessionDep,
    page: CursorDep,
    is_active: bool | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Name contains")] = None,
) -> Envelope[list[WorkflowOut]]:
    result = await service.list_workflows(session, access, page, is_active=is_active, query=q)
    return Envelope(
        data=[WorkflowOut.model_validate(w) for w in result.items],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_workflow(
    body: WorkflowCreate, access: CanWrite, session: SessionDep
) -> Envelope[WorkflowDetailOut]:
    """Create a workflow; its definition must be valid and becomes version 1."""
    workflow, version = await service.create_workflow(
        session,
        access,
        name=body.name,
        description=body.description,
        definition=body.definition,
        message=body.message,
    )
    return Envelope(data=_detail(workflow, version))


@router.post("/validate")
async def validate_workflow(body: WorkflowValidate, access: CanWrite) -> Envelope[ValidationOut]:
    """Check a definition without saving it. Problems are returned, not raised."""
    result = service.validate(body.definition)
    return Envelope(
        data=ValidationOut(
            valid=result.is_valid, issues=[IssueOut.from_issue(i) for i in result.issues]
        )
    )


@router.get("/{workflow_id}")
async def get_workflow(
    workflow_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[WorkflowDetailOut]:
    workflow, version = await service.get_workflow(session, access, workflow_id)
    return Envelope(data=_detail(workflow, version))


@router.patch("/{workflow_id}")
async def update_workflow(
    workflow_id: uuid.UUID, body: WorkflowUpdate, access: CanWrite, session: SessionDep
) -> Envelope[WorkflowDetailOut]:
    """Edit name, description or activity; a changed ``definition`` becomes a new version."""
    workflow, version = await service.update_workflow(
        session,
        access,
        workflow_id,
        name=body.name,
        description=body.description,
        is_active=body.is_active,
        definition=body.definition,
        message=body.message,
        base_version_id=body.base_version_id,
    )
    return Envelope(data=_detail(workflow, version))


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workflow(workflow_id: uuid.UUID, access: CanWrite, session: SessionDep) -> None:
    await service.delete_workflow(session, access, workflow_id)


@router.get("/{workflow_id}/versions")
async def list_versions(
    workflow_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
    page: CursorDep,
    branch: Annotated[str | None, Query(max_length=100)] = None,
) -> Envelope[list[VersionSummaryOut]]:
    """Newest first, without definitions."""
    result = await service.list_versions(session, access, workflow_id, page, branch=branch)
    return Envelope(
        data=[VersionSummaryOut.model_validate(v) for v in result.items],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.get("/{workflow_id}/versions/{version_id}")
async def get_version(
    workflow_id: uuid.UUID, version_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[VersionOut]:
    version = await service.get_version(session, access, workflow_id, version_id)
    return Envelope(data=VersionOut.model_validate(version))


@router.post("/{workflow_id}/versions", status_code=status.HTTP_201_CREATED)
async def save_version(
    workflow_id: uuid.UUID,
    body: VersionCreate,
    access: CanWrite,
    session: SessionDep,
    response: Response,
) -> Envelope[VersionOut]:
    """Save a definition on a branch; one equal to its newest version answers 200."""
    version, created = await service.save_version(
        session,
        access,
        workflow_id,
        branch=body.branch,
        definition=body.definition,
        message=body.message,
        base_version_id=body.base_version_id,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return Envelope(data=VersionOut.model_validate(version))


@router.get("/{workflow_id}/versions/{left_id}/diff/{right_id}")
async def diff_versions(
    workflow_id: uuid.UUID,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    access: CanRead,
    session: SessionDep,
) -> Envelope[VersionDiffOut]:
    """Nodes and edges added, removed or changed from the left version to the right one."""
    left, right, diff = await service.diff_versions(session, access, workflow_id, left_id, right_id)
    return Envelope(
        data=VersionDiffOut(
            left=VersionSummaryOut.model_validate(left),
            right=VersionSummaryOut.model_validate(right),
            nodes=[NodeChangeOut.model_validate(node) for node in diff.nodes],
            edges=[EdgeChangeOut.model_validate(edge) for edge in diff.edges],
            layout_changed=diff.layout_changed,
        )
    )


def _branch(head: WorkflowVersion) -> BranchOut:
    return BranchOut(name=head.branch, head=VersionSummaryOut.model_validate(head))


@router.get("/{workflow_id}/branches")
async def list_branches(
    workflow_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[list[BranchOut]]:
    """``main`` first, then by name."""
    heads = await service.list_branches(session, access, workflow_id)
    return Envelope(data=[_branch(head) for head in heads])


@router.post("/{workflow_id}/branches", status_code=status.HTTP_201_CREATED)
async def create_branch(
    workflow_id: uuid.UUID, body: BranchCreate, access: CanWrite, session: SessionDep
) -> Envelope[BranchOut]:
    """Start a branch; its version 1 is a copy of the version it starts from."""
    head = await service.create_branch(
        session,
        access,
        workflow_id,
        name=body.name,
        from_version_id=body.from_version_id,
        message=body.message,
    )
    return Envelope(data=_branch(head))


@router.post("/{workflow_id}/rollback", status_code=status.HTTP_201_CREATED)
async def rollback(
    workflow_id: uuid.UUID,
    body: RollbackRequest,
    access: CanWrite,
    session: SessionDep,
    response: Response,
) -> Envelope[VersionSummaryOut]:
    """Save an earlier version, or one of another branch, as the newest version of a branch.

    Answers 200 without a new version if the branch already ends with the same definition.
    """
    version, created = await service.restore_version(
        session,
        access,
        workflow_id,
        version_id=body.version_id,
        branch=body.branch,
        message=body.message,
        base_version_id=body.base_version_id,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return Envelope(data=VersionSummaryOut.model_validate(version))


def _environment(env: WorkflowEnv, assigned: service.Assigned | None) -> EnvironmentOut:
    if assigned is None:
        return EnvironmentOut(env=env, version=None)
    environment, version = assigned
    return EnvironmentOut(
        env=env,
        version=VersionSummaryOut.model_validate(version),
        updated_by=environment.updated_by,
        updated_at=environment.updated_at,
    )


@router.get("/{workflow_id}/environments")
async def list_environments(
    workflow_id: uuid.UUID, access: CanRead, session: SessionDep
) -> Envelope[list[EnvironmentOut]]:
    """Every environment; ``version`` is null where nothing is assigned."""
    assigned = await service.list_environments(session, access, workflow_id)
    return Envelope(data=[_environment(env, assigned.get(env)) for env in WorkflowEnv])


@router.put("/{workflow_id}/environments/{env}")
async def assign_environment(
    workflow_id: uuid.UUID,
    env: WorkflowEnv,
    body: EnvironmentAssign,
    access: CanWrite,
    session: SessionDep,
) -> Envelope[EnvironmentOut]:
    """Choose the version an environment runs. Production needs the admin role.

    Webhooks, schedules and events run the production version.
    """
    assigned = await service.assign_environment(session, access, workflow_id, env, body.version_id)
    return Envelope(data=_environment(env, assigned))


@router.delete("/{workflow_id}/environments/{env}", status_code=status.HTTP_204_NO_CONTENT)
async def clear_environment(
    workflow_id: uuid.UUID, env: WorkflowEnv, access: CanWrite, session: SessionDep
) -> None:
    """Without a production version, triggers run the active version again."""
    await service.clear_environment(session, access, workflow_id, env)
