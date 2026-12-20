"""Cron validation and schedule computation rules for reminders."""

from datetime import UTC, datetime, timedelta

import pytest

from comraide.core.domain.reminders import (
    MIN_RECURRENCE,
    next_cron_occurrence,
    validate_cron_expression,
)


def test_standard_sparse_schedules_are_accepted() -> None:
    for expression in (
        "0 9 21 * *",  # monthly on the 21st at 9:00
        "*/5 * * * *",  # exactly at the 5-minute floor
        "0 9 * * 1",  # weekly on Mondays
        "0 0 29 2 *",  # leap-day sparse
        "30 8 1 1 *",  # yearly
        "0 9 1 * *",  # first of each month
    ):
        assert validate_cron_expression(expression) == expression


def test_schedules_denser_than_five_minutes_are_rejected() -> None:
    for expression in (
        "* * * * *",  # every minute
        "*/2 * * * *",  # every two minutes
        "*/4 * * * *",  # one below the floor
        "*/2 0 1 1 *",  # dense packing on a single rare day
        "1,2,3,4 * * * *",  # one-minute gaps inside every hour
    ):
        with pytest.raises(ValueError, match="5 minutes"):
            validate_cron_expression(expression)


def test_cross_midnight_compression_is_detected() -> None:
    # 23:59 and the next day's 00:00 are one minute apart even though every
    # same-day pair looks sparse.
    with pytest.raises(ValueError, match="5 minutes"):
        validate_cron_expression("0,59 0,23 * * *")


def test_noncanonical_whitespace_is_rejected() -> None:
    for expression in ("59 23 * * *\n", " 0 9 * * *", "0  9 * * *", "0 9 * * * "):
        with pytest.raises(ValueError):
            validate_cron_expression(expression)


def test_malformed_expressions_are_rejected() -> None:
    for expression in (
        "",
        "not a cron",
        "0 9 21 *",  # four fields
        "0 0 9 21 * *",  # six fields (seconds)
        "@daily",
        "0 9 32 * *",  # impossible day
        "x" * 200,
    ):
        with pytest.raises(ValueError):
            validate_cron_expression(expression)


def test_floor_constant_is_five_minutes() -> None:
    assert timedelta(minutes=5) == MIN_RECURRENCE


def test_next_occurrence_is_strictly_after_the_reference() -> None:
    at = datetime(2026, 1, 21, 9, 0, tzinfo=UTC)  # exactly on a 9:00 UTC fire time
    occurrence = next_cron_occurrence("0 9 21 * *", at, "UTC")
    assert occurrence == datetime(2026, 2, 21, 9, 0, tzinfo=UTC)


def test_next_occurrence_same_day_when_still_ahead() -> None:
    at = datetime(2026, 1, 21, 8, 30, tzinfo=UTC)
    occurrence = next_cron_occurrence("0 9 21 * *", at, "UTC")
    assert occurrence == datetime(2026, 1, 21, 9, 0, tzinfo=UTC)


def test_next_occurrence_evaluates_in_the_user_timezone() -> None:
    # 9:00 in Madrid in January is 8:00 UTC.
    at = datetime(2026, 1, 20, 12, 0, tzinfo=UTC)
    occurrence = next_cron_occurrence("0 9 21 * *", at, "Europe/Madrid")
    assert occurrence == datetime(2026, 1, 21, 8, 0, tzinfo=UTC)


def test_five_minute_cron_occurrences_advance_forward() -> None:
    at = datetime(2026, 1, 1, 10, 1, tzinfo=UTC)
    occurrence = next_cron_occurrence("*/5 * * * *", at, "UTC")
    assert occurrence == datetime(2026, 1, 1, 10, 5, tzinfo=UTC)
