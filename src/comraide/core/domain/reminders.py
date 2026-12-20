"""Reminders: one-shot and recurring notifications scheduled by the model.

A reminder belongs to the message that created it. One-shot reminders carry no
cron expression and fire once at ``next_fire_at``; recurring reminders carry a
standard five-field cron expression evaluated in the user's timezone and
``next_fire_at`` always holds the next occurrence. Recurring schedules denser
than one fire per five minutes are rejected as spam protection.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from croniter import croniter

# Anti-spam floor: no recurring reminder may fire more often than this.
MIN_RECURRENCE = timedelta(minutes=5)

# Validation iterates occurrences within a horizon that is guaranteed to cover
# the densest packing day of any yearly calendar pattern, bounded in cost by an
# iteration cap far above the density needed to reveal a violation.
_CRON_HORIZON = timedelta(days=370)
_CRON_MAX_OCCURRENCES = 3000

MAX_CRON_CHARS = 100
MAX_REMINDER_BODY_CHARS = 500


class ReminderStatus(StrEnum):
    ACTIVE = "active"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


def validate_cron_expression(value: object) -> str:
    """Validate a standard five-field cron expression with a recurrence floor."""
    if not isinstance(value, str) or len(value) > MAX_CRON_CHARS:
        raise ValueError("cron expressions must be short strings")
    if value != " ".join(value.split()):
        raise ValueError("cron expressions must use single-space separators without padding")
    if len(value.split()) != 5:
        raise ValueError("cron expressions must have exactly five fields")
    if not croniter.is_valid(value):
        raise ValueError("cron expression is not valid")
    # Wall-clock iteration: the density of a schedule is a property of its
    # minute/hour fields, and any yearly calendar pattern shows its densest
    # packing within a 370-day window. DST noise is irrelevant for a floor
    # measured in minutes.
    start = datetime(2026, 1, 1, tzinfo=UTC)
    iterator = croniter(value, start)
    horizon_end = start + _CRON_HORIZON
    previous: datetime | None = None
    for _ in range(_CRON_MAX_OCCURRENCES):
        occurrence = iterator.get_next(datetime)
        if occurrence >= horizon_end:
            break
        if previous is not None and occurrence - previous < MIN_RECURRENCE:
            raise ValueError("recurring reminders may not fire more often than every 5 minutes")
        previous = occurrence
    return value


def next_cron_occurrence(expression: str, after: datetime, timezone: str) -> datetime:
    """The first occurrence strictly after the given instant, evaluated in the zone."""
    zoned = after.astimezone(ZoneInfo(timezone))
    occurrence = croniter(expression, zoned).get_next(datetime)
    return occurrence.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ReminderInput:
    """One reminder write extracted from a message, instants already resolved."""

    body: str
    cron: str | None
    next_fire_at: datetime
    timezone: str


@dataclass(frozen=True, slots=True)
class Reminder:
    """One stored reminder row read back for scheduling or display.

    Delivery addressing rides along in channel terms, resolved through the
    originating message's channel.
    """

    id: int
    channel_type: str
    channel_external_id: int | None
    user_id: int
    body: str
    cron: str | None
    next_fire_at: datetime
    timezone: str
