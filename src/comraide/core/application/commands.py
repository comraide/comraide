"""Slash-command use cases: /help /list /stats /retry /language /reminders."""

import re
from dataclasses import dataclass
from datetime import date
from zoneinfo import ZoneInfo

from comraide.core.application.reporting import format_list, format_stats
from comraide.core.domain.journal import RetryOutcome, command_name
from comraide.core.domain.ports import UnitOfWork
from comraide.core.domain.reminders import Reminder
from comraide.core.shared.i18n import catalog_plural, catalog_text, supported_locales

KeyboardRow = tuple[tuple[str, str], ...]
KeyboardRows = tuple[KeyboardRow, ...]


@dataclass(frozen=True, slots=True)
class CommandResponse:
    text: str
    keyboard: KeyboardRows | None = None


def language_keyboard(locale: str) -> KeyboardRows:
    rows: list[KeyboardRow] = [
        ((language_display_name(choice), f"lang:set:{choice}"),)
        for choice in sorted(supported_locales())
    ]
    rows.append(((catalog_text(locale, "cmd.language.automatic"), "lang:reset"),))
    return tuple(rows)


def language_display_name(locale: str) -> str:
    if locale in supported_locales():
        return catalog_text(locale, "language.name")
    return locale


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_date(value: str) -> date | None:
    if _DATE_RE.fullmatch(value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _usage(command: str, *, locale: str) -> str:
    return catalog_text(locale, "bot.command_usage", command=command)


_TAG_RE = re.compile(r"^[\w][\w-]{0,62}$", re.UNICODE)


def _parse_tag(value: str) -> str | None:
    if _TAG_RE.fullmatch(value) is None:
        return None
    return value.lower()


def _parse_period(parts: list[str], command: str, *, locale: str) -> tuple[str, date, date] | str:
    if len(parts) != 4:
        return _usage(command, locale=locale)
    tag = _parse_tag(parts[1])
    if tag is None:
        return _usage(command, locale=locale)
    date_from = _parse_date(parts[2])
    date_to = _parse_date(parts[3])
    if date_from is None or date_to is None or date_from > date_to:
        return _usage(command, locale=locale)
    return tag, date_from, date_to


async def language_prompt(uow: UnitOfWork, *, user_id: int, locale: str) -> CommandResponse:
    stored = await uow.users.stored_language(user_id=user_id)
    if stored:
        current = language_display_name(stored)
    else:
        current = catalog_text(locale, "cmd.language.automatic")
    return CommandResponse(
        text=catalog_text(locale, "cmd.language.prompt", current=current),
        keyboard=language_keyboard(locale),
    )


REMINDERS_LIST_LIMIT = 20
REMINDER_CANCEL_LABEL_CHARS = 24


def _reminder_line(index: int, reminder: Reminder, *, locale: str) -> str:
    when = reminder.next_fire_at.astimezone(ZoneInfo(reminder.timezone)).strftime("%Y-%m-%d %H:%M")
    if reminder.cron is None:
        return catalog_text(
            locale, "cmd.reminders.line_once", index=index, body=reminder.body, when=when
        )
    return catalog_text(
        locale,
        "cmd.reminders.line_repeating",
        index=index,
        body=reminder.body,
        when=when,
        cron=reminder.cron,
    )


def reminders_response(reminders: list[Reminder], total: int, *, locale: str) -> CommandResponse:
    if not reminders:
        return CommandResponse(text=catalog_text(locale, "cmd.reminders.empty"))
    lines = [catalog_text(locale, "cmd.reminders.header")]
    rows: list[KeyboardRow] = []
    for index, reminder in enumerate(reminders, start=1):
        lines.append(_reminder_line(index, reminder, locale=locale))
        label_body = reminder.body[:REMINDER_CANCEL_LABEL_CHARS]
        rows.append(
            (
                (
                    catalog_text(locale, "cmd.reminders.cancel", body=label_body),
                    f"reminder:cancel:{reminder.id}",
                ),
            )
        )
    hidden = total - len(reminders)
    if hidden > 0:
        lines.append(
            catalog_plural(locale, "cmd.reminders.more", "cmd.reminders.more_plural", hidden)
        )
    return CommandResponse(text="\n".join(lines), keyboard=tuple(rows))


async def reminders_prompt(uow: UnitOfWork, *, user_id: int, locale: str) -> CommandResponse:
    listed, total = await uow.reminders.list_active(user_id=user_id, limit=REMINDERS_LIST_LIMIT)
    return reminders_response(listed, total, locale=locale)


async def command_response(
    uow: UnitOfWork,
    *,
    user_id: int,
    body: str,
    retry_outcome: RetryOutcome | None,
    max_reply_chars: int,
    locale: str,
) -> CommandResponse:
    parts = body.strip().split()
    name = command_name(body)
    if name in {"start", "help"}:
        return CommandResponse(text=catalog_text(locale, "bot.help"))
    if name == "language":
        return await language_prompt(uow, user_id=user_id, locale=locale)
    if name == "reminders":
        if len(parts) != 1:
            return CommandResponse(text=catalog_text(locale, "cmd.reminders.usage"))
        return await reminders_prompt(uow, user_id=user_id, locale=locale)
    if name in {"list", "stats"}:
        parsed = _parse_period(parts, name, locale=locale)
        if isinstance(parsed, str):
            return CommandResponse(text=parsed)
        tag, date_from, date_to = parsed
        if name == "list":
            events, total = await uow.reporting.list_events(
                user_id=user_id,
                tag=tag,
                date_from=date_from,
                date_to=date_to,
                limit=10,
            )
            return CommandResponse(
                text=format_list(events, total, max_chars=max_reply_chars, locale=locale)
            )
        summary = await uow.reporting.stats_events(
            user_id=user_id,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
        )
        return CommandResponse(text=format_stats(summary, locale=locale))
    if name == "retry":
        if len(parts) != 1:
            return CommandResponse(text=catalog_text(locale, "bot.retry_usage_with_arguments"))
        if retry_outcome == RetryOutcome.REQUEUED:
            return CommandResponse(text=catalog_text(locale, "bot.retrying"))
        return CommandResponse(text=catalog_text(locale, "bot.retry_invalid_target"))
    return CommandResponse(text=catalog_text(locale, "bot.unknown_command"))
