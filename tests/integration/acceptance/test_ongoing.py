"""Acceptance: ongoing activities, continuations and the finish flow."""

from datetime import UTC

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.telegram.polling import build_application, dispatch_update
from tests.conftest import (
    fetch_events,
)
from tests.helpers import (
    event_result,
    events_result,
    make_callback_update,
    make_update,
    no_event_result,
    ongoing_root,
    root_payload,
    utc_datetime,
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
