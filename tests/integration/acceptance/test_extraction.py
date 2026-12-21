"""Acceptance: the extraction pipeline from pending row to committed events."""

import asyncio
from datetime import date, timedelta

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.core.domain.extraction import ExtractionError
from comraide.telegram.polling import dispatch_update
from tests.conftest import (
    fetch_events,
    inbound_rows,
)
from tests.helpers import (
    child_payload,
    event_result,
    events_result,
    make_update,
    root_payload,
    tag_stats,
    utc_datetime,
)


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
