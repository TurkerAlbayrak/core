"""Import every module's models so ``Base.metadata`` is complete.

Used by Alembic and the test suite; application code imports models from their own module.
"""

from flowcore.core.db import Base
from flowcore.modules.auth.models import User
from flowcore.modules.workflows.models import Workflow, WorkflowVersion
from flowcore.modules.workspaces.models import Workspace, WorkspaceMember, WorkspaceRole

__all__ = [
    "Base",
    "User",
    "Workflow",
    "WorkflowVersion",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceRole",
]
