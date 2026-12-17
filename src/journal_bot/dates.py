import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

_ISO_DATE_RE  = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
_YESTERDAY_RE = re.compile(r"\b(?:yesterday|вчера)\b", re.IGNORECASE)
_TODAY_RE     = re.compile(r"\b(?:today|сегодня)\b", re.IGNORECASE)
_TOMORROW_RE  = re.compile(r"\b(?:tomorrow|завтра)\b", re.IGNORECASE)


def ensure_aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def local_reference_date(sent_at: datetime, timezone: str) -> date:
    return ensure_aware_utc(sent_at).astimezone(ZoneInfo(timezone)).date()


def deterministic_event_date(text: str, reference_date: date) -> date | None:
    """Extract dates only for exact forms supported deterministically."""
    explicit = _ISO_DATE_RE.search(text)
    if explicit is not None:
        try:
            return date.fromisoformat(explicit.group(1))
        except ValueError:
            return None
    if _YESTERDAY_RE.search(text):
        return reference_date - timedelta(days=1)
    if _TODAY_RE.search(text):
        return reference_date
    if _TOMORROW_RE.search(text):
        return reference_date + timedelta(days=1)
    return None
