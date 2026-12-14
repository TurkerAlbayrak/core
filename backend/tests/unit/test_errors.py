from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from flowcore.config import Settings
from flowcore.core.errors import (
    ConflictError,
    ErrorDetail,
    NotFoundError,
    UnauthorizedError,
    UnprocessableError,
)
from flowcore.main import create_app


class Item(BaseModel):
    name: str
    quantity: int


def build_app(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/test/not-found")
    async def not_found() -> None:
        raise NotFoundError

    @app.get("/test/conflict")
    async def conflict() -> None:
        raise ConflictError(
            "Version changed",
            code="version.conflict",
            details=[ErrorDetail(message="expected 3", loc=["body", "version"])],
        )

    @app.get("/test/unauthorized")
    async def unauthorized() -> None:
        raise UnauthorizedError(code="auth.token_expired")

    @app.post("/test/items")
    async def create_item(item: Item) -> Item:
        return item

    @app.get("/test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internal detail")

    return app


@pytest.fixture
def error_client(settings: Settings) -> Iterator[TestClient]:
    # The 500 handler returns a response; the test client must not re-raise the error.
    with TestClient(build_app(settings), raise_server_exceptions=False) as client:
        yield client


def test_app_error_uses_standard_body(error_client: TestClient) -> None:
    response = error_client.get("/test/not-found")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "resource.not_found",
            "message": "Resource not found",
            "details": [],
            "request_id": response.headers["X-Request-ID"],
        }
    }


def test_app_error_carries_custom_code_and_details(error_client: TestClient) -> None:
    response = error_client.get("/test/conflict")

    error = response.json()["error"]
    assert response.status_code == 409
    assert error["code"] == "version.conflict"
    assert error["message"] == "Version changed"
    assert error["details"] == [{"message": "expected 3", "loc": ["body", "version"], "type": None}]


def test_validation_error_lists_fields(error_client: TestClient) -> None:
    response = error_client.post("/test/items", json={"name": "x", "quantity": "many"})

    error = response.json()["error"]
    assert response.status_code == 422
    assert error["code"] == "request.validation_failed"
    assert [detail["loc"] for detail in error["details"]] == [["body", "quantity"]]
    assert error["details"][0]["type"] == "int_parsing"


def test_unknown_route_uses_standard_body(error_client: TestClient) -> None:
    response = error_client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "resource.not_found"


def test_wrong_method_keeps_allow_header(error_client: TestClient) -> None:
    response = error_client.delete("/test/items")

    assert response.status_code == 405
    assert response.json()["error"]["code"] == "request.method_not_allowed"
    assert response.headers["allow"] == "POST"


def test_unexpected_error_hides_details_but_keeps_request_id(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    # Built inside the test so the log handler writes to capsys' stdout.
    with TestClient(build_app(settings), raise_server_exceptions=False) as client:
        response = client.get("/test/crash", headers={"X-Request-ID": "trace-123"})

    error = response.json()["error"]
    assert response.status_code == 500
    assert error == {
        "code": "internal",
        "message": "Internal server error",
        "details": [],
        "request_id": "trace-123",
    }
    assert response.headers["X-Request-ID"] == "trace-123"
    assert "secret internal detail" not in response.text
    logged = capsys.readouterr().out
    assert "unhandled_error" in logged
    assert "trace-123" in logged
    assert "secret internal detail" in logged


def test_unauthorized_names_the_auth_scheme(error_client: TestClient) -> None:
    response = error_client.get("/test/unauthorized")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "auth.token_expired"


def test_unprocessable_error_is_422_with_details(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/test/unprocessable")
    async def unprocessable() -> None:
        raise UnprocessableError(
            code="workflow.invalid_definition",
            details=[ErrorDetail(message="cycle", loc=["definition", "edges"], type="cycle")],
        )

    with TestClient(app) as client:
        response = client.get("/test/unprocessable")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "workflow.invalid_definition"
    assert error["message"] == "The request content is not valid"
    assert error["details"] == [
        {"message": "cycle", "loc": ["definition", "edges"], "type": "cycle"}
    ]
