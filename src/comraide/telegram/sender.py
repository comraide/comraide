"""aiogram adapter implementing the domain MessageSender port for Telegram.

Telegram is currently the only proactively deliverable channel: the adapter
validates the channel type and addresses delivery by the channel-external
chat id. Interactive operations map the channel-generic interaction idioms
onto Telegram callback queries and message edits.
"""

import logging
import zlib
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

logger = logging.getLogger(__name__)


def _log_telegram_failure(
    operation: str,
    exc: TelegramAPIError,
    context: dict[str, object],
) -> None:
    details = " ".join(f"{key}={value}" for key, value in context.items())
    logger.exception(
        "telegram %s failed: %s: %s api_method=%s %s",
        operation,
        type(exc).__name__,
        exc,
        type(exc.method).__name__,
        details,
    )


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
        widget_html = widget_document(rich) if rich is not None and chat_data is not None else None
        try:
            if widget_html is not None and chat_data is not None:
                # Richly presented messages go out as widgets: the fixed document
                # embeds the template and the chat state carries the dynamic
                # values, so a later state edit re-renders the delivered message.
                # The plain text rides along as the caption, keeping push
                # previews and unsupported clients meaningful. A state too large
                # for the widget limit degrades to the plain text delivery.
                message = await self._bot.send_widget(
                    chat_id=chat_id,
                    html=widget_html,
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
            document_bytes = widget_html.encode("utf-8") if widget_html is not None else b""
            state_keys = ",".join(sorted(rich.state)) if rich is not None else "-"
            zlib9_bytes = len(zlib.compress(document_bytes, 9)) if document_bytes else 0
            _log_telegram_failure(
                "send",
                exc,
                {
                    "chat_id":               chat_id,
                    "mode":                  "widget" if widget_html is not None else "plain",
                    "caption_chars":         len(text),
                    "keyboard_rows":         len(keyboard or ()),
                    "rich_state_keys":       state_keys,
                    "widget_document_bytes": len(document_bytes),
                    "widget_zlib9_bytes":    zlib9_bytes,
                    "widget_state_bytes":    len(chat_data.encode("utf-8")) if chat_data else 0,
                },
            )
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
            _log_telegram_failure(
                "callback answer",
                exc,
                {
                    "interaction_id_chars": len(interaction_id),
                    "text_chars":           len(text),
                },
            )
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
            _log_telegram_failure(
                "message edit",
                exc,
                {
                    "chat_id":       chat_id,
                    "message_id":    message_external_id,
                    "text_chars":    len(text),
                    "keyboard_rows": len(keyboard or ()),
                },
            )
            raise DeliveryError("telegram_message_edit_failed") from exc
        except TelegramAPIError as exc:
            _log_telegram_failure(
                "message edit",
                exc,
                {
                    "chat_id":       chat_id,
                    "message_id":    message_external_id,
                    "text_chars":    len(text),
                    "keyboard_rows": len(keyboard or ()),
                },
            )
            raise DeliveryError("telegram_message_edit_failed") from exc

    @staticmethod
    def _telegram_chat_id(channel_type: ChannelType, channel_external_id: int | None) -> int:
        """Resolve the delivery address, refusing channels Telegram cannot reach."""
        if channel_type != ChannelType.TELEGRAM or channel_external_id is None:
            raise DeliveryError(f"telegram delivery impossible for channel {channel_type}")
        return channel_external_id
