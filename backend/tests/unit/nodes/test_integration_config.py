"""The parts of the PostgreSQL and Redis nodes that need no server."""

import datetime as dt
import decimal
import uuid
from typing import Any

import pytest

from flowcore.modules.nodes.builtin.integration.postgres import to_json
from flowcore.modules.nodes.builtin.integration.redis_node import RedisConfig, RedisNode

ID = uuid.UUID("6a2f41a3-c54c-fce8-32d2-0324e1c32e22")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (True, True),
        (decimal.Decimal("1.50"), "1.50"),
        (dt.datetime(2026, 12, 23, 9, 30, tzinfo=dt.UTC), "2026-12-23T09:30:00+00:00"),
        (dt.time(9, 30), "09:30:00"),
        (dt.timedelta(minutes=2), 120.0),
        (ID, str(ID)),
        (memoryview(b"\x01\x02"), "AQI="),
        ([decimal.Decimal(1), (ID,)], ["1", [str(ID)]]),
        ({"at": dt.date(2026, 12, 23)}, {"at": "2026-12-23"}),
        (range(2), "range(0, 2)"),  # an unknown type, e.g. a PostgreSQL range
    ],
)
def test_database_values_become_json(value: Any, expected: Any) -> None:
    assert to_json(value) == expected


@pytest.mark.parametrize(
    ("config", "issues"),
    [
        ({"operation": "get"}, []),
        ({"operation": "set", "value": 1, "ttl_seconds": 5}, []),
        ({"operation": "lpush"}, [("config.value_required", ("value",))]),
        ({"operation": "incr", "ttl_seconds": 5}, [("config.invalid_value", ("ttl_seconds",))]),
    ],
)
def test_redis_options_must_fit_the_operation(config: dict[str, Any], issues: list[Any]) -> None:
    node = RedisNode(RedisConfig.model_validate({"host": "redis", "key": "k", **config}))
    assert [(issue.code, issue.path) for issue in node.validate()] == issues
