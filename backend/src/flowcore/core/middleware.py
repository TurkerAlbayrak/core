"""ASGI middleware."""

import re

import structlog
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from flowcore.core.context import request_id_var
from flowcore.core.db import new_id

REQUEST_ID_HEADER = "X-Request-ID"
# Accept ids from a trusted proxy, but never let arbitrary input into logs and headers.
_VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")


class RequestIdMiddleware:
    """Assign every HTTP request an id, expose it to logs and return it as a header.

    Written as plain ASGI rather than ``BaseHTTPMiddleware`` so it does not buffer
    responses or break contextvars propagation.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = Headers(scope=scope).get(REQUEST_ID_HEADER)
        if incoming and _VALID_REQUEST_ID.fullmatch(incoming):
            request_id = incoming
        else:
            request_id = new_id().hex
        # Also kept on request.state: the 500 handler runs outside this middleware,
        # after the contextvar below has been reset.
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        token = request_id_var.set(request_id)
        try:
            with structlog.contextvars.bound_contextvars(request_id=request_id):
                await self.app(scope, receive, send_with_request_id)
        finally:
            request_id_var.reset(token)
