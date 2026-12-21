"""Acceptance: intake upserts, deduplication, edits, redelivery and crash recovery."""

import asyncio
from datetime import date, timedelta

import pytest
from sqlalchemy.exc import SQLAlchemyError

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
import comraide.storage.repositories.journal as journal_repositories
from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import InboundObservation
from comraide.core.domain.ports import PersistenceError
from comraide.storage.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.storage.repositories import upsert_inbound
from comraide.telegram.polling import build_application, dispatch_update
from tests.conftest import (
    fetch_events,
    fetch_users,
    inbound_rows,
    outbound_rows,
)
from tests.helpers import (
    CHAT_ID,
    TEST_TIMEZONE,
    USER_ID,
    event_result,
    make_update,
    tag_stats,
    utc_datetime,
)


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
    original_apply = journal_repositories.apply_extraction_result
    failed = False

    async def fail_first_apply(*args, **kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise SQLAlchemyError("injected post-intake failure")
        return await original_apply(*args, **kwargs)

    monkeypatch.setattr(journal_repositories, "apply_extraction_result", fail_first_apply)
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
