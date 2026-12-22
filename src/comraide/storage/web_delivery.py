"""Database-backed delivery adapter for web channels.

Web users read their transcript from the database, so delivering to a web
channel requires no external side effect at all: the adapter mints the
channel-local message key and lets the transcript recording that follows be
the delivery itself. Message edits are equally database-backed: the transcript
rewrite performed by the application layer is the entire visible effect, so
the adapter's edit operation is a deliberate no-op. Button answers do not
exist on web channels yet and fail loudly rather than silently vanishing.
"""

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.ports import (
    DeliveryError,
    KeyboardRows,
    RichContent,
    SentMessageInfo,
)
from comraide.storage.repositories.journal import allocate_external_id


class WebSender:
    """The web-channel implementation of the delivery port."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def send_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: KeyboardRows | None = None,
        rich: RichContent | None = None,
    ) -> SentMessageInfo:
        # Rich presentation data is deliberately ignored here: web rendering is
        # driven by the metadata recorded on the transcript row itself.
        if channel_type != ChannelType.WEB:
            raise DeliveryError(f"web delivery cannot address channel type {channel_type}")
        async with self._session_factory() as session:
            external_id = await allocate_external_id(session)
        return SentMessageInfo(
            message_external_id=external_id,
            sent_at=datetime.now(UTC),
            body=text,
        )

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        raise DeliveryError("web channels have no interactive idioms")

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        # Web delivery is the transcript row itself: the application layer's
        # rewrite of that row is the whole edit, so nothing is left to do here.
        if channel_type != ChannelType.WEB:
            raise DeliveryError(f"web delivery cannot address channel type {channel_type}")
