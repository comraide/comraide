import asyncio
import logging
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import update as sql_update
from sqlalchemy.exc import SQLAlchemyError

import comraide.storage.repositories as repositories
from comraide.core.domain.channels import ChannelType
from comraide.core.domain.extraction import ExtractionError
from comraide.core.domain.journal import InboundObservation
from comraide.core.domain.ports import PersistenceError
from comraide.storage.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.storage.models import UserRow
from comraide.storage.repositories import stats_events, upsert_inbound
from comraide.telegram.polling import build_application, dispatch_update
from tests.conftest import (
    fetch_events,
    fetch_facts,
    fetch_messages,
    fetch_users,
    inbound_rows,
    outbound_rows,
)
from tests.helpers import (
    CHAT_ID,
    TEST_TIMEZONE,
    USER_ID,
    child_payload,
    event_result,
    events_result,
    make_callback_update,
    make_update,
    no_event_result,
    root_payload,
    utc_datetime,
)


async def tag_stats(session_factory, tag: str, day: date):
    async with session_factory() as session:
        return await stats_events(
            session,
            user_id=USER_ID,
            tag=tag,
            date_from=day,
            date_to=day,
        )


async def test_a1_foreign_users_and_groups_are_not_persisted_or_sent_to_model(
    application, session_factory, extractor, sender
) -> None:
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at, user_id=1000),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=at,
            chat_id=300,
            chat_type="group",
        ),
    )

    assert await fetch_messages(session_factory) == []
    assert extractor.calls == []
    assert sender.sent_texts == []


async def test_a2_message_is_stored_once_and_successful_reply_is_archived(
    settings, application, session_factory, extractor, sender
) -> None:
    extractor.when("Started a workout", event_result(["workout"], {"phase": "start"}))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Started a workout",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )

    inbound = await inbound_rows(session_factory)
    outbound = await outbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert len(inbound) == 1
    assert inbound[0].status == "ready"
    assert len(events) == 1
    assert events[0].tags == ["workout"]
    assert events[0].data == {"phase": "start"}
    assert events[0].event_date == date(2026, 1, 1)
    assert events[0].parent_id is None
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
    await dispatch_update(
        restarted_application,
        make_update(
            update_id=2,
            message_id=2,
            text="/list workout 2026-01-01 2026-01-01",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    assert "Started a workout" in sender.sent_texts[-1]


async def test_workout_message_produces_hierarchical_events(
    application, session_factory, extractor, sender
) -> None:
    text = "I made a workout. Squats 4 sets 80kg x 8. Bench-press 4 sets 60kg x 8"
    extractor.when(
        "workout",
        event_result(
            ["workout"],
            {},
            children=[
                child_payload(
                    ["workout", "squats"],
                    {"exercise": "squats", "sets": [{"weight_kg": 80, "reps": 8, "count": 4}]},
                ),
                child_payload(
                    ["workout", "bench-press"],
                    {"exercise": "bench press", "sets": [{"weight_kg": 60, "reps": 8, "count": 4}]},
                ),
            ],
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text=text,
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )

    events = await fetch_events(session_factory)
    assert len(events) == 3
    roots = [event for event in events if event.parent_id is None]
    children = [event for event in events if event.parent_id is not None]
    assert len(roots) == 1
    assert roots[0].tags == ["workout"]
    assert len(children) == 2
    assert all(child.parent_id == roots[0].id for child in children)
    assert all(child.message_id == roots[0].message_id for child in children)
    squats = next(child for child in children if "squats" in child.tags)
    assert squats.data["exercise"] == "squats"

    confirmation = sender.sent_texts[-1]
    lines = confirmation.split("\n")
    assert lines[0].startswith("Saved: workout")
    assert any(line.startswith("- workout, squats") for line in lines)
    assert any(line.startswith("- workout, bench-press") for line in lines)


async def test_core_flow_edit_replaces_events_and_duplicate_delivery(
    application, session_factory, extractor
) -> None:
    day = date(2026, 1, 1)
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].data["distance_km"] == 5

    edit = make_update(
        update_id=2,
        message_id=1,
        text="Ran 6 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=5),
    )
    await dispatch_update(application, edit)
    rows = await inbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 6 km"
    assert len(events) == 1
    assert events[0].data["distance_km"] == 6

    summary = await tag_stats(session_factory, "running", day)
    assert summary.count == 1
    distance = next(item for item in summary.sums if item.key == "distance_km")
    assert distance.total == 6

    calls_before_duplicate = len(extractor.calls)
    await dispatch_update(application, edit)
    assert len(extractor.calls) == calls_before_duplicate
    assert len(await inbound_rows(session_factory)) == 1


async def test_a3_late_model_result_for_old_text_is_discarded(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    gate = asyncio.Event()

    async def delayed(extraction_input):
        await gate.wait()
        return event_result(["running"], {"distance_km": 5})

    extractor.when("Ran 5 km", delayed)
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    async def send_original():
        await dispatch_update(
            application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
        )

    task = asyncio.create_task(send_original())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    edit = make_update(
        update_id=2,
        message_id=1,
        text="Ran 6 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=5),
    )
    await dispatch_update(application, edit)
    gate.set()
    await task

    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].data["distance_km"] == 6


async def test_stale_model_failure_does_not_overwrite_newer_pending_edit(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    gate = asyncio.Event()

    async def delayed_failure(extraction_input):
        await gate.wait()
        raise ExtractionError("model_transient_error", retryable=False)

    extractor.when("Ran 5 km", delayed_failure)
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    task = asyncio.create_task(
        dispatch_update(
            application,
            make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at),
        )
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=5),
        ),
    )
    gate.set()
    await task

    rows = await inbound_rows(session_factory)
    assert rows[0].status == "ready"
    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].data["distance_km"] == 6


async def test_a4_category_change_removes_old_events_and_keys(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ate an apple", event_result(["food"], {"items": ["apple"]}))

    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ate an apple",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=3),
        ),
    )

    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].tags == ["food"]
    assert "distance_km" not in events[0].data
    running = await tag_stats(session_factory, "running", date(2026, 1, 1))
    assert running.count == 0


async def test_a5_duplicates_unchanged_edits_stale_updates_and_equal_timestamp_ties(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    original = make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    await dispatch_update(application, original)
    calls = len(extractor.calls)

    await dispatch_update(application, original)
    assert len(extractor.calls) == calls

    unchanged_edit = make_update(
        update_id=2,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=2),
    )
    await dispatch_update(application, unchanged_edit)
    assert len(extractor.calls) == calls

    stale = make_update(
        update_id=1,
        message_id=1,
        text="Ran 6 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=1),
    )
    await dispatch_update(application, stale)
    rows = await inbound_rows(session_factory)
    assert rows[0].body == "Ran 5 km"

    tie_edit = make_update(
        update_id=3,
        message_id=1,
        text="Ran 6 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=2),
    )
    await dispatch_update(application, tie_edit)
    rows = await inbound_rows(session_factory)
    assert rows[0].body == "Ran 6 km"

    older_tie = make_update(
        update_id=2,
        message_id=1,
        text="Ran 5 km",
        sent_at=sent_at,
        edited=True,
        edit_at=sent_at + timedelta(minutes=2),
    )
    await dispatch_update(application, older_tie)
    rows = await inbound_rows(session_factory)
    assert rows[0].body == "Ran 6 km"


async def test_a6_same_texts_are_independent_and_mixed_note_stays_journal(
    application, session_factory, extractor
) -> None:
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when(
        "Walked 3 km and ate an apple",
        event_result(["journal"], {"details": ["walked 3 km", "ate an apple"]}),
    )
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at)
    )
    await dispatch_update(
        application, make_update(update_id=2, message_id=2, text="Ran 5 km", sent_at=at)
    )
    await dispatch_update(
        application,
        make_update(update_id=3, message_id=3, text="Walked 3 km and ate an apple", sent_at=at),
    )

    events = await fetch_events(session_factory)
    assert len(events) == 3
    running = [event for event in events if "running" in event.tags]
    assert len(running) == 2
    journal = [event for event in events if "journal" in event.tags]
    assert len(journal) == 1
    stats = await tag_stats(session_factory, "running", date(2026, 1, 1))
    assert stats.count == 2
    journal_stats = await tag_stats(session_factory, "journal", date(2026, 1, 1))
    assert journal_stats.count == 1


async def test_a7_stats_sums_numeric_keys_generically_with_coverage(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5, "duration_min": 27}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))
    extractor.when("Lunch", event_result(["food"], {"calories_kcal": 540}))
    at = utc_datetime(2026, 1, 1)
    for index, text in enumerate(["Ran 5 km", "Ran 6 km", "Lunch"], start=1):
        await dispatch_update(
            application, make_update(update_id=index, message_id=index, text=text, sent_at=at)
        )

    await dispatch_update(
        application,
        make_update(
            update_id=10,
            message_id=10,
            text="/stats running 2026-01-01 2026-01-01",
            sent_at=at,
        ),
    )
    reply = sender.sent_texts[-1]
    assert "Records: 2" in reply
    assert "distance_km: 11" in reply
    assert "2 of 2" in reply
    assert "duration_min: 27" in reply
    assert "1 of 2" in reply
    assert "calories" not in reply


async def test_a8_model_gets_original_send_datetime_even_after_next_day_edit(
    application, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1, hour=12)
    extractor.when(
        "Yesterday I ran 5 km",
        event_result(["running"], {"distance_km": 5}, event_date="2025-12-31"),
    )

    await dispatch_update(
        application,
        make_update(update_id=1, message_id=1, text="Yesterday I ran 5 km", sent_at=sent_at),
    )
    assert extractor.calls[0].reference_datetime.date() == date(2026, 1, 1)

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Yesterday I ran 5 km!",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(days=1),
        ),
    )
    assert extractor.calls[-1].reference_datetime.date() == date(2026, 1, 1)


async def test_a9_model_timeout_preserves_text_and_retry_counts_event_once(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "Ran 5 km",
        [
            ExtractionError("model_transient_error", retryable=True),
            ExtractionError("model_transient_error", retryable=True),
            event_result(["running"], {"distance_km": 5}),
        ],
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "failed"
    assert sender.sent_texts[-1].startswith("Text saved, but analysis failed")

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="/retry",
            sent_at=utc_datetime(2026, 1, 1, minute=5),
            reply_to_message_id=1,
        ),
    )
    rows = await inbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert rows[0].status == "ready"
    assert len(events) == 1
    stats = await tag_stats(session_factory, "running", date(2026, 1, 1))
    assert stats.count == 1


async def test_malformed_model_output_marks_failure_without_losing_text(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", ExtractionError("model_invalid_schema", retryable=False))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "failed"
    assert rows[0].body == "Ran 5 km"
    assert await fetch_events(session_factory) == []


async def test_a10_questions_commands_and_replies_are_archived_but_not_counted(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("How much did I run", no_event_result())
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="How much did I run?", sent_at=at)
    )
    rows = await inbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert rows[0].status == "ignored"
    assert events == []
    assert sender.sent_texts[-1] == "Saved without an event. Commands: /help, /list, /stats."

    inbound_before = len(await inbound_rows(session_factory))
    await dispatch_update(
        application, make_update(update_id=2, message_id=2, text="/help", sent_at=at)
    )
    inbound_rows_after = await inbound_rows(session_factory)
    assert len(inbound_rows_after) == inbound_before + 1
    command_row = inbound_rows_after[-1]
    assert command_row.status == "ignored"
    assert "personal journal" in sender.sent_texts[-1]
    assert await fetch_events(session_factory) == []


async def test_a11_restart_recovery_processes_interrupted_pending_row(
    settings, session_factory, sender, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    async with session_factory() as session:
        await upsert_inbound(
            session,
            InboundObservation(
                channel_type=ChannelType.TELEGRAM,
                channel_external_id=CHAT_ID,
                user_external_id=USER_ID,
                message_external_id=1,
                body="Ran 5 km",
                sent_at=sent_at,
                source_changed_at=sent_at,
                delivery_sequence=1,
                timezone=TEST_TIMEZONE,
                language_code="en",
                reply_to_external_id=None,
                username="runner",
                first_name="Ran",
                last_name=None,
            ),
        )
        await session.commit()

    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    restarted_application = build_application(
        settings=settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    await restarted_application.recover_pending()

    row = (await inbound_rows(session_factory))[0]
    assert row.status == "ready"
    assert len(await fetch_events(session_factory)) == 1
    assert len(extractor.calls) == 1


async def test_known_tags_are_suggested_to_the_model_for_three_months(
    application, extractor
) -> None:
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Read 30 pages", event_result(["reading"], {"pages": 30}))

    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Read 30 pages",
            sent_at=utc_datetime(2026, 1, 2),
        ),
    )

    assert len(extractor.calls) == 2
    assert extractor.calls[0].known_tags == []
    assert "running" in extractor.calls[1].known_tags


async def test_measurements_pass_through_in_original_units(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "Ran 5 miles",
        event_result(["running"], {"distance_mi": 5, "duration_min": 40}),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 miles",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    events = await fetch_events(session_factory)
    assert events[0].data == {"distance_mi": 5, "duration_min": 40}


async def test_a12_empty_allowlist_allows_and_isolates_multiple_users(
    settings, session_factory, extractor, sender
) -> None:
    unrestricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset()})
    application = build_application(
        settings=unrestricted_settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ate", event_result(["food"], {"calories_kcal": 300}))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            user_id=42,
            chat_id=42,
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ate an apple",
            sent_at=at,
            user_id=43,
            chat_id=43,
        ),
    )

    users = await fetch_users(session_factory)
    events = await fetch_events(session_factory)
    assert {user.id for user in users} == {42, 43}
    assert len(events) == 2

    async with session_factory() as session:
        stats42 = await stats_events(
            session,
            user_id=42,
            tag="running",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 1),
        )
        stats43 = await stats_events(
            session,
            user_id=43,
            tag="running",
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 1),
        )
    assert stats42.count == 1
    assert stats43.count == 0

    await dispatch_update(
        application,
        make_update(
            update_id=3,
            message_id=2,
            text="/stats running 2026-01-01 2026-01-01",
            sent_at=at,
            user_id=43,
            chat_id=43,
        ),
    )
    assert sender.sent_texts[-1] == "No records"


async def test_a13_non_empty_allowlist_accepts_listed_users_and_ignores_unlisted(
    settings, session_factory, extractor, sender
) -> None:
    restricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset({42, 43})})
    application = build_application(
        settings=restricted_settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            user_id=43,
            chat_id=43,
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            user_id=1000,
            chat_id=1000,
        ),
    )

    users = await fetch_users(session_factory)
    assert [user.id for user in users] == [43]
    assert len(extractor.calls) == 1


async def test_user_identity_is_stored_and_refreshed_from_latest_observation(
    application, session_factory, extractor
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            username="runner",
            first_name="Ran",
            last_name="Ner",
        ),
    )
    users = await fetch_users(session_factory)
    assert (users[0].username, users[0].first_name, users[0].last_name) == (
        "runner",
        "Ran",
        "Ner",
    )

    # Identity mirrors the latest observation unconditionally, including
    # removal: a dropped username overwrites back to NULL.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=at,
            username=None,
            first_name="Renamed",
            last_name=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert (users[0].username, users[0].first_name, users[0].last_name) == (
        None,
        "Renamed",
        None,
    )


async def test_a14_automatic_language_sources_only_fill_an_empty_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            language_code="ru-RU",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"
    assert sender.sent_texts[-1].startswith("Saved:")

    # A NULL telegram value never erases a stored preference.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=at,
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"

    # A changed telegram value does not overwrite a non-empty preference either:
    # automatic sources only fill emptiness; manual choice happens through /language.
    await dispatch_update(
        application,
        make_update(
            update_id=3,
            message_id=3,
            text="Ran 5 km",
            sent_at=at,
            language_code="de",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"


async def test_detected_non_english_language_fills_an_empty_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Я пробежал 5 км",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    assert sender.sent_texts[-1].startswith("Сохранено:")


async def test_detected_english_never_fills_the_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code is None


async def test_unsupported_detected_language_is_stored_raw_but_replies_fall_back(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Corri", event_result(["running"], {"distance_km": 5}, language="pt"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Corri 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "pt"
    # There is no Portuguese catalog: the reply falls back instead of crashing.
    assert sender.sent_texts[-1].startswith("Saved:")


async def test_detected_spanish_is_answered_in_spanish(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("corrí", event_result(["running"], {"distance_km": 5}, language="es"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ayer corrí 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "es"
    assert sender.sent_texts[-1].startswith("Guardado:")


async def test_reply_uses_detected_message_language_over_stored_locale(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            language_code="en",
        ),
    )
    assert sender.sent_texts[-1].startswith("Saved:")
    # The stored locale is English, but the message is Russian: the answer is Russian.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Я пробежал 5 км",
            sent_at=at,
            language_code="en",
        ),
    )
    assert sender.sent_texts[-1].startswith("Сохранено:")
    # The detected language did not overwrite the filled English preference.
    users = await fetch_users(session_factory)
    assert users[0].language_code == "en"


async def test_language_command_keyboard_and_manual_choice_is_sticky(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at, language_code="en"),
    )
    await dispatch_update(
        application,
        make_update(update_id=2, message_id=2, text="/language", sent_at=at, language_code="en"),
    )
    assert "Interface language" in sender.sent_texts[-1]
    keyboard = sender.sent_keyboards[-1]
    assert keyboard is not None
    labels = [label for row in keyboard for label, _ in row]
    datas = [data for row in keyboard for _, data in row]
    assert "English" in labels
    assert "Español" in labels
    assert "Русский" in labels
    assert "Automatic" in labels
    assert "lang:set:ru" in datas
    assert "lang:reset" in datas

    # The user taps Russian: the preference is written, toasted in Russian and the
    # keyboard message is refreshed.
    await dispatch_update(
        application, make_callback_update(update_id=3, data="lang:set:ru", language_code="en")
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    assert sender.callback_answers[-1] == "Язык изменён: Русский."
    assert sender.edits, "the keyboard message must be refreshed after selection"

    # Neither the telegram API value nor detected message language overwrite the manual choice.
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=4,
            message_id=4,
            text="Ran 5 km",
            sent_at=at,
            language_code="en",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    # An English message is still answered in English even though the locale is manual Russian.
    assert sender.sent_texts[-1].startswith("Saved:")

    # Resetting clears the preference so automatic sources can fill it again.
    await dispatch_update(
        application, make_callback_update(update_id=5, data="lang:reset", language_code="en")
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code is None
    assert sender.callback_answers[-1].endswith("automatic detection is active.")


async def test_a15_russian_flow_uses_russian_prompt_and_copy(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(
            ["running"], {"distance_km": 5, "duration_min": 27}, "2025-12-31", language="ru"
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Вчера я пробежал 5 км за 27 минут",
            sent_at=utc_datetime(2026, 1, 1),
            language_code="ru",
        ),
    )

    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].event_date == date(2025, 12, 31)
    assert events[0].data["distance_km"] == 5
    assert extractor.calls[0].locale == "ru"
    assert sender.sent_texts[-1].startswith("Сохранено:")


async def test_russian_failure_and_retry_copy_is_localized(application, sender, extractor) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "Временная ошибка",
        [
            ExtractionError("model_api_error", retryable=False),
            event_result(["journal"], {}, language="ru"),
        ],
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Временная ошибка",
            sent_at=sent_at,
            language_code="ru",
        ),
    )
    assert sender.sent_texts[-1] == (
        "Текст сохранён, но анализ не удался. Отредактируйте сообщение или повторите анализ"
    )

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="/retry",
            sent_at=sent_at + timedelta(minutes=1),
            language_code="ru",
            reply_to_message_id=1,
        ),
    )
    assert "Повторяю анализ." in sender.sent_texts
    # Reprocessing edits the original failure answer in place instead of
    # appending a new confirmation to the chat.
    assert not any(text.startswith("Обновлено:") for text in sender.sent_texts)
    assert sender.edits[-1][1].startswith("Обновлено:")


async def test_edit_reprocessing_edits_original_answer_in_place(
    application, session_factory, extractor, sender
) -> None:
    """A corrected message updates its original confirmation rather than spamming chat."""
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    assert len(sender.sent_texts) == 1
    original_answer_external_id = 10001  # first FakeSender id after the initial value
    assert sender.edits == []

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=5),
        ),
    )

    # No new chat message: the original answer was edited in place with the new data.
    assert len(sender.sent_texts) == 1
    assert len(sender.edits) == 1
    edited_external_id, edited_text, _keyboard = sender.edits[0]
    assert edited_external_id == original_answer_external_id
    assert edited_text.startswith("Updated: running")
    assert "6" in edited_text

    # The transcript row mirrors the channel-side edit: still one outbound row,
    # body rewritten in place.
    outbound = await outbound_rows(session_factory)
    assert len(outbound) == 1
    assert outbound[0].body.startswith("Updated: running")


async def test_edit_reprocessing_falls_back_to_fresh_answer_when_edit_impossible(
    application, session_factory, extractor, sender
) -> None:
    """When the original answer was deleted on the channel, a fresh message is sent."""
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    await dispatch_update(
        application, make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=sent_at)
    )
    assert len(sender.sent_texts) == 1

    sender.fail_edits = True
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="Ran 6 km",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=5),
        ),
    )

    assert len(sender.sent_texts) == 2
    assert sender.sent_texts[-1].startswith("Updated: running")
    outbound = await outbound_rows(session_factory)
    assert len(outbound) == 2


async def test_web_edit_reprocessing_rewrites_answer_row_in_place(
    application, session_factory, extractor, sender
) -> None:
    """Web answers are transcript rows: reprocessing rewrites the row, no duplicate."""
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    extractor.when("Ran 6 km", event_result(["running"], {"distance_km": 6}))

    def web_observation(external_id: int, body: str, changed_at: datetime) -> InboundObservation:
        return InboundObservation(
            channel_type=ChannelType.WEB,
            channel_external_id=None,
            user_external_id=USER_ID,
            message_external_id=external_id,
            body=body,
            sent_at=utc_datetime(2026, 1, 1),
            source_changed_at=changed_at,
            delivery_sequence=None,
            timezone=TEST_TIMEZONE,
            language_code=None,
            reply_to_external_id=None,
            username=None,
            first_name=None,
            last_name=None,
        )

    await application.handle_inbound(
        web_observation(1, "Ran 5 km", utc_datetime(2026, 1, 1)), edited=False, drain=False
    )
    await application.recover_pending()
    outbound = await outbound_rows(session_factory)
    assert len(outbound) == 1
    original_body = outbound[0].body
    assert original_body.startswith("Saved: running")

    await application.handle_inbound(
        web_observation(1, "Ran 6 km", utc_datetime(2026, 1, 1) + timedelta(minutes=5)),
        edited=True,
        drain=False,
    )
    await application.recover_pending()

    outbound = await outbound_rows(session_factory)
    assert len(outbound) == 1
    assert outbound[0].body.startswith("Updated: running")
    assert outbound[0].body != original_body


async def test_retry_does_not_target_another_users_failed_message(
    settings, session_factory, extractor, sender
) -> None:
    unrestricted_settings = settings.model_copy(update={"allowed_user_ids": frozenset()})
    application = build_application(
        settings=unrestricted_settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    extractor.when("fail me", ExtractionError("model_api_error", retryable=False))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="fail me",
            sent_at=at,
            user_id=42,
            chat_id=42,
        ),
    )
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "failed"

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="/retry",
            sent_at=at + timedelta(minutes=1),
            user_id=43,
            chat_id=43,
            reply_to_message_id=1,
        ),
    )
    rows = await inbound_rows(session_factory)
    targets = [row for row in rows if row.body == "fail me"]
    assert len(targets) == 1
    assert targets[0].status == "failed"
    assert sender.sent_texts[-1] == "Send /retry as a reply to your unanalyzed message."


async def test_invalid_command_period_gets_example(application, sender) -> None:
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="/stats nonsense",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    assert sender.sent_texts[-1].startswith("Usage: /stats <tag>")


async def test_send_failure_does_not_invalidate_committed_event(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    sender.fail_next = True
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    rows = await inbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert rows[0].status == "ready"
    assert len(events) == 1
    assert sender.sent_texts == []


async def test_database_failure_prevents_reply_and_inference(settings, extractor, sender) -> None:
    bad_engine = create_engine_for_url(
        "postgresql+psycopg://postgres@localhost:59999/comraide_test",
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
        with pytest.raises(PersistenceError):
            await dispatch_update(
                bad_application,
                make_update(
                    update_id=1,
                    message_id=1,
                    text="Ran 5 km",
                    sent_at=utc_datetime(2026, 1, 1),
                ),
            )
    finally:
        await bad_engine.dispose()
    assert extractor.calls == []
    assert sender.sent_texts == []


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
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    original_apply = repositories.apply_extraction_result
    failed = False

    async def fail_first_apply(*args, **kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise SQLAlchemyError("injected post-intake failure")
        return await original_apply(*args, **kwargs)

    monkeypatch.setattr(repositories, "apply_extraction_result", fail_first_apply)
    with pytest.raises(PersistenceError):
        await dispatch_update(application, update)
    rows = await inbound_rows(session_factory)
    assert rows[0].status == "pending"

    await dispatch_update(application, update)
    rows = await inbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert rows[0].status == "ready"
    assert len(events) == 1
    assert len(extractor.calls) == 2


async def test_retry_without_valid_target_gets_instruction(application, sender) -> None:
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="/retry",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    assert sender.sent_texts[-1] == "Send /retry as a reply to your unanalyzed message."


async def test_concurrent_duplicate_intake_commits_one_row(session_factory) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    observation = InboundObservation(
        channel_type=ChannelType.TELEGRAM,
        channel_external_id=CHAT_ID,
        user_external_id=USER_ID,
        message_external_id=1,
        body="Ran 5 km",
        sent_at=sent_at,
        source_changed_at=sent_at,
        delivery_sequence=1,
        timezone=TEST_TIMEZONE,
        language_code="en",
        reply_to_external_id=None,
        username="runner",
        first_name="Ran",
        last_name=None,
    )

    async def intake() -> None:
        async with session_factory() as session:
            await upsert_inbound(session, observation)
            await session.commit()

    await asyncio.gather(intake(), intake())
    rows = await inbound_rows(session_factory)
    users = await fetch_users(session_factory)
    assert len(rows) == 1
    assert rows[0].body == "Ran 5 km"
    assert [user.id for user in users] == [USER_ID]


async def test_debug_logging_emits_truncated_colored_categories(
    application, sender, extractor, caplog
) -> None:
    long_text = "x" * 250
    extractor.when(long_text, event_result(["journal"], {}))
    with caplog.at_level(logging.DEBUG):
        await dispatch_update(
            application,
            make_update(
                update_id=1,
                message_id=1,
                text=long_text,
                sent_at=utc_datetime(2026, 1, 1),
            ),
        )

    inbound = [r for r in caplog.records if r.name == "comraide.telegram.in"]
    assert len(inbound) == 1
    inbound_message = inbound[0].getMessage()
    assert "message received" in inbound_message
    assert "edited=False" in inbound_message
    assert "x" * 100 + "..." in inbound_message
    assert "x" * 101 not in inbound_message

    outbound = [r for r in caplog.records if r.name == "comraide.telegram.out"]
    assert len(outbound) == 1
    assert "answer sent" in outbound[0].getMessage()

    sql = [r for r in caplog.records if r.name.startswith("comraide.sql")]
    assert sql
    assert any("params=" in r.getMessage() for r in sql)
    # Data-changing statements route to the write logger, reads to the read logger.
    writes = [r for r in caplog.records if r.name == "comraide.sql.write"]
    reads = [r for r in caplog.records if r.name == "comraide.sql.read"]
    assert any("INSERT INTO messages" in r.getMessage() for r in writes)
    assert not any("INSERT" in r.getMessage() for r in reads)
    assert any("SELECT" in r.getMessage() for r in reads)


async def test_info_level_does_not_emit_content_entries(
    application, sender, extractor, caplog
) -> None:
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    with caplog.at_level(logging.INFO):
        await dispatch_update(
            application,
            make_update(
                update_id=1,
                message_id=1,
                text="Ran 5 km",
                sent_at=utc_datetime(2026, 1, 1),
            ),
        )

    content_loggers = {
        "comraide.telegram.in",
        "comraide.telegram.out",
        "comraide.sql",
    }
    assert not [r for r in caplog.records if r.name in content_loggers]


async def test_multiple_root_events_produce_multiple_confirmation_lines(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "busy day",
        events_result(
            root_payload(["running"], {"distance_km": 5}),
            root_payload(["food"], {"calories_kcal": 540}),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="busy day",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    events = await fetch_events(session_factory)
    assert len(events) == 2
    lines = sender.sent_texts[-1].split("\n")
    assert lines[0].startswith("Saved: running")
    assert lines[1].startswith("Also: food")


async def test_facts_are_stored_and_passed_as_memory_to_the_next_extraction(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "arrived in Mexico",
        event_result(["travel"], facts=[{"name": "location", "value": "Mexico"}]),
    )
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I just arrived in Mexico",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    facts = await fetch_facts(session_factory)
    assert len(facts) == 1
    assert facts[0].user_id == USER_ID
    assert facts[0].name == "location"
    assert facts[0].value == "Mexico"
    assert facts[0].updated_at is not None

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 2),
        ),
    )
    # The second extraction saw the stored fact with its timestamp as context.
    memory = extractor.calls[-1].memory
    assert [(fact.name, fact.value) for fact in memory] == [("location", "Mexico")]
    assert memory[0].updated_at is not None


async def test_facts_are_overwritten_by_newer_messages(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "Mexico",
        event_result(["travel"], facts=[{"name": "location", "value": "Mexico"}]),
    )
    extractor.when(
        "Spain",
        event_result(["travel"], facts=[{"name": "location", "value": "Spain"}]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1, message_id=1, text="I am in Mexico", sent_at=utc_datetime(2026, 1, 1)
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2, message_id=2, text="Now I am in Spain", sent_at=utc_datetime(2026, 1, 3)
        ),
    )
    facts = await fetch_facts(session_factory)
    assert len(facts) == 1
    assert facts[0].value == "Spain"


async def test_facts_from_no_event_messages_are_stored(
    application, session_factory, extractor
) -> None:
    extractor.when(
        "turned 35",
        no_event_result(facts=[{"name": "age", "value": "35"}]),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Yesterday I turned 35",
            sent_at=utc_datetime(2026, 1, 1),
        ),
    )
    facts = await fetch_facts(session_factory)
    assert [(fact.name, fact.value) for fact in facts] == [("age", "35")]


async def test_stale_completion_does_not_write_facts(
    application, session_factory, extractor
) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    gate = asyncio.Event()

    async def delayed_mexico(extraction_input):
        await gate.wait()
        return event_result(["travel"], facts=[{"name": "location", "value": "Mexico"}])

    extractor.when("Mexico", delayed_mexico)
    extractor.when(
        "Spain",
        event_result(["travel"], facts=[{"name": "location", "value": "Spain"}]),
    )

    task = asyncio.create_task(
        dispatch_update(
            application,
            make_update(update_id=1, message_id=1, text="I am in Mexico", sent_at=sent_at),
        )
    )
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # The edit supersedes the in-flight extraction before it completes.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=1,
            text="I am in Spain",
            sent_at=sent_at,
            edited=True,
            edit_at=sent_at + timedelta(minutes=5),
        ),
    )
    gate.set()
    await task

    facts = await fetch_facts(session_factory)
    assert [(fact.name, fact.value) for fact in facts] == [("location", "Spain")]


def ongoing_root(
    tags: list[str],
    started_at: str = "2026-01-01T10:00:00",
    finish_label: str = "Finish workout",
    data: dict[str, object] | None = None,
) -> dict[str, object]:
    return root_payload(
        tags,
        data or {},
        ongoing=True,
        started_at=started_at,
        finish_label=finish_label,
    )


async def test_ongoing_event_stores_start_and_shows_finish_button(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].started_at is not None
    assert events[0].started_at.astimezone(UTC).isoformat() == "2026-01-01T10:00:00+00:00"
    assert events[0].finished_at is None
    assert events[0].finish_label == "Finish workout"
    keyboard = sender.sent_keyboards[-1]
    assert keyboard is not None
    labels = [label for row in keyboard for label, _ in row]
    datas = [data for row in keyboard for _, data in row]
    assert labels == ["Finish workout"]
    assert datas == [f"event:finish:{events[0].id}"]


async def test_continuation_attaches_to_ongoing_and_unrelated_stays_independent(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    extractor.when(
        "Squats",
        events_result(
            root_payload(
                ["workout", "squats"],
                {"exercise": "squats", "sets": [{"weight_kg": 80, "reps": 8, "count": 3}]},
                continues_ongoing=True,
            )
        ),
    )
    extractor.when("mom called", event_result(["journal"], {}))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Squats 80kg 3x8",
            sent_at=utc_datetime(2026, 1, 1, 10, 20),
        ),
    )
    events = await fetch_events(session_factory)
    parent = next(event for event in events if event.parent_id is None)
    squats = next(event for event in events if "squats" in event.tags)
    assert squats.parent_id == parent.id
    # The second extraction saw the ongoing context.
    ongoing_input = extractor.calls[-1].ongoing
    assert ongoing_input is not None
    assert ongoing_input.tags == ["workout"]

    await dispatch_update(
        application,
        make_update(
            update_id=3,
            message_id=3,
            text="My mom called me",
            sent_at=utc_datetime(2026, 1, 1, 10, 25),
        ),
    )
    events = await fetch_events(session_factory)
    journal = next(event for event in events if event.tags == ["journal"])
    assert journal.parent_id is None


async def test_finish_button_closes_event_exactly_once(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    events = await fetch_events(session_factory)
    event_id = events[0].id

    await dispatch_update(
        application,
        make_callback_update(update_id=2, data=f"event:finish:{event_id}"),
    )
    events = await fetch_events(session_factory)
    assert events[0].finished_at is not None
    assert sender.callback_answers[-1] == "Event finished."
    # The keyboard is removed so the button cannot be pressed twice.
    assert sender.edits, "the confirmation message must lose its keyboard"

    await dispatch_update(
        application,
        make_callback_update(update_id=3, data=f"event:finish:{event_id}"),
    )
    assert sender.callback_answers[-1] == "This event is already finished."


async def test_finish_callback_cannot_close_another_users_event(
    settings, session_factory, extractor, sender
) -> None:
    """Event ids are sequential and enumerable, and crafted callback data can
    carry any of them: the finish write must be scoped to the pressing user."""
    multi_user_settings = settings.model_copy(update={"allowed_user_ids": frozenset({42, 43})})
    application = build_application(
        settings=multi_user_settings,
        session_factory=session_factory,
        sender=sender,
        extractor=extractor,
    )
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    events = await fetch_events(session_factory)
    event_id = events[0].id

    # A different allowed user (43) fires a crafted callback at the victim's event.
    await dispatch_update(
        application,
        make_callback_update(update_id=2, data=f"event:finish:{event_id}", user_id=43),
    )

    events = await fetch_events(session_factory)
    assert events[0].finished_at is None, "a foreign user must not finish the event"

    # The owner still can.
    await dispatch_update(
        application,
        make_callback_update(update_id=3, data=f"event:finish:{event_id}"),
    )
    events = await fetch_events(session_factory)
    assert events[0].finished_at is not None


async def test_finish_message_records_model_resolved_finish_time(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    extractor.when(
        "done with the workout",
        no_event_result(finish_ongoing_at="2026-01-01T11:00:00"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="I'm done with the workout",
            sent_at=utc_datetime(2026, 1, 1, 11, 30),
        ),
    )
    events = await fetch_events(session_factory)
    assert events[0].finished_at is not None
    assert events[0].finished_at.astimezone(UTC).isoformat() == "2026-01-01T11:00:00+00:00"
    # No finish button once the activity is closed.
    assert sender.sent_keyboards[-1] is None


async def test_new_ongoing_event_closes_the_previous_one(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("started a workout", events_result(ongoing_root(["workout"])))
    extractor.when(
        "Started watching",
        events_result(
            ongoing_root(
                ["film"],
                started_at="2026-01-01T12:00:00",
                finish_label="Finish film",
            )
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 10, 0),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Started watching a film",
            sent_at=utc_datetime(2026, 1, 1, 12, 0),
        ),
    )
    events = await fetch_events(session_factory)
    workout = next(event for event in events if event.tags == ["workout"])
    film = next(event for event in events if event.tags == ["film"])
    assert workout.finished_at is not None
    assert workout.finished_at.astimezone(UTC).isoformat() == "2026-01-01T12:00:00+00:00"
    assert film.finished_at is None


async def test_expired_ongoing_event_is_not_open_after_eight_hours(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "started a workout",
        events_result(ongoing_root(["workout"], started_at="2026-01-01T01:00:00")),
    )
    extractor.when(
        "Squats",
        events_result(root_payload(["workout", "squats"], {"reps": 8}, continues_ongoing=True)),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 1, 0),
        ),
    )
    # Nine hours later the activity is auto-finished: no ongoing context reaches
    # the model and the continuation cannot attach to the expired parent.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Squats 80kg",
            sent_at=utc_datetime(2026, 1, 1, 10, 30),
        ),
    )
    assert extractor.calls[-1].ongoing is None
    events = await fetch_events(session_factory)
    squats = next(event for event in events if "squats" in event.tags)
    assert squats.parent_id is None
    # And the finish button no longer rides on confirmations.
    assert sender.sent_keyboards[-1] is None


async def test_ongoing_context_present_within_eight_hours(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "started a workout",
        events_result(ongoing_root(["workout"], started_at="2026-01-01T01:00:00")),
    )
    extractor.when("Squats", event_result(["workout", "squats"], {"reps": 8}))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="I've just started a workout",
            sent_at=utc_datetime(2026, 1, 1, 1, 0),
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Squats 80kg",
            sent_at=utc_datetime(2026, 1, 1, 8, 30),
        ),
    )
    # Seven and a half hours after the start the activity is still open.
    assert extractor.calls[-1].ongoing is not None


async def test_web_message_is_processed_through_the_same_pipeline(
    application, session_factory, extractor, sender
) -> None:
    """A web-composed message extracts and answers exactly like a Telegram one."""
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    observation = InboundObservation(
        channel_type=ChannelType.WEB,
        channel_external_id=None,
        user_external_id=USER_ID,
        message_external_id=1,
        body="Ran 5 km",
        sent_at=utc_datetime(2026, 1, 1),
        source_changed_at=utc_datetime(2026, 1, 1),
        delivery_sequence=None,
        timezone=TEST_TIMEZONE,
        language_code=None,
        reply_to_external_id=None,
        username=None,
        first_name=None,
        last_name=None,
    )
    result = await application.handle_inbound(observation, edited=False, drain=False)
    # Intake commits without extracting: the bot's periodic drain owns the trigger.
    assert extractor.calls == []

    await application.recover_pending()

    assert len(extractor.calls) == 1
    inbound = await inbound_rows(session_factory)
    outbound = await outbound_rows(session_factory)
    events = await fetch_events(session_factory)
    assert len(inbound) == 1
    assert inbound[0].status == "ready"
    assert len(events) == 1
    assert events[0].tags == ["running"]
    assert len(outbound) == 1
    assert outbound[0].in_reply_to_id == result.message_id
    assert len(sender.sent_texts) == 1


async def test_deleted_web_message_and_artifacts_vanish(
    application, session_factory, extractor, sender
) -> None:
    """Deletion removes the message, the system answer and every artifact."""
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    observation = InboundObservation(
        channel_type=ChannelType.WEB,
        channel_external_id=None,
        user_external_id=USER_ID,
        message_external_id=1,
        body="Ran 5 km",
        sent_at=utc_datetime(2026, 1, 1),
        source_changed_at=utc_datetime(2026, 1, 1),
        delivery_sequence=None,
        timezone=TEST_TIMEZONE,
        language_code=None,
        reply_to_external_id=None,
        username=None,
        first_name=None,
        last_name=None,
    )
    result = await application.handle_inbound(observation, edited=False, drain=False)
    await application.recover_pending()
    assert len(await outbound_rows(session_factory)) == 1

    deleted = await application.delete_own_message(user_id=USER_ID, message_id=result.message_id)

    assert deleted is True
    assert await fetch_messages(session_factory) == []
    assert await fetch_events(session_factory) == []
    again = await application.delete_own_message(user_id=USER_ID, message_id=result.message_id)
    assert again is False


async def test_blocked_user_messages_are_neither_stored_nor_processed(
    application, session_factory, extractor, sender
) -> None:
    """Blocking drops intake before any write: no rows, no extraction, no replies."""
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at),
    )
    assert len(await fetch_messages(session_factory)) >= 1

    async with session_factory() as session:
        await session.execute(
            sql_update(UserRow).where(UserRow.id == USER_ID).values(blocked_at=at)
        )
        await session.commit()
    count_before = len(await fetch_messages(session_factory))
    outbound_before = len(await outbound_rows(session_factory))
    calls_before = len(extractor.calls)

    await dispatch_update(
        application,
        make_update(update_id=2, message_id=2, text="Swam 1 km", sent_at=at),
    )
    await dispatch_update(
        application,
        make_update(update_id=3, message_id=3, text="/start", sent_at=at),
    )

    assert len(await fetch_messages(session_factory)) == count_before
    assert len(extractor.calls) == calls_before
    assert len(await outbound_rows(session_factory)) == outbound_before

    # Unblocking resumes intake immediately.
    async with session_factory() as session:
        await session.execute(
            sql_update(UserRow).where(UserRow.id == USER_ID).values(blocked_at=None)
        )
        await session.commit()
    extractor.when("Swam 1 km", event_result(["swimming"], {"distance_km": 1}))
    await dispatch_update(
        application,
        make_update(update_id=4, message_id=4, text="Swam 1 km", sent_at=at),
    )
    assert len(await fetch_messages(session_factory)) > count_before
