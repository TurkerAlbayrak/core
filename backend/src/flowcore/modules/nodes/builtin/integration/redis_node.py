"""Redis: one command against a Redis server the workflow names.

Supported operations: ``get``, ``set`` (with an optional TTL), ``delete``, ``incr``,
``lpush``, ``rpop`` and ``publish`` (``key`` is the channel). Values that are not text
are stored as JSON; ``parse_json`` reads them back.

The host goes through the SSRF guard (egress.py) and the connection goes to the checked
address, so TLS checks the certificate chain but not the server name. Like the PostgreSQL node,
the password is part of the config until encrypted credentials arrive (Day 21).
"""

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from redis import exceptions as redis_errors
from redis.asyncio import Redis

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.builtin.integration.egress import (
    EgressPolicy,
    checked_address,
    default_policy,
)

Operation = Literal["get", "set", "delete", "incr", "lpush", "rpop", "publish"]
_NEEDS_VALUE = frozenset({"set", "lpush", "publish"})
_TIMEOUT_MARGIN_SECONDS = 5


class RedisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=6379, ge=1, le=65535)
    db: int = Field(default=0, ge=0, le=15)
    username: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, max_length=1000)
    tls: bool = False
    operation: Operation
    key: str = Field(min_length=1, max_length=1024)
    value: Any = None
    ttl_seconds: int | None = Field(default=None, ge=1, le=31_536_000, description="For set")
    parse_json: bool = Field(default=False, description="Decode values read as JSON")
    timeout_seconds: float = Field(default=10, gt=0, le=60)


def _encode(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, allow_nan=False)


class RedisNode(Node[RedisConfig]):
    type = "integration.redis"
    category = NodeCategory.INTEGRATION
    title = "Redis"
    description = "Runs one Redis command: get, set, delete, incr, lpush, rpop or publish."
    config_model = RedisConfig
    default_timeout_seconds = 10 + _TIMEOUT_MARGIN_SECONDS
    max_concurrency = 20

    def __init__(self, config: RedisConfig, *, policy: EgressPolicy | None = None) -> None:
        super().__init__(config)
        self._policy = policy  # tests allow the local server

    def default_timeout(self) -> float:
        return self.config.timeout_seconds + _TIMEOUT_MARGIN_SECONDS

    def validate(self) -> list[ValidationIssue]:
        config = self.config
        issues = []
        if config.operation in _NEEDS_VALUE and config.value is None:
            message = f"{config.operation} needs a value"
            issues.append(ValidationIssue("config.value_required", message, ("value",)))
        if config.ttl_seconds is not None and config.operation != "set":
            message = "ttl_seconds only applies to set"
            issues.append(ValidationIssue("config.invalid_value", message, ("ttl_seconds",)))
        return issues

    def classify_error(self, exc: Exception) -> ErrorKind:
        if isinstance(exc, redis_errors.AuthenticationError | redis_errors.ResponseError):
            return ErrorKind.PERMANENT
        if isinstance(exc, redis_errors.ConnectionError | redis_errors.TimeoutError):
            return ErrorKind.TRANSIENT
        return super().classify_error(exc)

    def _decode(self, value: Any) -> Any:
        if not isinstance(value, str) or not self.config.parse_json:
            return value
        try:
            return json.loads(value)
        except ValueError:
            return value

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        address = await checked_address(config.host, config.port, self._policy or default_policy())
        client = Redis(
            host=address,
            port=config.port,
            db=config.db,
            username=config.username,
            password=config.password,
            ssl=config.tls,
            ssl_check_hostname=False,  # connected by address, see the module docstring
            ssl_cert_reqs="required",
            socket_timeout=config.timeout_seconds,
            socket_connect_timeout=config.timeout_seconds,
            decode_responses=True,
        )
        key = config.key
        try:
            match config.operation:
                case "get":
                    result: Any = self._decode(await client.get(key))
                case "set":
                    result = await client.set(key, _encode(config.value), ex=config.ttl_seconds)
                case "delete":
                    result = await client.delete(key)
                case "incr":
                    result = await client.incr(key)
                case "lpush":
                    result = await client.lpush(key, _encode(config.value))
                case "rpop":
                    result = self._decode(await client.rpop(key))
                case "publish":
                    result = await client.publish(key, _encode(config.value))
        finally:
            await client.aclose()
        return NodeResult.main([{"key": key, "operation": config.operation, "result": result}])
