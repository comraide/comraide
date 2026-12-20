"""The admin web shell's own settings: storage and web serving only."""

from functools import lru_cache

from comraide.core.shared.config import DatabaseSettings, WebServerSettings, env_file_override


class AdminSettings(DatabaseSettings, WebServerSettings):
    pass


@lru_cache
def get_admin_settings() -> AdminSettings:
    return AdminSettings(_env_file=env_file_override())
