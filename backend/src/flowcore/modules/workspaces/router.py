"""Current user, workspaces, members and API keys."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status

from flowcore.core.deps import CursorDep, SessionDep
from flowcore.core.responses import Envelope, Meta
from flowcore.modules.auth.deps import CurrentUser
from flowcore.modules.workspaces import service
from flowcore.modules.workspaces.deps import require
from flowcore.modules.workspaces.models import WorkspaceRole
from flowcore.modules.workspaces.permissions import Permission
from flowcore.modules.workspaces.schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    MemberCreate,
    MemberOut,
    MembershipOut,
    MemberUpdate,
    MeOut,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspaceUpdate,
)
from flowcore.modules.workspaces.service import Access, Member

router = APIRouter(prefix="/api/v1")

# Managing people, keys and the workspace itself always needs a person, never a key.
CanRead = Annotated[Access, Depends(require(Permission.WORKSPACE_READ))]
CanManageWorkspace = Annotated[
    Access, Depends(require(Permission.WORKSPACE_MANAGE, allow_api_key=False))
]
CanManageMembers = Annotated[
    Access, Depends(require(Permission.MEMBERS_MANAGE, allow_api_key=False))
]
CanManageApiKeys = Annotated[
    Access, Depends(require(Permission.API_KEYS_MANAGE, allow_api_key=False))
]


def _member_out(member: Member) -> MemberOut:
    return MemberOut(
        user_id=member.user.id,
        email=member.user.email,
        display_name=member.user.display_name,
        role=member.role,
        joined_at=member.joined_at,
    )


# --- Me --------------------------------------------------------------------------------


@router.get("/me", tags=["auth"])
async def me(user: CurrentUser, session: SessionDep) -> Envelope[MeOut]:
    """The signed-in user and every workspace they belong to."""
    memberships = await service.list_memberships(session, user)
    return Envelope(
        data=MeOut(
            id=user.id,
            email=user.email,
            display_name=user.display_name,
            memberships=[
                MembershipOut(workspace=WorkspaceOut.model_validate(workspace), role=role)
                for workspace, role in memberships
            ],
        )
    )


# --- Workspaces ------------------------------------------------------------------------


@router.get("/workspaces", tags=["workspaces"])
async def list_workspaces(
    user: CurrentUser, session: SessionDep, page: CursorDep
) -> Envelope[list[MembershipOut]]:
    result, roles = await service.list_workspaces(session, user, page)
    return Envelope(
        data=[
            MembershipOut(workspace=WorkspaceOut.model_validate(w), role=roles[w.id])
            for w in result.items
        ],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.post("/workspaces", status_code=status.HTTP_201_CREATED, tags=["workspaces"])
async def create_workspace(
    body: WorkspaceCreate, user: CurrentUser, session: SessionDep
) -> Envelope[MembershipOut]:
    """Create a workspace; the caller becomes its owner."""
    workspace = await service.create_workspace(session, user, name=body.name, slug=body.slug)
    return Envelope(
        data=MembershipOut(
            workspace=WorkspaceOut.model_validate(workspace), role=WorkspaceRole.OWNER
        )
    )


@router.get("/workspaces/{workspace_id}", tags=["workspaces"])
async def get_workspace(access: CanRead) -> Envelope[MembershipOut]:
    return Envelope(
        data=MembershipOut(
            workspace=WorkspaceOut.model_validate(access.workspace), role=access.role
        )
    )


@router.patch("/workspaces/{workspace_id}", tags=["workspaces"])
async def update_workspace(
    body: WorkspaceUpdate, access: CanManageWorkspace, session: SessionDep
) -> Envelope[WorkspaceOut]:
    workspace = await service.update_workspace(
        session, access, name=body.name, concurrency_limit=body.concurrency_limit
    )
    return Envelope(data=WorkspaceOut.model_validate(workspace))


@router.delete(
    "/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["workspaces"]
)
async def delete_workspace(access: CanManageWorkspace, session: SessionDep) -> None:
    await service.delete_workspace(session, access)


# --- Members ---------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/members", tags=["members"])
async def list_members(
    access: CanRead, session: SessionDep, page: CursorDep
) -> Envelope[list[MemberOut]]:
    members, next_cursor = await service.list_members(session, access, page)
    return Envelope(data=[_member_out(m) for m in members], meta=Meta(next_cursor=next_cursor))


@router.post(
    "/workspaces/{workspace_id}/members", status_code=status.HTTP_201_CREATED, tags=["members"]
)
async def add_member(
    body: MemberCreate, access: CanManageMembers, session: SessionDep
) -> Envelope[MemberOut]:
    """Add a registered user by email. Only owners can add another owner."""
    member = await service.add_member(session, access, email=body.email, role=body.role)
    return Envelope(data=_member_out(member))


@router.patch("/workspaces/{workspace_id}/members/{user_id}", tags=["members"])
async def change_member_role(
    user_id: uuid.UUID, body: MemberUpdate, access: CanManageMembers, session: SessionDep
) -> Envelope[MemberOut]:
    member = await service.change_member_role(session, access, user_id=user_id, role=body.role)
    return Envelope(data=_member_out(member))


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["members"],
)
async def remove_member(user_id: uuid.UUID, access: CanManageMembers, session: SessionDep) -> None:
    await service.remove_member(session, access, user_id=user_id)


# --- API keys --------------------------------------------------------------------------


@router.get("/workspaces/{workspace_id}/api-keys", tags=["api-keys"])
async def list_api_keys(
    access: CanManageApiKeys, session: SessionDep, page: CursorDep
) -> Envelope[list[ApiKeyOut]]:
    result = await service.list_api_keys(session, access, page)
    return Envelope(
        data=[ApiKeyOut.model_validate(key) for key in result.items],
        meta=Meta(next_cursor=result.next_cursor),
    )


@router.post(
    "/workspaces/{workspace_id}/api-keys", status_code=status.HTTP_201_CREATED, tags=["api-keys"]
)
async def create_api_key(
    body: ApiKeyCreate, access: CanManageApiKeys, session: SessionDep
) -> Envelope[ApiKeyCreated]:
    """Create a key for the workspace. The key is returned only once."""
    key, raw_key = await service.create_api_key(
        session, access, name=body.name, role=WorkspaceRole(body.role), expires_at=body.expires_at
    )
    return Envelope(data=ApiKeyCreated(**ApiKeyOut.model_validate(key).model_dump(), key=raw_key))


@router.delete(
    "/workspaces/{workspace_id}/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["api-keys"],
)
async def revoke_api_key(key_id: uuid.UUID, access: CanManageApiKeys, session: SessionDep) -> None:
    await service.revoke_api_key(session, access, key_id=key_id)
