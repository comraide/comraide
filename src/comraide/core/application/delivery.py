"""Channel-routing composite for the delivery port.

The pipeline addresses replies by channel type; the composite dispatches each
channel type to its own adapter. Telegram delivery crosses a network boundary,
while web delivery is database-backed, but the pipeline never learns the
difference.
"""

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import (
    DeliveryError,
    KeyboardRows,
    MessageSender,
    RichContent,
    SentMessageInfo,
)


class CompositeSender:
    """Route each delivery operation to the adapter of the addressed channel type.

    Interaction answers are delegated to one designated interactive channel:
    interaction identifiers carry no channel type because only channels with
    interactive idioms produce them, and Telegram is currently the only one.
    """

    def __init__(
        self,
        senders: dict[ChannelType, MessageSender],
        *,
        interaction_channel: ChannelType,
    ) -> None:
        self._senders = dict(senders)
        self._interaction_channel = interaction_channel

    def _route(self, channel_type: ChannelType) -> MessageSender:
        sender = self._senders.get(channel_type)
        if sender is None:
            raise DeliveryError(f"no delivery adapter for channel type {channel_type}")
        return sender

    async def send_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: KeyboardRows | None = None,
        rich: RichContent | None = None,
    ) -> SentMessageInfo:
        return await self._route(channel_type).send_message(
            channel_type=channel_type,
            channel_external_id=channel_external_id,
            text=text,
            keyboard=keyboard,
            rich=rich,
        )

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        await self._route(self._interaction_channel).answer_interaction(
            interaction_id=interaction_id,
            text=text,
        )

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        await self._route(channel_type).edit_message_text(
            channel_type=channel_type,
            channel_external_id=channel_external_id,
            message_external_id=message_external_id,
            text=text,
            keyboard=keyboard,
        )
