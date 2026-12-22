"""aiogram adapter implementing the domain MessageSender port for Telegram.

Telegram is currently the only proactively deliverable channel: the adapter
validates the channel type and addresses delivery by the channel-external
chat id. Interactive operations map the channel-generic interaction idioms
onto Telegram callback queries and message edits.
"""

from datetime import UTC

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import (
    DeliveryError,
    KeyboardRows,
    RichContent,
    SentMessageInfo,
)
from comraide.telegram.widgets import widget_document, widget_state_data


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
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: KeyboardRows | None = None,
        rich: RichContent | None = None,
    ) -> SentMessageInfo:
        chat_id = self._telegram_chat_id(channel_type, channel_external_id)
        chat_data = widget_state_data(rich) if rich is not None else None
        try:
            if rich is not None and chat_data is not None:
                # Richly presented messages go out as widgets: the fixed document
                # embeds the template and the chat state carries the dynamic
                # values, so a later state edit re-renders the delivered message.
                # The plain text rides along as the caption, keeping push
                # previews and unsupported clients meaningful. A state too large
                # for the widget limit degrades to the plain text delivery.
                message = await self._bot.send_widget(
                    chat_id=chat_id,
                    html=widget_document(rich),
                    chat_data=chat_data,
                    caption=text,
                    reply_markup=_aiogram_markup(keyboard) if keyboard is not None else None,
                )
            else:
                message = await self._bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    reply_markup=_aiogram_markup(keyboard) if keyboard is not None else None,
                )
        except TelegramAPIError as exc:
            raise DeliveryError("telegram_send_failed") from exc
        sent_at = message.date
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=UTC)
        return SentMessageInfo(
            message_external_id=message.message_id,
            sent_at=sent_at,
            body=message.text or message.caption or text,
        )

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        try:
            await self._bot.answer_callback_query(
                callback_query_id=interaction_id,
                text=text,
            )
        except TelegramAPIError as exc:
            raise DeliveryError("telegram_callback_answer_failed") from exc

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        chat_id = self._telegram_chat_id(channel_type, channel_external_id)
        try:
            await self._bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_external_id,
                text=text,
                reply_markup=_aiogram_markup(keyboard) if keyboard is not None else None,
            )
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                # Reprocessing can reproduce the identical confirmation; the
                # desired end state already holds, so the edit is a success.
                return
            raise DeliveryError("telegram_message_edit_failed") from exc
        except TelegramAPIError as exc:
            raise DeliveryError("telegram_message_edit_failed") from exc

    @staticmethod
    def _telegram_chat_id(channel_type: ChannelType, channel_external_id: int | None) -> int:
        """Resolve the delivery address, refusing channels Telegram cannot reach."""
        if channel_type != ChannelType.TELEGRAM or channel_external_id is None:
            raise DeliveryError(f"telegram delivery impossible for channel {channel_type}")
        return channel_external_id
