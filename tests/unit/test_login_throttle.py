"""Unit coverage for the login throttle's two independent dimensions."""

from comraide.admin.auth import (
    _THROTTLE_EMAIL_MAX_ATTEMPTS,
    _THROTTLE_EMAIL_WINDOW_SECONDS,
    _THROTTLE_MAX_ATTEMPTS,
    _THROTTLE_WINDOW_SECONDS,
    LoginThrottle,
)


def test_ip_email_dimension_blocks_after_five_attempts_in_a_minute() -> None:
    throttle = LoginThrottle()
    key = "10.0.0.1|admin@example.com"
    for attempt in range(_THROTTLE_MAX_ATTEMPTS):
        assert not throttle.is_blocked(key, 1000.0)
        throttle.record_failure(key, 1000.0 + attempt)
    assert throttle.is_blocked(key, 1000.0 + _THROTTLE_MAX_ATTEMPTS)


def test_email_dimension_blocks_independently_of_source_ip() -> None:
    """Rotating source IPs must not reset the budget against one account."""
    throttle = LoginThrottle()
    email_key = "email|admin@example.com"
    now = 1000.0
    for _index in range(_THROTTLE_EMAIL_MAX_ATTEMPTS):
        assert not throttle.is_blocked(email_key, now)
        throttle.record_failure(email_key, now)
        now += 60.0  # spaced a minute apart: the per-IP dimension never triggers
    assert throttle.is_blocked(email_key, now)


def test_email_dimension_window_is_one_hour() -> None:
    throttle = LoginThrottle()
    key = "email|admin@example.com"
    for index in range(_THROTTLE_EMAIL_MAX_ATTEMPTS):
        throttle.record_failure(key, 1000.0 + index)
    assert throttle.is_blocked(key, 1000.0 + _THROTTLE_EMAIL_WINDOW_SECONDS - 100)
    assert not throttle.is_blocked(key, 1000.0 + _THROTTLE_EMAIL_WINDOW_SECONDS + 100)


def test_prune_keeps_email_keys_for_their_longer_window() -> None:
    throttle = LoginThrottle()
    email_key = "email|admin@example.com"
    throttle.record_failure(email_key, 1000.0)
    # Past the short retention horizon the key must survive: dropping it would
    # silently reset the long-window budget.
    throttle.prune(1000.0 + 700.0)
    assert email_key in throttle.attempts
    throttle.prune(1000.0 + _THROTTLE_EMAIL_WINDOW_SECONDS + 1.0)
    assert email_key not in throttle.attempts


def test_ip_window_unchanged() -> None:
    throttle = LoginThrottle()
    key = "10.0.0.1|admin@example.com"
    for index in range(_THROTTLE_MAX_ATTEMPTS):
        throttle.record_failure(key, 1000.0 + index)
    assert throttle.is_blocked(key, 1000.0 + _THROTTLE_WINDOW_SECONDS - 10)
    assert not throttle.is_blocked(key, 1000.0 + _THROTTLE_WINDOW_SECONDS + 10)
