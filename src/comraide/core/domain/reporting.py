"""Reporting read-model value objects returned by repository ports."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ListedEvent:
    event_date: date
    sent_at: datetime
    message_external_id: int
    body: str


@dataclass(frozen=True, slots=True)
class KeySum:
    key: str
    total: Decimal
    count: int


@dataclass(frozen=True, slots=True)
class StatsSummary:
    count: int
    sums: list[KeySum]


@dataclass(frozen=True, slots=True)
class UserSummary:
    user_id: int
    language_code: str | None
    username: str | None
    first_name: str | None
    last_name: str | None
    message_count: int
    blocked_at: datetime | None


@dataclass(frozen=True, slots=True)
class StoredEvent:
    """One persisted event row as the admin read model needs it."""

    id: int
    parent_id: int | None
    tags: list[str]
    event_date: date
    data: dict[str, object]
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class ReminderSource:
    """The message whose reminder a notification row delivers.

    The body travels with the transcript row so the client can render the
    reply excerpt even while the source message itself is outside the loaded
    window.
    """

    id: int
    body: str


@dataclass(frozen=True, slots=True)
class TranscriptMessage:
    """One transcript row in the user-facing messenger view, across all channels."""

    id: int
    direction: str
    body: str
    sent_at: datetime
    status: str
    channel_type: str
    in_reply_to_id: int | None
    source_changed_at: datetime | None = None
    reminder_source: ReminderSource | None = None
    meta: dict[str, object] | None = None
    event_parent_message_id: int | None = None
    event_child_message_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class TranscriptEntry:
    """One transcript message with its events for the admin interface."""

    message_external_id: int
    direction: str
    body: str
    sent_at: datetime
    status: str
    events: list[StoredEvent]


@dataclass(frozen=True, slots=True)
class AdminAccount:
    id: int
    email: str
    created_at: datetime
