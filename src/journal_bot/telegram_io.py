import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from journal_bot.logformat import truncate_content
from journal_bot.persistence import OutboundObservation, record_outbound

logger = logging.getLogger(__name__)
telegram_out = logging.getLogger("journal_bot.telegram.out")


KeyboardRow = tuple[tuple[str, str], ...]
KeyboardRows = tuple[KeyboardRow, ...]


def _aiogram_markup(keyboard: KeyboardRows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
            for row in keyboard
        ]
    )


@dataclass(frozen=True, slots=True)
class SentMessageInfo:
    telegram_message_id: int
    sent_at: datetime
    body: str


class TelegramSender(Protocol):
    async def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> SentMessageInfo:
        pass

    async def answer_callback_query(self, *, callback_query_id: str, text: str) -> None:
        pass

    async def edit_message_text(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        pass


class TelegramSendError(Exception):
    pass


class AiogramTelegramSender:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> SentMessageInfo:
        try:
            message = await self._bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=_aiogram_markup(keyboard) if keyboard is not None else None,
            )
        except TelegramAPIError as exc:
            raise TelegramSendError("telegram_send_failed") from exc
        sent_at = message.date
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=UTC)
        return SentMessageInfo(
            telegram_message_id=message.message_id,
            sent_at=sent_at,
            body=message.text or text,
        )

    async def answer_callback_query(self, *, callback_query_id: str, text: str) -> None:
        try:
            await self._bot.answer_callback_query(
                callback_query_id=callback_query_id,
                text=text,
            )
        except TelegramAPIError as exc:
            raise TelegramSendError("telegram_callback_answer_failed") from exc

    async def edit_message_text(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        try:
            await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=_aiogram_markup(keyboard) if keyboard is not None else None,
            )
        except TelegramAPIError as exc:
            raise TelegramSendError("telegram_message_edit_failed") from exc


class ReplyService:
    def __init__(
        self,
        *,
        sender: TelegramSender,
        session_factory: async_sessionmaker[AsyncSession],
        timezone: str,
    ) -> None:
        self._sender = sender
        self._session_factory = session_factory
        self._timezone = timezone

    async def send_and_record(
        self,
        *,
        chat_id: int,
        user_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> bool:
        try:
            sent = await self._sender.send_message(chat_id=chat_id, text=text, keyboard=keyboard)
        except TelegramSendError as exc:
            # Transient and retried by Telegram redelivery: concise entry without a traceback.
            logger.warning("telegram reply send failed: %s: %s", type(exc).__name__, exc)
            return False
        telegram_out.debug(
            'answer sent user_id=%s chat_id=%s text="%s"',
            user_id,
            chat_id,
            truncate_content(sent.body),
        )
        try:
            async with self._session_factory() as session:
                await record_outbound(
                    session,
                    OutboundObservation(
                        chat_id=chat_id,
                        user_id=user_id,
                        telegram_message_id=sent.telegram_message_id,
                        body=sent.body,
                        sent_at=sent.sent_at,
                        timezone=self._timezone,
                    ),
                )
                await session.commit()
        except SQLAlchemyError:
            # A committed event must not be invalidated by transcript persistence failure.
            # This is an operational fault: keep the full traceback for investigation.
            logger.exception("outbound transcript persistence failed")
            return False
        return True

    async def answer_callback(self, *, callback_query_id: str, text: str) -> None:
        await self._sender.answer_callback_query(callback_query_id=callback_query_id, text=text)

    async def edit_message(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        await self._sender.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            keyboard=keyboard,
        )
