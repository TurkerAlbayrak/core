"""Role-based access control: what each workspace role may do.

Mirrors the role matrix in docs/architecture/06-api.md. Endpoints check a permission,
never a role name, so changing what a role may do is a one-line change here.
"""

from enum import StrEnum

from flowcore.modules.workspaces.models import WorkspaceRole


class Permission(StrEnum):
    WORKSPACE_READ = "workspace.read"
    WORKSPACE_MANAGE = "workspace.manage"  # settings, deletion
    MEMBERS_MANAGE = "members.manage"
    API_KEYS_MANAGE = "api_keys.manage"
    WORKFLOWS_WRITE = "workflows.write"  # create, edit, run
    APPROVALS_DECIDE = "approvals.decide"
    PRODUCTION_PROMOTE = "production.promote"
    DEAD_LETTERS_MANAGE = "dead_letters.manage"  # list, requeue and close


_ALL_ROLES = frozenset(WorkspaceRole)

ROLE_PERMISSIONS: dict[Permission, frozenset[WorkspaceRole]] = {
    Permission.WORKSPACE_READ: _ALL_ROLES,
    Permission.WORKSPACE_MANAGE: frozenset({WorkspaceRole.OWNER}),
    Permission.MEMBERS_MANAGE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.API_KEYS_MANAGE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.WORKFLOWS_WRITE: frozenset(
        {WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.EDITOR}
    ),
    Permission.APPROVALS_DECIDE: frozenset(
        {WorkspaceRole.OWNER, WorkspaceRole.ADMIN, WorkspaceRole.APPROVER}
    ),
    Permission.PRODUCTION_PROMOTE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
    Permission.DEAD_LETTERS_MANAGE: frozenset({WorkspaceRole.OWNER, WorkspaceRole.ADMIN}),
}


def has_permission(role: WorkspaceRole, permission: Permission) -> bool:
    return role in ROLE_PERMISSIONS[permission]
