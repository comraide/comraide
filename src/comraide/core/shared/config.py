"""Composable settings mixins for the component shells.

Each shell (telegram bot, admin web, user web) composes its own settings class
from these mixin groups and validates only the environment it actually uses:
the admin interface must start without extraction credentials, and the bot
never needs web-server configuration. All classes read the same environment
namespace, so deployment variable names are unchanged.
"""

import os
from typing import Annotated
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AllowedUserIds = Annotated[frozenset[int], NoDecode]


def env_file_override() -> str:
    return os.environ.get("COMRAIDE_ENV_FILE", ".env")


class SettingsBase(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    log_level: str = "INFO"

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            msg = "unsupported log level"
            raise ValueError(msg)
        return normalized


class DatabaseSettings(SettingsBase):
    database_url: str = Field(min_length=1)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            msg = "database_url must use PostgreSQL with psycopg"
            raise ValueError(msg)
        return value


class WebServerSettings(SettingsBase):
    web_host:           str       = "127.0.0.1"
    web_port:           int       = Field(default=8000, ge=1, le=65535)
    web_session_secret: str | None = None
    web_cookie_secure:  bool      = False
    web_static_dir:     str | None = None


class TelegramChannelSettings(SettingsBase):
    telegram_bot_token:    str            = Field(min_length=1)
    allowed_user_ids:      AllowedUserIds = frozenset()

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def parse_allowed_user_ids(cls, value: object) -> object:
        if value is None:
            return frozenset()
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return frozenset()
            parts = stripped.split(",")
            if any(not part.strip() for part in parts):
                msg = "allowed_user_ids must be a comma-separated list of numeric IDs"
                raise ValueError(msg)
            return frozenset(parts)
        return value

    @field_validator("allowed_user_ids")
    @classmethod
    def validate_allowed_user_ids(cls, value: frozenset[int]) -> frozenset[int]:
        if any(user_id <= 0 for user_id in value):
            msg = "allowed_user_ids must contain positive numeric Telegram user IDs"
            raise ValueError(msg)
        return value


class JournalSettings(SettingsBase):
    """Journaling behavior shared by every shell that intakes or replies."""

    timezone:         str = Field(min_length=1)
    max_reply_chars:  int = Field(default=3500, ge=500, le=4000)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            msg = "timezone must be a valid IANA timezone"
            raise ValueError(msg) from exc
        return value


class PipelineSettings(JournalSettings):
    """Extraction client and processing-pipeline behavior configuration."""

    openai_base_url:            str   = Field(min_length=1)
    openai_api_key:             str   = Field(min_length=1)
    openai_model:               str   = Field(min_length=1)
    openai_structured_output:   bool  = True
    openai_timeout_seconds:     float = Field(default=20.0, gt=0, le=120)
    openai_max_output_tokens:   int   = Field(default=800, ge=100, le=4000)
    extraction_max_retries:     int   = Field(default=2, ge=0, le=5)
    extraction_backoff_seconds: float = Field(default=0.5, ge=0, le=10)

    @field_validator("openai_base_url")
    @classmethod
    def validate_openai_base_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            msg = "openai_base_url must be an explicit http or https URL"
            raise ValueError(msg)
        if parsed.username is not None or parsed.password is not None:
            msg = "openai_base_url must not contain credentials"
            raise ValueError(msg)
        return value

