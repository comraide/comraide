"""The telegram bot shell's own settings: channel, extraction, pipeline, storage."""

from functools import lru_cache

from pydantic import Field

from comraide.core.shared.config import (
    DatabaseSettings,
    PipelineSettings,
    TelegramChannelSettings,
    env_file_override,
)


class BotSettings(DatabaseSettings, TelegramChannelSettings, PipelineSettings):
    polling_timeout_seconds:         int   = Field(default=30, ge=1, le=60)
    polling_error_backoff_seconds:   float = Field(default=2.0, ge=0.1, le=60)
    reminder_check_interval_seconds: float = Field(default=30.0, ge=5, le=300)


@lru_cache
def get_bot_settings() -> BotSettings:
    return BotSettings(_env_file=env_file_override())
