"""Inbound update intake and callback interaction: the journaling use cases."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from comraide.core.application.commands import (
    CommandResponse,
    command_response,
    language_display_name,
    language_prompt,
    reminders_prompt,
)
from comraide.core.application.processing import PendingProcessor
from comraide.core.application.replies import ReplyService
from comraide.core.domain.journal import (
    CallbackObservation,
    Direction,
    InboundObservation,
    InboundUpsertResult,
)
from comraide.core.domain.ports import DeliveryError, UnitOfWork
from comraide.core.shared.i18n import catalog_text, normalize_language_code, supported_locales
from comraide.core.shared.logformat import truncate_content

logger = logging.getLogger(__name__)
telegram_in = logging.getLogger("comraide.telegram.in")


class JournalApplication:
    def __init__(
        self,
        *,
        uow_factory: Callable[[], UnitOfWork],
        allowed_user_ids: frozenset[int],
        timezone: str,
        processor: PendingProcessor | None,
        replies: ReplyService,
        max_reply_chars: int,
    ) -> None:
        self._uow_factory = uow_factory
        self._allowed_user_ids = allowed_user_ids
        self._timezone = timezone
        self._processor = processor
        self._replies = replies
        self._max_reply_chars = max_reply_chars

    @property
    def allowed_user_ids(self) -> frozenset[int]:
        return self._allowed_user_ids

    @property
    def timezone(self) -> str:
        return self._timezone

    async def recover_pending(self) -> None:
        await self._drain()

    async def _drain(self) -> None:
        # Compositions without the extraction pipeline (the user web shell)
        # never drain: the bot process is the single consumer of the backlog.
        if self._processor is not None:
            await self._processor.drain_pending()

    async def delete_own_message(self, *, user_id: int, message_id: int) -> bool:
        """Remove one of the user's own messages with everything its existence produced.

        Inbound rows cascade to their events and reminders, the delivered
        notifications of those reminders and the system's answers; a completion
        already in flight discards itself because the conditional write can no
        longer match the deleted row. Independent outbound rows such as reminder
        notifications delete on their own, while answer rows are never deleted
        directly — they are collected with their source message. Returns False
        when the message does not exist, belongs to someone else or is an answer.
        """
        async with self._uow_factory() as uow:
            owned = await uow.journal.find_owned_message(user_id=user_id, message_id=message_id)
            deletable = owned is not None and (
                owned.direction is Direction.INBOUND or owned.in_reply_to_id is None
            )
            if not deletable:
                await uow.rollback()
                return False
            await uow.journal.delete_message_and_artifacts(message_id=message_id)
            await uow.commit()
        return True

    async def handle_callback(self, callback: CallbackObservation) -> None:
        if callback.data.startswith("event:finish:"):
            await self._handle_finish_callback(callback)
            return
        if callback.data.startswith("reminder:cancel:"):
            await self._handle_reminder_cancel_callback(callback)
            return
        if not callback.data.startswith("lang:"):
            return
        user_id = callback.user_id
        if callback.data == "lang:reset":
            async with self._uow_factory() as uow:
                await uow.users.set_language(user_id=user_id, language_code=None)
                await uow.commit()
            toast_locale = normalize_language_code(callback.user_language_code)
            toast = catalog_text(toast_locale, "cmd.language.cleared")
        elif callback.data.startswith("lang:set:"):
            chosen = callback.data.removeprefix("lang:set:")
            if chosen not in supported_locales():
                return
            async with self._uow_factory() as uow:
                await uow.users.set_language(user_id=user_id, language_code=chosen)
                await uow.commit()
            toast_locale = chosen
            toast = catalog_text(
                chosen, "cmd.language.applied", language=language_display_name(chosen)
            )
        else:
            return
        try:
            await self._replies.answer_interaction(
                interaction_id=callback.interaction_id,
                text=toast,
            )
            refreshed = await self._refreshed_language_prompt(user_id, toast_locale)
            await self._replies.edit_message(
                channel_type=callback.channel_type,
                channel_external_id=callback.channel_external_id,
                message_external_id=callback.message_external_id,
                text=refreshed.text,
                keyboard=refreshed.keyboard,
            )
        except DeliveryError as exc:
            logger.warning("language callback interaction failed: %s: %s", type(exc).__name__, exc)

    async def _handle_reminder_cancel_callback(self, callback: CallbackObservation) -> None:
        try:
            reminder_id = int(callback.data.removeprefix("reminder:cancel:"))
        except ValueError:
            return
        async with self._uow_factory() as uow:
            applied = await uow.reminders.cancel(
                reminder_id=reminder_id,
                user_id=callback.user_id,
            )
            stored = await uow.users.stored_language(user_id=callback.user_id)
            await uow.commit()
        locale = normalize_language_code(stored or callback.user_language_code)
        key = "reminder.cancel.done" if applied else "reminder.cancel.already"
        try:
            await self._replies.answer_interaction(
                interaction_id=callback.interaction_id,
                text=catalog_text(locale, key),
            )
            refreshed = await self._refreshed_reminders_prompt(callback.user_id, locale)
            await self._replies.edit_message(
                channel_type=callback.channel_type,
                channel_external_id=callback.channel_external_id,
                message_external_id=callback.message_external_id,
                text=refreshed.text,
                keyboard=refreshed.keyboard,
            )
        except DeliveryError as exc:
            logger.warning(
                "reminder cancel interaction failed: %s: %s", type(exc).__name__, exc
            )

    async def _refreshed_reminders_prompt(self, user_id: int, locale: str) -> CommandResponse:
        async with self._uow_factory() as uow:
            return await reminders_prompt(uow, user_id=user_id, locale=locale)

    async def _handle_finish_callback(self, callback: CallbackObservation) -> None:
        try:
            event_id = int(callback.data.removeprefix("event:finish:"))
        except ValueError:
            return
        async with self._uow_factory() as uow:
            applied = await uow.journal.finish_event(
                event_id=event_id,
                user_id=callback.user_id,
                finished_at=datetime.now(UTC),
            )
            stored = await uow.users.stored_language(user_id=callback.user_id)
            await uow.commit()
        locale = normalize_language_code(stored or callback.user_language_code)
        key = "event.finish.done" if applied else "event.finish.already"
        try:
            await self._replies.answer_interaction(
                interaction_id=callback.interaction_id,
                text=catalog_text(locale, key),
            )
            if applied:
                # Drop the keyboard so the button cannot be pressed twice.
                await self._replies.edit_message(
                    channel_type=callback.channel_type,
                    channel_external_id=callback.channel_external_id,
                    message_external_id=callback.message_external_id,
                    text=callback.message_text,
                    keyboard=None,
                )
        except DeliveryError as exc:
            logger.warning("finish callback interaction failed: %s: %s", type(exc).__name__, exc)

    async def _refreshed_language_prompt(self, user_id: int, locale: str) -> CommandResponse:
        async with self._uow_factory() as uow:
            return await language_prompt(uow, user_id=user_id, locale=locale)

    async def handle_inbound(
        self,
        observation: InboundObservation,
        *,
        edited: bool,
        drain: bool = True,
    ) -> InboundUpsertResult | None:
        """Journal one inbound observation and handle commands synchronously.

        Free-text extraction is triggered by draining the pending backlog.
        Telegram intake drains inline because the polling loop owns the trigger;
        web intake passes ``drain=False`` because the request must not wait on
        the model - the bot process drains on a fixed cadence instead.

        A blocked user's messages are neither stored nor processed on any
        channel: intake returns None before any write reaches the database.
        """
        telegram_in.debug(
            'message received user=%s message=%s edited=%s text="%s"',
            observation.user_external_id,
            observation.message_external_id,
            edited,
            truncate_content(observation.body),
        )

        async with self._uow_factory() as uow:
            blocked = await uow.users.blocked_at(user_id=observation.user_external_id)
        if blocked is not None:
            logger.info(
                "intake dropped for blocked user_id=%s channel=%s",
                observation.user_external_id,
                observation.channel_type,
            )
            return None

        async with self._uow_factory() as uow:
            result = await uow.journal.upsert_inbound(observation)
            await uow.commit()

        if not result.content_changed:
            if drain:
                await self._drain()
            return result

        if result.is_command:
            async with self._uow_factory() as uow:
                response = await command_response(
                    uow,
                    user_id=result.user_id,
                    body=result.body,
                    retry_outcome=result.retry_outcome,
                    max_reply_chars=self._max_reply_chars,
                    locale=result.locale,
                )
            await self._replies.send_and_record(
                channel_type=result.channel_type,
                channel_external_id=result.channel_external_id,
                user_id=result.user_id,
                text=response.text,
                keyboard=response.keyboard,
                in_reply_to_message_id=result.message_id,
            )
            if (
                drain
                and result.retry_outcome is not None
                and result.retry_outcome.value == "requeued"
            ):
                await self._drain()
            return result

        if drain:
            await self._drain()
        return result
