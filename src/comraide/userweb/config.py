"""The user web shell's own settings.

Telegram channel settings are required because sign-in verifies Telegram Login
payloads against the bot token and enforces the same allowlist as the bot.
"""

from functools import lru_cache

from comraide.core.shared.config import (
    DatabaseSettings,
    TelegramChannelSettings,
    WebServerSettings,
    env_file_override,
)


class UserwebSettings(DatabaseSettings, WebServerSettings, TelegramChannelSettings):
    pass


@lru_cache
def get_userweb_settings() -> UserwebSettings:
    return UserwebSettings(_env_file=env_file_override())
