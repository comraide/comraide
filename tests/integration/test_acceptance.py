import asyncio
import logging
from datetime import date, timedelta

import pytest
from sqlalchemy.exc import SQLAlchemyError

import journal_bot.processing as processing
from journal_bot.extraction import ExtractionError
from journal_bot.main import build_application
from journal_bot.persistence import (
    InboundObservation,
    create_engine_for_url,
    create_session_factory,
    upsert_inbound,
)
from journal_bot.reporting import stats_events
from tests.conftest import fetch_messages, fetch_users, inbound_rows, outbound_rows
from tests.helpers import CHAT_ID, TEST_TIMEZONE, USER_ID, event_result, make_update, utc_datetime


async def activity_stats(session_factory, day: date):
    async with session_factory() as session:
        return await stats_events(
            session,
            user_id    = USER_ID,
            event_type = "activity",
            date_from  = day,
            date_to    = day,
        )


async def test_a1_foreign_users_and_groups_are_not_persisted_or_sent_to_model(
    application, session_factory, extractor, sender
) -> None:
    at = utc_datetime(2026, 1, 1)
    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at, user_id=1000)
    )
    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 2,
            text       = "Ran 5 km",
            sent_at    = at,
            chat_id    = 300,
            chat_type  = "group",
        )
    )

    assert await fetch_messages(session_factory) == []
    assert extractor.calls == []
    assert sender.sent_texts == []


async def test_a2_message_is_stored_once_and_successful_reply_is_archived(
    settings, application, session_factory, extractor, sender
) -> None:
    extractor.when("Started a workout", event_result("workout", {"phase": "start"}))
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Started a workout",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )

    inbound  = await inbound_rows(session_factory)
    outbound = await outbound_rows(session_factory)
    assert len(inbound) == 1
    assert inbound[0].status == "ready"
    assert inbound[0].event_type == "workout"
    assert inbound[0].data == {"phase": "start"}
    assert len(outbound) == 1
    assert outbound[0].status == "ignored"
    assert outbound[0].body.startswith("Saved:")
    assert len(extractor.calls) == 1

    restarted_application = build_application(
        settings        = settings,
        session_factory = session_factory,
        sender          = sender,
        extractor       = extractor,
    )
    await restarted_application.recover_pending()
    assert len(await inbound_rows(session_factory)) == 1
    assert len(extractor.calls) == 1
    await restarted_application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 2,
            text       = "/list workout 2026-01-01 2026-01-01",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )
    assert "Started a workout" in sender.sent_texts[-1]


async def test_core_flow_edit_to_six_km_stats_and_duplicate_delivery(
    application, session_factory, extractor
) -> None:
    day     = date(2026, 1, 1)
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ran 6 km", event_result("activity", {"kind": "running", "distance_m": 6000}))

    original = make_update(
        update_id  = 1,
        message_id = 1,
        text       = "Ran 5 km",
        sent_at    = sent_at,
    )
    await application.handle_update(original)
    row = (await inbound_rows(session_factory))[0]
    assert row.event_type == "activity"
    assert row.data["distance_m"] == 5000

    edit = make_update(
        update_id  = 2,
        message_id = 1,
        text       = "Ran 6 km",
        sent_at    = sent_at,
        edited     = True,
        edit_at    = sent_at + timedelta(minutes=5),
    )
    await application.handle_update(edit)
    rows = await inbound_rows(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 6 km"
    assert rows[0].data["distance_m"] == 6000
    summary = await activity_stats(session_factory, day)
    assert summary.count == 1
    assert summary.distance_m_total == 6000

    calls_before_duplicate = len(extractor.calls)
    await application.handle_update(edit)
    assert len(extractor.calls) == calls_before_duplicate
    assert len(await inbound_rows(session_factory)) == 1


async def test_a3_late_model_result_for_old_text_is_discarded(
    application, session_factory, extractor
) -> None:
    sent_at       = utc_datetime(2026, 1, 1)
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    async def delayed_five(extraction_input):
        first_started.set()
        await release_first.wait()
        return event_result("activity", {"kind": "running", "distance_m": 5000})

    extractor.when("Ran 5 km", delayed_five)
    extractor.when("Ran 6 km", event_result("activity", {"kind": "running", "distance_m": 6000}))
    first = asyncio.create_task(
        application.handle_update(
            make_update(
                update_id  = 1,
                message_id = 1,
                text       = "Ran 5 km",
                sent_at    = sent_at,
            )
        )
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)

    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 1,
            text       = "Ran 6 km",
            sent_at    = sent_at,
            edited     = True,
            edit_at    = sent_at + timedelta(minutes=1),
        )
    )
    release_first.set()
    await asyncio.wait_for(first, timeout=1)

    rows = await inbound_rows(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 6 km"
    assert rows[0].data["distance_m"] == 6000
    assert len(await outbound_rows(session_factory)) == 1


async def test_stale_model_failure_does_not_overwrite_newer_pending_edit(
    application, session_factory, extractor
) -> None:
    sent_at       = utc_datetime(2026, 1, 1)
    first_started = asyncio.Event()
    release_first = asyncio.Event()

    async def delayed_failure(extraction_input):
        first_started.set()
        await release_first.wait()
        raise ExtractionError("model_invalid_json", retryable=False)

    extractor.when("Ran 5 km", delayed_failure)
    extractor.when("Ran 6 km", event_result("activity", {"kind": "running", "distance_m": 6000}))
    first = asyncio.create_task(
        application.handle_update(
            make_update(
                update_id  = 1,
                message_id = 1,
                text       = "Ran 5 km",
                sent_at    = sent_at,
            )
        )
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)
    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 1,
            text       = "Ran 6 km",
            sent_at    = sent_at,
            edited     = True,
            edit_at    = sent_at + timedelta(minutes=1),
        )
    )
    release_first.set()
    await asyncio.wait_for(first, timeout=1)

    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert row.event_type == "activity"
    assert row.data["distance_m"] == 6000


async def test_a4_category_change_removes_old_activity_and_json_keys(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    day     = sent_at.date()
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ate an apple", event_result("food", {"items": [{"name": "apple"}]}))

    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 1,
            text       = "Ate an apple",
            sent_at    = sent_at,
            edited     = True,
            edit_at    = sent_at + timedelta(minutes=1),
        )
    )

    row = (await inbound_rows(session_factory))[0]
    assert row.event_type == "food"
    assert "distance_m" not in row.data
    assert (await activity_stats(session_factory, day)).count == 0


async def test_a5_duplicates_unchanged_edits_stale_updates_and_equal_timestamp_ties(
    application, session_factory, extractor
) -> None:
    sent_at   = utc_datetime(2026, 1, 1)
    edit_time = sent_at + timedelta(minutes=10)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ran 7 km", event_result("activity", {"kind": "running", "distance_m": 7000}))
    original = make_update(
        update_id  = 10,
        message_id = 1,
        text       = "Ran 5 km",
        sent_at    = sent_at,
    )
    await application.handle_update(original)
    initial_calls = len(extractor.calls)

    await application.handle_update(original)
    unchanged_edit = make_update(
        update_id  = 11,
        message_id = 1,
        text       = "Ran 5 km",
        sent_at    = sent_at,
        edited     = True,
        edit_at    = edit_time,
    )
    await application.handle_update(unchanged_edit)
    assert len(extractor.calls) == initial_calls

    stale_changed = make_update(
        update_id  = 12,
        message_id = 1,
        text       = "Ran 7 km",
        sent_at    = sent_at,
        edited     = True,
        edit_at    = edit_time - timedelta(minutes=1),
    )
    await application.handle_update(stale_changed)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 5 km"
    assert len(extractor.calls) == initial_calls

    newer_equal_timestamp = make_update(
        update_id  = 13,
        message_id = 1,
        text       = "Ran 7 km",
        sent_at    = sent_at,
        edited     = True,
        edit_at    = edit_time,
    )
    await application.handle_update(newer_equal_timestamp)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 7 km"
    assert row.data["distance_m"] == 7000

    older_equal_timestamp = make_update(
        update_id  = 11,
        message_id = 1,
        text       = "Ran 5 km",
        sent_at    = sent_at,
        edited     = True,
        edit_at    = edit_time,
    )
    await application.handle_update(older_equal_timestamp)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 7 km"


async def test_a6_same_texts_are_independent_and_mixed_note_is_one_journal_row(
    application, session_factory, extractor
) -> None:
    day     = date(2026, 1, 1)
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when(
        "Walked 3 km and ate an apple",
        event_result("journal", {"details": ["walked 3 km", "ate an apple"]}),
    )
    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(update_id=2, message_id=2, text="Ran 5 km", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(
            update_id  = 3,
            message_id = 3,
            text       = "Walked 3 km and ate an apple",
            sent_at    = sent_at,
        )
    )

    summary = await activity_stats(session_factory, day)
    assert summary.count == 2
    assert summary.distance_m_total == 10000
    rows = await inbound_rows(session_factory)
    assert len(rows) == 3
    journal = [row for row in rows if row.event_type == "journal"]
    assert len(journal) == 1
    assert len(journal[0].data["details"]) == 2


async def test_a7_food_stats_count_explicit_calories_coverage(
    application, session_factory, extractor, sender
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Lunch, 540 kcal", event_result("food", {"calories_kcal": 540}))
    extractor.when("Ate an apple", event_result("food", {"items": [{"name": "apple"}]}))
    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Lunch, 540 kcal", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(update_id=2, message_id=2, text="Ate an apple", sent_at=sent_at)
    )

    async with session_factory() as session:
        summary = await stats_events(
            session,
            user_id    = USER_ID,
            event_type = "food",
            date_from  = date(2026, 1, 1),
            date_to    = date(2026, 1, 1),
        )
    assert summary.count == 2
    assert summary.calories_kcal_total == 540
    assert summary.calories_kcal_count == 1

    await application.handle_update(
        make_update(
            update_id  = 3,
            message_id = 3,
            text       = "/stats food 2026-01-01 2026-01-01",
            sent_at    = sent_at,
        )
    )
    assert "540 kcal; data available for 1 of 2 records" in sender.sent_texts[-1]


async def test_a8_yesterday_is_relative_to_original_send_even_after_next_day_edit(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1, hour=12)
    extractor.when(
        "Yesterday I ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000})
    )
    extractor.when(
        "Yesterday I ran 6 km", event_result("activity", {"kind": "running", "distance_m": 6000})
    )
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Yesterday I ran 5 km",
            sent_at    = sent_at,
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.event_date == date(2025, 12, 31)

    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 1,
            text       = "Yesterday I ran 6 km",
            sent_at    = sent_at,
            edited     = True,
            edit_at    = utc_datetime(2026, 1, 2, hour=9),
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.event_date == date(2025, 12, 31)
    assert row.data["distance_m"] == 6000
    assert extractor.calls[-1].reference_date == date(2026, 1, 1)


async def test_a9_model_timeout_preserves_text_and_retry_counts_event_once(
    application, session_factory, extractor, sender
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    failure = ExtractionError("model_timeout", retryable=True)
    extractor.when("Ran 5 km", [failure, failure])
    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.status == "failed"
    assert row.body == "Ran 5 km"
    assert (
        sender.sent_texts[-1]
        == "Text saved, but analysis failed. Edit the message or retry analysis"
    )

    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    retry_update = make_update(
        update_id           = 2,
        message_id          = 2,
        text                = "/retry",
        sent_at             = sent_at + timedelta(minutes=1),
        reply_to_message_id = 1,
    )
    await application.handle_update(retry_update)

    rows    = await inbound_rows(session_factory)
    target  = next(row for row in rows if row.telegram_message_id == 1)
    command = next(row for row in rows if row.telegram_message_id == 2)
    assert target.status == "ready"
    assert target.event_type == "activity"
    assert command.status == "ignored"
    assert len(extractor.calls) == 3
    assert (await activity_stats(session_factory, date(2026, 1, 1))).count == 1
    assert "Retrying analysis." in sender.sent_texts
    assert len(await outbound_rows(session_factory)) == 3

    await application.handle_update(retry_update)
    assert len(extractor.calls) == 3
    assert len(await outbound_rows(session_factory)) == 3


async def test_malformed_model_output_marks_failure_without_losing_text(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "Ran 5 km",
        ExtractionError("model_invalid_json", retryable=False),
    )
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Ran 5 km",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.status == "failed"
    assert row.body == "Ran 5 km"
    assert row.event_type is None
    assert row.data == {}


async def test_a10_questions_commands_and_replies_are_archived_but_not_counted(
    application, session_factory, extractor, sender
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 2,
            text       = "How much did I run in November?",
            sent_at    = sent_at,
        )
    )
    await application.handle_update(
        make_update(
            update_id  = 3,
            message_id = 3,
            text       = "/list activity 2026-01-01 2026-01-01",
            sent_at    = sent_at,
        )
    )
    await application.handle_update(
        make_update(
            update_id  = 4,
            message_id = 4,
            text       = "/stats activity 2026-01-01 2026-01-01",
            sent_at    = sent_at,
        )
    )

    inbound  = await inbound_rows(session_factory)
    outbound = await outbound_rows(session_factory)
    assert len(inbound) == 4
    assert len(outbound) == 4
    assert [row.status for row in inbound] == ["ready", "ignored", "ignored", "ignored"]
    assert all(row.status == "ignored" for row in outbound)
    assert "Found record: 1" in sender.sent_texts[-2]
    assert "Ran 5 km" in sender.sent_texts[-2]
    assert "Record: 1" in sender.sent_texts[-1]
    assert "How much did I run" not in sender.sent_texts[-2]
    summary = await activity_stats(session_factory, date(2026, 1, 1))
    assert summary.count == 1
    assert summary.distance_m_total == 5000


async def test_a11_restart_recovery_processes_interrupted_pending_row(
    settings, session_factory, sender, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    async with session_factory() as session:
        await upsert_inbound(
            session,
            InboundObservation(
                chat_id             = CHAT_ID,
                user_id             = USER_ID,
                telegram_message_id = 1,
                body                = "Ran 5 km",
                sent_at             = sent_at,
                source_changed_at   = sent_at,
                update_id           = 1,
                timezone            = TEST_TIMEZONE,
                language_code       = "en",
                reply_to_message_id = None,
            ),
        )
        await session.commit()

    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    restarted_application = build_application(
        settings        = settings,
        session_factory = session_factory,
        sender          = sender,
        extractor       = extractor,
    )
    await restarted_application.recover_pending()

    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert row.event_type == "activity"
    assert len(extractor.calls) == 1


async def test_a12_empty_allowlist_allows_and_isolates_multiple_users(
    settings, session_factory, extractor, sender
) -> None:
    unrestricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset()})
    application           = build_application(
        settings        = unrestricted_settings,
        session_factory = session_factory,
        sender          = sender,
        extractor       = extractor,
    )
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "User one ran 5 km",
        event_result("activity", {"kind": "running", "distance_m": 5000}),
    )
    extractor.when(
        "User two ran 8 km",
        event_result("activity", {"kind": "running", "distance_m": 8000}),
    )

    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "User one ran 5 km",
            sent_at    = sent_at,
            user_id    = 101,
            chat_id    = 9001,
        )
    )
    await application.handle_update(
        make_update(
            update_id  = 2,
            message_id = 1,
            text       = "User two ran 8 km",
            sent_at    = sent_at + timedelta(minutes=1),
            user_id    = 202,
            chat_id    = 9002,
        )
    )

    users = await fetch_users(session_factory)
    assert [user.telegram_user_id for user in users] == [101, 202]
    rows         = await fetch_messages(session_factory)
    rows_by_chat = {(row.chat_id, row.direction): row.user_id for row in rows}
    assert rows_by_chat[9001, "inbound"] == 101
    assert rows_by_chat[9001, "outbound"] == 101
    assert rows_by_chat[9002, "inbound"] == 202
    assert rows_by_chat[9002, "outbound"] == 202

    await application.handle_update(
        make_update(
            update_id  = 3,
            message_id = 2,
            text       = "/stats activity 2026-01-01 2026-01-01",
            sent_at    = sent_at + timedelta(minutes=2),
            user_id    = 101,
            chat_id    = 9001,
        )
    )
    assert "Distance: 5 km" in sender.sent_texts[-1]
    await application.handle_update(
        make_update(
            update_id  = 4,
            message_id = 2,
            text       = "/stats activity 2026-01-01 2026-01-01",
            sent_at    = sent_at + timedelta(minutes=3),
            user_id    = 202,
            chat_id    = 9002,
        )
    )
    assert "Distance: 8 km" in sender.sent_texts[-1]

    await application.handle_update(
        make_update(
            update_id  = 5,
            message_id = 3,
            text       = "/list activity 2026-01-01 2026-01-01",
            sent_at    = sent_at + timedelta(minutes=4),
            user_id    = 101,
            chat_id    = 9001,
        )
    )
    assert "User one ran 5 km" in sender.sent_texts[-1]
    assert "User two ran 8 km" not in sender.sent_texts[-1]
    await application.handle_update(
        make_update(
            update_id  = 6,
            message_id = 3,
            text       = "/list activity 2026-01-01 2026-01-01",
            sent_at    = sent_at + timedelta(minutes=5),
            user_id    = 202,
            chat_id    = 9002,
        )
    )
    assert "User two ran 8 km" in sender.sent_texts[-1]
    assert "User one ran 5 km" not in sender.sent_texts[-1]


async def test_a13_non_empty_allowlist_accepts_listed_users_and_ignores_unlisted(
    settings, session_factory, extractor, sender
) -> None:
    restricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset({101, 202})})
    application         = build_application(
        settings        = restricted_settings,
        session_factory = session_factory,
        sender          = sender,
        extractor       = extractor,
    )
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Allowed user one note", event_result("journal", {}))
    extractor.when("Allowed user two note", event_result("journal", {}))

    for update_id, user_id, chat_id, text in [
        (1, 101, 9001, "Allowed user one note"),
        (2, 202, 9002, "Allowed user two note"),
        (3, 303, 9003, "Unlisted user note"),
    ]:
        await application.handle_update(
            make_update(
                update_id  = update_id,
                message_id = 1,
                text       = text,
                sent_at    = sent_at + timedelta(minutes=update_id),
                user_id    = user_id,
                chat_id    = chat_id,
            )
        )

    users = await fetch_users(session_factory)
    assert [user.telegram_user_id for user in users] == [101, 202]
    inbound = await inbound_rows(session_factory)
    assert {row.user_id for row in inbound} == {101, 202}
    assert len(inbound) == 2
    assert len(extractor.calls) == 2
    assert len(sender.sent_texts) == 2


async def test_a14_language_code_is_stored_updated_and_falls_back(
    application, session_factory, sender, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    await application.handle_update(
        make_update(
            update_id     = 1,
            message_id    = 1,
            text          = "/help",
            sent_at       = sent_at,
            language_code = None,
        )
    )
    users = await fetch_users(session_factory)
    assert len(users) == 1
    assert users[0].language_code is None
    assert sender.sent_texts[-1].startswith("This is a personal journal")

    await application.handle_update(
        make_update(
            update_id     = 2,
            message_id    = 2,
            text          = "/help",
            sent_at       = sent_at + timedelta(minutes=1),
            language_code = "ru",
        )
    )
    users = await fetch_users(session_factory)
    assert len(users) == 1
    assert users[0].language_code == "ru"
    assert sender.sent_texts[-1].startswith("Это личный дневник")

    replies_before_edit = len(sender.sent_texts)
    await application.handle_update(
        make_update(
            update_id     = 3,
            message_id    = 2,
            text          = "/help",
            sent_at       = sent_at + timedelta(minutes=1),
            edited        = True,
            edit_at       = sent_at + timedelta(minutes=2),
            language_code = "ru-RU",
        )
    )
    users = await fetch_users(session_factory)
    assert len(users) == 1
    assert users[0].language_code == "ru-RU"
    assert len(sender.sent_texts) == replies_before_edit

    await application.handle_update(
        make_update(
            update_id     = 4,
            message_id    = 3,
            text          = "/help",
            sent_at       = sent_at + timedelta(minutes=3),
            language_code = "ru-RU",
        )
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"
    assert sender.sent_texts[-1].startswith("This is a personal journal")

    await application.handle_update(
        make_update(
            update_id     = 5,
            message_id    = 4,
            text          = "/help",
            sent_at       = sent_at + timedelta(minutes=4),
            language_code = None,
        )
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code is None
    assert sender.sent_texts[-1].startswith("This is a personal journal")
    assert extractor.calls == []


async def test_a15_russian_activity_uses_locale_prompt_and_deterministic_metric_parsing(
    application, session_factory, extractor, sender
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "Вчера я пробежал",
        event_result("activity", {"kind": "running"}),
    )
    await application.handle_update(
        make_update(
            update_id     = 1,
            message_id    = 1,
            text          = "Вчера я пробежал 5 км за 27 минут",
            sent_at       = sent_at,
            language_code = "ru",
        )
    )

    users = await fetch_users(session_factory)
    row   = (await inbound_rows(session_factory))[0]
    assert users[0].language_code == "ru"
    assert extractor.calls[0].locale == "ru"
    assert row.event_date == date(2025, 12, 31)
    assert row.data == {"kind": "running", "distance_m": 5000, "duration_s": 1620}
    assert sender.sent_texts[-1] == "Сохранено: бег | 5 км | 27 мин"  # noqa: RUF001

    await application.handle_update(
        make_update(
            update_id     = 2,
            message_id    = 2,
            text          = "/stats activity 2025-12-31 2025-12-31",
            sent_at       = sent_at + timedelta(minutes=1),
            language_code = "ru",
        )
    )
    assert "Дистанция: 5 км" in sender.sent_texts[-1]
    assert "Длительность: 27 мин" in sender.sent_texts[-1]


async def test_russian_failure_and_retry_copy_is_localized(
    application, sender, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "Временная ошибка",
        [
            ExtractionError("model_api_error", retryable=False),
            event_result("journal", {}),
        ],
    )
    await application.handle_update(
        make_update(
            update_id     = 1,
            message_id    = 1,
            text          = "Временная ошибка",
            sent_at       = sent_at,
            language_code = "ru",
        )
    )
    assert sender.sent_texts[-1] == (
        "Текст сохранён, но анализ не удался. Отредактируйте сообщение или повторите анализ"
    )

    await application.handle_update(
        make_update(
            update_id           = 2,
            message_id          = 2,
            text                = "/retry",
            sent_at             = sent_at + timedelta(minutes=1),
            language_code       = "ru",
            reply_to_message_id = 1,
        )
    )
    assert "Повторяю анализ." in sender.sent_texts
    assert sender.sent_texts[-1] == "Обновлено: заметка"


async def test_retry_does_not_target_another_users_failed_message(
    settings, session_factory, extractor, sender
) -> None:
    unrestricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset()})
    application           = build_application(
        settings        = unrestricted_settings,
        session_factory = session_factory,
        sender          = sender,
        extractor       = extractor,
    )
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "Failing user one note",
        ExtractionError("model_unavailable", retryable=False),
    )
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Failing user one note",
            sent_at    = sent_at,
            user_id    = 101,
            chat_id    = 9001,
        )
    )
    target = (await inbound_rows(session_factory))[0]
    assert target.user_id == 101
    assert target.status == "failed"
    failed_generation = target.generation

    await application.handle_update(
        make_update(
            update_id           = 2,
            message_id          = 2,
            text                = "/retry",
            sent_at             = sent_at + timedelta(minutes=1),
            user_id             = 202,
            chat_id             = 9001,
            reply_to_message_id = 1,
        )
    )

    target = (await inbound_rows(session_factory))[0]
    assert target.status == "failed"
    assert target.generation == failed_generation
    assert sender.sent_texts[-1] == "Send /retry as a reply to your unanalyzed message."


async def test_invalid_command_period_gets_example(application, sender) -> None:
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "/stats activity 2026-01-02 2026-01-01",
            sent_at    = utc_datetime(2026, 1, 2),
        )
    )
    assert "Example: /stats activity" in sender.sent_texts[-1]


async def test_send_failure_does_not_invalidate_committed_event(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    sender.fail_next = True
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Ran 5 km",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert row.event_type == "activity"
    assert await outbound_rows(session_factory) == []


async def test_database_failure_prevents_reply_and_inference(settings, extractor, sender) -> None:
    bad_engine      = create_engine_for_url(
        "postgresql+psycopg://postgres@localhost:59999/journal_bot_test",
        pool_size=1,
    )
    bad_factory     = create_session_factory(bad_engine)
    bad_application = build_application(
        settings        = settings,
        session_factory = bad_factory,
        sender          = sender,
        extractor       = extractor,
    )
    try:
        with pytest.raises(SQLAlchemyError):
            await bad_application.handle_update(
                make_update(
                    update_id  = 1,
                    message_id = 1,
                    text       = "Ran 5 km",
                    sent_at    = utc_datetime(2026, 1, 1),
                )
            )
    finally:
        await bad_engine.dispose()
    assert extractor.calls == []
    assert sender.sent_texts == []


async def test_deterministic_units_fill_missing_model_values(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "Yesterday I ran 5 km for 27 minutes",
        event_result("activity", {"kind": "running"}),
    )
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "Yesterday I ran 5 km for 27 minutes",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.data["distance_m"] == 5000
    assert row.data["duration_s"] == 1620


async def test_redelivery_after_post_intake_database_failure_resumes_pending(
    application,
    extractor,
    session_factory,
    monkeypatch,
) -> None:
    update = make_update(
        update_id  = 1,
        message_id = 1,
        text       = "Ran 5 km",
        sent_at    = utc_datetime(2026, 1, 1),
    )
    extractor.when("Ran", event_result("activity", {"kind": "running", "distance_m": 5000}))
    original_apply = processing.apply_extraction_result
    failed         = False

    async def fail_first_apply(*args, **kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise SQLAlchemyError("injected post-intake failure")
        return await original_apply(*args, **kwargs)

    monkeypatch.setattr(processing, "apply_extraction_result", fail_first_apply)
    with pytest.raises(SQLAlchemyError):
        await application.handle_update(update)
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "pending"

    await application.handle_update(update)
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "ready"
    assert rows[0].event_type == "activity"
    assert len(extractor.calls) == 2


async def test_retry_without_valid_target_gets_instruction(application, sender) -> None:
    await application.handle_update(
        make_update(
            update_id  = 1,
            message_id = 1,
            text       = "/retry",
            sent_at    = utc_datetime(2026, 1, 1),
        )
    )
    assert sender.sent_texts[-1] == "Send /retry as a reply to your unanalyzed message."


async def test_concurrent_duplicate_intake_commits_one_row(session_factory) -> None:
    sent_at     = utc_datetime(2026, 1, 1)
    observation = InboundObservation(
        chat_id             = CHAT_ID,
        user_id             = USER_ID,
        telegram_message_id = 1,
        body                = "Ran 5 km",
        sent_at             = sent_at,
        source_changed_at   = sent_at,
        update_id           = 1,
        timezone            = TEST_TIMEZONE,
        language_code       = "en",
        reply_to_message_id = None,
    )

    async def intake() -> None:
        async with session_factory() as session:
            await upsert_inbound(session, observation)
            await session.commit()

    await asyncio.gather(intake(), intake())
    rows  = await inbound_rows(session_factory)
    users = await fetch_users(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 5 km"
    assert [user.telegram_user_id for user in users] == [USER_ID]


async def test_debug_logging_emits_truncated_colored_categories(
    application, sender, extractor, caplog
) -> None:
    long_text = "x" * 250
    extractor.when(long_text, event_result("journal", {}))
    with caplog.at_level(logging.DEBUG):
        await application.handle_update(
            make_update(
                update_id  = 1,
                message_id = 1,
                text       = long_text,
                sent_at    = utc_datetime(2026, 1, 1),
            )
        )

    inbound = [r for r in caplog.records if r.name == "journal_bot.telegram.in"]
    assert len(inbound) == 1
    inbound_message = inbound[0].getMessage()
    assert "message received" in inbound_message
    assert "edited=False" in inbound_message
    assert "x" * 100 + "..." in inbound_message
    assert "x" * 101 not in inbound_message

    outbound = [r for r in caplog.records if r.name == "journal_bot.telegram.out"]
    assert len(outbound) == 1
    assert "answer sent" in outbound[0].getMessage()

    sql = [r for r in caplog.records if r.name == "journal_bot.sql"]
    assert sql
    assert any("INSERT INTO messages" in r.getMessage() for r in sql)
    assert any("params=" in r.getMessage() for r in sql)


async def test_info_level_does_not_emit_content_entries(
    application, sender, extractor, caplog
) -> None:
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running"}))
    with caplog.at_level(logging.INFO):
        await application.handle_update(
            make_update(
                update_id  = 1,
                message_id = 1,
                text       = "Ran 5 km",
                sent_at    = utc_datetime(2026, 1, 1),
            )
        )

    content_loggers = {
        "journal_bot.telegram.in",
        "journal_bot.telegram.out",
        "journal_bot.sql",
    }
    assert not [r for r in caplog.records if r.name in content_loggers]
