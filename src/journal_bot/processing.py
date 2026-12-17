import asyncio
import logging
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.dates import local_reference_datetime, months_before
from journal_bot.extraction import EventExtractor, ExtractionError, ExtractionInput
from journal_bot.extraction_schemas import ExtractedChild, ExtractedEvent
from journal_bot.formatting import confirmation_text, extraction_failure_text, no_event_text
from journal_bot.i18n import supported_locales
from journal_bot.persistence import (
    EventChildInput,
    EventInput,
    PendingMessage,
    apply_extraction_failure,
    apply_extraction_result,
    distinct_tags_since,
    fill_language_if_empty,
    next_pending,
)
from journal_bot.telegram_io import ReplyService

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
        session_factory: async_sessionmaker[AsyncSession],
        extractor: EventExtractor,
        replies: ReplyService,
        max_retries: int,
        backoff_seconds: float,
    ) -> None:
        self._session_factory = session_factory
        self._extractor = extractor
        self._replies = replies
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds

    async def drain_pending(self) -> None:
        while True:
            async with self._session_factory() as session:
                pending = await next_pending(session)
            if pending is None:
                return
            await self.process_message(pending)

    async def process_message(self, pending: PendingMessage) -> None:
        reference_datetime = local_reference_datetime(pending.sent_at, pending.timezone)
        reference_date = reference_datetime.date()
        async with self._session_factory() as session:
            known_tags = await distinct_tags_since(
                session,
                user_id=pending.user_id,
                since=months_before(reference_date, TAG_SUGGESTION_MONTHS),
            )
        extraction_input = ExtractionInput(
            text=pending.body,
            reference_datetime=reference_datetime,
            timezone=pending.timezone,
            known_tags=known_tags[:TAG_SUGGESTION_LIMIT],
            locale=pending.locale,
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
            async with self._session_factory() as session:
                applied = await apply_extraction_failure(
                    session,
                    chat_id=pending.chat_id,
                    telegram_message_id=pending.telegram_message_id,
                    generation=pending.generation,
                )
                if not applied:
                    await session.rollback()
                    return
                await session.commit()
            await self._replies.send_and_record(
                chat_id=pending.chat_id,
                user_id=pending.user_id,
                text=extraction_failure_text(pending.locale),
            )
            return

        events = [_event_input(event, reference_date) for event in result.events]
        async with self._session_factory() as session:
            applied = await apply_extraction_result(
                session,
                chat_id=pending.chat_id,
                telegram_message_id=pending.telegram_message_id,
                generation=pending.generation,
                events=events,
            )
            if not applied:
                await session.rollback()
                return
            if result.language.split("-")[0] != "en":
                # English detection carries no information because English is the
                # default anyway; other detected languages fill an empty preference.
                await fill_language_if_empty(
                    session,
                    user_id=pending.user_id,
                    language_code=result.language,
                )
            await session.commit()

        reply_locale = result.language if result.language in supported_locales() else pending.locale
        if not events:
            text = no_event_text(reply_locale)
        else:
            text = confirmation_text(events, pending.generation, locale=reply_locale)
        await self._replies.send_and_record(
            chat_id=pending.chat_id,
            user_id=pending.user_id,
            text=text,
        )
