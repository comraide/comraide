import pytest
from pydantic import ValidationError

from journal_bot.config import Settings


def valid_settings_kwargs() -> dict[str, object]:
    return {
        "telegram_bot_token": "token",
        "owner_user_id": 1,
        "database_url": "postgresql+psycopg://user:pass@localhost:5432/db",
        "timezone": "Europe/Moscow",
        "openai_base_url": "http://localhost:11434/v1",
        "openai_api_key": "key",
        "openai_model": "model",
    }


def test_settings_accept_valid_required_configuration() -> None:
    settings = Settings(**valid_settings_kwargs())
    assert settings.timezone == "Europe/Moscow"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "postgresql://user:pass@localhost/db"),
        ("database_url", "sqlite:///journal.db"),
        ("timezone", "Not/AZone"),
        ("owner_user_id", 0),
        ("openai_base_url", "not-a-url"),
        ("openai_base_url", "https://user:secret@example.invalid/v1"),
    ],
)
def test_settings_reject_invalid_configuration(field: str, value: object) -> None:
    kwargs = valid_settings_kwargs()
    kwargs[field] = value
    with pytest.raises(ValidationError):
        Settings(**kwargs)
