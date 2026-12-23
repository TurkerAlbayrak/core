"""Cron expressions in time zones."""

from datetime import UTC, datetime

import pytest

from flowcore.modules.triggers.cron import InvalidScheduleError, next_run


def test_next_run_is_strictly_after_the_given_time() -> None:
    after = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)

    assert next_run("0 9 * * *", "UTC", after) == datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    assert next_run("*/15 * * * *", "UTC", after) == datetime(2026, 12, 22, 9, 15, tzinfo=UTC)


def test_the_time_zone_decides_the_wall_clock_time() -> None:
    after = datetime(2026, 12, 22, 0, 0, tzinfo=UTC)

    # 09:00 in Istanbul (UTC+3) is 06:00 UTC.
    assert next_run("0 9 * * *", "Europe/Istanbul", after) == datetime(
        2026, 12, 22, 6, 0, tzinfo=UTC
    )


def test_daylight_saving_time_keeps_the_local_time() -> None:
    # Berlin: UTC+1 in winter, UTC+2 in summer (from 29 March 2026).
    before = next_run("0 9 * * *", "Europe/Berlin", datetime(2026, 3, 27, 12, tzinfo=UTC))
    after = next_run("0 9 * * *", "Europe/Berlin", datetime(2026, 3, 30, 12, tzinfo=UTC))

    assert before == datetime(2026, 3, 28, 8, 0, tzinfo=UTC)
    assert after == datetime(2026, 3, 31, 7, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("cron", "timezone", "message"),
    [
        ("not a cron", "UTC", "Invalid cron"),
        ("61 * * * *", "UTC", "Invalid cron"),
        ("0 0 30 2 *", "UTC", "Invalid cron"),  # February 30th never comes
        ("0 9 * * *", "Mars/Olympus", "Unknown time zone"),
        ("0 9 * * *", "../etc/passwd", "Unknown time zone"),
    ],
)
def test_rejects_what_cannot_be_scheduled(cron: str, timezone: str, message: str) -> None:
    with pytest.raises(InvalidScheduleError, match=message):
        next_run(cron, timezone, datetime(2026, 12, 22, tzinfo=UTC))
