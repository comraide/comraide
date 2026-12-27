"""Pydantic response schemas of the user-facing web interface."""

from datetime import datetime

from pydantic import BaseModel, Field


class UserOut(BaseModel):
    id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    locale: str


class ReminderSourceOut(BaseModel):
    id: int
    body: str


class TranscriptMessageOut(BaseModel):
    id: int
    direction: str
    body: str
    sent_at: datetime
    channel_type: str
    status: str
    in_reply_to_id: int | None
    source_changed_at: datetime
    reminder_source: ReminderSourceOut | None = None
    html: str | None = None
    event_parent_message_id: int | None = None
    event_child_message_ids: list[int] | None = None


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=4096)


class UiStringsOut(BaseModel):
    locale: str
    strings: dict[str, str]


class OngoingOut(BaseModel):
    finish_label: str


class FinishOut(BaseModel):
    finished: bool
