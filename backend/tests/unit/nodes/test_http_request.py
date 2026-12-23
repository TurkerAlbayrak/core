import asyncio
import json
import uuid
from collections.abc import Callable, Coroutine
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError

from flowcore.modules.nodes.base import ErrorKind, NodeContext, NodeError, NodeTimeoutError
from flowcore.modules.nodes.builtin.integration.http_request import (
    HttpRequestConfig,
    HttpRequestNode,
    HttpStatusError,
)

CTX = NodeContext(node_id="fetch")
Handler = (
    Callable[[httpx2.Request], httpx2.Response]
    | Callable[[httpx2.Request], Coroutine[None, None, httpx2.Response]]
)


def node(handler: Handler, **config: Any) -> HttpRequestNode:
    return HttpRequestNode(
        HttpRequestConfig.model_validate({"url": "https://api.example.com/orders"} | config),
        transport=httpx2.MockTransport(handler),
    )


async def test_get_returns_status_headers_and_json_body() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"orders": [1, 2]})

    result = await node(
        handler, headers={"X-Trace": "abc"}, query={"page": 2, "open": True}
    ).execute(CTX, [{}])

    [item] = result.outputs["main"]
    assert item["status"] == 200
    assert item["body"] == {"orders": [1, 2]}
    assert item["headers"]["content-type"] == "application/json"
    assert seen[0].method == "GET"
    assert seen[0].headers["X-Trace"] == "abc"
    assert seen[0].url.params["page"] == "2"
    assert result.metadata["url"].startswith("https://api.example.com/orders?")


async def test_the_idempotency_key_is_sent_only_when_asked_for() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200)

    ctx = NodeContext(node_id="charge", execution_id=uuid.UUID(int=7), attempt=2)
    await node(handler, method="POST").execute(ctx, [])
    await node(handler, method="POST", idempotency_header="Idempotency-Key").execute(ctx, [])
    await node(
        handler,
        method="POST",
        idempotency_header="Idempotency-Key",
        headers={"idempotency-key": "order-1042"},
    ).execute(ctx, [])

    assert "Idempotency-Key" not in seen[0].headers
    assert seen[1].headers["Idempotency-Key"] == f"{uuid.UUID(int=7)}:charge:2"
    assert seen[2].headers["Idempotency-Key"] == "order-1042"  # the user's own key wins


@pytest.mark.parametrize(
    ("url", "query", "expected"),
    [
        ("https://api.example.com/orders?x=1", {}, "x=1"),
        ("https://api.example.com/orders?x=1&page=1", {"page": 2}, "x=1&page=2"),
        ("https://api.example.com/orders", {"open": True}, "open=true"),
    ],
)
async def test_query_is_merged_into_the_url(url: str, query: dict[str, Any], expected: str) -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200)

    await node(handler, url=url, query=query).execute(CTX, [])

    assert seen[0].url.query.decode() == expected


async def test_post_sends_the_body_as_json() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {"name": "Ada"}
        return httpx2.Response(201, text="created")

    result = await node(handler, method="POST", body={"name": "Ada"}).execute(CTX, [])

    assert result.outputs["main"][0]["body"] == "created"


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx2.Response(204), None),
        (httpx2.Response(200, text="{bad", headers={"content-type": "application/json"}), "{bad"),
    ],
)
async def test_body_decoding(response: httpx2.Response, expected: Any) -> None:
    result = await node(lambda _: response).execute(CTX, [])

    assert result.outputs["main"][0]["body"] == expected


@pytest.mark.parametrize(
    ("status", "kind"),
    [(404, ErrorKind.PERMANENT), (429, ErrorKind.TRANSIENT), (503, ErrorKind.TRANSIENT)],
)
async def test_error_status_fails_with_a_classified_error(status: int, kind: ErrorKind) -> None:
    http = node(lambda _: httpx2.Response(status))

    with pytest.raises(HttpStatusError) as caught:
        await http.execute(CTX, [])

    assert caught.value.status == status
    assert http.classify_error(caught.value) is kind


async def test_error_status_can_be_returned_as_output() -> None:
    result = await node(lambda _: httpx2.Response(404), fail_on_error_status=False).execute(CTX, [])

    assert result.outputs["main"][0]["status"] == 404


async def test_oversized_responses_are_rejected() -> None:
    http = node(lambda _: httpx2.Response(200, content=b"x" * 50), max_response_bytes=10)

    with pytest.raises(NodeError, match="larger than 10 bytes"):
        await http.execute(CTX, [])


@pytest.mark.parametrize(
    "exc", [httpx2.ConnectError("refused"), httpx2.ReadTimeout("slow")], ids=["connect", "read"]
)
async def test_network_errors_are_transient(exc: Exception) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise exc

    http = node(handler)

    with pytest.raises(httpx2.TransportError) as caught:
        await http.execute(CTX, [])

    assert http.classify_error(caught.value) is ErrorKind.TRANSIENT


def test_url_may_be_an_expression() -> None:
    config = HttpRequestConfig(url="{{ $node.lookup.output.url }}")

    assert config.url.startswith("{{")


def test_validate_rejects_a_body_on_get() -> None:
    http = node(lambda _: httpx2.Response(200), body={"x": 1})

    assert [i.code for i in http.validate()] == ["config.body_not_allowed"]
    assert node(lambda _: httpx2.Response(200), method="PUT", body=[1]).validate() == []


@pytest.mark.parametrize(
    "config",
    [
        {"url": "ftp://example.com"},
        {"url": "https://example.com", "method": "TRACE"},
        {"url": "https://example.com", "timeout_seconds": 0},
        {},
    ],
)
def test_config_schema(config: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        HttpRequestNode.from_config(config)


def test_node_timeout_follows_the_configured_request_timeout() -> None:
    assert node(lambda _: httpx2.Response(200), timeout_seconds=120).default_timeout() == 125
    assert node(lambda _: httpx2.Response(200)).default_timeout() == (
        HttpRequestNode.default_timeout_seconds
    )


async def test_a_request_timeout_above_the_class_default_is_not_cut_short(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Scaled down: a class default of 10 ms stands for 60 s, a request taking 50 ms for
    # one that a 120 s timeout_seconds allows.
    monkeypatch.setattr(HttpRequestNode, "default_timeout_seconds", 0.01)

    async def slow(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(0.05)
        return httpx2.Response(200, json={"ok": True})

    fetch = node(slow, timeout_seconds=1)
    result = await fetch.run(CTX, [])

    assert result.outputs["main"][0]["body"] == {"ok": True}
    with pytest.raises(NodeTimeoutError):  # a node-level limit still wins
        await fetch.run(CTX, [], timeout_seconds=0.01)
