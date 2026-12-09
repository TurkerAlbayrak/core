import asyncio

from fastapi import FastAPI
from fastapi.testclient import TestClient

from flowcore import __version__
from flowcore.core.health import run_checks


async def _ok() -> None:
    return None


async def _fail() -> None:
    raise ConnectionError("unreachable")


async def _slow() -> None:
    await asyncio.sleep(1)


def test_health_returns_ok_without_dependencies(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_ready_returns_200_when_all_checks_pass(app: FastAPI, client: TestClient) -> None:
    app.state.readiness_checks = {"database": _ok, "redis": _ok}

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "redis": "ok"}}


def test_ready_returns_503_when_a_check_fails(app: FastAPI, client: TestClient) -> None:
    app.state.readiness_checks = {"database": _ok, "redis": _fail}

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "checks": {"database": "ok", "redis": "error"},
    }


async def test_run_checks_marks_slow_check_as_failed() -> None:
    report = await run_checks({"slow": _slow, "fast": _ok}, timeout_seconds=0.05)

    assert report.checks == {"slow": "error", "fast": "ok"}
    assert report.ready is False


async def test_run_checks_with_no_checks_is_ready() -> None:
    report = await run_checks({}, timeout_seconds=0.05)

    assert report.ready is True
