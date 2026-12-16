"""Helpers that insert valid rows with sensible defaults; override only what a test needs."""

import hashlib
import json
import secrets
from itertools import count
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.security import generate_secret, hash_secret
from flowcore.models import (
    ApiKey,
    Execution,
    NodeRun,
    User,
    Workflow,
    WorkflowVersion,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)
from flowcore.modules.executions.models import TriggerType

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


async def make_member(
    session: AsyncSession, workspace: Workspace, role: WorkspaceRole, user: User | None = None
) -> User:
    """Add ``user`` (a new one by default) to ``workspace`` with ``role``."""
    user = user or await make_user(session)
    session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=role))
    await session.flush()
    return user


async def make_api_key(
    session: AsyncSession,
    workspace: Workspace,
    role: WorkspaceRole = WorkspaceRole.EDITOR,
    **overrides: Any,
) -> tuple[ApiKey, str]:
    """A stored key and its plaintext ``fc_<prefix>_<secret>`` form."""
    prefix = secrets.token_hex(4)
    raw_key = f"fc_{prefix}_{generate_secret()}"
    values: dict[str, Any] = {
        "workspace_id": workspace.id,
        "name": "test key",
        "prefix": prefix,
        "key_hash": hash_secret(raw_key),
        "role": role,
    }
    key = ApiKey(**(values | overrides))
    session.add(key)
    await session.flush()
    return key, raw_key


async def make_execution(
    session: AsyncSession, version: WorkflowVersion, workspace: Workspace, **overrides: Any
) -> Execution:
    values: dict[str, Any] = {
        "workspace_id": workspace.id,
        "workflow_id": version.workflow_id,
        "workflow_version_id": version.id,
        "trigger_type": TriggerType.MANUAL,
    }
    execution = Execution(**(values | overrides))
    session.add(execution)
    await session.flush()
    return execution


async def make_node_run(
    session: AsyncSession, execution: Execution, node_id: str = "start", **overrides: Any
) -> NodeRun:
    run = NodeRun(**({"execution_id": execution.id, "node_id": node_id} | overrides))
    session.add(run)
    await session.flush()
    return run
