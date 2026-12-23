"""Workflows and their immutable versions (ADR-0005).

Saving a definition validates it and stores it as a new version; versions are never
edited. Saving the same definition again does not create a duplicate version.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import ConflictError, ErrorDetail, NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.core.pagination import CursorParams, Page
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.workflows import repository
from flowcore.modules.workflows.definition import WorkflowDefinition
from flowcore.modules.workflows.models import Workflow, WorkflowVersion
from flowcore.modules.workflows.validation import ValidationResult, validate_definition
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)

MAIN_BRANCH = "main"


def checksum(document: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON form; equal definitions have equal checksums."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate(raw: Any) -> ValidationResult:
    return validate_definition(raw, get_registry())


def _require_valid(raw: Any) -> WorkflowDefinition:
    result = validate(raw)
    if result.definition is None or result.issues:
        raise UnprocessableError(
            "Workflow definition is invalid",
            code="workflow.invalid_definition",
            details=[
                ErrorDetail(message=issue.message, loc=["definition", *issue.path], type=issue.code)
                for issue in result.issues
            ],
        )
    return result.definition


def _not_found() -> NotFoundError:
    return NotFoundError("Workflow not found", code="workflow.not_found")


async def _add_version(
    session: AsyncSession,
    access: Access,
    workflow: Workflow,
    definition: WorkflowDefinition,
    *,
    parent: WorkflowVersion | None,
    message: str,
) -> WorkflowVersion:
    document = definition.to_document()
    number = await repository.latest_version_number(session, workflow.id, MAIN_BRANCH) + 1
    version = WorkflowVersion(
        workflow_id=workflow.id,
        number=number,
        branch=MAIN_BRANCH,
        parent_version_id=parent.id if parent else None,
        definition=document,
        checksum=checksum(document),
        created_by=access.actor_id,
        message=message,
    )
    session.add(version)
    await session.flush()
    await session.refresh(version)  # load the server-side created_at
    workflow.active_version_id = version.id
    return version


async def create_workflow(
    session: AsyncSession,
    access: Access,
    *,
    name: str,
    description: str,
    definition: dict[str, Any],
    message: str,
) -> tuple[Workflow, WorkflowVersion]:
    """Create a workflow with its first version."""
    parsed = _require_valid(definition)
    workflow = Workflow(workspace_id=access.workspace.id, name=name, description=description)
    session.add(workflow)
    await session.flush()
    version = await _add_version(session, access, workflow, parsed, parent=None, message=message)
    await session.commit()
    await session.refresh(workflow)
    logger.info("workflow_created", workflow_id=str(workflow.id), version=version.number)
    return workflow, version


async def get_workflow(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID
) -> tuple[Workflow, WorkflowVersion | None]:
    workflow = await repository.get_workflow(
        session, access.workspace.id, workflow_id, for_update=False
    )
    if workflow is None:
        raise _not_found()
    return workflow, await _active_version(session, workflow)


async def _active_version(session: AsyncSession, workflow: Workflow) -> WorkflowVersion | None:
    if workflow.active_version_id is None:
        return None
    return await repository.get_version(session, workflow.id, workflow.active_version_id)


async def list_workflows(
    session: AsyncSession,
    access: Access,
    params: CursorParams,
    *,
    is_active: bool | None,
    query: str | None,
) -> Page[Workflow]:
    return await repository.list_workflows(
        session, access.workspace.id, params, is_active=is_active, query=query
    )


async def update_workflow(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    *,
    name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
    definition: dict[str, Any] | None = None,
    message: str = "",
    base_version_id: uuid.UUID | None = None,
) -> tuple[Workflow, WorkflowVersion | None]:
    """Edit metadata and, if ``definition`` changed, save it as a new active version."""
    parsed = _require_valid(definition) if definition is not None else None
    workflow = await repository.get_workflow(
        session, access.workspace.id, workflow_id, for_update=True
    )
    if workflow is None:
        raise _not_found()
    if base_version_id is not None and base_version_id != workflow.active_version_id:
        raise ConflictError(
            "The workflow was saved by someone else since you opened it",
            code="workflow.version_conflict",
        )

    active = await _active_version(session, workflow)
    if parsed is not None and (active is None or active.checksum != checksum(parsed.to_document())):
        active = await _add_version(
            session, access, workflow, parsed, parent=active, message=message
        )
        logger.info("workflow_version_created", workflow_id=str(workflow.id), version=active.number)
    if name is not None:
        workflow.name = name
    if description is not None:
        workflow.description = description
    if is_active is not None:
        workflow.is_active = is_active

    await session.commit()
    await session.refresh(workflow)
    return workflow, active


async def delete_workflow(session: AsyncSession, access: Access, workflow_id: uuid.UUID) -> None:
    """Soft delete: versions stay, so past executions keep their definition."""
    workflow = await repository.get_workflow(
        session, access.workspace.id, workflow_id, for_update=True
    )
    if workflow is None:
        raise _not_found()
    workflow.deleted_at = datetime.now(UTC)
    workflow.is_active = False
    await session.commit()
    logger.info("workflow_deleted", workflow_id=str(workflow_id), user_id=str(access.actor_id))


async def list_versions(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    params: CursorParams,
    *,
    branch: str | None,
) -> Page[WorkflowVersion]:
    await get_workflow(session, access, workflow_id)
    return await repository.list_versions(session, workflow_id, params, branch=branch)


async def get_version(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, version_id: uuid.UUID
) -> WorkflowVersion:
    await get_workflow(session, access, workflow_id)
    version = await repository.get_version(session, workflow_id, version_id)
    if version is None:
        raise NotFoundError("Version not found", code="workflow_version.not_found")
    return version
