"""Dependencies that authorize a request inside one workspace.

Usage::

    CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]

    @router.get("/workspaces/{workspace_id}/workflows")
    async def list_workflows(access: CanRead) -> ...:
        ...  # every query filters by access.workspace.id
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

import structlog
from fastapi import Depends, Path
from fastapi.security import APIKeyHeader

from flowcore.core.deps import SessionDep, SettingsDep
from flowcore.modules.auth.deps import BearerCredentials
from flowcore.modules.workspaces import service
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.service import Access

api_key_scheme = APIKeyHeader(
    name="X-API-Key", auto_error=False, description="Workspace API key: fc_<prefix>_<secret>"
)
ApiKeyCredentials = Annotated[str | None, Depends(api_key_scheme)]

AccessDependency = Callable[..., Awaitable[Access]]


async def _authorize(
    workspace_id: uuid.UUID,
    permission: Permission,
    allow_api_key: bool,
    session: SessionDep,
    settings: SettingsDep,
    bearer: BearerCredentials,
    api_key: ApiKeyCredentials,
) -> Access:
    access = await service.resolve_access(
        session,
        settings,
        workspace_id=workspace_id,
        permission=permission,
        bearer_token=bearer.credentials if bearer else None,
        api_key=api_key,
        allow_api_key=allow_api_key,
    )
    structlog.contextvars.bind_contextvars(workspace_id=str(workspace_id))
    return access


def require(permission: Permission, *, allow_api_key: bool = True) -> AccessDependency:
    """Workspace taken from the ``{workspace_id}`` path parameter."""

    async def dependency(
        workspace_id: Annotated[uuid.UUID, Path()],
        session: SessionDep,
        settings: SettingsDep,
        bearer: BearerCredentials,
        api_key: ApiKeyCredentials,
    ) -> Access:
        return await _authorize(
            workspace_id, permission, allow_api_key, session, settings, bearer, api_key
        )

    return dependency
