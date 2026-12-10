"""Helpers that insert valid rows with sensible defaults; override only what a test needs."""

import hashlib
import json
from itertools import count
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import (
    User,
    Workflow,
    WorkflowVersion,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)

_sequence = count(1)


async def make_user(session: AsyncSession, **overrides: Any) -> User:
    n = next(_sequence)
    values: dict[str, Any] = {
        "email": f"user{n}@example.com",
        "password_hash": "not-a-real-hash",
        "display_name": f"User {n}",
    }
    user = User(**(values | overrides))
    session.add(user)
    await session.flush()
    return user


async def make_workspace(
    session: AsyncSession, *, owner: User | None = None, **overrides: Any
) -> Workspace:
    n = next(_sequence)
    workspace = Workspace(**({"name": f"Workspace {n}", "slug": f"workspace-{n}"} | overrides))
    session.add(workspace)
    await session.flush()
    if owner is not None:
        session.add(
            WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.OWNER)
        )
        await session.flush()
    return workspace


async def make_workflow(
    session: AsyncSession,
    workspace: Workspace,
    *,
    definition: dict[str, Any] | None = None,
    **overrides: Any,
) -> tuple[Workflow, WorkflowVersion]:
    """A workflow with its first version set as active."""
    n = next(_sequence)
    workflow = Workflow(**({"workspace_id": workspace.id, "name": f"Workflow {n}"} | overrides))
    session.add(workflow)
    await session.flush()

    definition = definition if definition is not None else {"nodes": [], "edges": []}
    checksum = hashlib.sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest()
    version = WorkflowVersion(
        workflow_id=workflow.id, number=1, definition=definition, checksum=checksum
    )
    session.add(version)
    await session.flush()

    workflow.active_version_id = version.id
    await session.flush()
    return workflow, version
