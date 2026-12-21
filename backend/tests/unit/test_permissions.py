import pytest

from flowcore.modules.workspaces.models import WorkspaceRole
from flowcore.modules.workspaces.permissions import ROLE_PERMISSIONS, Permission, has_permission
from flowcore.modules.workspaces.service import _slugify

OWNER, ADMIN, EDITOR, VIEWER, APPROVER = (
    WorkspaceRole.OWNER,
    WorkspaceRole.ADMIN,
    WorkspaceRole.EDITOR,
    WorkspaceRole.VIEWER,
    WorkspaceRole.APPROVER,
)

# The role matrix of docs/architecture/06-api.md, written out independently.
EXPECTED = {
    Permission.WORKSPACE_READ: {OWNER, ADMIN, EDITOR, VIEWER, APPROVER},
    Permission.WORKSPACE_MANAGE: {OWNER},
    Permission.MEMBERS_MANAGE: {OWNER, ADMIN},
    Permission.API_KEYS_MANAGE: {OWNER, ADMIN},
    Permission.WORKFLOWS_WRITE: {OWNER, ADMIN, EDITOR},
    Permission.APPROVALS_DECIDE: {OWNER, ADMIN, APPROVER},
    Permission.PRODUCTION_PROMOTE: {OWNER, ADMIN},
    Permission.DEAD_LETTERS_MANAGE: {OWNER, ADMIN},
}


def test_every_permission_is_mapped() -> None:
    assert set(ROLE_PERMISSIONS) == set(Permission)


@pytest.mark.parametrize("permission", list(Permission))
@pytest.mark.parametrize("role", list(WorkspaceRole))
def test_matrix(role: WorkspaceRole, permission: Permission) -> None:
    assert has_permission(role, permission) is (role in EXPECTED[permission])


@pytest.mark.parametrize(
    ("name", "base"),
    [
        ("Acme Ops", "acme-ops"),
        ("  Çok  Güzel I\u015f\u0131k!! ", "cok-guzel-isik"),
        ("!!!", "workspace"),
        ("a" * 60, "a" * 40),
    ],
)
def test_slugify(name: str, base: str) -> None:
    slug = _slugify(name)

    prefix, _, suffix = slug.rpartition("-")
    assert prefix == base
    assert len(suffix) == 6
