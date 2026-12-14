"""Node catalog: every registered node type with its ports and JSON Schemas."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from flowcore.core.deps import SessionDep, SettingsDep
from flowcore.core.errors import UnauthorizedError
from flowcore.core.responses import Envelope
from flowcore.modules.auth import service as auth_service
from flowcore.modules.auth.deps import BearerCredentials
from flowcore.modules.nodes.base import NodeCategory
from flowcore.modules.nodes.registry import NodeRegistry, get_registry
from flowcore.modules.nodes.schemas import NodeTypeOut
from flowcore.modules.workspaces import service as workspaces_service
from flowcore.modules.workspaces.deps import ApiKeyCredentials


async def authenticated(
    session: SessionDep,
    settings: SettingsDep,
    bearer: BearerCredentials,
    api_key: ApiKeyCredentials,
) -> None:
    """The catalog belongs to no workspace: any signed-in user or valid API key may read it."""
    if api_key is not None:
        await workspaces_service.authenticate_api_key(session, api_key)
    elif bearer is not None:
        await auth_service.authenticate_access_token(session, settings, bearer.credentials)
    else:
        raise UnauthorizedError


router = APIRouter(prefix="/api/v1/nodes", tags=["nodes"], dependencies=[Depends(authenticated)])
RegistryDep = Annotated[NodeRegistry, Depends(get_registry)]


@router.get("")
async def list_node_types(
    registry: RegistryDep, category: Annotated[NodeCategory | None, Query()] = None
) -> Envelope[list[NodeTypeOut]]:
    nodes = [n for n in registry.all() if category is None or n.category == category]
    return Envelope(data=[NodeTypeOut.from_node(n) for n in nodes])


@router.get("/{node_type}")
async def get_node_type(
    registry: RegistryDep, node_type: Annotated[str, Path(max_length=100)]
) -> Envelope[NodeTypeOut]:
    return Envelope(data=NodeTypeOut.from_node(registry.require(node_type)))
