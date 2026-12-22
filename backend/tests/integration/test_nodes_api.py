"""Node catalog endpoints."""

from collections.abc import Callable

import pytest
from httpx2 import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from flowcore.models import User
from flowcore.modules.nodes.builtin import BUILTIN_NODES
from tests.factories import make_api_key, make_user, make_workspace

pytestmark = pytest.mark.integration

AuthHeaders = Callable[[User], dict[str, str]]


@pytest.fixture
async def headers(session: AsyncSession, auth_headers: AuthHeaders) -> dict[str, str]:
    return auth_headers(await make_user(session))


async def test_lists_every_builtin_node_with_its_schemas(
    api_client: AsyncClient, headers: dict[str, str]
) -> None:
    response = await api_client.get("/api/v1/nodes", headers=headers)

    assert response.status_code == 200
    nodes = {node["type"]: node for node in response.json()["data"]}
    assert set(nodes) == {node.type for node in BUILTIN_NODES}
    if_node = nodes["logic.if"]
    assert if_node["category"] == "logic"
    assert if_node["output_ports"] == ["true", "false"]
    assert "conditions" in if_node["config_schema"]["properties"]
    assert nodes["trigger.manual"]["input_ports"] == []
    assert nodes["integration.http_request"]["output_schema"]["required"] == [
        "status",
        "headers",
        "body",
    ]
    assert nodes["data.transform"]["output_schema"] is None
    assert nodes["logic.switch"]["dynamic_outputs"] is True
    assert nodes["logic.if"]["dynamic_outputs"] is False


async def test_filters_by_category(api_client: AsyncClient, headers: dict[str, str]) -> None:
    response = await api_client.get("/api/v1/nodes?category=trigger", headers=headers)

    assert [node["type"] for node in response.json()["data"]] == ["trigger.event", "trigger.manual"]


async def test_gets_one_node_type(api_client: AsyncClient, headers: dict[str, str]) -> None:
    response = await api_client.get("/api/v1/nodes/integration.http_request", headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["title"] == "HTTP Request"


async def test_unknown_node_type_is_404(api_client: AsyncClient, headers: dict[str, str]) -> None:
    response = await api_client.get("/api/v1/nodes/data.nope", headers=headers)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node.unknown_type"


async def test_api_keys_can_read_the_catalog(
    api_client: AsyncClient, session: AsyncSession
) -> None:
    _, raw_key = await make_api_key(session, await make_workspace(session))

    response = await api_client.get("/api/v1/nodes", headers={"X-API-Key": raw_key})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer not-a-token"}, {"X-API-Key": "fc_bad_key"}],
    ids=["anonymous", "bad-token", "bad-key"],
)
async def test_catalog_requires_authentication(
    api_client: AsyncClient, headers: dict[str, str]
) -> None:
    response = await api_client.get("/api/v1/nodes", headers=headers)

    assert response.status_code == 401
