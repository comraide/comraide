"""Extraction value objects: what the model sees and what it returns.

Pure Python types only. The wire-format validation of untrusted model output
lives in the intelligence adapter, which converts validated payloads into
these domain types at the boundary.
"""

from dataclasses import dataclass, field
from datetime import date, datetime

from comraide.core.domain.journal import OngoingEvent
from comraide.core.domain.memory import UserFact

MAX_ROOT_EVENTS = 5
MAX_CHILD_EVENTS = 20
MAX_TAGS_PER_EVENT = 5
MAX_TAG_CHARS = 32
MAX_DATA_KEYS = 20
MAX_DATA_DEPTH = 4
MAX_DATA_ITEMS = 60
MAX_DATA_STRING = 200
MAX_FACTS_PER_MESSAGE = 10
MAX_FACT_NAME_CHARS = 64
MAX_FACT_VALUE_CHARS = 200
MAX_REMINDERS_PER_MESSAGE = 5
MAX_REMINDER_ERROR_CHARS = 200


@dataclass(frozen=True, slots=True)
class ExtractedChild:
    tags:       list[str]
    event_date: date | None = None
    data:       dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExtractedEvent(ExtractedChild):
    children:          list[ExtractedChild] = field(default_factory=list)
    ongoing:           bool = False
    started_at:        datetime | None = None
    continues_ongoing: bool = False
    finish_label:      str | None = None


@dataclass(frozen=True, slots=True)
class ExtractedFact:
    """One stable long-term fact about the user stated in the message."""

    name:  str
    value: str


@dataclass(frozen=True, slots=True)
class ExtractedReminder:
    """One reminder request: exactly one of a one-shot wall time or a cron schedule."""

    body:    str
    fire_at: datetime | None = None
    cron:    str | None = None


@dataclass(frozen=True, slots=True)
class ExtractionResult:
    """The validated model response: language, events, facts and reminder requests."""

    language:         str
    events:           list[ExtractedEvent]
    facts:            list[ExtractedFact]
    finish_ongoing_at: datetime | None = None
    reminders:        list[ExtractedReminder] = field(default_factory=list)
    reminder_error:   str | None = None


@dataclass(frozen=True, slots=True)
class ExtractionInput:
    """Everything the model is allowed to see for one extraction."""

    text:               str
    reference_datetime: datetime
    timezone:           str
    known_tags:         list[str]
    locale:             str
    memory:             list[UserFact] = field(default_factory=list)
    ongoing:            OngoingEvent | None = None


class ExtractionError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
