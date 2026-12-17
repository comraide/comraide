import logging
from datetime import UTC, datetime

from aiogram.enums import ChatType
from aiogram.types import Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.commands import command_response
from journal_bot.logformat import truncate_content
from journal_bot.persistence import InboundObservation, upsert_inbound
from journal_bot.processing import PendingProcessor
from journal_bot.telegram_io import ReplyService

telegram_in = logging.getLogger("journal_bot.telegram.in")


def _message_datetime(value: int | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(value, UTC)


def observation_from_update(
    update: Update,
    *,
    allowed_user_ids: frozenset[int],
    timezone:         str,
) -> InboundObservation | None:
    message = update.edited_message if update.edited_message is not None else update.message
    if message is None or message.text is None:
        return None
    if message.from_user is None:
        return None
    if allowed_user_ids and message.from_user.id not in allowed_user_ids:
        return None
    if message.chat.type != ChatType.PRIVATE:
        return None
    message_date        = _message_datetime(message.date)
    source_changed_at   = (
        _message_datetime(message.edit_date) if message.edit_date is not None else message_date
    )
    reply_to_message_id = None
    if message.reply_to_message is not None:
        reply_to_message_id = message.reply_to_message.message_id
    return InboundObservation(
        chat_id             = message.chat.id,
        user_id             = message.from_user.id,
        telegram_message_id = message.message_id,
        body                = message.text,
        sent_at             = message_date,
        source_changed_at   = source_changed_at,
        update_id           = update.update_id,
        timezone            = timezone,
        language_code       = message.from_user.language_code,
        reply_to_message_id = reply_to_message_id,
    )


class JournalApplication:
    def __init__(
        self,
        *,
        session_factory:  async_sessionmaker[AsyncSession],
        allowed_user_ids: frozenset[int],
        timezone:         str,
        processor:        PendingProcessor,
        replies:          ReplyService,
        max_reply_chars:  int,
    ) -> None:
        self._session_factory  = session_factory
        self._allowed_user_ids = allowed_user_ids
        self._timezone         = timezone
        self._processor        = processor
        self._replies          = replies
        self._max_reply_chars  = max_reply_chars

    async def recover_pending(self) -> None:
        await self._processor.drain_pending()

    async def handle_update(self, update: Update) -> None:
        observation = observation_from_update(
            update,
            allowed_user_ids = self._allowed_user_ids,
            timezone         = self._timezone,
        )
        if observation is None:
            return

        telegram_in.debug(
            "message received user_id=%s message_id=%s edited=%s text=\"%s\"",
            observation.user_id,
            observation.telegram_message_id,
            update.edited_message is not None,
            truncate_content(observation.body),
        )

        async with self._session_factory() as session:
            result = await upsert_inbound(session, observation)
            await session.commit()

        if not result.content_changed:
            await self._processor.drain_pending()
            return

        if result.is_command:
            async with self._session_factory() as session:
                response = await command_response(
                    session,
                    user_id         = result.user_id,
                    body            = result.body,
                    retry_outcome   = result.retry_outcome,
                    max_reply_chars = self._max_reply_chars,
                    locale          = result.locale,
                )
            await self._replies.send_and_record(
                chat_id = result.chat_id,
                user_id = result.user_id,
                text    = response,
            )
            if result.retry_outcome is not None and result.retry_outcome.value == "requeued":
                await self._processor.drain_pending()
            return

        await self._processor.drain_pending()
