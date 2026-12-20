"""Pydantic response and request schemas of the user-facing web interface."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class TelegramLoginRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    auth_date: int
    hash: str
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None

    def verification_payload(self) -> dict[str, str]:
        return {
            key: str(value)
            for key, value in self.model_dump().items()
            if value is not None
        }


class UserOut(BaseModel):
    id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    locale: str


class TranscriptMessageOut(BaseModel):
    id: int
    direction: str
    body: str
    sent_at: datetime
    channel_type: str


class UiStringsOut(BaseModel):
    locale: str
    strings: dict[str, str]
