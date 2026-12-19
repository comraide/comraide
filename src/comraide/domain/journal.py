"""Core journal value objects and enumerations.

These types describe the journaling bounded context without any infrastructure
dependency. SQLAlchemy rows mirror them inside the persistence adapter.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

_COMMAND_RE = re.compile(r"^/(\w+)")


# Continuous events close automatically this many hours after their start,
# even without an explicit finish. Evaluated lazily: nothing is ever rewritten.
ONGOING_AUTO_FINISH_HOURS = 8


class Direction(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class MessageStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    IGNORED = "ignored"
    FAILED = "failed"


class RetryOutcome(StrEnum):
    REQUEUED = "requeued"
    TARGET_MISSING = "target_missing"
    TARGET_NOT_FAILED = "target_not_failed"
    NO_TARGET = "no_target"


def command_name(body: str) -> str | None:
    match = _COMMAND_RE.match(body.strip())
    return match.group(1).lower() if match else None


@dataclass(frozen=True, slots=True)
class EventChildInput:
    tags: list[str]
    event_date: date
    data: dict[str, object]


@dataclass(frozen=True, slots=True)
class EventInput:
    tags: list[str]
    event_date: date
    data: dict[str, object]
    children: list[EventChildInput]
    ongoing: bool = False
    started_at: datetime | None = None
    continues_ongoing: bool = False
    finish_label: str | None = None


@dataclass(frozen=True, slots=True)
class OngoingEvent:
    """The user's current open continuous activity, if any."""

    id: int
    tags: list[str]
    started_at: datetime
    data: dict[str, object]
    finish_label: str


@dataclass(frozen=True, slots=True)
class InboundObservation:
    chat_id: int
    user_id: int
    telegram_message_id: int
    body: str
    sent_at: datetime
    source_changed_at: datetime
    update_id: int | None
    timezone: str
    language_code: str | None
    reply_to_message_id: int | None
    username: str | None
    first_name: str | None
    last_name: str | None


@dataclass(frozen=True, slots=True)
class InboundUpsertResult:
    chat_id: int
    user_id: int
    telegram_message_id: int
    body: str
    generation: int
    is_command: bool
    content_changed: bool
    locale: str
    retry_outcome: RetryOutcome | None


@dataclass(frozen=True, slots=True)
class PendingMessage:
    chat_id: int
    user_id: int
    telegram_message_id: int
    body: str
    sent_at: datetime
    timezone: str
    locale: str
    generation: int


@dataclass(frozen=True, slots=True)
class OutboundObservation:
    chat_id: int
    user_id: int
    telegram_message_id: int
    body: str
    sent_at: datetime
    timezone: str
    reminder_id: int | None = None


@dataclass(frozen=True, slots=True)
class CallbackObservation:
    """One inline-keyboard callback as a domain input."""

    query_id: str
    user_id: int
    chat_id: int
    message_id: int
    message_text: str
    data: str
    user_language_code: str | None
