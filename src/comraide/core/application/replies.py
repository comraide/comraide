"""Outbound reply use case: deliver through the sender port, then record.

Telegram sends and database commits are separate operations; a send failure
never invalidates an already committed event, and a recording failure never
unsends a delivered reply.
"""

import logging
from collections.abc import Callable

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import OutboundObservation
from comraide.core.domain.ports import (
    DeliveryError,
    KeyboardRows,
    MessageSender,
    PersistenceError,
    UnitOfWork,
)
from comraide.core.shared.logformat import truncate_content

logger = logging.getLogger(__name__)
telegram_out = logging.getLogger("comraide.telegram.out")


class ReplyService:
    def __init__(
        self,
        *,
        sender: MessageSender,
        uow_factory: Callable[[], UnitOfWork],
        timezone: str,
    ) -> None:
        self._sender = sender
        self._uow_factory = uow_factory
        self._timezone = timezone

    async def send_and_record(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        user_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
        in_reply_to_message_id: int | None = None,
    ) -> bool:
        try:
            sent = await self._sender.send_message(
                channel_type=channel_type,
                channel_external_id=channel_external_id,
                text=text,
                keyboard=keyboard,
            )
        except DeliveryError as exc:
            # Transient and retried by redelivery: concise entry without a traceback.
            logger.warning("reply delivery failed: %s: %s", type(exc).__name__, exc)
            return False
        telegram_out.debug(
            'answer sent user_id=%s channel=%s:%s text="%s"',
            user_id,
            channel_type,
            channel_external_id,
            truncate_content(sent.body),
        )
        try:
            async with self._uow_factory() as uow:
                await uow.journal.record_outbound(
                    OutboundObservation(
                        channel_type=channel_type,
                        channel_external_id=channel_external_id,
                        user_id=user_id,
                        message_external_id=sent.message_external_id,
                        body=sent.body,
                        sent_at=sent.sent_at,
                        timezone=self._timezone,
                        in_reply_to_message_id=in_reply_to_message_id,
                    )
                )
                await uow.commit()
        except PersistenceError:
            # A committed event must not be invalidated by transcript persistence failure.
            # This is an operational fault: keep the full traceback for investigation.
            logger.exception("outbound transcript persistence failed")
            return False
        return True

    async def deliver_answer(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        user_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
        in_reply_to_message_id: int,
    ) -> bool:
        """Deliver the processing answer as the single evolving artifact per message.

        The first completion sends a fresh answer; every reprocessing edits that
        same message in place and rewrites the transcript row, so a correction
        never spams the chat with a chain of superseded confirmations. When the
        original answer cannot be edited (for example the user deleted it in
        Telegram), delivery falls back to a fresh message.
        """
        async with self._uow_factory() as uow:
            answer = await uow.journal.latest_answer_for(message_id=in_reply_to_message_id)
        if answer is None:
            return await self.send_and_record(
                channel_type=channel_type,
                channel_external_id=channel_external_id,
                user_id=user_id,
                text=text,
                keyboard=keyboard,
                in_reply_to_message_id=in_reply_to_message_id,
            )
        try:
            await self._sender.edit_message_text(
                channel_type=channel_type,
                channel_external_id=channel_external_id,
                message_external_id=answer.message_external_id,
                text=text,
                keyboard=keyboard,
            )
        except DeliveryError as exc:
            logger.info(
                "answer edit impossible, falling back to a fresh message: %s: %s",
                type(exc).__name__,
                exc,
            )
            return await self.send_and_record(
                channel_type=channel_type,
                channel_external_id=channel_external_id,
                user_id=user_id,
                text=text,
                keyboard=keyboard,
                in_reply_to_message_id=in_reply_to_message_id,
            )
        try:
            async with self._uow_factory() as uow:
                await uow.journal.update_outbound_body(message_id=answer.message_id, body=text)
                await uow.commit()
        except PersistenceError:
            # The channel-side edit already happened; a transcript rewrite failure
            # leaves the stored copy stale but never unsays the delivered edit.
            logger.exception("outbound answer transcript update failed")
            return False
        return True

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        await self._sender.answer_interaction(interaction_id=interaction_id, text=text)

    async def edit_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None:
        await self._sender.edit_message_text(
            channel_type=channel_type,
            channel_external_id=channel_external_id,
            message_external_id=message_external_id,
            text=text,
            keyboard=keyboard,
        )
