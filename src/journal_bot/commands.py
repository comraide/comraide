import re
from datetime import date
from textwrap import dedent

from sqlalchemy.ext.asyncio import AsyncSession

from journal_bot.persistence import RetryOutcome, command_name
from journal_bot.reporting import (
    ALLOWED_EVENT_TYPES,
    format_list,
    format_stats,
    list_events,
    stats_events,
)

HELP_TEXT = """\
This is a personal journal. Write free-form text: "Started a workout", "Ran 5 km for 27 minutes", \
"Lunch, 540 kcal".
You can correct a record by editing the original Telegram message.
Commands:
/list <type> <from> <to> - latest records, for example /list activity 2026-10-01 2026-12-31
/stats <type> <from> <to> - totals for a period
/retry - as a reply to an unanalyzed message, retry analysis
Types: workout, activity, food, journal. Source messages and bot replies are stored; text is sent \
only to the configured OpenAI-compatible endpoint and to this installation's PostgreSQL database.\
"""

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _parse_date(value: str) -> date | None:
    if _DATE_RE.fullmatch(value) is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _usage(command: str) -> str:
    example_type = "activity"
    return dedent(
        f"""\
        Invalid command. Example: /{command} {example_type} 2026-10-01 2026-12-31.
        Types: {', '.join(ALLOWED_EVENT_TYPES)}. Both dates are inclusive.
        """
    ).strip().replace("\n", " ")


def _parse_period(parts: list[str], command: str) -> tuple[str, date, date] | str:
    if len(parts) != 4:
        return _usage(command)
    event_type = parts[1]
    if event_type not in ALLOWED_EVENT_TYPES:
        return _usage(command)
    date_from = _parse_date(parts[2])
    date_to   = _parse_date(parts[3])
    if date_from is None or date_to is None or date_from > date_to:
        return _usage(command)
    return event_type, date_from, date_to


async def command_response(
    session: AsyncSession,
    *,
    user_id:         int,
    body:            str,
    retry_outcome:   RetryOutcome | None,
    max_reply_chars: int,
) -> str:
    parts = body.strip().split()
    name  = command_name(body)
    if name in {"start", "help"}:
        return HELP_TEXT
    if name in {"list", "stats"}:
        parsed = _parse_period(parts, name)
        if isinstance(parsed, str):
            return parsed
        event_type, date_from, date_to = parsed
        if name == "list":
            events, total = await list_events(
                session,
                user_id    = user_id,
                event_type = event_type,
                date_from  = date_from,
                date_to    = date_to,
                limit      = 10,
            )
            return format_list(events, total, max_chars=max_reply_chars)
        summary = await stats_events(
            session,
            user_id    = user_id,
            event_type = event_type,
            date_from  = date_from,
            date_to    = date_to,
        )
        return format_stats(event_type, summary)
    if name == "retry":
        if len(parts) != 1:
            return "Send /retry without arguments as a reply to your unanalyzed message."
        if retry_outcome == RetryOutcome.REQUEUED:
            return "Retrying analysis."
        return "Send /retry as a reply to your unanalyzed message."
    return "Unknown command. Available commands: /help, /list, /stats and /retry."
