"""Readiness checks for external dependencies."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from flowcore.core.logging import get_logger

Check = Callable[[], Awaitable[None]]
CheckStatus = Literal["ok", "error"]

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    checks: dict[str, CheckStatus]

    @property
    def ready(self) -> bool:
        return all(status == "ok" for status in self.checks.values())


async def run_checks(checks: Mapping[str, Check], *, timeout_seconds: float) -> ReadinessReport:
    """Run all checks concurrently; a check fails if it raises or exceeds the timeout."""

    async def run(name: str, check: Check) -> tuple[str, CheckStatus]:
        try:
            await asyncio.wait_for(check(), timeout=timeout_seconds)
        except Exception as exc:
            logger.warning("readiness_check_failed", check=name, error=repr(exc))
            return name, "error"
        return name, "ok"

    results = await asyncio.gather(*(run(name, check) for name, check in checks.items()))
    return ReadinessReport(checks=dict(results))
