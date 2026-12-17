from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from journal_bot.i18n import catalog_plural, catalog_text
from journal_bot.number_format import decimal_text
from journal_bot.persistence import Direction, EventRow, MessageRow, MessageStatus

MAX_SUM_KEYS = 20


@dataclass(frozen=True, slots=True)
class ListedEvent:
    event_date:          date
    sent_at:             datetime
    telegram_message_id: int
    body:                str


@dataclass(frozen=True, slots=True)
class KeySum:
    key:    str
    total:  Decimal
    count:  int


@dataclass(frozen=True, slots=True)
class StatsSummary:
    count: int
    sums:  list[KeySum]


def _ready_join_filters(
    user_id: int, tag: str, date_from: date, date_to: date
) -> tuple[ColumnElement[bool], ...]:
    return (
        MessageRow.user_id == user_id,
        MessageRow.direction == Direction.INBOUND.value,
        MessageRow.status == MessageStatus.READY.value,
        EventRow.tags.contains([tag]),
        EventRow.event_date >= date_from,
        EventRow.event_date <= date_to,
    )


def _events_joined_messages() -> Select[tuple[EventRow, MessageRow]]:
    return (
        select(EventRow, MessageRow)
        .select_from(EventRow)
        .join(
            MessageRow,
            (MessageRow.chat_id == EventRow.chat_id)
            & (MessageRow.telegram_message_id == EventRow.telegram_message_id),
        )
    )


async def list_events(
    session: AsyncSession,
    *,
    user_id:   int,
    tag:       str,
    date_from: date,
    date_to:   date,
    limit:     int = 10,
) -> tuple[list[ListedEvent], int]:
    filters = _ready_join_filters(user_id, tag, date_from, date_to)
    rows    = (
        await session.execute(
            _events_joined_messages()
            .where(*filters)
            .order_by(
                EventRow.event_date.desc(),
                MessageRow.sent_at.desc(),
                MessageRow.telegram_message_id.desc(),
            )
        )
    ).all()
    events: list[ListedEvent] = []
    seen:   set[tuple[int, int]] = set()
    for event_row, message_row in rows:
        key = (message_row.chat_id, message_row.telegram_message_id)
        if key in seen:
            continue
        seen.add(key)
        if len(events) < limit:
            events.append(
                ListedEvent(
                    event_date          = event_row.event_date,
                    sent_at             = message_row.sent_at,
                    telegram_message_id = message_row.telegram_message_id,
                    body                = message_row.body,
                )
            )
    return events, len(seen)


async def stats_events(
    session: AsyncSession,
    *,
    user_id:   int,
    tag:       str,
    date_from: date,
    date_to:   date,
) -> StatsSummary:
    filters = _ready_join_filters(user_id, tag, date_from, date_to)
    rows    = (
        await session.execute(
            select(EventRow.data)
            .select_from(EventRow)
            .join(
                MessageRow,
                (MessageRow.chat_id == EventRow.chat_id)
                & (MessageRow.telegram_message_id == EventRow.telegram_message_id),
            )
            .where(*filters)
        )
    ).all()
    totals: dict[str, Decimal] = {}
    counts: dict[str, int]     = {}
    for (data,) in rows:
        for key, value in data.items():
            if isinstance(value, bool) or not isinstance(value, int | float):
                continue
            totals[key] = totals.get(key, Decimal(0)) + Decimal(str(value))
            counts[key] = counts.get(key, 0) + 1
    keys  = sorted(totals)[:MAX_SUM_KEYS]
    sums  = [KeySum(key=key, total=totals[key], count=counts[key]) for key in keys]
    return StatsSummary(count=len(rows), sums=sums)


def format_stats(summary: StatsSummary, *, locale: str) -> str:
    if summary.count == 0:
        return catalog_text(locale, "stats.no_records")
    lines = [catalog_plural(locale, "stats.records", "stats.records_plural", summary.count)]
    for key_sum in summary.sums:
        rendered = decimal_text(key_sum.total, locale=locale)
        value    = catalog_plural(
            locale,
            "stats.coverage",
            "stats.coverage_plural",
            summary.count,
            rendered = rendered,
            present  = key_sum.count,
            total    = summary.count,
        )
        lines.append(catalog_text(locale, "stats.key_line", key=key_sum.key, value=value))
    return "\n".join(lines)


def format_list(
    events: list[ListedEvent],
    total:  int,
    *,
    max_chars: int,
    locale:    str,
) -> str:
    if total == 0:
        return catalog_text(locale, "stats.no_records")
    header = catalog_plural(locale, "list.found_records", "list.found_records_plural", total)
    if len(events) < total:
        header += " " + catalog_text(locale, "list.showing_latest", shown=len(events))
    lines = [header]
    for event in events:
        compact_body = " ".join(event.body.split())
        lines.append(f"{event.event_date.isoformat()} - {compact_body}")
    rendered = "\n".join(lines)
    if len(rendered) <= max_chars:
        return rendered
    suffix = catalog_text(locale, "format.list_truncation_suffix")
    return rendered[: max_chars - len(suffix)].rstrip() + suffix
