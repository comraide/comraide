"""Unit tests of the aiogram sender adapter's widget delivery branch."""

import logging
from datetime import UTC, datetime

import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage, SendWidget

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import DeliveryError, RichContent
from comraide.core.shared.richtext import (
    REMINDER_NOTIFICATION_CSS,
    REMINDER_NOTIFICATION_TEMPLATE,
)
from comraide.telegram.sender import AiogramTelegramSender


class FakeBot:
    def __init__(self) -> None:
        self.widgets: list[dict[str, object]] = []
        self.messages: list[dict[str, object]] = []

    async def send_widget(self, **kwargs: object) -> object:
        self.widgets.append(kwargs)
        return _fake_message()

    async def send_message(self, **kwargs: object) -> object:
        self.messages.append(kwargs)
        return _fake_message()


class FailingWidgetBot(FakeBot):
    async def send_widget(self, **kwargs: object) -> object:
        method = SendWidget(
            chat_id=42,
            html="<html>private widget document</html>",
            chat_data='{"content":"private reminder"}',
            caption="private caption",
        )
        raise TelegramBadRequest(method=method, message="Bad Request: widget type invalid")


class FailingTelegramBot(FakeBot):
    async def send_message(self, **kwargs: object) -> object:
        method = SendMessage(chat_id=42, text="private plain text")
        raise TelegramBadRequest(method=method, message="Bad Request: chat not found")

    async def edit_message_text(self, **kwargs: object) -> object:
        method = EditMessageText(chat_id=42, message_id=77, text="private edited text")
        raise TelegramBadRequest(method=method, message="Bad Request: message to edit not found")

    async def answer_callback_query(self, **kwargs: object) -> object:
        method = AnswerCallbackQuery(callback_query_id="private-callback", text="private answer")
        raise TelegramBadRequest(method=method, message="Bad Request: query is too old")


def _fake_message() -> object:
    class _Message:
        message_id = 777
        date = datetime(2026, 1, 1, tzinfo=UTC)
        text = None
        caption = "Reminder: stretch"

    return _Message()


def _rich(content: str = "stretch") -> RichContent:
    return RichContent(
        template=REMINDER_NOTIFICATION_TEMPLATE,
        css=REMINDER_NOTIFICATION_CSS,
        state={"title": "Reminder:", "content": content},
    )


@pytest.mark.asyncio
async def test_rich_content_goes_out_as_a_widget_with_caption_and_state() -> None:
    bot = FakeBot()
    sender = AiogramTelegramSender(bot)  # type: ignore[arg-type]

    sent = await sender.send_message(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=42,
        text="Reminder: stretch",
        rich=_rich(),
    )

    assert len(bot.widgets) == 1
    widget = bot.widgets[0]
    assert widget["chat_id"] == 42
    assert widget["caption"] == "Reminder: stretch"
    assert widget["chat_data"] == '{"title":"Reminder:","content":"stretch"}'
    assert "reminder-notification" in str(widget["html"])
    assert bot.messages == []
    assert sent.message_external_id == 777
    # the transcript body keeps the plain text even though message.text is empty
    assert sent.body == "Reminder: stretch"


@pytest.mark.asyncio
async def test_plain_messages_never_use_widgets() -> None:
    bot = FakeBot()
    sender = AiogramTelegramSender(bot)  # type: ignore[arg-type]

    await sender.send_message(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=42,
        text="plain reply",
    )

    assert bot.widgets == []
    assert len(bot.messages) == 1


@pytest.mark.asyncio
async def test_oversize_state_degrades_to_the_plain_text_delivery() -> None:
    bot = FakeBot()
    sender = AiogramTelegramSender(bot)  # type: ignore[arg-type]

    await sender.send_message(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=42,
        text="Reminder: huge",
        rich=_rich("x" * 2000),
    )

    assert bot.widgets == []
    assert len(bot.messages) == 1
    assert bot.messages[0]["text"] == "Reminder: huge"


@pytest.mark.asyncio
async def test_widget_send_failure_logs_error_context_without_message_content(caplog) -> None:
    sender = AiogramTelegramSender(FailingWidgetBot())  # type: ignore[arg-type]

    with (
        caplog.at_level(logging.ERROR, logger="comraide.telegram.sender"),
        pytest.raises(DeliveryError, match="telegram_send_failed"),
    ):
        await sender.send_message(
            channel_type=ChannelType.TELEGRAM,
            channel_external_id=42,
            text="Reminder: stretch",
            rich=_rich(),
        )

    records = [
        record
        for record in caplog.records
        if record.name == "comraide.telegram.sender" and record.levelno == logging.ERROR
    ]
    assert len(records) == 1
    record = records[0]
    assert record.exc_info is not None
    assert record.exc_info[0] is TelegramBadRequest
    rendered = record.getMessage()
    assert "telegram send failed" in rendered
    assert "TelegramBadRequest" in rendered
    assert "widget type invalid" in rendered
    assert "api_method=SendWidget" in rendered
    assert "chat_id=42" in rendered
    assert "mode=widget" in rendered
    assert "rich_state_keys=content,title" in rendered
    assert "widget_document_bytes=" in rendered
    assert "widget_zlib9_bytes=" in rendered
    assert "widget_state_bytes=" in rendered
    assert "stretch" not in rendered
    assert "private" not in rendered


@pytest.mark.asyncio
async def test_plain_edit_and_callback_failures_log_error_contexts(caplog) -> None:
    sender = AiogramTelegramSender(FailingTelegramBot())  # type: ignore[arg-type]

    with caplog.at_level(logging.ERROR, logger="comraide.telegram.sender"):
        with pytest.raises(DeliveryError, match="telegram_send_failed"):
            await sender.send_message(
                channel_type=ChannelType.TELEGRAM,
                channel_external_id=42,
                text="plain reply",
            )
        with pytest.raises(DeliveryError, match="telegram_message_edit_failed"):
            await sender.edit_message_text(
                channel_type=ChannelType.TELEGRAM,
                channel_external_id=42,
                message_external_id=77,
                text="edited reply",
            )
        with pytest.raises(DeliveryError, match="telegram_callback_answer_failed"):
            await sender.answer_interaction(interaction_id="callback-id", text="Done")

    rendered = [
        record.getMessage()
        for record in caplog.records
        if record.name == "comraide.telegram.sender" and record.levelno == logging.ERROR
    ]
    assert len(rendered) == 3
    assert any(
        "telegram send failed" in line and "api_method=SendMessage" in line
        for line in rendered
    )
    assert any(
        "telegram message edit failed" in line and "api_method=EditMessageText" in line
        for line in rendered
    )
    assert any(
        "telegram callback answer failed" in line and "api_method=AnswerCallbackQuery" in line
        for line in rendered
    )
    assert all("private" not in line for line in rendered)
