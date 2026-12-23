"""PostgreSQL: runs one SQL statement against a database the workflow names.

``rows`` mode outputs every result row as an item; ``execute`` mode outputs one item with
the command status (``INSERT 0 3``). Values go in ``params`` and are sent separately from
the SQL (``$1``, ``$2``…), never spliced into it. ``read_only`` runs the statement in a
read-only transaction.

Rows are read through a cursor, a few at a time, and reading stops as soon as they exceed
``max_rows`` or ``max_result_bytes``: the server is chosen by the workflow's author, so
the worker must not buffer whatever it sends. The node then fails and the transaction is
rolled back. One single row is always read whole.

The host goes through the SSRF guard (egress.py) and the connection goes to the checked
address. TLS therefore cannot verify the server name: ``require`` encrypts without
verifying, like libpq's ``sslmode=require``.

Known gap: the password is part of the config, so it is stored with the workflow and the
node run. Encrypted credentials replace it on Day 21 (docs/ROADMAP.md).
"""

import base64
import datetime as dt
import decimal
import json
import uuid
from typing import Any, Literal

import asyncpg
from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
)
from flowcore.modules.nodes.builtin.integration.egress import (
    EgressPolicy,
    checked_address,
    default_policy,
)

_TIMEOUT_MARGIN_SECONDS = 5
# SQLSTATE classes worth a retry: connection exception, transaction rollback
# (serialization failure, deadlock), insufficient resources, operator intervention.
_TRANSIENT_STATES = ("08", "40", "53", "57")
_MAX_BATCH_ROWS = 500


class PostgresConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=63)
    user: str = Field(min_length=1, max_length=63)
    password: str = Field(default="", max_length=1000)
    ssl: Literal["disable", "prefer", "require"] = "prefer"
    query: str = Field(min_length=1, max_length=100_000)
    params: list[Any] = Field(default_factory=list, max_length=1000)
    mode: Literal["rows", "execute"] = "rows"
    read_only: bool = False
    max_rows: int = Field(default=1000, ge=1, le=100_000, description="Fail beyond this")
    max_result_bytes: int = Field(
        default=1_000_000, ge=1, le=10_000_000, description="Fail beyond this, as JSON"
    )
    timeout_seconds: float = Field(default=30, gt=0, le=300)


def to_json(value: Any) -> Any:
    """A database value as JSON: exact decimals as text, binary as base64."""
    match value:
        case None | bool() | int() | float() | str():
            return value
        case decimal.Decimal():
            return str(value)
        case dt.datetime() | dt.date() | dt.time():
            return value.isoformat()
        case dt.timedelta():
            return value.total_seconds()
        case uuid.UUID():
            return str(value)
        case bytes() | bytearray() | memoryview():
            return base64.b64encode(bytes(value)).decode()
        case list() | tuple():
            return [to_json(v) for v in value]
        case dict():
            return {str(k): to_json(v) for k, v in value.items()}
        case _:
            return str(value)


class PostgresNode(Node[PostgresConfig]):
    type = "integration.postgres"
    category = NodeCategory.INTEGRATION
    title = "PostgreSQL"
    description = "Runs a SQL statement and outputs the rows or the command status."
    config_model = PostgresConfig
    default_timeout_seconds = 30 + _TIMEOUT_MARGIN_SECONDS
    max_concurrency = 10

    def __init__(self, config: PostgresConfig, *, policy: EgressPolicy | None = None) -> None:
        super().__init__(config)
        self._policy = policy  # tests allow the local database

    def default_timeout(self) -> float:
        return self.config.timeout_seconds + _TIMEOUT_MARGIN_SECONDS

    def classify_error(self, exc: Exception) -> ErrorKind:
        if isinstance(exc, asyncpg.PostgresError):
            state = exc.sqlstate or ""
            if state.startswith(_TRANSIENT_STATES):
                return ErrorKind.TRANSIENT
            return ErrorKind.USER if state.startswith("42") else ErrorKind.PERMANENT
        if isinstance(exc, OSError | asyncpg.InterfaceError):
            return ErrorKind.TRANSIENT
        return super().classify_error(exc)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        address = await checked_address(config.host, config.port, self._policy or default_policy())
        connection = await asyncpg.connect(
            host=address,
            port=config.port,
            database=config.database,
            user=config.user,
            password=config.password,
            ssl=config.ssl,
            timeout=config.timeout_seconds,
            command_timeout=config.timeout_seconds,
            statement_cache_size=0,  # one statement per connection, nothing to reuse
        )
        try:
            async with connection.transaction(readonly=config.read_only):
                if config.mode == "execute":
                    status = await connection.execute(config.query, *config.params)
                    return NodeResult.main([{"status": status}])
                rows = await self._read_limited(connection)
        finally:
            await connection.close()
        return NodeResult.main(rows, rows=len(rows))

    async def _read_limited(self, connection: Any) -> list[Item]:
        config = self.config
        cursor = await connection.cursor(config.query, *config.params)
        rows: list[Item] = []
        size = largest = 0
        batch = 1
        # One row beyond max_rows is enough to know there are too many.
        while records := await cursor.fetch(min(batch, config.max_rows + 1 - len(rows))):
            for record in records:
                row = {key: to_json(value) for key, value in record.items()}
                row_size = len(json.dumps(row))
                size += row_size
                largest = max(largest, row_size)
                rows.append(row)
            if len(rows) > config.max_rows:
                raise NodeError(
                    f"Query returned more than max_rows ({config.max_rows}) rows",
                    kind=ErrorKind.USER,
                )
            if size > config.max_result_bytes:
                raise NodeError(
                    f"Query returned more than max_result_bytes ({config.max_result_bytes})",
                    kind=ErrorKind.USER,
                )
            # Grow slowly, and never ask for more rows of the largest size seen so far
            # than the remaining bytes allow.
            fitting = (config.max_result_bytes - size) // largest + 1
            batch = min(batch * 2, fitting, _MAX_BATCH_ROWS)
        return rows
