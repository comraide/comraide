"""The user web shell's own settings.

Telegram channel settings are required because sign-in verifies Telegram Login
payloads against the bot token and enforces the same allowlist as the bot.
"""

from functools import lru_cache

from pydantic import Field

from comraide.core.shared.config import (
    DatabaseSettings,
    JournalSettings,
    TelegramChannelSettings,
    WebServerSettings,
    env_file_override,
)


class UserwebSettings(
    DatabaseSettings, WebServerSettings, TelegramChannelSettings, JournalSettings
):
    # The OIDC client secret issued by @BotFather for the sign-in flow; the
    # client id is the bot's numeric id derived from the bot token.
    telegram_oidc_client_secret: str = Field(min_length=1)
    # The externally visible origin of this application (for example
    # https://user.example.com). Required in deployment because TLS terminates
    # at the reverse proxy; unset in development, where the vite dev proxy
    # makes the request-derived origin correct.
    web_public_origin:           str | None = None


@lru_cache
def get_userweb_settings() -> UserwebSettings:
    return UserwebSettings(_env_file=env_file_override())
