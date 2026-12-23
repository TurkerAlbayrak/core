"""HTTP Request: calls an external HTTP API and returns the response as one item.

Requests only reach public internet addresses; see ``egress.py`` for the SSRF guard.
"""

import json
from typing import Any, Literal

import httpx2
from pydantic import BaseModel, ConfigDict, Field

from flowcore.modules.nodes.base import (
    ErrorKind,
    Item,
    Node,
    NodeCategory,
    NodeContext,
    NodeError,
    NodeResult,
    ValidationIssue,
)
from flowcore.modules.nodes.builtin.integration.egress import GuardedTransport, default_policy

Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]
_NO_BODY: frozenset[str] = frozenset({"GET", "HEAD"})


_TIMEOUT_MARGIN_SECONDS = 5


class HttpRequestConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    method: Method = "GET"
    url: str = Field(
        pattern=r"^(https?://|\{\{)",
        max_length=2048,
        description="http(s) URL; may be built from an expression",
    )
    headers: dict[str, str] = Field(default_factory=dict)
    query: dict[str, str | int | float | bool] = Field(default_factory=dict)
    body: Any = Field(default=None, description="Sent as JSON")
    timeout_seconds: float = Field(
        default=30,
        gt=0,
        le=300,
        description=(
            "Request timeout. Without a node-level timeout_seconds the node may run 5 s "
            "longer; a node-level value is a hard limit and wins if it is shorter."
        ),
    )
    fail_on_error_status: bool = Field(
        default=True, description="Fail the node on 4xx/5xx instead of returning the response"
    )
    max_response_bytes: int = Field(default=1_000_000, ge=1, le=10_000_000)
    idempotency_header: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9-]+$",
        max_length=64,
        description=(
            "Header that carries the attempt's idempotency key (e.g. Idempotency-Key), so an "
            "API that deduplicates requests ignores a repeated delivery; not sent if unset"
        ),
    )


class HttpResponseItem(BaseModel):
    status: int
    headers: dict[str, str]
    body: Any


class HttpStatusError(NodeError):
    def __init__(self, status: int) -> None:
        # Rate limits and server errors may pass; other client errors will not.
        kind = ErrorKind.TRANSIENT if status == 429 or status >= 500 else ErrorKind.PERMANENT
        super().__init__(f"HTTP {status}", kind=kind)
        self.status = status


def _decode(content: bytes, content_type: str) -> Any:
    if not content:
        return None
    text = content.decode("utf-8", errors="replace")
    if "json" in content_type:
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def _headers(config: HttpRequestConfig, ctx: NodeContext) -> dict[str, str]:
    """The configured headers, plus the idempotency key unless they already set it."""
    headers = dict(config.headers)
    name = config.idempotency_header
    if name is not None and name.lower() not in {key.lower() for key in headers}:
        headers[name] = ctx.idempotency_key
    return headers


class HttpRequestNode(Node[HttpRequestConfig]):
    type = "integration.http_request"
    category = NodeCategory.INTEGRATION
    title = "HTTP Request"
    description = "Sends an HTTP request and outputs the status, headers and body."
    config_model = HttpRequestConfig
    output_model = HttpResponseItem
    # For the default config; default_timeout() follows the configured timeout_seconds.
    default_timeout_seconds = 30 + _TIMEOUT_MARGIN_SECONDS

    def __init__(
        self, config: HttpRequestConfig, *, transport: httpx2.AsyncBaseTransport | None = None
    ) -> None:
        super().__init__(config)
        self._transport = transport  # tests inject a mock transport

    def validate(self) -> list[ValidationIssue]:
        if self.config.method in _NO_BODY and self.config.body is not None:
            return [
                ValidationIssue(
                    code="config.body_not_allowed",
                    message=f"{self.config.method} requests cannot have a body",
                    path=("body",),
                )
            ]
        return []

    def default_timeout(self) -> float:
        # The client enforces timeout_seconds itself and fails with a clearer message;
        # the node-level limit only backs it up.
        return self.config.timeout_seconds + _TIMEOUT_MARGIN_SECONDS

    def classify_error(self, exc: Exception) -> ErrorKind:
        if isinstance(exc, httpx2.TimeoutException | httpx2.TransportError):
            return ErrorKind.TRANSIENT
        return super().classify_error(exc)

    async def execute(self, ctx: NodeContext, items: list[Item]) -> NodeResult:
        config = self.config
        transport = self._transport or GuardedTransport(default_policy())
        async with httpx2.AsyncClient(
            transport=transport,
            timeout=config.timeout_seconds,
            follow_redirects=False,  # a redirect could point inside; see egress.py
            trust_env=False,  # no proxy from the environment connects on our behalf
        ) as client:
            request = client.build_request(
                config.method,
                # params= would replace a query string already in the URL; merge instead.
                httpx2.URL(config.url).copy_merge_params(config.query),
                headers=_headers(config, ctx),
                json=config.body,
            )
            url = str(request.url)  # the guard rewrites the request to the checked address
            response = await client.send(request, stream=True)
            try:
                content = await self._read_limited(response)
            finally:
                await response.aclose()

        if config.fail_on_error_status and response.status_code >= 400:
            raise HttpStatusError(response.status_code)

        item = HttpResponseItem(
            status=response.status_code,
            headers=dict(response.headers),
            body=_decode(content, response.headers.get("content-type", "")),
        )
        return NodeResult.main([item.model_dump()], url=url)

    async def _read_limited(self, response: httpx2.Response) -> bytes:
        limit = self.config.max_response_bytes
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > limit:
                raise NodeError(f"Response is larger than {limit} bytes")
            chunks.append(chunk)
        return b"".join(chunks)
