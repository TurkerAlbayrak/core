"""Workflow CRUD, validation and version history inside a workspace."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.workflows import service
from flowcore.modules.workflows.models import Workflow, WorkflowVersion
from flowcore.modules.workflows.schemas import (
    IssueOut,
    ValidationOut,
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
