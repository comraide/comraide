import re
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from journal_bot.i18n import catalog_text
from journal_bot.persistence import RetryOutcome, command_name
from journal_bot.reporting import (
    format_list,
    format_stats,
    list_events,
    stats_events,
)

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
    date_to   = _parse_date(parts[3])
    if date_from is None or date_to is None or date_from > date_to:
        return _usage(command, locale=locale)
    return tag, date_from, date_to


async def command_response(
    session: AsyncSession,
    *,
    user_id:         int,
    body:            str,
    retry_outcome:   RetryOutcome | None,
    max_reply_chars: int,
    locale:          str,
) -> str:
    parts = body.strip().split()
    name  = command_name(body)
    if name in {"start", "help"}:
        return catalog_text(locale, "bot.help")
    if name in {"list", "stats"}:
        parsed = _parse_period(parts, name, locale=locale)
        if isinstance(parsed, str):
            return parsed
        tag, date_from, date_to = parsed
        if name == "list":
            events, total = await list_events(
                session,
                user_id   = user_id,
                tag       = tag,
                date_from = date_from,
                date_to   = date_to,
                limit     = 10,
            )
            return format_list(events, total, max_chars=max_reply_chars, locale=locale)
        summary = await stats_events(
            session,
            user_id   = user_id,
            tag       = tag,
            date_from = date_from,
            date_to   = date_to,
        )
        return format_stats(summary, locale=locale)
    if name == "retry":
        if len(parts) != 1:
            return catalog_text(locale, "bot.retry_usage_with_arguments")
        if retry_outcome == RetryOutcome.REQUEUED:
            return catalog_text(locale, "bot.retrying")
        return catalog_text(locale, "bot.retry_invalid_target")
    return catalog_text(locale, "bot.unknown_command")
