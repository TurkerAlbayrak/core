"""PostgreSQL and Redis nodes against real servers on this machine."""

import ipaddress
import uuid
from typing import Any

import pytest
from sqlalchemy import make_url

from flowcore.config import Environment, Settings
from flowcore.modules.nodes.base import ErrorKind, Item, NodeContext
from flowcore.modules.nodes.builtin.integration.egress import EgressPolicy
from flowcore.modules.nodes.builtin.integration.postgres import PostgresConfig, PostgresNode
from flowcore.modules.nodes.builtin.integration.redis_node import RedisConfig, RedisNode

pytestmark = pytest.mark.integration

CTX = NodeContext(node_id="n")
LOCAL = EgressPolicy((ipaddress.ip_network("127.0.0.0/8"),))


def ipv4(host: str | None) -> str:
    # CI names its services "localhost", which may resolve to ::1 first.
    return "127.0.0.1" if host in (None, "localhost") else host


# --- PostgreSQL -----------------------------------------------------------------------


@pytest.fixture
def pg(database_url: str) -> dict[str, Any]:
    url = make_url(database_url)
    return {
        "host": ipv4(url.host),
        "port": url.port or 5432,
        "database": url.database,
        "user": url.username,
        "password": url.password or "",
        "ssl": "disable",
    }


async def run_sql(pg: dict[str, Any], query: str, **config: Any) -> list[Item]:
    node = PostgresNode(
        PostgresConfig.model_validate({**pg, "query": query, **config}), policy=LOCAL
    )
    return (await node.run(CTX, [{}])).outputs["main"]


async def test_postgres_rows_become_json_items(pg: dict[str, Any]) -> None:
    query = (
        "select n, $1::text as label, 1.50::numeric as price, '\\x0102'::bytea as raw,"
        " date '2026-12-17' as day, '6a2f41a3-c54c-fce8-32d2-0324e1c32e22'::uuid as id"
        " from generate_series(1, 2) as n"
    )
    rows = await run_sql(pg, query, params=["x"])
    assert rows[1] == {
        "n": 2,
        "label": "x",
        "price": "1.50",
        "raw": "AQI=",
        "day": "2026-12-17",
        "id": "6a2f41a3-c54c-fce8-32d2-0324e1c32e22",
    }


async def test_postgres_execute_mode_returns_the_status(pg: dict[str, Any]) -> None:
    # The test database is recreated for every test session, so a fixed name is safe.
    await run_sql(pg, "create table node_test_items (id int, name text)", mode="execute")
    try:
        insert = "insert into node_test_items values ($1, $2), ($3, $4)"
        status = await run_sql(pg, insert, mode="execute", params=[1, "a", 2, "b"])
        assert status == [{"status": "INSERT 0 2"}]
        rows = await run_sql(pg, "select name from node_test_items order by id")
        assert rows == [{"name": "a"}, {"name": "b"}]
    finally:
        await run_sql(pg, "drop table node_test_items", mode="execute")


@pytest.mark.parametrize(
    ("query", "config", "kind", "message"),
    [
        ("selec 1", {}, ErrorKind.USER, "syntax error"),
        (
            "create table nope (id int)",
            {"read_only": True, "mode": "execute"},
            ErrorKind.PERMANENT,
            "read-only",
        ),
        ("select * from generate_series(1, 3)", {"max_rows": 2}, ErrorKind.USER, "max_rows"),
    ],
)
async def test_postgres_errors_are_classified(
    pg: dict[str, Any], query: str, config: dict[str, Any], kind: ErrorKind, message: str
) -> None:
    node = PostgresNode(
        PostgresConfig.model_validate({**pg, "query": query, **config}), policy=LOCAL
    )
    with pytest.raises(Exception, match=message) as caught:
        await node.run(CTX, [{}])
    assert node.classify_error(caught.value) is kind


# --- Redis ----------------------------------------------------------------------------


@pytest.fixture
def redis_server() -> dict[str, Any]:
    url = make_url(Settings(environment=Environment.TEST).redis_url)
    return {"host": ipv4(url.host), "port": url.port or 6379}


async def redis(server: dict[str, Any], operation: str, key: str, **config: Any) -> Any:
    raw = {**server, "operation": operation, "key": key, **config}
    node = RedisNode(RedisConfig.model_validate(raw), policy=LOCAL)
    (item,) = (await node.run(CTX, [{}])).outputs["main"]
    return item["result"]


async def test_redis_commands(redis_server: dict[str, Any]) -> None:
    key = f"flowcore:test:{uuid.uuid4().hex}"
    try:
        assert await redis(redis_server, "set", key, value={"a": [1]}, ttl_seconds=60) is True
        assert await redis(redis_server, "get", key) == '{"a": [1]}'
        assert await redis(redis_server, "get", key, parse_json=True) == {"a": [1]}
        assert await redis(redis_server, "delete", key) == 1
        assert await redis(redis_server, "get", key) is None
        assert await redis(redis_server, "incr", key) == 1
        assert await redis(redis_server, "incr", key) == 2
        await redis(redis_server, "delete", key)
        assert await redis(redis_server, "lpush", key, value="first") == 1
        assert await redis(redis_server, "lpush", key, value="second") == 2
        assert await redis(redis_server, "rpop", key) == "first"
        assert await redis(redis_server, "publish", key, value="hi") == 0  # no subscribers
    finally:
        await redis(redis_server, "delete", key)


async def test_redis_wrong_type_is_permanent(redis_server: dict[str, Any]) -> None:
    key = f"flowcore:test:{uuid.uuid4().hex}"
    await redis(redis_server, "lpush", key, value="x")
    try:
        node = RedisNode(RedisConfig(**redis_server, operation="incr", key=key), policy=LOCAL)
        with pytest.raises(Exception, match="WRONGTYPE") as caught:
            await node.run(CTX, [{}])
        assert node.classify_error(caught.value) is ErrorKind.PERMANENT
    finally:
        await redis(redis_server, "delete", key)
