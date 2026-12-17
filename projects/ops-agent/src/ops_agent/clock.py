"""Time in Brasília. Brazil has had no daylight saving time since 2019, so a fixed UTC-3
offset is enough and the Lambda needs no time-zone database."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone

BRASILIA = timezone(timedelta(hours=-3), "BRT")

Clock = Callable[[], datetime]


def system_clock() -> datetime:
    return datetime.now(UTC)


def local_date(at: datetime) -> date:
    """The calendar date in Brasília of an aware datetime."""
    return at.astimezone(BRASILIA).date()
