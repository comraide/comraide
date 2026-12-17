import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.dates import deterministic_event_date, local_reference_date
from journal_bot.extraction import EventExtractor, ExtractionError, ExtractionInput
from journal_bot.extraction_schemas import NoEvent, data_as_json
from journal_bot.formatting import confirmation_text, extraction_failure_text, no_event_text
from journal_bot.normalization import normalize_event_data
from journal_bot.persistence import (
    PendingMessage,
    apply_extraction_failure,
    apply_extraction_result,
    next_pending,
)
from journal_bot.telegram_io import ReplyService

logger = logging.getLogger(__name__)


class PendingProcessor:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        extractor:       EventExtractor,
        replies:         ReplyService,
        max_retries:     int,
        backoff_seconds: float,
    ) -> None:
        self._session_factory = session_factory
        self._extractor       = extractor
        self._replies         = replies
        self._max_retries     = max_retries
        self._backoff_seconds = backoff_seconds

    async def drain_pending(self) -> None:
        while True:
            async with self._session_factory() as session:
                pending = await next_pending(session)
            if pending is None:
                return
            await self.process_message(pending)

    async def process_message(self, pending: PendingMessage) -> None:
        reference_date   = local_reference_date(pending.sent_at, pending.timezone)
        extraction_input = ExtractionInput(
            text           = pending.body,
            reference_date = reference_date,
            timezone       = pending.timezone,
            locale         = pending.locale,
        )
        result           = None
        failure: ExtractionError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                result  = await self._extractor.extract(extraction_input)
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
                    chat_id             = pending.chat_id,
                    telegram_message_id = pending.telegram_message_id,
                    generation          = pending.generation,
                )
                if not applied:
                    await session.rollback()
                    return
                await session.commit()
            await self._replies.send_and_record(
                chat_id = pending.chat_id,
                user_id = pending.user_id,
                text    = extraction_failure_text(pending.locale),
            )
            return

        if isinstance(result, NoEvent):
            event_type = None
            event_date = None
            data: dict[str, object] = {}
        else:
            event_type = result.event_type
            exact_date = deterministic_event_date(pending.body, reference_date)
            event_date = exact_date or result.event_date or reference_date
            data       = normalize_event_data(
                result.event_type,
                pending.body,
                data_as_json(result.data),
            )

        async with self._session_factory() as session:
            applied = await apply_extraction_result(
                session,
                chat_id             = pending.chat_id,
                telegram_message_id = pending.telegram_message_id,
                generation          = pending.generation,
                event_type          = event_type,
                event_date          = event_date,
                data                = data,
            )
            if not applied:
                await session.rollback()
                return
            await session.commit()

        if event_type is None:
            text = no_event_text(pending.locale)
        else:
            text = confirmation_text(
                event_type,
                data,
                pending.generation,
                locale = pending.locale,
            )
        await self._replies.send_and_record(
            chat_id = pending.chat_id,
            user_id = pending.user_id,
            text    = text,
        )
