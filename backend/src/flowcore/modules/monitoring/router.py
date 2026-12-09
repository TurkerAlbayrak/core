"""System probes used by container orchestrators and load balancers."""

from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from flowcore import __version__
from flowcore.core.health import CheckStatus, run_checks

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]


@router.get("/health")
async def health() -> HealthResponse:
    """Liveness: the process is up and serving requests. Never touches dependencies."""
    return HealthResponse(status="ok", version=__version__)


@router.get(
    "/ready",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def ready(request: Request, response: Response) -> ReadinessResponse:
    """Readiness: database and Redis are reachable."""
    report = await run_checks(
        request.app.state.readiness_checks,
        timeout_seconds=request.app.state.settings.dependency_timeout_seconds,
    )
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ready" if report.ready else "not_ready", checks=report.checks)
