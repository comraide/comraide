from functools import lru_cache
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    telegram_bot_token: str = Field(min_length=1)
    owner_user_id: int = Field(gt=0)
    database_url: str = Field(min_length=1)
    timezone: str = Field(min_length=1)
    openai_base_url: str = Field(min_length=1)
    openai_api_key: str = Field(min_length=1)
    openai_model: str = Field(min_length=1)
    openai_structured_output: bool = True
    openai_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    openai_max_output_tokens: int = Field(default=800, ge=100, le=4000)
    extraction_max_retries: int = Field(default=2, ge=0, le=5)
    extraction_backoff_seconds: float = Field(default=0.5, ge=0, le=10)
    polling_timeout_seconds: int = Field(default=30, ge=1, le=60)
    polling_error_backoff_seconds: float = Field(default=2.0, ge=0.1, le=60)
    max_reply_chars: int = Field(default=3500, ge=500, le=4000)
    log_level: str = "INFO"

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            msg = "timezone must be a valid IANA timezone"
            raise ValueError(msg) from exc
        return value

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

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        if not value.startswith("postgresql+psycopg://"):
            msg = "database_url must use PostgreSQL with psycopg"
            raise ValueError(msg)
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            msg = "unsupported log level"
            raise ValueError(msg)
        return normalized


@lru_cache
def get_settings() -> Settings:
    return Settings()
