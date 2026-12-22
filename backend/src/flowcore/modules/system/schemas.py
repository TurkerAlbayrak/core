"""Responses of the system endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class WorkerOut(BaseModel):
    id: str
    role: str | None
    pool: str | None
    status: Literal["online", "offline"]
    last_seen: datetime
    version: str | None
    concurrency: int | None
    in_flight: int | None
    cpu_percent: float | None
    memory_bytes: int | None


class GroupOut(BaseModel):
    name: str
    consumers: int
    pending: int
    waiting: int | None
    oldest_pending_age_ms: int | None
    oldest_waiting_age_ms: int | None


class StreamOut(BaseModel):
    stream: str
    length: int
    groups: list[GroupOut]


class DelayedOut(BaseModel):
    key: str
    size: int
    next_due_in_ms: int | None


class QueuesOut(BaseModel):
    streams: list[StreamOut]
    delayed: DelayedOut
