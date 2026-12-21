"""Pending-message extraction pipeline: the core journaling use case."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from comraide.core.application.rendering import (
    confirmation_text,
    extraction_failure_text,
    no_event_text,
    reminder_error_text,
    reminder_lines,
)
from comraide.core.application.replies import ReplyService
from comraide.core.domain.dates import local_reference_datetime, months_before
from comraide.core.domain.extraction import (
    ExtractedChild,
    ExtractedEvent,
    ExtractedReminder,
    ExtractionError,
    ExtractionInput,
)
from comraide.core.domain.journal import (
    ONGOING_AUTO_FINISH_HOURS,
    EventChildInput,
    EventInput,
    OngoingEvent,
    PendingMessage,
)
from comraide.core.domain.language import detected_fill_allowed, reply_locale
from comraide.core.domain.memory import FactInput
from comraide.core.domain.ports import EventExtractor, UnitOfWork
from comraide.core.domain.reminders import ReminderInput, next_cron_occurrence
from comraide.core.shared.i18n import supported_locales

logger = logging.getLogger(__name__)

TAG_SUGGESTION_MONTHS = 3
TAG_SUGGESTION_LIMIT = 100


def _child_input(child: ExtractedChild, fallback_date: date) -> EventChildInput:
    return EventChildInput(
        tags=list(child.tags),
        event_date=child.event_date or fallback_date,
        data=dict(child.data),
    )


def _resolve_instant(naive: datetime, timezone: str) -> datetime:
    """Interpret a model-resolved naive wall-clock time in the user's timezone."""
    return naive.replace(tzinfo=ZoneInfo(timezone)).astimezone(UTC)


def _event_input(
    event: ExtractedEvent,
    fallback_date: date,
    timezone: str,
) -> EventInput:
    parent_date = event.event_date or fallback_date
    started_at = None
    if event.started_at is not None:
        started_at = _resolve_instant(event.started_at, timezone)
    return EventInput(
        tags=list(event.tags),
        event_date=parent_date,
        data=dict(event.data),
        children=[_child_input(child, parent_date) for child in event.children],
        ongoing=event.ongoing,
        started_at=started_at,
        continues_ongoing=event.continues_ongoing,
        finish_label=event.finish_label,
    )


def _reminder_input(
    reminder: ExtractedReminder,
    reference_datetime: datetime,
    timezone: str,
) -> ReminderInput:
    """Resolve one extracted reminder into persistence form.

    One-shot wall times interpret in the user's timezone like ongoing instants.
    Recurring schedules anchor their first occurrence strictly after the message
    reference instant; occurrences missed while the message waited in the pending
    backlog fire late exactly once, matching the scheduler's send-late rule.
    """
    if reminder.cron is not None:
        first_fire = next_cron_occurrence(reminder.cron, reference_datetime, timezone)
    elif reminder.fire_at is not None:
        first_fire = _resolve_instant(reminder.fire_at, timezone)
    else:
        raise ValueError("validated reminders always carry one schedule variant")
    return ReminderInput(
        body=reminder.body,
        cron=reminder.cron,
        next_fire_at=first_fire,
        timezone=timezone,
    )


def _finish_keyboard(
    ongoing: OngoingEvent | None,
) -> tuple[tuple[tuple[str, str], ...], ...] | None:
    if ongoing is None:
        return None
    return (((ongoing.finish_label, f"event:finish:{ongoing.id}"),),)


class PendingProcessor:
    def __init__(
        self,
        *,
        uow_factory: Callable[[], UnitOfWork],
        extractor: EventExtractor,
        replies: ReplyService,
        max_retries: int,
        backoff_seconds: float,
    ) -> None:
        self._uow_factory = uow_factory
        self._extractor = extractor
        self._replies = replies
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds
        self._drain_lock = asyncio.Lock()

    async def drain_pending(self) -> None:
        # Single sequential consumer: one drain loop per process. A concurrent
        # trigger skips because the in-flight loop picks up everything committed
        # before its final poll; the periodic trigger covers the tail race.
        if self._drain_lock.locked():
            return
        async with self._drain_lock:
            while True:
                async with self._uow_factory() as uow:
                    pending = await uow.journal.next_pending()
                if pending is None:
                    return
                await self.process_message(pending)

    async def process_message(self, pending: PendingMessage) -> None:
        reference_datetime = local_reference_datetime(pending.sent_at, pending.timezone)
        reference_date = reference_datetime.date()
        # Openness is evaluated against the message's own reference instant, not
        # wall-clock processing time: a backlog item asks "was the activity open
        # when the user wrote this?", and tests stay deterministic.
        open_since = reference_datetime - timedelta(hours=ONGOING_AUTO_FINISH_HOURS)
        async with self._uow_factory() as uow:
            known_tags = await uow.journal.distinct_tags_since(
                user_id=pending.user_id,
                since=months_before(reference_date, TAG_SUGGESTION_MONTHS),
            )
            memory = await uow.memory.list_facts(user_id=pending.user_id)
            ongoing = await uow.journal.current_ongoing(
                user_id=pending.user_id,
                open_since=open_since,
            )
        extraction_input = ExtractionInput(
            text=pending.body,
            reference_datetime=reference_datetime,
            timezone=pending.timezone,
            known_tags=known_tags[:TAG_SUGGESTION_LIMIT],
            locale=pending.locale,
            memory=memory,
            ongoing=ongoing,
        )
        result = None
        failure: ExtractionError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                result = await self._extractor.extract(extraction_input)
                failure = None
                break
            except ExtractionError as exc:
                failure = exc
                if not exc.retryable or attempt == self._max_retries:
                    break
                await asyncio.sleep(self._backoff_seconds * (2**attempt))

        if result is None:
            if failure is None:
                raise RuntimeError("extraction ended without result or failure")
            logger.warning("event extraction failed: %s", failure.code)
            async with self._uow_factory() as uow:
                applied = await uow.journal.apply_extraction_failure(
                    message_id=pending.message_id,
                    generation=pending.generation,
                )
                if not applied:
                    await uow.rollback()
                    return
                await uow.commit()
            await self._replies.deliver_answer(
                channel_type=pending.channel_type,
                channel_external_id=pending.channel_external_id,
                user_id=pending.user_id,
                text=extraction_failure_text(pending.locale),
                in_reply_to_message_id=pending.message_id,
            )
            return

        events = [_event_input(event, reference_date, pending.timezone) for event in result.events]
        reminder_inputs = [
            _reminder_input(reminder, reference_datetime, pending.timezone)
            for reminder in result.reminders
        ]
        # Facts with duplicate names in one message: the later occurrence wins,
        # matching the sequential upsert ordering across messages.
        facts = list(
            {
                fact.name: FactInput(name=fact.name, value=fact.value) for fact in result.facts
            }.values()
        )
        finish_instant = None
        if result.finish_ongoing_at is not None:
            finish_instant = _resolve_instant(result.finish_ongoing_at, pending.timezone)
        async with self._uow_factory() as uow:
            open_parent_id = None
            if ongoing is not None and any(event.continues_ongoing for event in events):
                open_parent_id = ongoing.id
            applied = await uow.journal.apply_extraction_result(
                message_id=pending.message_id,
                generation=pending.generation,
                events=events,
                ongoing_parent_id=open_parent_id,
            )
            if not applied:
                await uow.rollback()
                return
            if ongoing is not None:
                # One ongoing event at a time: an explicit finish resolves at the
                # model-resolved instant; a new ongoing activity closes the old one
                # at the new one's start. Both writes are conditional and idempotent.
                if finish_instant is not None:
                    await uow.journal.finish_event(
                        event_id=ongoing.id,
                        user_id=pending.user_id,
                        finished_at=finish_instant,
                    )
                new_ongoing = next((event for event in events if event.ongoing), None)
                if new_ongoing is not None and new_ongoing.started_at is not None:
                    await uow.journal.finish_event(
                        event_id=ongoing.id,
                        user_id=pending.user_id,
                        finished_at=new_ongoing.started_at,
                    )
            if facts:
                # Inside the conditional completion transaction: stale completions
                # must never write memory.
                await uow.memory.upsert_facts(user_id=pending.user_id, facts=facts)
            # Reminders share the conditional completion transaction for the same
            # reason: a superseded interpretation must never schedule notifications.
            await uow.reminders.replace_for_message(
                message_id=pending.message_id,
                user_id=pending.user_id,
                reminders=reminder_inputs,
            )
            if detected_fill_allowed(result.language):
                # English detection carries no information because English is the
                # default anyway; other detected languages fill an empty preference.
                await uow.users.fill_language_if_empty(
                    user_id=pending.user_id,
                    language_code=result.language,
                )
            await uow.commit()

        locale = reply_locale(result.language, pending.locale, supported_locales())
        if result.reminder_error is not None:
            text = reminder_error_text(locale, reason=result.reminder_error)
        elif not events and not reminder_inputs:
            text = no_event_text(locale)
        else:
            parts: list[str] = []
            if events:
                parts.append(confirmation_text(events, pending.generation, locale=locale))
            parts.extend(reminder_lines(reminder_inputs, locale=locale))
            text = "\n".join(parts)
        # The finish button rides on every confirmation while an activity is open,
        # so the user never has to scroll back to the opening message.
        open_since = reference_datetime - timedelta(hours=ONGOING_AUTO_FINISH_HOURS)
        async with self._uow_factory() as uow:
            still_open = await uow.journal.current_ongoing(
                user_id=pending.user_id,
                open_since=open_since,
            )
        await self._replies.deliver_answer(
            channel_type=pending.channel_type,
            channel_external_id=pending.channel_external_id,
            user_id=pending.user_id,
            text=text,
            keyboard=_finish_keyboard(still_open),
            in_reply_to_message_id=pending.message_id,
        )
