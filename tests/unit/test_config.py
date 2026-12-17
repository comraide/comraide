import pytest
from pydantic import ValidationError

from journal_bot.shared.config import Settings


def valid_settings_kwargs() -> dict[str, object]:
    return {
        "telegram_bot_token": "token",
        "database_url": "postgresql+psycopg://user:pass@localhost:5432/db",
        "timezone": "Europe/Moscow",
        "openai_base_url": "http://localhost:11434/v1",
        "openai_api_key": "key",
        "openai_model": "model",
    }


def test_settings_accept_valid_required_configuration() -> None:
    settings = Settings(**valid_settings_kwargs())
    assert settings.timezone == "Europe/Moscow"
    assert settings.allowed_user_ids == frozenset()


def test_allowed_user_ids_parse_comma_separated_environment_value(monkeypatch) -> None:
    for key, value in {
        "TELEGRAM_BOT_TOKEN": "token",
        "DATABASE_URL": "postgresql+psycopg://user:pass@localhost:5432/db",
        "TIMEZONE": "Europe/Moscow",
        "OPENAI_BASE_URL": "http://localhost:11434/v1",
        "OPENAI_API_KEY": "key",
        "OPENAI_MODEL": "model",
        "ALLOWED_USER_IDS": "123, 456,123",
    }.items():
        monkeypatch.setenv(key, value)
    assert Settings().allowed_user_ids == frozenset({123, 456})
    monkeypatch.setenv("ALLOWED_USER_IDS", "")
    assert Settings().allowed_user_ids == frozenset()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "postgresql://user:pass@localhost/db"),
        ("database_url", "sqlite:///journal.db"),
        ("timezone", "Not/AZone"),
        ("allowed_user_ids", frozenset({0})),
        ("allowed_user_ids", "1, invalid"),
        ("allowed_user_ids", "1,,2"),
        ("allowed_user_ids", "0"),
        ("openai_base_url", "not-a-url"),
        ("openai_base_url", "https://user:secret@example.invalid/v1"),
    ],
)
def test_settings_reject_invalid_configuration(field: str, value: object) -> None:
    kwargs = valid_settings_kwargs()
    kwargs[field] = value
    with pytest.raises(ValidationError):
        Settings(**kwargs)
