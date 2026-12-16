"""Standard success envelope: ``{"data": ..., "meta": {...}}``."""

from pydantic import BaseModel, Field


class Meta(BaseModel):
    next_cursor: str | None = None


class Envelope[T](BaseModel):
    data: T
    meta: Meta = Field(default_factory=Meta)
