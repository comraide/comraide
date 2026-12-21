"""Acceptance: long-term memory fact storage, overwrite and staleness rules."""

import asyncio
from datetime import timedelta

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.telegram.polling import dispatch_update
from tests.conftest import (
    fetch_facts,
)
from tests.helpers import (
    USER_ID,
    event_result,
    make_update,
    no_event_result,
    utc_datetime,
)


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
