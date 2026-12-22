"""Application settings loaded from environment variables."""

from enum import StrEnum
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, IPvAnyNetwork, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_JWT_SECRET = "dev-only-insecure-jwt-secret-change-me"  # noqa: S105
_MIN_JWT_SECRET_LENGTH = 32


class ExecutionMode(StrEnum):
    IN_PROCESS = "in_process"  # the API runs nodes itself; nothing else to start
    QUEUE = "queue"  # nodes run on worker processes (python -m flowcore.worker)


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

    # How executions run (docs/architecture/05-worker-queue.md). Workers always use the
    # queue; the API must be set to "queue" too for them to receive anything.
    execution_mode: ExecutionMode = ExecutionMode.IN_PROCESS
    queue_prefix: str = Field(default="fc", min_length=1, description="Prefix of Redis keys")
    worker_concurrency: int = Field(default=10, gt=0, description="Node tasks per worker")
    worker_pool: Literal["default", "long"] = Field(
        default="default",
        description="Which tasks a worker runs: the high and default lanes, or long-running nodes",
    )
    worker_shutdown_grace_seconds: float = Field(
        default=30, ge=0, description="How long running nodes may finish on shutdown"
    )

    # ADR-0009: short-lived JWT access tokens, rotating opaque refresh tokens.
    jwt_secret: SecretStr = SecretStr(_DEV_JWT_SECRET)
    access_token_ttl_seconds: int = Field(default=15 * 60, gt=0)
    refresh_token_ttl_seconds: int = Field(default=14 * 24 * 60 * 60, gt=0)

    # Nodes that open network connections (HTTP Request, PostgreSQL, Redis, SMTP) only
    # reach public internet addresses. Networks listed here are reachable too, e.g.
    # '["127.0.0.1/32"]' for a local test server. The name predates the other nodes.
    http_node_allowed_networks: list[IPvAnyNetwork] = Field(default_factory=list)

    @model_validator(mode="after")
    def _require_real_secret_in_production(self) -> Self:
        if self.environment is Environment.PRODUCTION:
            secret = self.jwt_secret.get_secret_value()
            if secret == _DEV_JWT_SECRET or len(secret) < _MIN_JWT_SECRET_LENGTH:
                raise ValueError(
                    f"FLOWCORE_JWT_SECRET must be set to at least "
                    f"{_MIN_JWT_SECRET_LENGTH} characters in production"
                )
        return self

    @property
    def use_json_logs(self) -> bool:
        if self.log_json is not None:
            return self.log_json
        return self.environment is not Environment.LOCAL


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
