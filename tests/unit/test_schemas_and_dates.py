from datetime import UTC, date, datetime

import pytest

from comraide.core.domain.dates import ensure_aware_utc, local_reference_datetime, months_before
from comraide.core.domain.extraction import MAX_CHILD_EVENTS, MAX_TAGS_PER_EVENT
from comraide.intelligence.schemas import ExtractionValidationError, validate_extraction_payload


def valid_root(**overrides: object) -> dict[str, object]:
    root: dict[str, object] = {
        "tags": ["workout"],
        "event_date": None,
        "data": {},
        "children": [],
        "ongoing": False,
        "started_at": None,
        "continues_ongoing": False,
        "finish_label": None,
    }
    root.update(overrides)
    return root


def test_hierarchical_workout_tree_validates() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [
                valid_root(
                    children=[
                        {
                            "tags": ["workout", "squats"],
                            "event_date": "2026-12-17",
                            "data": {
                                "exercise": "squats",
                                "sets": [{"weight_kg": 80, "reps": 8, "count": 4}],
                            },
                        },
                        {
                            "tags": ["bench-press"],
                            "event_date": None,
                            "data": {"exercise": "bench press"},
                        },
                    ]
                )
            ],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert len(result.events) == 1
    assert len(result.events[0].children) == 2
    assert result.events[0].children[0].event_date == date(2026, 12, 17)
    assert result.events[0].children[1].event_date is None


def test_fact_names_must_be_lowercase_snake_case() -> None:
    for name in ["Location", "my location", "location!", "", "1location"]:
        with pytest.raises(ExtractionValidationError):
            validate_extraction_payload(
                {
                    "language": "en",
                    "events": [],
                    "facts": [{"name": name, "value": "Mexico"}],
                    "finish_ongoing_at": None,
                    "reminders": [],
                    "reminder_error": None,
                }
            )
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [],
            "facts": [{"name": "home_location", "value": "Mexico"}],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.facts[0].name == "home_location"


def test_fact_values_are_bounded_and_non_empty() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"language": "en", "events": [], "facts": [{"name": "age", "value": ""}]}
        )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"language": "en", "events": [], "facts": [{"name": "age", "value": "x" * 201}]}
        )


def test_facts_are_bounded_per_message() -> None:
    facts = [{"name": f"fact_{index}", "value": "x"} for index in range(11)]
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [],
                "facts": facts,
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [],
            "facts": facts[:10],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert len(result.facts) == 10


def test_empty_events_is_the_no_event_variant() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.events == []


def test_multiple_root_events_validate() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [valid_root(), valid_root(tags=["food"], data={"calories_kcal": 0})],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert len(result.events) == 2
    assert result.events[1].data["calories_kcal"] == 0


@pytest.mark.parametrize(
    "tags",
    [
        [],
        ["Upper"],
        ["has space"],
        [" workout"],
        ["two", "two", "two", "two", "two", "two"],
        ["x" * 33],
        ["tag!"],
    ],
)
def test_invalid_tags_are_rejected(tags: list[str]) -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(tags=tags)],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )


def test_too_many_tags_rejected() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(tags=["a", "b", "c", "d", "e", "f"])],
                "facts": [],
            }
        )
    assert MAX_TAGS_PER_EVENT == 5


def test_duplicate_tags_are_deduplicated() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [valid_root(tags=["run", "run", "run"])],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.events[0].tags == ["run"]


def test_unicode_tags_are_accepted() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [valid_root(tags=["прогулка", "чтение"])],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.events[0].tags == ["прогулка", "чтение"]


@pytest.mark.parametrize(
    "data",
    [
        {"deep": {"a": {"b": {"c": {"d": 1}}}}},
        {"nan": float("nan")},
        {"inf": float("inf")},
        {"long": "x" * 201},
        {f"key{i}": i for i in range(21)},
        {"bad key ": 1},
    ],
)
def test_invalid_data_objects_are_rejected(data: dict[str, object]) -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(data=data)],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )


def test_negative_numbers_are_allowed_for_temperature_like_values() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [valid_root(data={"temperature_c": -5})],
            "facts": [],
            "finish_ongoing_at": None,
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.events[0].data["temperature_c"] == -5


def test_children_cannot_have_children() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [
                    valid_root(
                        children=[
                            {
                                "tags": ["a"],
                                "event_date": None,
                                "data": {},
                                "children": [],
                            }
                        ]
                    )
                ],
            }
        )


def test_children_count_is_bounded() -> None:
    children = [{"tags": ["a"], "event_date": None, "data": {}}] * (MAX_CHILD_EVENTS + 1)
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(children=children)],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(extra=1)],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload({"language": "en", "events": [], "extra": 1})


def test_invalid_date_strings_are_rejected() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(event_date="not-a-date")],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [valid_root(event_date="2026-13-40")],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            }
        )


def test_ensure_aware_utc_normalizes_naive_and_aware() -> None:
    naive = datetime(2026, 1, 1, 12, 0)
    assert ensure_aware_utc(naive).tzinfo is UTC


def test_local_reference_datetime_applies_timezone() -> None:
    moment = datetime(2026, 1, 1, 23, 30, tzinfo=UTC)
    local = local_reference_datetime(moment, "America/Argentina/Buenos_Aires")
    assert local.date() == date(2026, 1, 1)
    assert local.hour == 20
    shift = local_reference_datetime(datetime(2026, 1, 1, 1, 0, tzinfo=UTC), "Asia/Tokyo")
    assert shift.date() == date(2026, 1, 1)
    assert shift.hour == 10


def test_months_before_handles_year_and_month_length_edges() -> None:
    assert months_before(date(2026, 3, 31), 3) == date(2025, 12, 31)
    assert months_before(date(2026, 1, 15), 3) == date(2025, 10, 15)
    assert months_before(date(2026, 5, 31), 3) == date(2026, 2, 28)
    assert months_before(date(2026, 1, 1), 1) == date(2025, 12, 1)


def ongoing_event_payload(**overrides: object) -> dict[str, object]:
    event: dict[str, object] = {
        "tags": ["workout"],
        "event_date": None,
        "data": {},
        "children": [],
        "ongoing": True,
        "started_at": "2026-01-01T10:00:00",
        "continues_ongoing": False,
        "finish_label": "Finish workout",
    }
    event.update(overrides)
    return event


def payload_with(event: dict[str, object]) -> dict[str, object]:
    return {
        "language": "en",
        "events": [event],
        "facts": [],
        "finish_ongoing_at": None,
        "reminders": [],
        "reminder_error": None,
    }


def test_ongoing_event_requires_start_and_label() -> None:
    result = validate_extraction_payload(payload_with(ongoing_event_payload()))
    assert result.events[0].ongoing is True
    assert result.events[0].started_at == datetime(2026, 1, 1, 10, 0)
    for broken in (
        ongoing_event_payload(started_at=None),
        ongoing_event_payload(finish_label=None),
        ongoing_event_payload(finish_label=""),
    ):
        with pytest.raises(ExtractionValidationError):
            validate_extraction_payload(payload_with(broken))


def test_non_ongoing_event_forbids_start_and_label() -> None:
    for broken in (
        ongoing_event_payload(ongoing=False),
        ongoing_event_payload(ongoing=False, started_at=None),
        ongoing_event_payload(ongoing=False, finish_label=None, started_at="2026-01-01T10:00:00"),
    ):
        with pytest.raises(ExtractionValidationError):
            validate_extraction_payload(payload_with(broken))


def test_continuation_cannot_have_children() -> None:
    broken = ongoing_event_payload(
        ongoing=False,
        started_at=None,
        finish_label=None,
        continues_ongoing=True,
        children=[{"tags": ["x"], "event_date": None, "data": {}}],
    )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(payload_with(broken))
    valid = ongoing_event_payload(
        ongoing=False,
        started_at=None,
        finish_label=None,
        continues_ongoing=True,
    )
    result = validate_extraction_payload(payload_with(valid))
    assert result.events[0].continues_ongoing is True


def test_datetimes_must_be_naive_local_wall_time() -> None:
    broken = ongoing_event_payload(started_at="2026-01-01T10:00:00+03:00")
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(payload_with(broken))
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {
                "language": "en",
                "events": [],
                "facts": [],
                "finish_ongoing_at": "2026-01-01T11:00:00+03:00",
                "reminders": [],
                "reminder_error": None,
            }
        )
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [],
            "facts": [],
            "finish_ongoing_at": "2026-01-01T11:00:00",
            "reminders": [],
            "reminder_error": None,
        }
    )
    assert result.finish_ongoing_at == datetime(2026, 1, 1, 11, 0)
