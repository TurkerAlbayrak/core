"""Turns the status changes of an orchestrator transaction into live events."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import get_history
from sqlalchemy.orm.util import identity_key

from flowcore.modules.events.bus import LiveEvent
from flowcore.modules.executions.models import Execution, NodeRun
from flowcore.modules.executions.state import NodeRunStatus


class StatusChanges:
    """Collects every execution and node run whose status a session writes.

    Watching the session rather than each transition means no step of the orchestrator
    can forget to announce what it did.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._changed: dict[int, tuple[Execution, Execution | NodeRun]] = {}
        event.listen(session.sync_session, "before_flush", self._collect)

    def _collect(self, session: Session, *_: Any) -> None:
        for row in (*session.new, *session.dirty):
            if not isinstance(row, Execution | NodeRun):
                continue
            if not get_history(row, "status").has_changes():
                continue
            if isinstance(row, Execution):
                execution: Any = row
            else:
                execution = session.identity_map.get(identity_key(Execution, row.execution_id))
            if execution is not None:
                self._changed[id(row)] = (execution, row)

    def events(self) -> dict[uuid.UUID, list[LiveEvent]]:
        """By workspace, with each row's final status. Call it once the changes are committed."""
        now = datetime.now(UTC)
        events: dict[uuid.UUID, list[LiveEvent]] = {}
        for execution, row in self._changed.values():
            if row.status is NodeRunStatus.PENDING:
                continue  # planned: nothing has happened to the node yet
            live = LiveEvent(
                type=f"execution.{row.status}",
                execution_id=execution.id,
                workflow_id=execution.workflow_id,
                at=now,
            )
            if isinstance(row, NodeRun):
                live.type = f"node.{row.status}"
                live.node_id = row.node_id
                live.attempt = row.attempt
            events.setdefault(execution.workspace_id, []).append(live)
        return events
