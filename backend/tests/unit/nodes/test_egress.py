"""SSRF guard of the network nodes: where a connection may go and where it connects."""

import ipaddress
from typing import Any

import httpx2
import pytest

from flowcore.modules.nodes.base import ErrorKind, NodeContext, NodeError
from flowcore.modules.nodes.builtin.integration.egress import (
    EgressPolicy,
    GuardedTransport,
    checked_address,
)
from flowcore.modules.nodes.builtin.integration.http_request import (
    HttpRequestConfig,
    HttpRequestNode,
)
from flowcore.modules.nodes.registry import get_registry

CTX = NodeContext(node_id="fetch")
PUBLIC = "93.184.215.14"


class Upstream:
    """Stands in for the network: records what would have been sent where."""

    def __init__(self, response: httpx2.Response | None = None) -> None:
        self.requests: list[httpx2.Request] = []
        self.response = response or httpx2.Response(200, json={"ok": True})

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.response


def resolver(*answers: str) -> Any:
    async def resolve(host: str, port: int) -> list[str]:
        return list(answers)

    return resolve


def fetch(
    url: str,
    upstream: Upstream,
    *,
    answers: tuple[str, ...] = (PUBLIC,),
    allowed: tuple[str, ...] = (),
) -> HttpRequestNode:
    policy = EgressPolicy(tuple(ipaddress.ip_network(n) for n in allowed))
    transport = GuardedTransport(
        policy, inner=httpx2.MockTransport(upstream), resolver=resolver(*answers)
    )
    return HttpRequestNode(HttpRequestConfig(url=url), transport=transport)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://10.255.255.254:8080/",
        "http://192.168.1.1/",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/",
        "http://0.0.0.0/",
        "http://224.0.0.1/",
        "http://[::1]/",
        "http://[fe80::1]/",
        "http://[fc00::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://[::ffff:169.254.169.254]/",
    ],
)
async def test_internal_addresses_are_refused(url: str) -> None:
    upstream = Upstream()

    with pytest.raises(NodeError, match="not a public internet address") as caught:
        await fetch(url, upstream).execute(CTX, [])

    assert caught.value.kind is ErrorKind.PERMANENT
    assert upstream.requests == []


@pytest.mark.parametrize(
    "answers", [("10.0.0.5",), ("::1",), (PUBLIC, "127.0.0.1"), ("fe80::1%eth0",)]
)
async def test_a_name_that_resolves_inside_is_refused(answers: tuple[str, ...]) -> None:
    upstream = Upstream()

    with pytest.raises(NodeError, match=r"internal\.example\.com \(") as caught:
        await fetch("https://internal.example.com/", upstream, answers=answers).execute(CTX, [])

    assert caught.value.kind is ErrorKind.PERMANENT
    assert upstream.requests == []


async def test_connects_to_the_checked_address_under_the_original_name() -> None:
    upstream = Upstream()

    result = await fetch("https://api.example.com/orders", upstream).execute(CTX, [])

    (sent,) = upstream.requests
    assert sent.url == httpx2.URL(f"https://{PUBLIC}/orders")
    assert sent.headers["host"] == "api.example.com"
    assert sent.extensions["sni_hostname"] == "api.example.com"  # TLS checks the name
    assert result.outputs["main"][0]["status"] == 200
    assert result.metadata["url"] == "https://api.example.com/orders"


async def test_a_public_ipv6_literal_is_used_as_is() -> None:
    upstream = Upstream()

    await fetch("http://[2606:4700:4700::1111]/", upstream).execute(CTX, [])

    assert upstream.requests[0].url.host == "2606:4700:4700::1111"
    assert "sni_hostname" not in upstream.requests[0].extensions


async def test_allowed_networks_open_chosen_internal_addresses() -> None:
    upstream = Upstream()
    node = fetch("http://127.0.0.1:8000/hook", upstream, allowed=("127.0.0.1/32",))

    await node.execute(CTX, [])
    with pytest.raises(NodeError, match="not a public internet address"):
        await fetch("http://127.0.0.2/", Upstream(), allowed=("127.0.0.1/32",)).execute(CTX, [])

    assert upstream.requests[0].url == httpx2.URL("http://127.0.0.1:8000/hook")


async def test_redirects_are_not_followed() -> None:
    upstream = Upstream(httpx2.Response(302, headers={"location": "http://127.0.0.1/admin"}))

    result = await fetch("https://api.example.com/", upstream).execute(CTX, [])

    assert len(upstream.requests) == 1
    assert result.outputs["main"][0]["status"] == 302


async def test_a_name_that_does_not_resolve_is_a_transient_error() -> None:
    async def fail(host: str, port: int) -> list[str]:
        raise OSError("Name or service not known")

    transport = GuardedTransport(
        EgressPolicy(), inner=httpx2.MockTransport(Upstream()), resolver=fail
    )
    node = HttpRequestNode(HttpRequestConfig(url="https://nowhere.invalid/"), transport=transport)

    with pytest.raises(httpx2.ConnectError, match=r"Cannot resolve nowhere\.invalid") as caught:
        await node.execute(CTX, [])

    assert node.classify_error(caught.value) is ErrorKind.TRANSIENT


async def test_the_node_is_guarded_by_default() -> None:
    node = HttpRequestNode(HttpRequestConfig(url="http://169.254.169.254/latest/meta-data/"))

    with pytest.raises(NodeError, match="not a public internet address"):
        await node.execute(CTX, [])


# --- Other protocols ----------------------------------------------------------------


async def test_checked_address_returns_an_allowed_address() -> None:
    address = await checked_address(
        "db.example.com", 5432, EgressPolicy(), resolver=resolver(PUBLIC)
    )
    assert address == PUBLIC
    assert await checked_address(PUBLIC, 5432, EgressPolicy()) == PUBLIC


@pytest.mark.parametrize(
    ("host", "answers"),
    [("127.0.0.1", ()), ("db.example.com", (PUBLIC, "10.0.0.5")), ("::ffff:127.0.0.1", ())],
)
async def test_checked_address_refuses_internal_addresses(
    host: str, answers: tuple[str, ...]
) -> None:
    with pytest.raises(NodeError, match="not allowed") as caught:
        await checked_address(host, 6379, EgressPolicy(), resolver=resolver(*answers))
    assert caught.value.kind is ErrorKind.PERMANENT


async def test_checked_address_resolution_failures_are_transient() -> None:
    async def fail(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    for bad in (fail, resolver()):
        with pytest.raises(NodeError, match="Cannot resolve") as caught:
            await checked_address("nowhere.invalid", 25, EgressPolicy(), resolver=bad)
        assert caught.value.kind is ErrorKind.TRANSIENT


@pytest.mark.parametrize(
    ("node_type", "config"),
    [
        ("integration.postgres", {"database": "d", "user": "u", "query": "select 1"}),
        ("integration.redis", {"operation": "get", "key": "k"}),
        (
            "integration.smtp_email",
            {"from_address": "a@b.c", "to": ["d@e.f"], "subject": "s", "security": "none"},
        ),
    ],
)
async def test_network_nodes_are_guarded_by_default(node_type: str, config: dict[str, Any]) -> None:
    node = get_registry().require(node_type).from_config({"host": "127.0.0.1", **config})
    with pytest.raises(NodeError, match="not allowed"):
        await node.execute(CTX, [{}])
