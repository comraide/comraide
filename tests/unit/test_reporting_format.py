from decimal import Decimal

from journal_bot.formatting import confirmation_text, no_event_text, summarize_event
from journal_bot.reporting import StatsSummary, format_distance, format_duration, format_stats


def test_activity_confirmation_includes_recognized_facts() -> None:
    text = confirmation_text(
        "activity",
        {"kind": "running", "distance_m": 5000, "duration_s": 1620},
        generation=1,
    )
    assert text == "Saved: run | 5 km | 27 min"
    assert confirmation_text("activity", {"kind": "running"}, generation=2).startswith("Updated:")


def test_food_zero_calories_is_rendered() -> None:
    assert "0 kcal" in summarize_event("food", {"calories_kcal": 0})


def test_stats_formatting_for_food_coverage() -> None:
    summary  = StatsSummary(
        count               = 2,
        distance_m_total    = Decimal(0),
        distance_m_count    = 0,
        duration_s_total    = Decimal(0),
        duration_s_count    = 0,
        calories_kcal_total = Decimal(540),
        calories_kcal_count = 1,
        workout_start_count = 0,
    )
    rendered = format_stats("food", summary)
    assert "Records: 2" in rendered
    assert "540 kcal; data available for 1 of 2 records" in rendered


def test_empty_stats_and_workout_start_count() -> None:
    empty = StatsSummary(0, Decimal(0), 0, Decimal(0), 0, Decimal(0), 0, 0)
    assert format_stats("activity", empty) == "No records"
    workout = StatsSummary(3, Decimal(0), 0, Decimal(0), 0, Decimal(0), 0, 2)
    assert "Workout starts: 2" in format_stats("workout", workout)


def test_metric_formatting() -> None:
    assert format_distance(Decimal(6000)) == "6 km"
    assert format_distance(Decimal(6500)) == "6.5 km"
    assert format_distance(Decimal(800)) == "800 m"
    assert format_duration(Decimal(1620)) == "27 min"
    assert format_duration(Decimal(3600)) == "1 h"
    assert no_event_text().startswith("Saved without an event")
