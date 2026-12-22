"""Cron expressions: five fields, evaluated in an IANA time zone (cronsim).

Times go in and come out as aware UTC datetimes; the time zone only decides what
"09:00 on weekdays" means, including across daylight saving changes.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError


class InvalidScheduleError(ValueError):
    pass


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidScheduleError(f"Unknown time zone {name!r}") from exc


def next_run(cron: str, timezone: str, after: datetime) -> datetime:
    """The first time strictly after ``after`` at which ``cron`` fires."""
    local = after.astimezone(zone(timezone))
    try:
        fire = next(CronSim(cron, local))
    except CronSimError as exc:
        raise InvalidScheduleError(f"Invalid cron expression: {exc}") from exc
    except StopIteration as exc:  # pragma: no cover - cronsim rejects such expressions
        raise InvalidScheduleError("The cron expression never fires") from exc
    return fire.astimezone(UTC)
