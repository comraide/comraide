"""Outbound reply use case: deliver through the sender port, then record.

Telegram sends and database commits are separate operations; a send failure
never invalidates an already committed event, and a recording failure never
unsends a delivered reply.
"""

import logging
from collections.abc import Callable

from journal_bot.domain.journal import OutboundObservation
from journal_bot.domain.ports import (
    KeyboardRows,
    MessageSender,
    PersistenceError,
    TelegramSendError,
    UnitOfWork,
)
from journal_bot.shared.logformat import truncate_content

logger = logging.getLogger(__name__)
telegram_out = logging.getLogger("journal_bot.telegram.out")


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
            async with self._uow_factory() as uow:
                await uow.journal.record_outbound(
                    OutboundObservation(
                        chat_id=chat_id,
                        user_id=user_id,
                        telegram_message_id=sent.telegram_message_id,
                        body=sent.body,
                        sent_at=sent.sent_at,
                        timezone=self._timezone,
                    )
                )
                await uow.commit()
        except PersistenceError:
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
