"""Webhooks: signed HTTP requests that start a workflow (06-api.md, Trigger).

The caller sends ``X-FlowCore-Timestamp: <epoch seconds>`` and ``X-FlowCore-Signature:
sha256=<hex>``, the HMAC-SHA256 of ``{timestamp}.{raw body}`` under the webhook's secret.
A request older than :data:`MAX_AGE_SECONDS` is refused, so a captured one cannot be sent
again later. The body, a JSON object (or nothing), becomes the run payload. An
``Idempotency-Key`` header makes redeliveries of the same event return the first execution
instead of starting another.
"""

import json
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.core.errors import AppError, ConflictError, NotFoundError, UnprocessableError
from flowcore.core.logging import get_logger
from flowcore.core.security import generate_secret, signature_matches
from flowcore.modules.executions.data import contains_nul
from flowcore.modules.executions.models import Execution, TriggerType
from flowcore.modules.executions.service import record_execution
from flowcore.modules.triggers.models import Webhook
from flowcore.modules.triggers.service import runnable_version
from flowcore.modules.workflows import service as workflows
from flowcore.modules.workspaces.service import Access

logger = get_logger(__name__)

# Larger bodies are refused before they are read into memory twice.
MAX_BODY_BYTES = 1024 * 1024
# How far a request's timestamp may be from this server's clock, in either direction.
MAX_AGE_SECONDS = 300


class InvalidSignatureError(AppError):
    status_code = status.HTTP_401_UNAUTHORIZED
    code = "webhook.invalid_signature"
    message = "Missing or invalid X-FlowCore-Signature or X-FlowCore-Timestamp"


def _not_found() -> NotFoundError:
    return NotFoundError("Webhook not found", code="webhook.not_found")


async def list_webhooks(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID
) -> Sequence[Webhook]:
    await workflows.get_workflow(session, access, workflow_id)
    result = await session.scalars(
        select(Webhook).where(Webhook.workflow_id == workflow_id).order_by(Webhook.id)
    )
    return result.all()


async def create_webhook(session: AsyncSession, access: Access, workflow_id: uuid.UUID) -> Webhook:
    """A new webhook; its secret is readable from the returned object only."""
    await workflows.get_workflow(session, access, workflow_id)
    webhook = Webhook(
        workspace_id=access.workspace.id,
        workflow_id=workflow_id,
        path_token=generate_secret(24),
        secret=generate_secret(32),
        created_by=access.actor_id,
    )
    session.add(webhook)
    await session.commit()
    await session.refresh(webhook)
    logger.info("webhook_created", webhook_id=str(webhook.id), workflow_id=str(workflow_id))
    return webhook


async def delete_webhook(
    session: AsyncSession, access: Access, workflow_id: uuid.UUID, webhook_id: uuid.UUID
) -> None:
    await workflows.get_workflow(session, access, workflow_id)
    webhook = await session.get(Webhook, webhook_id)
    if webhook is None or webhook.workflow_id != workflow_id:
        raise _not_found()
    await session.delete(webhook)
    await session.commit()
    logger.info("webhook_deleted", webhook_id=str(webhook_id))


def _is_authentic(
    webhook: Webhook, body: bytes, timestamp: str | None, signature: str | None
) -> bool:
    if signature is None or timestamp is None:
        return False
    if not (timestamp.isascii() and timestamp.isdigit() and len(timestamp) <= 12):
        return False
    sent_at = int(timestamp)
    if abs(time.time() - sent_at) > MAX_AGE_SECONDS:
        return False
    return signature_matches(webhook.secret, body, sent_at, signature)


def _payload(body: bytes) -> dict[str, Any]:
    if not body.strip():
        return {}
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise UnprocessableError("Body is not valid JSON", code="webhook.invalid_body") from exc
    if not isinstance(payload, dict):
        raise UnprocessableError("Body must be a JSON object", code="webhook.invalid_body")
    if contains_nul(payload):
        raise UnprocessableError(
            "Body must not contain NUL characters", code="webhook.invalid_body"
        )
    return payload


async def receive(
    session: AsyncSession,
    path_token: str,
    body: bytes,
    *,
    timestamp: str | None,
    signature: str | None,
    idempotency_key: str | None,
) -> tuple[Execution, bool]:
    """Check the signature and record an execution; ``True`` if it is new."""
    webhook = await session.scalar(select(Webhook).where(Webhook.path_token == path_token))
    if webhook is None or not webhook.enabled:
        raise _not_found()
    if not _is_authentic(webhook, body, timestamp, signature):
        logger.warning("webhook_signature_rejected", webhook_id=str(webhook.id))
        raise InvalidSignatureError
    payload = _payload(body)
    version = await runnable_version(session, webhook.workflow_id)
    if version is None:
        raise ConflictError("The workflow is not active", code="workflow.inactive")
    webhook.last_triggered_at = datetime.now(UTC)
    return await record_execution(
        session,
        version,
        workspace_id=webhook.workspace_id,
        trigger_type=TriggerType.WEBHOOK,
        payload=payload,
        idempotency_key=(
            f"webhook:{webhook.id}:{idempotency_key}" if idempotency_key is not None else None
        ),
    )
