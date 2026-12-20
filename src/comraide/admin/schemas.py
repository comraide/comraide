from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints

from comraide.core.domain.admins import MIN_ADMIN_PASSWORD_LENGTH

AdminPassword = Annotated[
    str,
    StringConstraints(min_length=MIN_ADMIN_PASSWORD_LENGTH, max_length=256),
]


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class AdminOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    email: str
    created_at: datetime


class AdminCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: AdminPassword


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: AdminPassword


class TelegramUserOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    telegram_user_id: int
    language_code: str | None
    username: str | None
    first_name: str | None
    last_name: str | None
    message_count: int
    blocked_at: datetime | None


class FactOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    value: str
    updated_at: datetime


class ReminderOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    body: str
    cron: str | None
    next_fire_at: datetime
    timezone: str


class EventOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    parent_id: int | None
    tags: list[str]
    event_date: str
    data: dict[str, object]
    started_at: datetime | None
    finished_at: datetime | None
    ongoing: bool


class MessageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    telegram_message_id: int
    direction: str
    body: str
    sent_at: datetime
    status: str
    events: list[EventOut]


class MessagePageOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[MessageOut]
    page: int
    pages: int
    total: int
    per_page: int
