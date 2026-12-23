"""The whole backend as it is deployed: API, worker and scheduler, driven only over HTTP."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient

from flowcore import main as main_module
from flowcore import scheduler as scheduler_module
from flowcore import worker as worker_module
from flowcore.config import Environment, ExecutionMode, Settings, get_settings
from flowcore.core.security import sign
from flowcore.main import create_app
from tests.engine import Sessions, edge, node

pytestmark = pytest.mark.integration


class PaymentService:
    """An HTTP service that answers 503 while ``down`` and remembers what it was sent."""

    def __init__(self) -> None:
        self.down = True
        self.keys: list[str] = []
        self.bodies: list[Any] = []

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        headers = dict(
            line.lower().split(": ", 1) for line in head.split("\r\n")[1:] if ": " in line
        )
        body = await reader.readexactly(int(headers.get("content-length", 0)))
        self.keys.append(headers["idempotency-key"])
        self.bodies.append(json.loads(body))
        status = "503 Service Unavailable" if self.down else "200 OK"
        answer = b'{"paid": true}'
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(answer)}\r\nConnection: close\r\n\r\n".encode()
            + answer
        )
        await writer.drain()
        writer.close()


@pytest.fixture
async def payments() -> AsyncIterator[tuple[PaymentService, int]]:
    service = PaymentService()
    server = await asyncio.start_server(service.handle, "127.0.0.1", 0)
    async with server:
        yield service, server.sockets[0].getsockname()[1]


@pytest.fixture
def local_services(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Let nodes, which read the process-wide settings, connect to this machine."""
    monkeypatch.setenv("FLOWCORE_HTTP_NODE_ALLOWED_NETWORKS", '["127.0.0.0/8"]')
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def api(
    database_url: str,
    key_prefix: str,
    committing_sessions: Sessions,
    local_services: None,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    """A client of the API, with a worker and a scheduler running next to it."""
    monkeypatch.setattr(main_module, "QUEUE_BLOCK_MS", 50)
    monkeypatch.setattr(worker_module, "QUEUE_BLOCK_MS", 50)
    monkeypatch.setattr(scheduler_module, "DELAYED_INTERVAL_SECONDS", 0.02)
    settings = Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_url=database_url,
        execution_mode=ExecutionMode.QUEUE,
        queue_prefix=key_prefix,
        worker_shutdown_grace_seconds=1,
    )
    app = create_app(settings)
    stop = asyncio.Event()
    processes = [
        asyncio.create_task(worker_module.serve(settings, stop)),
        asyncio.create_task(scheduler_module.serve(settings, stop)),
    ]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield client
        stop.set()
        await asyncio.wait_for(asyncio.gather(*processes), timeout=10)


def data(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()["data"]


async def finished(api: AsyncClient, url: str) -> Any:
    for _ in range(500):
        execution = data(await api.get(url))
        if execution["status"] in ("succeeded", "failed", "cancelled"):
            return execution
        await asyncio.sleep(0.02)
    raise AssertionError("The execution did not finish within 10 s")


async def test_webhook_to_distributed_run_to_retries_to_dlq_and_back(
    api: AsyncClient, payments: tuple[PaymentService, int]
) -> None:
    service, port = payments
    account = {
        "email": "ada@example.com",
        "password": "correct horse battery",
        "display_name": "Ada",
    }
    data(await api.post("/api/v1/auth/register", json=account), 201)
    token = data(await api.post("/api/v1/auth/login", json=account))
    api.headers["Authorization"] = f"Bearer {token['access_token']}"
    workspace = data(await api.post("/api/v1/workspaces", json={"name": "Shop"}), 201)
    base = f"/api/v1/workspaces/{workspace['workspace']['id']}"

    charge = {
        "method": "POST",
        "url": f"http://127.0.0.1:{port}/charges",
        "body": {"order": "{{ $input.item.order }}"},
        "idempotency_header": "Idempotency-Key",
    }
    definition = {
        "nodes": [
            node("start", "trigger.manual"),
            node(
                "charge",
                "integration.http_request",
                charge,
                retry={"max_attempts": 2, "backoff": "fixed", "delay_seconds": 0.05},
            ),
            node("done", "data.transform", {"set": {"shipped": True}}),
        ],
        "edges": [edge("start", "charge"), edge("charge", "done")],
    }
    created = await api.post(
        f"{base}/workflows", json={"name": "Checkout", "definition": definition}
    )
    workflow = f"{base}/workflows/{data(created, 201)['id']}"
    data(await api.patch(workflow, json={"is_active": True}))
    hook = data(await api.post(f"{workflow}/webhooks"), 201)

    # The payment service is down: both attempts fail and the task is dead-lettered.
    body = b'{"order": 42}'
    now = int(time.time())
    signature = {
        "X-FlowCore-Timestamp": str(now),
        "X-FlowCore-Signature": sign(hook["secret"], body, now),
    }
    accepted = data(await api.post(hook["path"], content=body, headers=signature), 202)
    execution_url = f"{base}/executions/{accepted['execution_id']}"
    execution = await finished(api, execution_url)
    assert (execution["status"], execution["trigger_type"]) == ("failed", "webhook")
    [letter] = data(await api.get(f"{base}/dlq"))
    assert (letter["node_id"], letter["attempt"]) == ("charge", 2)
    assert letter["error"]["message"] == "HTTP 503"

    # It is back: requeuing finishes the same execution from where it stopped.
    service.down = False
    data(await api.post(f"{base}/dlq/{letter['id']}/requeue"), 202)
    execution = await finished(api, execution_url)
    assert execution["status"] == "succeeded", execution["error"]
    runs = data(await api.get(f"{execution_url}/nodes"))
    assert [(run["node_id"], run["attempt"], run["status"]) for run in runs] == [
        ("start", 1, "succeeded"),
        ("charge", 1, "failed"),
        ("done", 1, "skipped"),
        ("charge", 2, "failed"),
        ("charge", 3, "succeeded"),
        ("done", 2, "succeeded"),
    ]
    assert service.bodies == [{"order": 42}] * 3
    assert service.keys == [f"{accepted['execution_id']}:charge:{n}" for n in (1, 2, 3)]
    assert data(await api.get(f"{base}/dlq")) == []
