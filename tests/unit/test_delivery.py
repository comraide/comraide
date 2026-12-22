"""Unit tests of the channel-routing delivery composite."""

from datetime import UTC, datetime

import pytest

from comraide.core.application.delivery import CompositeSender
from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import DeliveryError, SentMessageInfo


class RecordingSender:
    def __init__(self) -> None:
        self.sent: list[tuple[ChannelType, int | None, str]] = []
        self.interactions: list[str] = []
        self.edits: list[int] = []

    async def send_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: object = None,
        rich: object = None,
    ) -> SentMessageInfo:
        self.sent.append((channel_type, channel_external_id, text))
        return SentMessageInfo(
            message_external_id=1,
            sent_at=datetime.now(UTC),
            body=text,
        )

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        self.interactions.append(interaction_id)

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: object = None,
    ) -> None:
        self.edits.append(message_external_id)


@pytest.mark.asyncio
async def test_composite_routes_by_channel_type() -> None:
    telegram = RecordingSender()
    web = RecordingSender()
    composite = CompositeSender(
        {ChannelType.TELEGRAM: telegram, ChannelType.WEB: web},
        interaction_channel=ChannelType.TELEGRAM,
    )

    await composite.send_message(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=42,
        text="for telegram",
    )
    await composite.send_message(
        channel_type=ChannelType.WEB,
        channel_external_id=None,
        text="for web",
    )

    assert telegram.sent == [(ChannelType.TELEGRAM, 42, "for telegram")]
    assert web.sent == [(ChannelType.WEB, None, "for web")]


@pytest.mark.asyncio
async def test_composite_delegates_interactions_to_the_designated_channel() -> None:
    telegram = RecordingSender()
    web = RecordingSender()
    composite = CompositeSender(
        {ChannelType.TELEGRAM: telegram, ChannelType.WEB: web},
        interaction_channel=ChannelType.TELEGRAM,
    )

    await composite.answer_interaction(interaction_id="cb-1", text="done")

    assert telegram.interactions == ["cb-1"]
    assert web.interactions == []


@pytest.mark.asyncio
async def test_composite_rejects_unroutable_channel_types() -> None:
    composite = CompositeSender(
        {ChannelType.TELEGRAM: RecordingSender()},
        interaction_channel=ChannelType.TELEGRAM,
    )

    with pytest.raises(DeliveryError):
        await composite.send_message(
            channel_type=ChannelType.WEB,
            channel_external_id=None,
            text="nowhere",
        )
