import logging
from datetime import UTC, datetime

from aiogram.enums import ChatType
from aiogram.types import Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.commands import (
    CommandResponse,
    command_response,
    language_display_name,
    language_prompt,
)
from journal_bot.i18n import catalog_text, normalize_language_code, supported_locales
from journal_bot.logformat import truncate_content
from journal_bot.persistence import (
    InboundObservation,
    set_user_language,
    upsert_inbound,
)
from journal_bot.processing import PendingProcessor
from journal_bot.telegram_io import ReplyService, TelegramSendError

logger = logging.getLogger(__name__)
telegram_in = logging.getLogger("journal_bot.telegram.in")


def _message_datetime(value: int | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(value, UTC)


def observation_from_update(
    update: Update,
    *,
    allowed_user_ids: frozenset[int],
    timezone: str,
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
    message_date = _message_datetime(message.date)
    source_changed_at = (
        _message_datetime(message.edit_date) if message.edit_date is not None else message_date
    )
    reply_to_message_id = None
    if message.reply_to_message is not None:
        reply_to_message_id = message.reply_to_message.message_id
    return InboundObservation(
        chat_id=message.chat.id,
        user_id=message.from_user.id,
        telegram_message_id=message.message_id,
        body=message.text,
        sent_at=message_date,
        source_changed_at=source_changed_at,
        update_id=update.update_id,
        timezone=timezone,
        language_code=message.from_user.language_code,
        reply_to_message_id=reply_to_message_id,
    )


class JournalApplication:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        allowed_user_ids: frozenset[int],
        timezone: str,
        processor: PendingProcessor,
        replies: ReplyService,
        max_reply_chars: int,
    ) -> None:
        self._session_factory = session_factory
        self._allowed_user_ids = allowed_user_ids
        self._timezone = timezone
        self._processor = processor
        self._replies = replies
        self._max_reply_chars = max_reply_chars

    async def recover_pending(self) -> None:
        await self._processor.drain_pending()

    async def handle_callback_query(self, update: Update) -> None:
        query = update.callback_query
        if query is None or query.data is None or query.message is None:
            return
        if query.from_user is None:
            return
        if self._allowed_user_ids and query.from_user.id not in self._allowed_user_ids:
            return
        if query.message.chat.type != ChatType.PRIVATE:
            return
        if not query.data.startswith("lang:"):
            return
        user_id = query.from_user.id
        chat_id = query.message.chat.id
        if query.data == "lang:reset":
            async with self._session_factory() as session:
                await set_user_language(session, user_id=user_id, language_code=None)
                await session.commit()
            toast_locale = normalize_language_code(query.from_user.language_code)
            toast = catalog_text(toast_locale, "cmd.language.cleared")
        elif query.data.startswith("lang:set:"):
            chosen = query.data.removeprefix("lang:set:")
            if chosen not in supported_locales():
                return
            async with self._session_factory() as session:
                await set_user_language(session, user_id=user_id, language_code=chosen)
                await session.commit()
            toast_locale = chosen
            toast = catalog_text(
                chosen, "cmd.language.applied", language=language_display_name(chosen)
            )
        else:
            return
        try:
            await self._replies.answer_callback(
                callback_query_id=query.id,
                text=toast,
            )
            refreshed = await self._refreshed_language_prompt(user_id, toast_locale)
            await self._replies.edit_message(
                chat_id=chat_id,
                message_id=query.message.message_id,
                text=refreshed.text,
                keyboard=refreshed.keyboard,
            )
        except TelegramSendError as exc:
            logger.warning("language callback interaction failed: %s: %s", type(exc).__name__, exc)

    async def _refreshed_language_prompt(self, user_id: int, locale: str) -> CommandResponse:
        async with self._session_factory() as session:
            return await language_prompt(session, user_id=user_id, locale=locale)

    async def handle_update(self, update: Update) -> None:
        if update.callback_query is not None:
            await self.handle_callback_query(update)
            return
        observation = observation_from_update(
            update,
            allowed_user_ids=self._allowed_user_ids,
            timezone=self._timezone,
        )
        if observation is None:
            return

        telegram_in.debug(
            'message received user_id=%s message_id=%s edited=%s text="%s"',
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
                    user_id=result.user_id,
                    body=result.body,
                    retry_outcome=result.retry_outcome,
                    max_reply_chars=self._max_reply_chars,
                    locale=result.locale,
                )
            await self._replies.send_and_record(
                chat_id=result.chat_id,
                user_id=result.user_id,
                text=response.text,
                keyboard=response.keyboard,
            )
            if result.retry_outcome is not None and result.retry_outcome.value == "requeued":
                await self._processor.drain_pending()
            return

        await self._processor.drain_pending()
