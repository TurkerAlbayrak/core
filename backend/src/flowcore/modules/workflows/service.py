"""Workflows and their immutable versions (ADR-0005).

Saving a definition validates it and stores it as a new version; versions are never
edited. Saving the same definition again does not create a duplicate version.

A branch is the versions that carry its name; it starts as a copy of another version.
The newest version of ``main`` is always the workflow's active version. An environment
points to one version of any branch, and triggers run what production points to.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import (
    ConflictError,
    ErrorDetail,
    ForbiddenError,
    NotFoundError,
    UnprocessableError,
)
from flowcore.core.logging import get_logger
from flowcore.core.pagination import CursorParams, Page
from flowcore.modules.nodes.registry import get_registry
from flowcore.modules.workflows import repository
from flowcore.modules.workflows.definition import WorkflowDefinition
from flowcore.modules.workflows.diff import DefinitionDiff, compare
from flowcore.modules.workflows.models import (
    Workflow,
    WorkflowEnv,
    WorkflowEnvironment,
    WorkflowVersion,
)
from flowcore.modules.workflows.validation import ValidationResult, validate_definition
from flowcore.modules.workspaces.permissions import Permission, has_permission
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
    branch: str,
    head: WorkflowVersion | None,
    parent: WorkflowVersion | None,
    message: str,
) -> WorkflowVersion:
    """Add a version after ``head``, the newest of ``branch``; the workflow must be locked."""
    document = definition.to_document()
    version = WorkflowVersion(
        workflow_id=workflow.id,
        number=head.number + 1 if head else 1,
        branch=branch,
        parent_version_id=parent.id if parent else None,
        definition=document,
        checksum=checksum(document),
        created_by=access.actor_id,
        message=message,
    )
    session.add(version)
    await session.flush()
    await session.refresh(version)  # load the server-side created_at
    if branch == MAIN_BRANCH:
        workflow.active_version_id = version.id
    logger.info(
        "workflow_version_created",
        workflow_id=str(workflow.id),
        branch=branch,
        version=version.number,
    )
    return version


async def _save_on_branch(
    session: AsyncSession,
    access: Access,
    workflow: Workflow,
    definition: WorkflowDefinition,
    *,
    branch: str,
    message: str,
    base_version_id: uuid.UUID | None,
) -> tuple[WorkflowVersion, bool]:
    """The version of ``branch`` holding ``definition``; ``True`` if it had to be added."""
    head = await _branch_head(session, workflow, branch)
    if base_version_id is not None and base_version_id != head.id:
        raise _version_conflict()
    if head.checksum == checksum(definition.to_document()):
        return head, False
    version = await _add_version(
        session,
        access,
        workflow,
        definition,
        branch=branch,
        head=head,
        parent=head,
        message=message,
    )
    return version, True


def _version_conflict() -> ConflictError:
    return ConflictError(
        "The workflow was saved by someone else since you opened it",
        code="workflow.version_conflict",
    )


async def _branch_head(session: AsyncSession, workflow: Workflow, branch: str) -> WorkflowVersion:
    head = await repository.branch_head(session, workflow.id, branch)
    if head is None:
        raise NotFoundError("Branch not found", code="workflow_branch.not_found")
    return head


async def _lock_workflow(session: AsyncSession, access: Access, workflow_id: uuid.UUID) -> Workflow:
    workflow = await repository.get_workflow(
        session, access.workspace.id, workflow_id, for_update=True
    )
    if workflow is None:
        raise _not_found()
    return workflow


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
    version = await _add_version(
        session,
        access,
        workflow,
        parsed,
        branch=MAIN_BRANCH,
        head=None,
        parent=None,
        message=message,
    )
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
    workflow = await _lock_workflow(session, access, workflow_id)
    if base_version_id is not None and base_version_id != workflow.active_version_id:
        raise _version_conflict()

    if parsed is None:
        active = await _active_version(session, workflow)
    else:
        active, _ = await _save_on_branch(
            session,
            access,
            workflow,
            parsed,
            branch=MAIN_BRANCH,
            message=message,
            base_version_id=None,  # checked above
        )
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
    workflow = await _lock_workflow(session, access, workflow_id)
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
    return await _version(session, workflow_id, version_id)


async def _version(
    session: AsyncSession, workflow_id: uuid.UUID, version_id: uuid.UUID
) -> WorkflowVersion:
    version = await repository.get_version(session, workflow_id, version_id)
    if version is None:
        raise NotFoundError("Version not found", code="workflow_version.not_found")
    return version


async def save_version(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    *,
    branch: str,
    definition: dict[str, Any],
    message: str,
    base_version_id: uuid.UUID | None,
) -> tuple[WorkflowVersion, bool]:
    """Save ``definition`` on a branch; ``True`` if it differs from the branch's newest."""
    parsed = _require_valid(definition)
    workflow = await _lock_workflow(session, access, workflow_id)
    saved = await _save_on_branch(
        session,
        access,
        workflow,
        parsed,
        branch=branch,
        message=message,
        base_version_id=base_version_id,
    )
    await session.commit()
    return saved


async def diff_versions(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    left_id: uuid.UUID,
    right_id: uuid.UUID,
) -> tuple[WorkflowVersion, WorkflowVersion, DefinitionDiff]:
    left = await get_version(session, access, workflow_id, left_id)
    right = await get_version(session, access, workflow_id, right_id)
    return left, right, compare(left.definition, right.definition)


async def list_branches(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID
) -> list[WorkflowVersion]:
    """The newest version of every branch: ``main`` first, the others by name."""
    await get_workflow(session, access, workflow_id)
    heads = await repository.list_branch_heads(session, workflow_id)
    return sorted(heads, key=lambda head: head.branch != MAIN_BRANCH)


async def create_branch(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    *,
    name: str,
    from_version_id: uuid.UUID | None,
    message: str = "",
) -> WorkflowVersion:
    """Start a branch with a copy of a version, by default the active one."""
    workflow = await _lock_workflow(session, access, workflow_id)
    if await repository.branch_head(session, workflow.id, name) is not None:
        raise ConflictError("A branch with this name exists", code="workflow_branch.exists")
    if from_version_id is None:
        source = await _branch_head(session, workflow, MAIN_BRANCH)
    else:
        source = await _version(session, workflow.id, from_version_id)
    version = await _add_version(
        session,
        access,
        workflow,
        _require_valid(source.definition),
        branch=name,
        head=None,
        parent=source,
        message=message or f"Branched from {source.branch} #{source.number}",
    )
    await session.commit()
    return version


async def restore_version(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    *,
    version_id: uuid.UUID,
    branch: str,
    message: str,
    base_version_id: uuid.UUID | None,
) -> tuple[WorkflowVersion, bool]:
    """Make an earlier version, or one of another branch, the newest of ``branch``.

    The history is kept: the definition is saved again as a new version. It is validated
    again too, since the node types may have changed since it was first saved.
    """
    workflow = await _lock_workflow(session, access, workflow_id)
    source = await _version(session, workflow.id, version_id)
    restored = await _save_on_branch(
        session,
        access,
        workflow,
        _require_valid(source.definition),
        branch=branch,
        message=message or f"Restored from {source.branch} #{source.number}",
        base_version_id=base_version_id,
    )
    await session.commit()
    return restored


Assigned = tuple[WorkflowEnvironment, WorkflowVersion]


async def list_environments(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID
) -> dict[WorkflowEnv, Assigned]:
    await get_workflow(session, access, workflow_id)
    return await repository.list_environments(session, workflow_id)


def _require_may_assign(access: Access, env: WorkflowEnv) -> None:
    if env is WorkflowEnv.PRODUCTION and not has_permission(
        access.role, Permission.PRODUCTION_PROMOTE
    ):
        raise ForbiddenError(
            f"Your role cannot perform {Permission.PRODUCTION_PROMOTE}", code="auth.forbidden"
        )


async def assign_environment(
    session: AsyncSession,
    access: Access,
    workflow_id: uuid.UUID,
    env: WorkflowEnv,
    version_id: uuid.UUID,
) -> Assigned:
    """Run ``version_id`` in ``env`` from now on; executions already started keep theirs."""
    _require_may_assign(access, env)
    workflow = await _lock_workflow(session, access, workflow_id)
    version = await _version(session, workflow.id, version_id)
    environment = await session.get(WorkflowEnvironment, (workflow.id, env))
    if environment is None:
        environment = WorkflowEnvironment(workflow_id=workflow.id, env=env)
        session.add(environment)
    environment.version_id = version.id
    environment.updated_by = access.actor_id
    await session.commit()
    await session.refresh(environment)
    logger.info(
        "workflow_environment_assigned",
        workflow_id=str(workflow_id),
        env=env,
        branch=version.branch,
        version=version.number,
    )
    return environment, version


async def clear_environment(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, env: WorkflowEnv
) -> None:
    """Assign nothing to ``env``; without a production version triggers run the active one."""
    _require_may_assign(access, env)
    workflow = await _lock_workflow(session, access, workflow_id)
    environment = await session.get(WorkflowEnvironment, (workflow.id, env))
    if environment is not None:
        await session.delete(environment)
    await session.commit()
    logger.info("workflow_environment_cleared", workflow_id=str(workflow_id), env=env)


async def environment_version(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, env: WorkflowEnv
) -> WorkflowVersion:
    assigned = (await list_environments(session, access, workflow_id)).get(env)
    if assigned is None:
        raise ConflictError(
            f"No version is assigned to {env}", code="workflow_environment.not_assigned"
        )
    return assigned[1]
