"""Reminder delivery: the scheduled-notification use case.

Delivery ordering mirrors the reply use case: the Telegram send happens first,
then the outbound transcript row and the schedule advance commit in one
transaction. A crash between send and commit can therefore redeliver a
notification after restart — the same documented at-least-once window as
extraction replies, preferred over silently losing reminders.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import OutboundObservation
from comraide.core.domain.ports import DeliveryError, MessageSender, RichContent, UnitOfWork
from comraide.core.domain.reminders import Reminder, next_cron_occurrence
from comraide.core.shared.i18n import catalog_text, normalize_language_code
from comraide.core.shared.logformat import truncate_content
from comraide.core.shared.richtext import (
    REMINDER_NOTIFICATION_CSS,
    REMINDER_NOTIFICATION_TEMPLATE,
)

logger = logging.getLogger(__name__)
telegram_out = logging.getLogger("comraide.telegram.out")

DUE_BATCH_LIMIT = 20


class ReminderScheduler:
    def __init__(
        self,
        *,
        uow_factory: Callable[[], UnitOfWork],
        sender: MessageSender,
        timezone: str,
    ) -> None:
        self._uow_factory = uow_factory
        self._sender = sender
        self._timezone = timezone

    async def run_due(self, now: datetime) -> int:
        """Fire every reminder due at the instant; returns the count delivered."""
        async with self._uow_factory() as uow:
            due = await uow.reminders.due_reminders(now=now, limit=DUE_BATCH_LIMIT)
        delivered = 0
        for reminder in due:
            if not await self._fire(reminder, now):
                # A send failure usually means Telegram is unreachable: stop the
                # pass instead of burning through the batch; everything stays due.
                break
            delivered += 1
        return delivered

    async def _fire(self, reminder: Reminder, now: datetime) -> bool:
        async with self._uow_factory() as uow:
            stored = await uow.users.stored_language(user_id=reminder.user_id)
        locale = normalize_language_code(stored)
        text = catalog_text(locale, "reminder.notification", body=reminder.body)
        # The rich presentation carries the localized title and the reminder
        # description as its dynamic state; the plain text stays the fallback.
        rich = RichContent(
            template=REMINDER_NOTIFICATION_TEMPLATE,
            css=REMINDER_NOTIFICATION_CSS,
            state={
                "title":   catalog_text(locale, "reminder.title"),
                "content": reminder.body,
            },
        )
        try:
            sent = await self._sender.send_message(
                channel_type=ChannelType(reminder.channel_type),
                channel_external_id=reminder.channel_external_id,
                text=text,
                rich=rich,
            )
        except DeliveryError as exc:
            logger.warning(
                "reminder %s send failed: %s: %s", reminder.id, type(exc).__name__, exc
            )
            return False
        logger.info("reminder fired id=%s user_id=%s", reminder.id, reminder.user_id)
        telegram_out.debug(
            'reminder sent user_id=%s channel=%s:%s text="%s"',
            reminder.user_id,
            reminder.channel_type,
            reminder.channel_external_id,
            truncate_content(sent.body),
        )
        new_next_fire_at = None
        if reminder.cron is not None:
            # Recurring reminders fire exactly once per pass no matter how many
            # occurrences were missed, then resume at the first future occurrence.
            new_next_fire_at = next_cron_occurrence(reminder.cron, now, reminder.timezone)
        async with self._uow_factory() as uow:
            advanced = await uow.reminders.advance(
                reminder_id=reminder.id,
                expected_next_fire_at=reminder.next_fire_at,
                new_next_fire_at=new_next_fire_at,
            )
            if not advanced:
                # Cancelled or re-extracted between the due scan and the send:
                # the notification is already delivered but no longer belongs to
                # an active schedule, so it stays out of the reminder log.
                logger.info("reminder %s moved on before its fire commit", reminder.id)
                return True
            await uow.journal.record_outbound(
                OutboundObservation(
                    channel_type=ChannelType(reminder.channel_type),
                    channel_external_id=reminder.channel_external_id,
                    user_id=reminder.user_id,
                    message_external_id=sent.message_external_id,
                    body=sent.body,
                    sent_at=sent.sent_at,
                    timezone=self._timezone,
                    reminder_id=reminder.id,
                    meta={"content": reminder.body},
                )
            )
            await uow.commit()
        return True
