"""Acceptance: allowlists, user identity, blocking and cross-user isolation."""

from datetime import date, timedelta

from sqlalchemy import update as sql_update

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.core.domain.extraction import ExtractionError
from comraide.storage.models import UserRow
from comraide.storage.repositories import stats_events
from comraide.telegram.polling import build_application, dispatch_update
from tests.conftest import (
    fetch_events,
    fetch_messages,
    fetch_users,
    inbound_rows,
    outbound_rows,
)
from tests.helpers import (
    USER_ID,
    event_result,
    make_update,
    utc_datetime,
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
