import calendar
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo


def ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def local_reference_datetime(sent_at: datetime, timezone: str) -> datetime:
    return ensure_aware_utc(sent_at).astimezone(ZoneInfo(timezone))


def months_before(day: date, months: int) -> date:
    index  = day.year * 12 + (day.month - 1) - months
    year   = index // 12
    month  = index % 12 + 1
    last   = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))
