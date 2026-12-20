"""Confirmation and extraction-outcome rendering for bot replies."""

from collections.abc import Mapping
from decimal import Decimal
from zoneinfo import ZoneInfo

from comraide.core.domain.journal import EventInput
from comraide.core.domain.reminders import ReminderInput
from comraide.core.shared.i18n import catalog_plural, catalog_text
from comraide.core.shared.number_format import decimal_text

MAX_PAIR_PARTS = 6
MAX_CHILD_LINES = 8


def _scalar_text(value: object, *, locale: str) -> str | None:
    if isinstance(value, bool):
        return catalog_text(locale, "format.boolean_true" if value else "format.boolean_false")
    if isinstance(value, int | float):
        return decimal_text(Decimal(str(value)), locale=locale)
    if isinstance(value, str):
        return value
    return None


def summarize_data(data: Mapping[str, object], *, locale: str) -> str:
    parts: list[str] = []
    for key, value in data.items():
        if len(parts) >= MAX_PAIR_PARTS:
            break
        scalar = _scalar_text(value, locale=locale)
        if scalar is not None:
            parts.append(f"{key}={scalar}")
        elif isinstance(value, list):
            parts.append(f"{key}[{len(value)}]")
    return ", ".join(parts)


def _event_line(tags: list[str], data: Mapping[str, object], *, locale: str) -> str:
    line = ", ".join(tags)
    summary = summarize_data(data, locale=locale)
    if summary:
        line += " | " + summary
    return line


def confirmation_text(
    events: list[EventInput],
    generation: int,
    *,
    locale: str,
) -> str:
    key = "confirmation.updated" if generation > 1 else "confirmation.saved"
    lines: list[str] = []
    for index, event in enumerate(events):
        template = key if index == 0 else "confirmation.next_event"
        lines.append(
            catalog_text(
                locale,
                template,
                summary=_event_line(event.tags, event.data, locale=locale),
            )
        )
        for child in event.children[:MAX_CHILD_LINES]:
            lines.append("- " + _event_line(child.tags, child.data, locale=locale))
        hidden = len(event.children) - MAX_CHILD_LINES
        if hidden > 0:
            lines.append(
                catalog_plural(
                    locale,
                    "confirmation.more_children",
                    "confirmation.more_children_plural",
                    hidden,
                )
            )
    return "\n".join(lines)


def _fire_wall_time(reminder: ReminderInput) -> str:
    return reminder.next_fire_at.astimezone(ZoneInfo(reminder.timezone)).strftime("%Y-%m-%d %H:%M")


def reminder_lines(reminders: list[ReminderInput], *, locale: str) -> list[str]:
    lines: list[str] = []
    for reminder in reminders:
        when = _fire_wall_time(reminder)
        if reminder.cron is None:
            lines.append(
                catalog_text(locale, "confirmation.reminder_once", body=reminder.body, when=when)
            )
        else:
            lines.append(
                catalog_text(
                    locale,
                    "confirmation.reminder_repeating",
                    body=reminder.body,
                    when=when,
                    cron=reminder.cron,
                )
            )
    return lines


def reminder_error_text(locale: str, *, reason: str) -> str:
    return catalog_text(locale, "reminder.error", reason=reason)


def no_event_text(locale: str) -> str:
    return catalog_text(locale, "confirmation.no_event")


def extraction_failure_text(locale: str) -> str:
    return catalog_text(locale, "confirmation.extraction_failed")
