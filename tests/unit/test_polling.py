import asyncio
import contextlib
import logging

from sqlalchemy.exc import SQLAlchemyError

from journal_bot.main import polling_loop
from tests.helpers import make_update, utc_datetime


class PollingBot:
    def __init__(self, updates_by_call: list[list[object]]) -> None:
        self.updates_by_call = updates_by_call
        self.offsets: list[int | None] = []
        self.second_call_started = asyncio.Event()

    async def get_updates(self, **kwargs):
        self.offsets.append(kwargs["offset"])
        call_index = len(self.offsets) - 1
        if call_index < len(self.updates_by_call):
            if call_index == 1:
                self.second_call_started.set()
            return self.updates_by_call[call_index]
        await asyncio.sleep(3600)
        return []


class ApplicationWithFailure:
    def __init__(self) -> None:
        self.handled: list[int] = []
        self.failed_once = False
        self.retried     = asyncio.Event()

    async def recover_pending(self) -> None:
        pass

    async def handle_update(self, update) -> None:
        self.handled.append(update.update_id)
        if update.update_id == 11 and not self.failed_once:
            self.failed_once = True
            raise SQLAlchemyError("injected database failure")
        if update.update_id == 11:
            self.retried.set()


async def test_database_failure_log_contains_traceback_and_update_context(caplog) -> None:
    failing_update = make_update(
        update_id  = 11,
        message_id = 2,
        text       = "two",
        sent_at    = utc_datetime(2026, 1, 1),
    )
    bot            = PollingBot([[failing_update], [failing_update]])
    application    = ApplicationWithFailure()
    task           = asyncio.create_task(
        polling_loop(
            bot                     = bot,
            application             = application,
            polling_timeout_seconds = 1,
            error_backoff_seconds   = 0.01,
        )
    )
    with caplog.at_level(logging.ERROR):
        await asyncio.wait_for(application.retried.wait(), timeout=1)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

    records = [
        record
        for record in caplog.records
        if record.name == "journal_bot.main" and record.levelno == logging.ERROR
    ]
    assert len(records) == 1
    record = records[0]
    assert record.exc_info is not None
    assert record.exc_info[0] is not None
    assert issubclass(record.exc_info[0], SQLAlchemyError)
    rendered = record.getMessage()
    assert rendered == "database failure while processing an update"
    assert record.update_id == 11


async def test_polling_does_not_acknowledge_update_after_database_failure() -> None:
    first_update   = make_update(
        update_id  = 10,
        message_id = 1,
        text       = "one",
        sent_at    = utc_datetime(2026, 1, 1),
    )
    failing_update = make_update(
        update_id  = 11,
        message_id = 2,
        text       = "two",
        sent_at    = utc_datetime(2026, 1, 1),
    )
    bot            = PollingBot([[first_update, failing_update], [failing_update]])
    application    = ApplicationWithFailure()
    task           = asyncio.create_task(
        polling_loop(
            bot                     = bot,
            application             = application,
            polling_timeout_seconds = 1,
            error_backoff_seconds   = 0,
        )
    )
    await asyncio.wait_for(application.retried.wait(), timeout=1)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

    assert bot.offsets[:2] == [None, 11]
    assert application.handled == [10, 11, 11]
