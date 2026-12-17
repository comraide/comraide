"""aiogram adapter implementing the domain MessageSender port."""

from datetime import UTC

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from journal_bot.domain.ports import KeyboardRows, SentMessageInfo, TelegramSendError


def _aiogram_markup(keyboard: KeyboardRows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
            for row in keyboard
        ]
    )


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
