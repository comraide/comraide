from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement, Numeric, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from journal_bot.persistence import Direction, MessageRow, MessageStatus

EventType = Literal["workout", "activity", "food", "journal"]
ALLOWED_EVENT_TYPES: tuple[str, ...] = ("workout", "activity", "food", "journal")


@dataclass(frozen=True, slots=True)
class ListedEvent:
    event_date:          date
    sent_at:             datetime
    telegram_message_id: int
    body:                str


@dataclass(frozen=True, slots=True)
class StatsSummary:
    count:               int
    distance_m_total:    Decimal
    distance_m_count:    int
    duration_s_total:    Decimal
    duration_s_count:    int
    calories_kcal_total: Decimal
    calories_kcal_count: int
    workout_start_count: int


def _ready_filter(
    user_id: int, event_type: str, date_from: date, date_to: date
) -> tuple[ColumnElement[bool], ...]:
    return (
        MessageRow.user_id == user_id,
        MessageRow.direction == Direction.INBOUND.value,
        MessageRow.status == MessageStatus.READY.value,
        MessageRow.event_type == event_type,
        MessageRow.event_date >= date_from,
        MessageRow.event_date <= date_to,
    )


async def list_events(
    session: AsyncSession,
    *,
    user_id:    int,
    event_type: str,
    date_from:  date,
    date_to:    date,
    limit:      int  = 10,
) -> tuple[list[ListedEvent], int]:
    filters = _ready_filter(user_id, event_type, date_from, date_to)
    total   = await session.scalar(select(func.count()).select_from(MessageRow).where(*filters))
    rows    = (
        await session.execute(
            select(
                MessageRow.event_date,
                MessageRow.sent_at,
                MessageRow.telegram_message_id,
                MessageRow.body,
            )
            .where(*filters)
            .order_by(
                MessageRow.event_date.desc(),
                MessageRow.sent_at.desc(),
                MessageRow.telegram_message_id.desc(),
            )
            .limit(limit)
        )
    ).all()
    events  = [
        ListedEvent(
            event_date          = row.event_date,
            sent_at             = row.sent_at,
            telegram_message_id = row.telegram_message_id,
            body                = row.body,
        )
        for row in rows
        if row.event_date is not None
    ]
    return events, int(total or 0)


async def stats_events(
    session: AsyncSession,
    *,
    user_id:    int,
    event_type: str,
    date_from:  date,
    date_to:    date,
) -> StatsSummary:
    distance    = cast(MessageRow.data["distance_m"].astext, Numeric)
    duration    = cast(MessageRow.data["duration_s"].astext, Numeric)
    calories    = cast(MessageRow.data["calories_kcal"].astext, Numeric)
    start_count = func.coalesce(
        func.sum(case((MessageRow.data["phase"].astext == "start", 1), else_=0)),
        0,
    )
    row         = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(distance), 0),
                func.count(MessageRow.data["distance_m"].astext),
                func.coalesce(func.sum(duration), 0),
                func.count(MessageRow.data["duration_s"].astext),
                func.coalesce(func.sum(calories), 0),
                func.count(MessageRow.data["calories_kcal"].astext),
                start_count,
            )
            .select_from(MessageRow)
            .where(*_ready_filter(user_id, event_type, date_from, date_to))
        )
    ).one()
    return StatsSummary(
        count               = int(row[0]),
        distance_m_total    = Decimal(str(row[1])),
        distance_m_count    = int(row[2]),
        duration_s_total    = Decimal(str(row[3])),
        duration_s_count    = int(row[4]),
        calories_kcal_total = Decimal(str(row[5])),
        calories_kcal_count = int(row[6]),
        workout_start_count = int(row[7]),
    )


def format_decimal(value: Decimal, *, unit: str) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        rendered = str(normalized.quantize(Decimal("1")))
    else:
        rendered = format(normalized, "f").rstrip("0").rstrip(".")
    return f"{rendered} {unit}"


def format_duration(seconds: Decimal) -> str:
    if seconds < 60:
        return format_decimal(seconds, unit="s")
    if seconds % 3600 == 0:
        return format_decimal(seconds / 3600, unit="h")
    if seconds % 60 == 0:
        return format_decimal(seconds / 60, unit="min")
    return format_decimal((seconds / 60).quantize(Decimal("0.1")), unit="min")


def format_distance(meters: Decimal) -> str:
    if meters >= 1000 and meters % 1000 == 0:
        return format_decimal(meters / 1000, unit="km")
    if meters >= 1000:
        return format_decimal((meters / 1000).quantize(Decimal("0.01")), unit="km")
    return format_decimal(meters, unit="m")


def _with_coverage(rendered: str, present: int, total: int) -> str:
    if present == 0:
        return "no data"
    return f"{rendered}; data available for {present} of {total} records"


def format_stats(event_type: str, summary: StatsSummary) -> str:
    if summary.count == 0:
        return "No records"
    lines = [f"Records: {summary.count}"]
    if event_type == "activity":
        distance = _with_coverage(
            format_distance(summary.distance_m_total), summary.distance_m_count, summary.count
        )
        duration = _with_coverage(
            format_duration(summary.duration_s_total), summary.duration_s_count, summary.count
        )
        lines.append(f"Distance: {distance}")
        lines.append(f"Duration: {duration}")
    elif event_type == "food":
        calories = _with_coverage(
            format_decimal(summary.calories_kcal_total, unit="kcal"),
            summary.calories_kcal_count,
            summary.count,
        )
        lines.append(f"Calories: {calories}")
    elif event_type == "workout":
        lines.append(f"Workout starts: {summary.workout_start_count}")
    return "\n".join(lines)


def format_list(events: list[ListedEvent], total: int, *, max_chars: int) -> str:
    if total == 0:
        return "No records"
    header = f"Found records: {total}"
    if len(events) < total:
        header += f" (showing latest {len(events)})"
    lines = [header]
    for event in events:
        compact_body = " ".join(event.body.split())
        lines.append(f"{event.event_date.isoformat()} - {compact_body}")
    rendered = "\n".join(lines)
    if len(rendered) <= max_chars:
        return rendered
    suffix = "\n..."
    return rendered[: max_chars - len(suffix)].rstrip() + suffix
