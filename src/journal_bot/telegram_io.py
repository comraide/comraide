import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.logformat import truncate_content
from journal_bot.persistence import OutboundObservation, record_outbound

logger       = logging.getLogger(__name__)
telegram_out = logging.getLogger("journal_bot.telegram.out")


@dataclass(frozen=True, slots=True)
class SentMessageInfo:
    telegram_message_id: int
    sent_at:             datetime
    body:                str


class TelegramSender(Protocol):
    async def send_message(self, *, chat_id: int, text: str) -> SentMessageInfo:
        pass


class TelegramSendError(Exception):
    pass


class AiogramTelegramSender:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_message(self, *, chat_id: int, text: str) -> SentMessageInfo:
        try:
            message = await self._bot.send_message(chat_id=chat_id, text=text)
        except TelegramAPIError as exc:
            raise TelegramSendError("telegram_send_failed") from exc
        sent_at = message.date
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=UTC)
        return SentMessageInfo(
            telegram_message_id = message.message_id,
            sent_at             = sent_at,
            body                = message.text or text,
        )


class ReplyService:
    def __init__(
        self,
        *,
        sender:          TelegramSender,
        session_factory: async_sessionmaker[AsyncSession],
        timezone:        str,
    ) -> None:
        self._sender          = sender
        self._session_factory = session_factory
        self._timezone        = timezone

    async def send_and_record(
        self,
        *,
        chat_id: int,
        user_id: int,
        text:    str,
    ) -> bool:
        try:
            sent = await self._sender.send_message(chat_id=chat_id, text=text)
        except TelegramSendError as exc:
            # Transient and retried by Telegram redelivery: concise entry without a traceback.
            logger.warning("telegram reply send failed: %s: %s", type(exc).__name__, exc)
            return False
        telegram_out.debug(
            "answer sent user_id=%s chat_id=%s text=\"%s\"",
            user_id,
            chat_id,
            truncate_content(sent.body),
        )
        try:
            async with self._session_factory() as session:
                await record_outbound(
                    session,
                    OutboundObservation(
                        chat_id             = chat_id,
                        user_id             = user_id,
                        telegram_message_id = sent.telegram_message_id,
                        body                = sent.body,
                        sent_at             = sent.sent_at,
                        timezone            = self._timezone,
                    ),
                )
                await session.commit()
        except SQLAlchemyError:
            # A committed event must not be invalidated by transcript persistence failure.
            # This is an operational fault: keep the full traceback for investigation.
            logger.exception("outbound transcript persistence failed")
            return False
        return True
