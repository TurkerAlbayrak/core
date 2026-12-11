"""Application settings loaded from environment variables."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Runtime configuration. Every field maps to a ``FLOWCORE_``-prefixed variable."""

    model_config = SettingsConfigDict(
        env_prefix="FLOWCORE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL
    log_level: LogLevel = "INFO"
    log_json: bool | None = Field(
        default=None,
        description="Render logs as JSON. Defaults to true outside the local environment.",
    )

    database_url: str = "postgresql+asyncpg://flowcore:flowcore@127.0.0.1:5432/flowcore"
    redis_url: str = "redis://127.0.0.1:6379/0"
    dependency_timeout_seconds: float = Field(default=2.0, gt=0)

    @property
    def use_json_logs(self) -> bool:
        if self.log_json is not None:
            return self.log_json
        return self.environment is not Environment.LOCAL


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
