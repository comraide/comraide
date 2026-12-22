"""Unit tests of the aiogram sender adapter's widget delivery branch."""

from datetime import UTC, datetime

import pytest

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import RichContent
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
