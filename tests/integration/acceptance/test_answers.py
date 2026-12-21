"""Acceptance: answer delivery, in-place reprocessing edits and the web pipeline."""

from datetime import datetime, timedelta

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.core.domain.channels import ChannelType
from comraide.core.domain.journal import InboundObservation
from comraide.telegram.polling import dispatch_update
from tests.conftest import (
    fetch_events,
    fetch_messages,
    inbound_rows,
    outbound_rows,
)
from tests.helpers import (
    TEST_TIMEZONE,
    USER_ID,
    event_result,
    make_update,
    utc_datetime,
)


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
