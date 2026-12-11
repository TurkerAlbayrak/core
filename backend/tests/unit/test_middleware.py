import json
import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from flowcore.config import Settings
from flowcore.core.context import request_id_var
from flowcore.core.logging import get_logger
from flowcore.main import create_app


@pytest.fixture
def json_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"log_json": True})


def build_app(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/test/context")
    async def context() -> dict[str, str | None]:
        get_logger("test").info("inside_request")
        return {"request_id": request_id_var.get()}

    return app


@pytest.fixture
def request_client(json_settings: Settings) -> Iterator[TestClient]:
    with TestClient(build_app(json_settings)) as client:
        yield client


def test_generates_request_id(request_client: TestClient) -> None:
    response = request_client.get("/test/context")

    request_id = response.headers["X-Request-ID"]
    assert uuid.UUID(hex=request_id).version == 7
    assert response.json() == {"request_id": request_id}


def test_reuses_valid_incoming_request_id(request_client: TestClient) -> None:
    response = request_client.get("/test/context", headers={"X-Request-ID": "lb-42.abc_DEF"})

    assert response.headers["X-Request-ID"] == "lb-42.abc_DEF"
    assert response.json() == {"request_id": "lb-42.abc_DEF"}


@pytest.mark.parametrize("bad", ["has space", "x" * 129, "a;b=c", "<script>"])
def test_replaces_unsafe_incoming_request_id(request_client: TestClient, bad: str) -> None:
    response = request_client.get("/test/context", headers={"X-Request-ID": bad})

    assert response.headers["X-Request-ID"] != bad
    assert uuid.UUID(hex=response.headers["X-Request-ID"]).version == 7


def test_request_id_is_added_to_logs_and_cleared_after(
    json_settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    # Built inside the test so the log handler writes to capsys' stdout.
    with TestClient(build_app(json_settings)) as client:
        response = client.get("/test/context")

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    event = next(line for line in lines if line["event"] == "inside_request")
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert request_id_var.get() is None


def test_health_also_returns_request_id(request_client: TestClient) -> None:
    assert request_client.get("/health").headers["X-Request-ID"]
