"""Acceptance: statistics aggregation, reference dates and report exclusions."""

from datetime import date, timedelta

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.telegram.polling import dispatch_update
from tests.conftest import (
    fetch_events,
    inbound_rows,
)
from tests.helpers import (
    event_result,
    make_update,
    no_event_result,
    utc_datetime,
)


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
