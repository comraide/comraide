import asyncio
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
from tests.conftest import fetch_messages, inbound_rows, outbound_rows
from tests.helpers import CHAT_ID, TEST_TIMEZONE, event_result, make_update, utc_datetime


async def activity_stats(session_factory, day: date):
    async with session_factory() as session:
        return await stats_events(
            session,
            chat_id=CHAT_ID,
            event_type="activity",
            date_from=day,
            date_to=day,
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
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=at,
            chat_id=300,
            chat_type="group",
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
            update_id=1,
            message_id=1,
            text="Started a workout",
            sent_at=utc_datetime(2026, 1, 1),
        )
    )

    inbound = await inbound_rows(session_factory)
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
        settings=settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    await restarted_application.recover_pending()
    assert len(await inbound_rows(session_factory)) == 1
    assert len(extractor.calls) == 1
    await restarted_application.handle_update(
        make_update(
            update_id=2,
            message_id=2,
            text="/list workout 2026-01-01 2026-01-01",
            sent_at=utc_datetime(2026, 1, 1),
        )
    )
    assert "Started a workout" in sender.sent_texts[-1]


async def test_core_flow_edit_to_six_km_stats_and_duplicate_delivery(
    application, session_factory, extractor
) -> None:
    day = date(2026, 1, 1)
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ran 6 km", event_result("activity", {"kind": "running", "distance_m": 6000}))

    original = make_update(
        update_id=1,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
    )
    await application.handle_update(original)
    row = (await inbound_rows(session_factory))[0]
    assert row.event_type == "activity"
    assert row.data["distance_m"] == 5000

    edit = make_update(
        update_id=2,
        message_id=1,
        text="Ran 6 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=5),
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
    sent_at = utc_datetime(2026, 1, 1)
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
                update_id=1,
                message_id=1,
                text="Ran 5 km",
                sent_at=sent_at,
            )
        )
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)

    await application.handle_update(
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=1),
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
    sent_at = utc_datetime(2026, 1, 1)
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
                update_id=1,
                message_id=1,
                text="Ran 5 km",
                sent_at=sent_at,
            )
        )
    )
    await asyncio.wait_for(first_started.wait(), timeout=1)
    await application.handle_update(
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=1),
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
    day = sent_at.date()
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ate an apple", event_result("food", {"items": [{"name": "apple"}]}))

    await application.handle_update(
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    await application.handle_update(
        make_update(
            update_id=2,
            message_id=1,
            text="Ate an apple",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=1),
        )
    )

    row = (await inbound_rows(session_factory))[0]
    assert row.event_type == "food"
    assert "distance_m" not in row.data
    assert (await activity_stats(session_factory, day)).count == 0


async def test_a5_duplicates_unchanged_edits_stale_updates_and_equal_timestamp_ties(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    edit_time = sent_at + timedelta(minutes=10)
    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    extractor.when("Ran 7 km", event_result("activity", {"kind": "running", "distance_m": 7000}))
    original = make_update(
        update_id=10,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
    )
    await application.handle_update(original)
    initial_calls = len(extractor.calls)

    await application.handle_update(original)
    unchanged_edit = make_update(
        update_id=11,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
        edited=True,
        edit_at=edit_time,
    )
    await application.handle_update(unchanged_edit)
    assert len(extractor.calls) == initial_calls

    stale_changed = make_update(
        update_id=12,
        message_id=1,
        text="Ran 7 km",
        sent_at=sent_at,
        edited=True,
        edit_at=edit_time - timedelta(minutes=1),
    )
    await application.handle_update(stale_changed)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 5 km"
    assert len(extractor.calls) == initial_calls

    newer_equal_timestamp = make_update(
        update_id=13,
        message_id=1,
        text="Ran 7 km",
        sent_at=sent_at,
        edited=True,
        edit_at=edit_time,
    )
    await application.handle_update(newer_equal_timestamp)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 7 km"
    assert row.data["distance_m"] == 7000

    older_equal_timestamp = make_update(
        update_id=11,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
        edited=True,
        edit_at=edit_time,
    )
    await application.handle_update(older_equal_timestamp)
    row = (await inbound_rows(session_factory))[0]
    assert row.body == "Ran 7 km"


async def test_a6_same_texts_are_independent_and_mixed_note_is_one_journal_row(
    application, session_factory, extractor
) -> None:
    day = date(2026, 1, 1)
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
            update_id=3,
            message_id=3,
            text="Walked 3 km and ate an apple",
            sent_at=sent_at,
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
            chat_id=CHAT_ID,
            event_type="food",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 1),
        )
    assert summary.count == 2
    assert summary.calories_kcal_total == 540
    assert summary.calories_kcal_count == 1

    await application.handle_update(
        make_update(
            update_id=3,
            message_id=3,
            text="/stats food 2026-01-01 2026-01-01",
            sent_at=sent_at,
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
            update_id=1,
            message_id=1,
            text="Yesterday I ran 5 km",
            sent_at=sent_at,
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.event_date == date(2025, 12, 31)

    await application.handle_update(
        make_update(
            update_id=2,
            message_id=1,
            text="Yesterday I ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=utc_datetime(2026, 1, 2, hour=9),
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
        update_id=2,
        message_id=2,
        text="/retry",
        sent_at=sent_at + timedelta(minutes=1),
        reply_to_message_id=1,
    )
    await application.handle_update(retry_update)

    rows = await inbound_rows(session_factory)
    target = next(row for row in rows if row.telegram_message_id == 1)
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
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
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
            update_id=2,
            message_id=2,
            text="How much did I run in November?",
            sent_at=sent_at,
        )
    )
    await application.handle_update(
        make_update(
            update_id=3,
            message_id=3,
            text="/list activity 2026-01-01 2026-01-01",
            sent_at=sent_at,
        )
    )
    await application.handle_update(
        make_update(
            update_id=4,
            message_id=4,
            text="/stats activity 2026-01-01 2026-01-01",
            sent_at=sent_at,
        )
    )

    inbound = await inbound_rows(session_factory)
    outbound = await outbound_rows(session_factory)
    assert len(inbound) == 4
    assert len(outbound) == 4
    assert [row.status for row in inbound] == ["ready", "ignored", "ignored", "ignored"]
    assert all(row.status == "ignored" for row in outbound)
    assert "Found records: 1" in sender.sent_texts[-2]
    assert "Ran 5 km" in sender.sent_texts[-2]
    assert "Records: 1" in sender.sent_texts[-1]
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
                chat_id=CHAT_ID,
                telegram_message_id=1,
                body="Ran 5 km",
                sent_at=sent_at,
                source_changed_at=sent_at,
                update_id=1,
                timezone=TEST_TIMEZONE,
                reply_to_message_id=None,
            ),
        )
        await session.commit()

    extractor.when("Ran 5 km", event_result("activity", {"kind": "running", "distance_m": 5000}))
    restarted_application = build_application(
        settings=settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    await restarted_application.recover_pending()

    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert row.event_type == "activity"
    assert len(extractor.calls) == 1


async def test_invalid_command_period_gets_example(application, sender) -> None:
    await application.handle_update(
        make_update(
            update_id=1,
            message_id=1,
            text="/stats activity 2026-01-02 2026-01-01",
            sent_at=utc_datetime(2026, 1, 2),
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
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
        )
    )
    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert row.event_type == "activity"
    assert await outbound_rows(session_factory) == []


async def test_database_failure_prevents_reply_and_inference(settings, extractor, sender) -> None:
    bad_engine = create_engine_for_url(
        "postgresql+psycopg://postgres@localhost:59999/journal_bot_test",
        pool_size=1,
    )
    bad_factory = create_session_factory(bad_engine)
    bad_application = build_application(
        settings=settings,
        session_factory=bad_factory,
        sender=sender,
        extractor=extractor,
    )
    try:
        with pytest.raises(SQLAlchemyError):
            await bad_application.handle_update(
                make_update(
                    update_id=1,
                    message_id=1,
                    text="Ran 5 km",
                    sent_at=utc_datetime(2026, 1, 1),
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
            update_id=1,
            message_id=1,
            text="Yesterday I ran 5 km for 27 minutes",
            sent_at=utc_datetime(2026, 1, 1),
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
        update_id=1,
        message_id=1,
        text="Ran 5 km",
        sent_at=utc_datetime(2026, 1, 1),
    )
    extractor.when("Ran", event_result("activity", {"kind": "running", "distance_m": 5000}))
    original_apply = processing.apply_extraction_result
    failed = False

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
            update_id=1,
            message_id=1,
            text="/retry",
            sent_at=utc_datetime(2026, 1, 1),
        )
    )
    assert sender.sent_texts[-1] == "Send /retry as a reply to your unanalyzed message."


async def test_concurrent_duplicate_intake_commits_one_row(session_factory) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    observation = InboundObservation(
        chat_id=CHAT_ID,
        telegram_message_id=1,
        body="Ran 5 km",
        sent_at=sent_at,
        source_changed_at=sent_at,
        update_id=1,
        timezone=TEST_TIMEZONE,
        reply_to_message_id=None,
    )

    async def intake() -> None:
        async with session_factory() as session:
            await upsert_inbound(session, observation)
            await session.commit()

    await asyncio.gather(intake(), intake())
    rows = await inbound_rows(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 5 km"
