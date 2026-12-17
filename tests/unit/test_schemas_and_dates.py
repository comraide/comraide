from datetime import date, datetime

import pytest

from journal_bot.dates import deterministic_event_date, local_reference_date
from journal_bot.extraction_schemas import (
    ExtractionValidationError,
    data_as_json,
    validate_extraction_payload,
)
from journal_bot.normalization import (
    deterministic_calories_kcal,
    deterministic_distance_m,
    deterministic_duration_s,
    normalize_event_data,
)


def test_product_examples_validate() -> None:
    examples = [
        ("workout", {"phase": "start"}),
        (
            "workout",
            {
                "exercise": "bench press",
                "sets": [
                    {"weight_kg": 60, "reps": 12},
                    {"weight_kg": 70, "reps": 10},
                ],
            },
        ),
        ("activity", {"kind": "walking", "phase": "start"}),
        ("activity", {"kind": "running", "distance_m": 5000, "duration_s": 1620}),
        ("food", {"items": [{"name": "egg", "count": 2}, {"name": "rice", "weight_g": 150}]}),
        ("food", {"calories_kcal": 540}),
        ("journal", {"tags": ["Spanish"]}),
        ("journal", {"details": ["walked 3 km", "ate an apple"]}),
        ("journal", {}),
    ]
    for event_type, data in examples:
        result = validate_extraction_payload(
            {"event_type": event_type, "event_date": None, "data": data}
        )
        assert result.event_type == event_type


def test_no_event_variant_requires_nulls_and_empty_data() -> None:
    result = validate_extraction_payload({"event_type": None, "event_date": None, "data": {}})
    assert result.event_type is None
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload({"event_type": None, "event_date": None, "data": {"x": 1}})


def test_explicit_zero_calories_is_distinct_from_absent_value() -> None:
    zero   = validate_extraction_payload(
        {"event_type": "food", "event_date": None, "data": {"calories_kcal": 0}}
    )
    absent = validate_extraction_payload(
        {
            "event_type": "food",
            "event_date": None,
            "data": {"items": [{"name": "apple", "count": 1}]},
        }
    )
    assert data_as_json(zero.data) == {"calories_kcal": 0}
    assert "calories_kcal" not in data_as_json(absent.data)


@pytest.mark.parametrize(
    "payload",
    [
        {"event_type": "activity", "event_date": None, "data": {"distance_m": -1}},
        {"event_type": "activity", "event_date": None, "data": {"distance_m": "5000"}},
        {"event_type": "activity", "event_date": None, "data": {"distance_m": float("nan")}},
        {"event_type": "activity", "event_date": None, "data": {"kind": "running", "extra": 1}},
        {"event_type": "workout", "event_date": None, "data": {"sets": [{"reps": 0}]}},
        {"event_type": "unknown", "event_date": None, "data": {}},
        {"event_type": "food", "event_date": "not-a-date", "data": {"calories_kcal": 1}},
    ],
)
def test_invalid_model_payloads_are_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(payload)


def test_unreasonable_json_nesting_is_rejected() -> None:
    nested: object = {}
    for _ in range(10):
        nested = [nested]
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"event_type": "journal", "event_date": None, "data": {"details": [nested]}}
        )


def test_collection_limits_are_enforced() -> None:
    details = ["x"] * 11
    with pytest.raises(ExtractionValidationError):
        validate_extraction_payload(
            {"event_type": "journal", "event_date": None, "data": {"details": details}}
        )


def test_english_relative_dates() -> None:
    reference = date(2026, 1, 1)
    assert deterministic_event_date("Yesterday I ran 5 km", reference) == date(2025, 12, 31)
    assert deterministic_event_date("yesterday I ran 5 km", reference) == date(2025, 12, 31)
    assert deterministic_event_date("I did not run today", reference) == reference
    assert deterministic_event_date("tomorrow run", reference) == date(2026, 1, 2)


def test_explicit_iso_date_has_priority_and_invalid_iso_is_ignored() -> None:
    reference = date(2026, 1, 1)
    assert deterministic_event_date("yesterday, 2025-12-30, ran", reference) == date(2025, 12, 30)
    assert deterministic_event_date("date 2026-99-99", reference) is None


def test_reference_date_uses_original_timezone() -> None:
    sent_at = datetime.fromisoformat("2026-01-01T01:30:00+00:00")
    assert local_reference_date(sent_at, "Asia/Vladivostok") == date(2026, 1, 1)
    assert local_reference_date(sent_at, "America/New_York") == date(2025, 12, 31)


def test_deterministic_unit_normalization_examples() -> None:
    assert deterministic_distance_m("Yesterday I ran 5 km for 27 minutes") == 5000
    assert deterministic_distance_m("walked 800 m") == 800
    assert deterministic_duration_s("Yesterday I ran 5 km for 27 minutes") == 1620
    assert deterministic_duration_s("ran for 1 hour 30 minutes") == 5400
    assert deterministic_duration_s("meeting in 27 minutes") is None
    assert deterministic_calories_kcal("Lunch, 0 kcal") == 0
    assert normalize_event_data("activity", "Ran 5 km", {"kind": "running"}) == {
        "kind": "running",
        "distance_m": 5000,
    }


def test_russian_relative_dates() -> None:
    reference = date(2026, 1, 1)
    assert deterministic_event_date("Вчера я пробежал 5 км", reference) == date(2025, 12, 31)
    assert deterministic_event_date("сегодня я гулял", reference) == reference
    assert deterministic_event_date("завтра побегу", reference) == date(2026, 1, 2)
    assert deterministic_event_date("вчерашний разговор", reference) is None


def test_russian_deterministic_unit_normalization_examples() -> None:
    text = "Вчера я пробежал 5 км за 27 минут"
    assert deterministic_distance_m(text) == 5000
    assert deterministic_duration_s(text) == 1620
    assert deterministic_distance_m("Я прошёл 800 метров") == 800
    assert deterministic_distance_m("Я проехал 2,5 километра") == 2500
    assert deterministic_duration_s("Я бежал 1 час 30 минут") == 5400
    assert deterministic_duration_s("встреча через 27 минут") is None
    assert deterministic_calories_kcal("Обед, 540 ккал") == 540
    assert deterministic_calories_kcal("Обед, 82,5 килокалории") == 82.5
    assert normalize_event_data("activity", text, {"kind": "running"}) == {
        "kind": "running",
        "distance_m": 5000,
        "duration_s": 1620,
    }
