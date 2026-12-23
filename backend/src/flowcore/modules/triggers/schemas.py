"""Requests and responses of the trigger endpoints."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from flowcore.modules.executions.data import contains_nul

Cron = Annotated[
    str,
    Field(
        min_length=9,
        max_length=120,
        description="Five fields: minute hour day-of-month month day-of-week",
        examples=["0 9 * * 1-5"],
    ),
]
TimeZone = Annotated[
    str, Field(min_length=1, max_length=64, description="IANA name", examples=["Europe/Istanbul"])
]


def _storable(value: dict[str, Any] | None) -> dict[str, Any] | None:
    # Valid JSON, but PostgreSQL jsonb refuses it.
    if value is not None and contains_nul(value):
        raise ValueError("must not contain NUL characters")
    return value


class ScheduleCreate(BaseModel):
    cron: Cron
    timezone: TimeZone = "UTC"
    input: dict[str, Any] = Field(
        default_factory=dict, description="Run payload; `scheduled_at` is added to it"
    )
    enabled: bool = True

    _check_input = field_validator("input")(_storable)


class ScheduleUpdate(BaseModel):
    cron: Cron | None = None
    timezone: TimeZone | None = None
    input: dict[str, Any] | None = None
    enabled: bool | None = None

    _check_input = field_validator("input")(_storable)


class ScheduleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    cron: str
    timezone: str
    input: dict[str, Any]
    enabled: bool
    next_run_at: datetime
    last_run_at: datetime | None
    created_at: datetime


class WebhookOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workflow_id: uuid.UUID
    path: str = Field(description="Where to POST, relative to the API's base URL")
    enabled: bool
    last_triggered_at: datetime | None
    created_at: datetime


class WebhookCreatedOut(WebhookOut):
    secret: str = Field(description="HMAC-SHA256 key for X-FlowCore-Signature; shown only once")


class WebhookAccepted(BaseModel):
    execution_id: uuid.UUID
