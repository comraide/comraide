from datetime import UTC, date, datetime

import pytest

from journal_bot.domain.dates import ensure_aware_utc, local_reference_datetime, months_before
from journal_bot.domain.extraction import (
    MAX_CHILD_EVENTS,
    MAX_TAGS_PER_EVENT,
    ExtractionValidationError,
    validate_extraction_payload,
)


def valid_root(**overrides: object) -> dict[str, object]:
    root: dict[str, object] = {
        "tags": ["workout"],
        "event_date": None,
        "data": {},
        "children": [],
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
                }
            )
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [],
            "facts": [{"name": "home_location", "value": "Mexico"}],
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
        validate_extraction_payload({"language": "en", "events": [], "facts": facts})
    result = validate_extraction_payload({"language": "en", "events": [], "facts": facts[:10]})
    assert len(result.facts) == 10


def test_empty_events_is_the_no_event_variant() -> None:
    result = validate_extraction_payload({"language": "en", "events": [], "facts": []})
    assert result.events == []


def test_multiple_root_events_validate() -> None:
    result = validate_extraction_payload(
        {
            "language": "en",
            "events": [valid_root(), valid_root(tags=["food"], data={"calories_kcal": 0})],
            "facts": [],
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
            {"language": "en", "events": [valid_root(tags=tags)], "facts": []}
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
        {"language": "en", "events": [valid_root(tags=["run", "run", "run"])], "facts": []}
    )
    assert result.events[0].tags == ["run"]


def test_unicode_tags_are_accepted() -> None:
    result = validate_extraction_payload(
        {"language": "en", "events": [valid_root(tags=["прогулка", "чтение"])], "facts": []}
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
            {"language": "en", "events": [valid_root(data=data)], "facts": []}
        )


def test_negative_numbers_are_allowed_for_temperature_like_values() -> None:
    result = validate_extraction_payload(
        {"language": "en", "events": [valid_root(data={"temperature_c": -5})], "facts": []}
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
            {"language": "en", "events": [valid_root(children=children)], "facts": []}
        )


def test_unknown_keys_are_rejected() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"language": "en", "events": [valid_root(extra=1)], "facts": []}
        )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload({"language": "en", "events": [], "extra": 1})


def test_invalid_date_strings_are_rejected() -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"language": "en", "events": [valid_root(event_date="not-a-date")], "facts": []}
        )
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"language": "en", "events": [valid_root(event_date="2026-13-40")], "facts": []}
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
