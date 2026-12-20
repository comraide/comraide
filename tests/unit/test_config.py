import pytest
from pydantic import ValidationError

from comraide.admin.config import AdminSettings
from comraide.telegram.config import BotSettings, get_bot_settings
from comraide.userweb.config import UserwebSettings


def valid_settings_kwargs() -> dict[str, object]:
    return {
        "telegram_bot_token": "token",
        "database_url": "postgresql+psycopg://user:pass@localhost:5432/db",
        "timezone": "Europe/Moscow",
        "openai_base_url": "http://localhost:11434/v1",
        "openai_api_key": "key",
        "openai_model": "model",
    }


def test_bot_settings_accept_valid_required_configuration() -> None:
    settings = BotSettings(**valid_settings_kwargs())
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
    assert BotSettings().allowed_user_ids == frozenset({123, 456})
    monkeypatch.setenv("ALLOWED_USER_IDS", "")
    assert BotSettings().allowed_user_ids == frozenset()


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
def test_bot_settings_reject_invalid_configuration(field: str, value: object) -> None:
    kwargs = valid_settings_kwargs()
    kwargs[field] = value
    with pytest.raises(ValidationError):
        BotSettings(**kwargs)


def test_component_settings_validate_only_their_own_environment() -> None:
    # The admin shell never touches telegram or extraction configuration, and
    # the user shell never touches extraction configuration: each starts with
    # only the variables it actually uses.
    admin = AdminSettings(
        _env_file=None, database_url="postgresql+psycopg://user:pass@localhost:5432/db"
    )
    assert not hasattr(admin, "telegram_bot_token")
    assert not hasattr(admin, "openai_model")

    userweb = UserwebSettings(
        _env_file=None,
        database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        telegram_bot_token="token",
        telegram_oidc_client_secret="oidc-secret",
        timezone="Europe/Moscow",
    )
    assert userweb.telegram_bot_token == "token"
    assert not hasattr(userweb, "openai_model")

    bot = BotSettings(**valid_settings_kwargs())
    assert not hasattr(bot, "web_port")


def test_component_settings_require_their_own_required_fields(monkeypatch) -> None:
    # Isolate from both real environment variables and any .env file present.
    for key in (
        "DATABASE_URL",
        "TELEGRAM_BOT_TOKEN",
        "TIMEZONE",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError):
        AdminSettings(_env_file=None)
    with pytest.raises(ValidationError):
        UserwebSettings(
            _env_file=None,
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
        )
    with pytest.raises(ValidationError):
        BotSettings(
            _env_file=None,
            database_url="postgresql+psycopg://user:pass@localhost:5432/db",
            telegram_bot_token="token",
        )


def test_get_bot_settings_honors_comraide_env_file_override(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / ".env.dev"
    env_file.write_text(
        """TELEGRAM_BOT_TOKEN=file-token
DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/db
TIMEZONE=Europe/Moscow
OPENAI_BASE_URL=http://localhost:11434/v1
OPENAI_API_KEY=key
OPENAI_MODEL=model
"""
    )
    monkeypatch.setenv("COMRAIDE_ENV_FILE", str(env_file))
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "DATABASE_URL",
        "TIMEZONE",
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)

    get_bot_settings.cache_clear()
    try:
        settings = get_bot_settings()
    finally:
        get_bot_settings.cache_clear()

    assert settings.telegram_bot_token == "file-token"
