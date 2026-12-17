from datetime import date
from decimal import Decimal

from journal_bot.formatting import confirmation_text, summarize_data
from journal_bot.persistence import EventChildInput, EventInput
from journal_bot.reporting import KeySum, ListedEvent, StatsSummary, format_list, format_stats
from tests.helpers import utc_datetime


def make_stats(count: int, sums: list[KeySum]) -> StatsSummary:
    return StatsSummary(count=count, sums=sums)


def test_stats_with_no_records() -> None:
    assert format_stats(make_stats(0, []), locale="en") == "No records"
    assert format_stats(make_stats(0, []), locale="ru") == "Нет записей"


def test_stats_generic_numeric_sums_with_coverage() -> None:
    summary = make_stats(
        3,
        [
            KeySum(key="distance_km", total=Decimal("15"), count=2),
            KeySum(key="duration_min", total=Decimal("81.5"), count=3),
        ],
    )
    lines = format_stats(summary, locale="en").split("\n")
    assert lines[0] == "Records: 3"
    assert lines[1] == "distance_km: 15; data available for 2 of 3 records"
    assert lines[2] == "duration_min: 81.5; data available for 3 of 3 records"


def test_stats_uses_locale_decimal_format() -> None:
    summary = make_stats(1, [KeySum(key="distance_km", total=Decimal("6.5"), count=1)])
    lines   = format_stats(summary, locale="ru").split("\n")
    assert lines[0] == "Запись: 1"
    assert "6,5" in lines[1]


def test_summarize_data_renders_scalars_and_list_sizes() -> None:
    summary = summarize_data(
        {
            "distance_km": 5,
            "title": "Dune",
            "sets": [1, 2, 3],
            "nested": {"ignored": True},
        },
        locale = "en",
    )
    assert "distance_km=5" in summary
    assert "title=Dune" in summary
    assert "sets[3]" in summary
    assert "nested" not in summary


def test_summarize_data_caps_pairs() -> None:
    data    = {f"key{i}": i for i in range(10)}
    summary = summarize_data(data, locale="en")
    assert summary.count("key") == 6


def make_input(
    tags:     list[str],
    data:     dict[str, object] | None = None,
    children: list[EventChildInput] | None = None,
) -> EventInput:
    return EventInput(
        tags       = tags,
        event_date = date(2026, 1, 1),
        data       = data or {},
        children   = children or [],
    )


def test_confirmation_tree_format_for_hierarchy() -> None:
    events = [
        make_input(
            ["workout"],
            children = [
                EventChildInput(
                    tags       = ["workout", "squats"],
                    event_date = date(2026, 1, 1),
                    data       = {"exercise": "squats", "reps": 8},
                ),
                EventChildInput(
                    tags       = ["bench-press"],
                    event_date = date(2026, 1, 1),
                    data       = {"exercise": "bench press"},
                ),
            ],
        )
    ]
    lines = confirmation_text(events, 1, locale="en").split("\n")
    assert lines[0] == "Saved: workout"
    assert lines[1] == "- workout, squats | exercise=squats, reps=8"
    assert lines[2] == "- bench-press | exercise=bench press"


def test_confirmation_updated_prefix_and_russian() -> None:
    events = [make_input(["running"], data={"distance_km": 5})]
    assert confirmation_text(events, 2, locale="en").startswith("Updated: running")
    russian = confirmation_text(events, 1, locale="ru")
    assert russian.startswith("Сохранено: running")
    assert "distance_km=5" in russian


def test_confirmation_caps_child_lines() -> None:
    children = [
        EventChildInput(tags=["c"], event_date=date(2026, 1, 1), data={}) for _ in range(10)
    ]
    text   = confirmation_text([make_input(["p"], children=children)], 1, locale="en")
    lines  = text.split("\n")
    assert len([line for line in lines if line.startswith("- c")]) == 8
    assert "and 2 more child events" in text


def test_format_list_renders_and_truncates() -> None:
    events = [
        ListedEvent(
            event_date          = date(2026, 1, 2),
            sent_at             = utc_datetime(2026, 1, 2),
            telegram_message_id = 5,
            body                = "Ran 5 km",
        )
    ]
    rendered = format_list(events, 1, max_chars=3500, locale="en")
    assert "2026-01-02 - Ran 5 km" in rendered
    assert rendered.startswith("Found record: 1")


def test_format_list_empty() -> None:
    assert format_list([], 0, max_chars=100, locale="en") == "No records"
