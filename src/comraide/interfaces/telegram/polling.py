import asyncio
import contextlib
import logging
from datetime import UTC, datetime

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.types import Update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from comraide.application.processing import PendingProcessor
from comraide.application.reminders import ReminderScheduler
from comraide.application.replies import ReplyService
from comraide.application.updates import JournalApplication
from comraide.domain.ports import EventExtractor, MessageSender, PersistenceError
from comraide.infrastructure.llm import OpenAIEventExtractor
from comraide.infrastructure.persistence.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.infrastructure.persistence.repositories import uow_factory
from comraide.infrastructure.telegram import AiogramTelegramSender
from comraide.interfaces.telegram.translation import (
    callback_from_update,
    observation_from_update,
)
from comraide.shared.config import Settings, get_settings
from comraide.shared.logformat import configure_logging

logger = logging.getLogger(__name__)


def build_application(
    *,
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    sender: MessageSender,
    extractor: EventExtractor,
) -> JournalApplication:
    """Composition root: wire adapters to application services through ports."""
    make_uow = uow_factory(session_factory)
    replies = ReplyService(
        sender=sender,
        uow_factory=make_uow,
        timezone=settings.timezone,
    )
    processor = PendingProcessor(
        uow_factory=make_uow,
        extractor=extractor,
        replies=replies,
        max_retries=settings.extraction_max_retries,
        backoff_seconds=settings.extraction_backoff_seconds,
    )
    return JournalApplication(
        uow_factory=make_uow,
        allowed_user_ids=settings.allowed_user_ids,
        timezone=settings.timezone,
        processor=processor,
        replies=replies,
        max_reply_chars=settings.max_reply_chars,
    )


async def dispatch_update(application: JournalApplication, update: Update) -> None:
    """Translate one raw update at the interface boundary and invoke the use case."""
    if update.callback_query is not None:
        callback = callback_from_update(update, allowed_user_ids=application.allowed_user_ids)
        if callback is not None:
            await application.handle_callback(callback)
        return
    observation = observation_from_update(
        update,
        allowed_user_ids=application.allowed_user_ids,
        timezone=application.timezone,
    )
    if observation is not None:
        await application.handle_inbound(observation, edited=update.edited_message is not None)


async def polling_loop(
    *,
    bot: Bot,
    application: JournalApplication,
    polling_timeout_seconds: int,
    error_backoff_seconds: float,
) -> None:
    offset: int | None = None
    await application.recover_pending()
    while True:
        try:
            updates = await bot.get_updates(
                offset=offset,
                timeout=polling_timeout_seconds,
                allowed_updates=["message", "edited_message", "callback_query"],
                request_timeout=polling_timeout_seconds + 10,
            )
        except TelegramRetryAfter as exc:
            logger.warning("telegram polling rate limited for %s seconds", exc.retry_after)
            await asyncio.sleep(max(float(exc.retry_after), error_backoff_seconds))
            continue
        except (TelegramNetworkError, TelegramServerError, TimeoutError) as exc:
            # Transient and retried: concise entry without a traceback.
            logger.warning("telegram polling request failed: %s: %s", type(exc).__name__, exc)
            await asyncio.sleep(error_backoff_seconds)
            continue

        database_failed = False
        for update in updates:
            try:
                await dispatch_update(application, update)
            except PersistenceError:
                # Do not advance the offset: intake for this update is retryable.
                # exc_info and structured extra are consumed by terminal output now
                # and by a future error-monitoring integration without call-site changes.
                database_failed = True
                logger.exception(
                    "database failure while processing an update",
                    extra={"update_id": update.update_id},
                )
                break
            offset = update.update_id + 1
        if database_failed:
            await asyncio.sleep(error_backoff_seconds)


async def reminder_loop(
    *,
    scheduler: ReminderScheduler,
    interval_seconds: float,
) -> None:
    """Fire due reminders on a fixed cadence, surviving database and runtime faults."""
    while True:
        try:
            await scheduler.run_due(datetime.now(UTC))
        except PersistenceError:
            logger.warning("reminder pass skipped: database unavailable", exc_info=True)
        except Exception:
            # The loop is the process supervision boundary for scheduled delivery:
            # a faulty reminder must never silence the remaining schedule.
            logger.exception("reminder pass failed")
        await asyncio.sleep(interval_seconds)


async def run_bot(settings: Settings) -> None:
    engine = create_engine_for_url(settings.database_url)
    session_factory = create_session_factory(engine)
    bot = Bot(token=settings.telegram_bot_token)
    extractor = OpenAIEventExtractor(
        base_url=settings.openai_base_url,
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        timeout_seconds=settings.openai_timeout_seconds,
        max_output_tokens=settings.openai_max_output_tokens,
        structured_output=settings.openai_structured_output,
    )
    sender = AiogramTelegramSender(bot)
    application = build_application(
        settings=settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    scheduler = ReminderScheduler(
        uow_factory=uow_factory(session_factory),
        sender=sender,
        timezone=settings.timezone,
    )
    try:
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except TelegramAPIError:
            raise RuntimeError("telegram webhook cleanup failed") from None
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(
                polling_loop(
                    bot=bot,
                    application=application,
                    polling_timeout_seconds=settings.polling_timeout_seconds,
                    error_backoff_seconds=settings.polling_error_backoff_seconds,
                )
            )
            tasks.create_task(
                reminder_loop(
                    scheduler=scheduler,
                    interval_seconds=settings.reminder_check_interval_seconds,
                )
            )
    finally:
        await extractor.aclose()
        await bot.session.close()
        await engine.dispose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_bot(settings))


if __name__ == "__main__":
    main()
