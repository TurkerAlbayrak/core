"""Import every module's models so ``Base.metadata`` is complete.

Used by Alembic and the test suite; application code imports models from their own module.
"""

from flowcore.core.db import Base
from flowcore.modules.auth.models import RefreshToken, User
from flowcore.modules.executions.models import Approval, DeadLetter, Execution, NodeRun
from flowcore.modules.triggers.models import Schedule, Webhook
from flowcore.modules.workflows.models import Workflow, WorkflowEnvironment, WorkflowVersion
from flowcore.modules.workspaces.models import ApiKey, Workspace, WorkspaceMember, WorkspaceRole

__all__ = [
    "ApiKey",
    "Approval",
    "Base",
    "DeadLetter",
    "Execution",
    "NodeRun",
    "RefreshToken",
    "Schedule",
    "User",
    "Webhook",
    "Workflow",
    "WorkflowEnvironment",
    "WorkflowVersion",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceRole",
]
