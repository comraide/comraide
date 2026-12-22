"""Reminder scheduling, delivery and management across the real pipeline."""

import asyncio
from datetime import UTC, datetime, timedelta

from comraide.core.application.reminders import ReminderScheduler
from comraide.core.shared.richtext import (
    REMINDER_NOTIFICATION_CSS,
    REMINDER_NOTIFICATION_TEMPLATE,
)
from comraide.storage.repositories import uow_factory
from comraide.telegram.polling import dispatch_update
from tests.conftest import fetch_reminders, inbound_rows, outbound_rows
from tests.helpers import (
    USER_ID,
    cron_reminder,
    make_callback_update,
    make_update,
    no_event_result,
    one_shot_reminder,
    utc_datetime,
)


def build_scheduler(session_factory, sender):
    return ReminderScheduler(
        uow_factory=uow_factory(session_factory),
        sender=sender,
        timezone="UTC",
    )


async def notification_rows(session_factory):
    """Outbound rows that are reminder notifications, not conversational replies."""
    return [
        row
        for row in await outbound_rows(session_factory)
        if row.body.startswith("Reminder:") or row.reminder_id is not None
    ]


async def test_one_shot_reminder_is_scheduled_and_confirmed(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "Remind me in 7 days to pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-08T12:00:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 7 days to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )

    reminders = await fetch_reminders(session_factory)
    assert len(reminders) == 1
    reminder = reminders[0]
    assert reminder.body == "pay for the phone"
    assert reminder.cron is None
    assert reminder.status == "active"
    assert reminder.next_fire_at == datetime(2026, 1, 8, 12, 0, tzinfo=UTC)
    assert reminder.timezone == "UTC"
    assert reminder.user_id == USER_ID

    inbound = await inbound_rows(session_factory)
    # A pure reminder message is not a journal event: ignored like commands.
    assert inbound[0].status == "ignored"
    assert not any("Reminder: " in text for text in sender.sent_texts)
    assert sender.sent_texts == ["Reminder saved: pay for the phone - 2026-01-08 12:00"]


async def test_recurring_reminder_first_occurrence_follows_the_reference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "Remind me on the 21st",
        no_event_result(reminders=[cron_reminder("check the gas", "0 9 21 * *")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me on the 21st of every month to check the gas",
            sent_at=utc_datetime(2026, 1, 5),
        ),
    )

    reminders = await fetch_reminders(session_factory)
    assert len(reminders) == 1
    assert reminders[0].cron == "0 9 21 * *"
    assert reminders[0].next_fire_at == datetime(2026, 1, 21, 9, 0, tzinfo=UTC)
    assert sender.sent_texts == [
        "Repeating reminder saved: check the gas - next fire 2026-01-21 09:00, schedule 0 9 21 * *"
    ]


async def test_due_one_shot_fires_once_and_links_the_notification(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-01T12:30:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 30 minutes to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    scheduler = build_scheduler(session_factory, sender)

    # Not yet due: nothing fires.
    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 29, tzinfo=UTC)) == 0
    assert await notification_rows(session_factory) == []

    # Due: exactly one notification, the reminder completes and the rows are linked.
    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 30, tzinfo=UTC)) == 1
    reminders = await fetch_reminders(session_factory)
    assert reminders[0].status == "completed"
    notifications = await notification_rows(session_factory)
    assert len(notifications) == 1
    assert notifications[0].body == "Reminder: pay for the phone"
    assert notifications[0].reminder_id == reminders[0].id
    # Conversational replies carry no reminder link.
    confirmations = [
        row for row in await outbound_rows(session_factory) if row.reminder_id is None
    ]
    assert all(not row.body.startswith("Reminder:") for row in confirmations)

    # A later pass does not redeliver.
    assert await scheduler.run_due(datetime(2026, 1, 1, 13, 0, tzinfo=UTC)) == 0
    assert len(await notification_rows(session_factory)) == 1


async def test_due_notification_carries_rich_state_and_metadata(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "stretch",
        no_event_result(reminders=[one_shot_reminder("stretch", "2026-01-01T12:30:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 30 minutes to stretch",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    scheduler = build_scheduler(session_factory, sender)

    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 30, tzinfo=UTC)) == 1

    # The delivery carries the channel-generic rich presentation: the shared
    # template and stylesheet plus the dynamic values as its state.
    rich = sender.sent_rich[-1]
    assert rich is not None
    assert rich.template == REMINDER_NOTIFICATION_TEMPLATE
    assert rich.css == REMINDER_NOTIFICATION_CSS
    assert rich.state == {"title": "Reminder:", "content": "stretch"}

    # The transcript row records the dynamic data as its metadata: the source
    # of truth for the web rendering and for future state rewrites.
    notifications = await notification_rows(session_factory)
    assert len(notifications) == 1
    assert notifications[0].meta == {"content": "stretch"}


async def test_missed_recurring_occurrences_fire_once_and_resume_the_schedule(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "check the gas",
        no_event_result(reminders=[cron_reminder("check the gas", "0 9 21 * *")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me monthly to check the gas",
            sent_at=utc_datetime(2025, 10, 1),
        ),
    )
    scheduler = build_scheduler(session_factory, sender)

    # The bot was down for three monthly occurrences: exactly one late
    # notification fires and the schedule resumes at the next future occurrence.
    now = datetime(2026, 1, 22, 10, 0, tzinfo=UTC)
    assert await scheduler.run_due(now) == 1
    reminders = await fetch_reminders(session_factory)
    assert reminders[0].status == "active"
    assert reminders[0].next_fire_at == datetime(2026, 2, 21, 9, 0, tzinfo=UTC)
    assert len(await notification_rows(session_factory)) == 1

    # Nothing more is due until February.
    assert await scheduler.run_due(now + timedelta(hours=2)) == 0
    assert len(await notification_rows(session_factory)) == 1


async def test_dense_minute_cron_fires_repeatedly_once_per_occurrence(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "stretch",
        no_event_result(reminders=[cron_reminder("stretch", "*/5 * * * *")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me every 5 minutes to stretch",
            sent_at=utc_datetime(2026, 1, 1, 12, 1),
        ),
    )
    scheduler = build_scheduler(session_factory, sender)
    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 5, 30, tzinfo=UTC)) == 1
    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 7, tzinfo=UTC)) == 0
    assert await scheduler.run_due(datetime(2026, 1, 1, 12, 10, 30, tzinfo=UTC)) == 1
    assert len(await notification_rows(session_factory)) == 2


async def test_send_failure_leaves_the_reminder_due(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-01T12:30:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me soon to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    scheduler = build_scheduler(session_factory, sender)
    due = datetime(2026, 1, 1, 12, 31, tzinfo=UTC)

    sender.fail_next = True
    assert await scheduler.run_due(due) == 0
    reminders = await fetch_reminders(session_factory)
    assert reminders[0].status == "active"
    assert await notification_rows(session_factory) == []

    # The next pass retries the same reminder.
    assert await scheduler.run_due(due + timedelta(minutes=1)) == 1
    assert (await fetch_reminders(session_factory))[0].status == "completed"


async def test_edit_cancels_superseded_reminders_and_completion_replaces(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-08T12:00:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 7 days to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    original = (await fetch_reminders(session_factory))[0]

    extractor.when(
        "pay for the internet",
        no_event_result(
            reminders=[one_shot_reminder("pay for the internet", "2026-01-09T12:00:00")]
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Remind me in 8 days to pay for the internet",
            sent_at=utc_datetime(2026, 1, 1),
            edited=True,
            edit_at=utc_datetime(2026, 1, 2),
        ),
    )

    reminders = await fetch_reminders(session_factory)
    assert len(reminders) == 2
    by_id = {reminder.id: reminder for reminder in reminders}
    # The superseded reminder retired instead of disappearing: history is kept.
    assert by_id[original.id].status == "cancelled"
    replacement = next(reminder for reminder in reminders if reminder.id != original.id)
    assert replacement.status == "active"
    assert replacement.body == "pay for the internet"
    assert replacement.next_fire_at == datetime(2026, 1, 9, 12, 0, tzinfo=UTC)


async def test_edit_cancellation_happens_before_extraction_completes(
    application, session_factory, extractor, sender
) -> None:
    # The extraction result for the edit never arrives in this test: the old
    # reminder must already be inactive right after the intake transaction.
    extractor.when(
        "water the plants",
        no_event_result(reminders=[one_shot_reminder("water the plants", "2026-01-08T12:00:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me to water the plants",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    original = (await fetch_reminders(session_factory))[0]
    assert original.status == "active"

    # An edit with no scripted extraction outcome: the default no-event result
    # still completes, so the assert targets the state machine, not a hang.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 5 km instead",
            sent_at=utc_datetime(2026, 1, 1),
            edited=True,
            edit_at=utc_datetime(2026, 1, 2),
        ),
    )
    reminders = await fetch_reminders(session_factory)
    by_id = {reminder.id: reminder for reminder in reminders}
    assert by_id[original.id].status == "cancelled"
    # The no-event replacement created no new reminders.
    assert len(reminders) == 1


async def test_reminder_error_answer_replaces_confirmation(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "every 10 days",
        no_event_result(reminder_error="cron cannot express a 10-day rhythm"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me every 10 days to water the plants",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    assert sender.sent_texts == [
        "I could not schedule that reminder: cron cannot express a 10-day rhythm"
    ]
    assert await fetch_reminders(session_factory) == []


async def test_reminders_command_lists_and_cancel_callback_retires(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-08T12:00:00")]),
    )
    extractor.when(
        "check the gas",
        no_event_result(reminders=[cron_reminder("check the gas", "0 9 21 * *")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 7 days to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Remind me monthly to check the gas",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    sender.sent_texts.clear()
    sender.sent_keyboards.clear()

    await dispatch_update(
        application,
        make_update(
            update_id=3,
            message_id=3,
            text="/reminders",
            sent_at=utc_datetime(2026, 1, 2),
        ),
    )
    assert len(sender.sent_texts) == 1
    listing = sender.sent_texts[0]
    assert listing.startswith("Active reminders:")
    assert "pay for the phone" in listing
    assert "check the gas" in listing
    assert "0 9 21 * *" in listing
    keyboard = sender.sent_keyboards[0]
    assert keyboard is not None
    labels = [button[0] for row in keyboard for button in row]
    callbacks = [button[1] for row in keyboard for button in row]
    assert labels == ["Cancel: pay for the phone", "Cancel: check the gas"]
    reminders = await fetch_reminders(session_factory)
    phone = next(reminder for reminder in reminders if reminder.body == "pay for the phone")
    assert f"reminder:cancel:{phone.id}" in callbacks

    # Pressing the cancel button retires the reminder and refreshes the list.
    await dispatch_update(
        application,
        make_callback_update(update_id=4, data=f"reminder:cancel:{phone.id}"),
    )
    assert sender.callback_answers[-1] == "Reminder cancelled."
    by_id = {reminder.id: reminder for reminder in await fetch_reminders(session_factory)}
    assert by_id[phone.id].status == "cancelled"
    assert len(sender.edits) == 1
    edited_text = sender.edits[0][1]
    assert "pay for the phone" not in edited_text
    assert "check the gas" in edited_text

    # Pressing again reports the already-inactive state.
    await dispatch_update(
        application,
        make_callback_update(update_id=5, data=f"reminder:cancel:{phone.id}"),
    )
    assert sender.callback_answers[-1] == "This reminder is no longer active."


async def test_cancel_cannot_touch_another_users_reminder(
    application, session_factory, extractor, sender, settings
) -> None:
    extractor.when(
        "pay for the phone",
        no_event_result(reminders=[one_shot_reminder("pay for the phone", "2026-01-08T12:00:00")]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Remind me in 7 days to pay for the phone",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    phone = (await fetch_reminders(session_factory))[0]
    # The fixture allowlist contains only USER_ID; a foreign user pressing a
    # button is filtered at the interface boundary before reaching the handler.
    foreign = make_callback_update(update_id=2, data=f"reminder:cancel:{phone.id}", user_id=999)
    await dispatch_update(application, foreign)
    assert (await fetch_reminders(session_factory))[0].status == "active"
    assert sender.callback_answers == []


async def test_empty_reminders_listing(application, sender) -> None:
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="/reminders",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    assert sender.sent_texts[0].startswith("You have no active reminders.")
    assert sender.sent_keyboards[0] is None


async def test_stale_completion_never_writes_reminders(
    application, session_factory, extractor, sender
) -> None:
    # The extraction for the original text is slow; an edit supersedes it before
    # the completion lands, so the old interpretation's reminders must never be
    # written. Mirror of the event and memory-fact staleness guarantee.
    sent_at = utc_datetime(2026, 1, 1)
    gate = asyncio.Event()

    async def delayed(extraction_input):
        await gate.wait()
        return no_event_result(
            reminders=[one_shot_reminder("pay for the phone", "2026-01-08T12:00:00")]
        )

    extractor.when("Remind me in 7 days", delayed)

    async def send_original():
        await dispatch_update(
            application,
            make_update(
                update_id=1,
                message_id=1,
                text="Remind me in 7 days to pay for the phone",
                sent_at=sent_at,
            ),
        )

    task = asyncio.create_task(send_original())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="just a note",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=5),
        ),
    )
    gate.set()
    await task

    assert await fetch_reminders(session_factory) == []
