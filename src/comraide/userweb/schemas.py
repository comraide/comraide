"""Pydantic response schemas of the user-facing web interface."""

from datetime import datetime

from pydantic import BaseModel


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
