"""Pending-message extraction pipeline: the core journaling use case."""

import asyncio
import logging
from collections.abc import Callable
from datetime import date

from journal_bot.application.rendering import (
    confirmation_text,
    extraction_failure_text,
    no_event_text,
)
from journal_bot.application.replies import ReplyService
from journal_bot.domain.dates import local_reference_datetime, months_before
from journal_bot.domain.extraction import (
    ExtractedChild,
    ExtractedEvent,
    ExtractionError,
    ExtractionInput,
)
from journal_bot.domain.journal import EventChildInput, EventInput, PendingMessage
from journal_bot.domain.language import detected_fill_allowed, reply_locale
from journal_bot.domain.memory import FactInput
from journal_bot.domain.ports import EventExtractor, UnitOfWork
from journal_bot.shared.i18n import supported_locales

logger = logging.getLogger(__name__)

TAG_SUGGESTION_MONTHS = 3
TAG_SUGGESTION_LIMIT = 100


def _child_input(child: ExtractedChild, fallback_date: date) -> EventChildInput:
    return EventChildInput(
        tags=list(child.tags),
        event_date=child.event_date or fallback_date,
        data=dict(child.data),
    )


def _event_input(event: ExtractedEvent, fallback_date: date) -> EventInput:
    parent_date = event.event_date or fallback_date
    return EventInput(
        tags=list(event.tags),
        event_date=parent_date,
        data=dict(event.data),
        children=[_child_input(child, parent_date) for child in event.children],
    )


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

    async def drain_pending(self) -> None:
        while True:
            async with self._uow_factory() as uow:
                pending = await uow.journal.next_pending()
            if pending is None:
                return
            await self.process_message(pending)

    async def process_message(self, pending: PendingMessage) -> None:
        reference_datetime = local_reference_datetime(pending.sent_at, pending.timezone)
        reference_date = reference_datetime.date()
        async with self._uow_factory() as uow:
            known_tags = await uow.journal.distinct_tags_since(
                user_id=pending.user_id,
                since=months_before(reference_date, TAG_SUGGESTION_MONTHS),
            )
            memory = await uow.memory.list_facts(user_id=pending.user_id)
        extraction_input = ExtractionInput(
            text=pending.body,
            reference_datetime=reference_datetime,
            timezone=pending.timezone,
            known_tags=known_tags[:TAG_SUGGESTION_LIMIT],
            locale=pending.locale,
            memory=memory,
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
                    chat_id=pending.chat_id,
                    telegram_message_id=pending.telegram_message_id,
                    generation=pending.generation,
                )
                if not applied:
                    await uow.rollback()
                    return
                await uow.commit()
            await self._replies.send_and_record(
                chat_id=pending.chat_id,
                user_id=pending.user_id,
                text=extraction_failure_text(pending.locale),
            )
            return

        events = [_event_input(event, reference_date) for event in result.events]
        # Facts with duplicate names in one message: the later occurrence wins,
        # matching the sequential upsert ordering across messages.
        facts = list(
            {
                fact.name: FactInput(name=fact.name, value=fact.value) for fact in result.facts
            }.values()
        )
        async with self._uow_factory() as uow:
            applied = await uow.journal.apply_extraction_result(
                chat_id=pending.chat_id,
                telegram_message_id=pending.telegram_message_id,
                generation=pending.generation,
                events=events,
            )
            if not applied:
                await uow.rollback()
                return
            if facts:
                # Inside the conditional completion transaction: stale completions
                # must never write memory.
                await uow.memory.upsert_facts(user_id=pending.user_id, facts=facts)
            if detected_fill_allowed(result.language):
                # English detection carries no information because English is the
                # default anyway; other detected languages fill an empty preference.
                await uow.users.fill_language_if_empty(
                    user_id=pending.user_id,
                    language_code=result.language,
                )
            await uow.commit()

        locale = reply_locale(result.language, pending.locale, supported_locales())
        if not events:
            text = no_event_text(locale)
        else:
            text = confirmation_text(events, pending.generation, locale=locale)
        await self._replies.send_and_record(
            chat_id=pending.chat_id,
            user_id=pending.user_id,
            text=text,
        )
