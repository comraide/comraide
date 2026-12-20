import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from comraide.core.domain.journal import OngoingEvent
from comraide.core.domain.memory import UserFact
from comraide.core.domain.reminders import MAX_REMINDER_BODY_CHARS, validate_cron_expression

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

_TAG_RE = re.compile(r"^\w[\w-]*$", re.UNICODE)
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[a-z]{2,8})?$")
_FACT_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _valid_tag(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_TAG_CHARS
        and value == value.strip().lower()
        and _TAG_RE.fullmatch(value) is not None
    )


def _json_depth(value: object) -> int:
    max_depth = 1
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        max_depth = max(max_depth, depth)
        if isinstance(current, dict):
            stack.extend((child, depth + 1) for child in current.values())
        elif isinstance(current, list):
            stack.extend((child, depth + 1) for child in current)
    return max_depth


def _json_items(value: object) -> int:
    count = 0
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        count += 1
        if isinstance(current, dict):
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return count


def validate_data_object(value: object) -> dict[str, object]:
    """Validate a free-form measurement/details object with strict size and type limits."""
    if not isinstance(value, dict):
        raise ValueError("event data must be a JSON object")
    if len(value) > MAX_DATA_KEYS:
        raise ValueError("event data has too many keys")
    if _json_depth(value) > MAX_DATA_DEPTH:
        raise ValueError("event data is nested too deeply")
    if _json_items(value) > MAX_DATA_ITEMS:
        raise ValueError("event data has too many items")
    for key in value:
        if not isinstance(key, str) or not key or len(key) > 60 or key != key.strip():
            raise ValueError("event data keys must be short clean strings")
    stack: list[object] = list(value.values())
    while stack:
        item = stack.pop()
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, int | float):
            if isinstance(item, float) and not math.isfinite(item):
                raise ValueError("numbers must be finite")
        elif isinstance(item, str):
            if len(item) > MAX_DATA_STRING:
                raise ValueError("strings in event data are too long")
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        else:
            raise ValueError("unsupported value type in event data")
    return value


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


Tags = Annotated[list[str], Field(min_length=1, max_length=MAX_TAGS_PER_EVENT)]


def validate_tags(value: object) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError("tags must be a non-empty list")
    if len(value) > MAX_TAGS_PER_EVENT:
        raise ValueError("too many tags")
    tags: list[str] = []
    for item in value:
        if not _valid_tag(item):
            raise ValueError(
                "tags must be lowercase alphanumeric words with optional dashes/underscores"
            )
        if item not in tags:
            tags.append(item)
    return tags


class ExtractedChild(StrictSchema):
    tags: Tags
    event_date: date | None = None
    data: dict[str, object] = {}

    @field_validator("tags", mode="before")
    @classmethod
    def check_tags(cls, value: object) -> object:
        return validate_tags(value)

    @field_validator("data", mode="before")
    @classmethod
    def check_data(cls, value: object) -> object:
        return validate_data_object(value)


def _validate_naive_local_datetime(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is not None:
        msg = "datetimes must be naive local wall time without a timezone offset"
        raise ValueError(msg)
    return value


class ExtractedEvent(ExtractedChild):
    children: Annotated[list[ExtractedChild], Field(max_length=MAX_CHILD_EVENTS)] = []
    ongoing: bool
    started_at: datetime | None
    continues_ongoing: bool
    finish_label: str | None

    @field_validator("started_at")
    @classmethod
    def check_started_at(cls, value: datetime | None) -> datetime | None:
        return _validate_naive_local_datetime(value)

    @field_validator("finish_label")
    @classmethod
    def check_finish_label(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > 64):
            msg = "finish labels must be non-empty short strings"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def check_ongoing_shape(self) -> ExtractedEvent:
        if self.ongoing:
            if self.started_at is None or self.finish_label is None:
                msg = "ongoing events require started_at and finish_label"
                raise ValueError(msg)
        elif self.started_at is not None or self.finish_label is not None:
            msg = "started_at and finish_label are only valid for ongoing events"
            raise ValueError(msg)
        if self.continues_ongoing and self.children:
            msg = "continuations of the ongoing event cannot have children of their own"
            raise ValueError(msg)
        return self


class ExtractedFact(StrictSchema):
    """One stable long-term fact about the user stated in the message."""

    name: str
    value: str

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if len(value) > MAX_FACT_NAME_CHARS or _FACT_NAME_RE.fullmatch(value) is None:
            msg = "fact names must be lowercase snake_case words"
            raise ValueError(msg)
        return value

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str) -> str:
        if not value.strip() or len(value) > MAX_FACT_VALUE_CHARS:
            msg = "fact values must be non-empty short strings"
            raise ValueError(msg)
        return value


class ExtractedReminder(StrictSchema):
    """One reminder request: exactly one of a one-shot wall time or a cron schedule."""

    body: str
    fire_at: datetime | None
    cron: str | None

    @field_validator("body")
    @classmethod
    def check_body(cls, value: str) -> str:
        if not value.strip() or len(value) > MAX_REMINDER_BODY_CHARS:
            msg = "reminder bodies must be non-empty short strings"
            raise ValueError(msg)
        return value

    @field_validator("fire_at")
    @classmethod
    def check_fire_at(cls, value: datetime | None) -> datetime | None:
        return _validate_naive_local_datetime(value)

    @field_validator("cron")
    @classmethod
    def check_cron(cls, value: str | None) -> str | None:
        if value is not None:
            validate_cron_expression(value)
        return value

    @model_validator(mode="after")
    def check_exactly_one_schedule(self) -> ExtractedReminder:
        if (self.fire_at is None) == (self.cron is None):
            msg = "reminders require exactly one of fire_at or cron"
            raise ValueError(msg)
        return self


class ExtractionResult(StrictSchema):
    """The model response: language, events, memory facts and reminder requests."""

    language: str
    events: Annotated[list[ExtractedEvent], Field(max_length=MAX_ROOT_EVENTS)]
    facts: Annotated[list[ExtractedFact], Field(max_length=MAX_FACTS_PER_MESSAGE)]
    finish_ongoing_at: datetime | None
    reminders: Annotated[list[ExtractedReminder], Field(max_length=MAX_REMINDERS_PER_MESSAGE)]
    reminder_error: str | None

    @field_validator("finish_ongoing_at")
    @classmethod
    def validate_finish_ongoing_at(cls, value: datetime | None) -> datetime | None:
        return _validate_naive_local_datetime(value)

    @field_validator("reminder_error")
    @classmethod
    def validate_reminder_error(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > MAX_REMINDER_ERROR_CHARS):
            msg = "reminder errors must be non-empty short strings"
            raise ValueError(msg)
        return value

    @field_validator("language")
    @classmethod
    def validate_language(cls, value: str) -> str:
        if _LANGUAGE_RE.fullmatch(value) is None:
            msg = "language must be a lowercase ISO 639 code such as en, ru or pt-br"
            raise ValueError(msg)
        return value


class ExtractionValidationError(ValueError):
    pass


def validate_extraction_payload(payload: object) -> ExtractionResult:
    try:
        return ExtractionResult.model_validate(payload)
    except ValueError as exc:
        raise ExtractionValidationError(str(exc)[:200]) from exc


EXTRACTION_JSON_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["language", "events", "facts", "finish_ongoing_at", "reminders", "reminder_error"],
    "properties": {
        "language": {"type": "string", "maxLength": 12},
        "events": {
            "type": "array",
            "maxItems": MAX_ROOT_EVENTS,
            "items": {"$ref": "#/$defs/root_event"},
        },
        "facts": {
            "type": "array",
            "maxItems": MAX_FACTS_PER_MESSAGE,
            "items": {"$ref": "#/$defs/fact"},
        },
        "finish_ongoing_at": {"type": ["string", "null"]},
        "reminders": {
            "type": "array",
            "maxItems": MAX_REMINDERS_PER_MESSAGE,
            "items": {"$ref": "#/$defs/reminder"},
        },
        "reminder_error": {"type": ["string", "null"], "maxLength": MAX_REMINDER_ERROR_CHARS},
    },
    "$defs": {
        "reminder": {
            "type": "object",
            "additionalProperties": False,
            "required": ["body", "fire_at", "cron"],
            "properties": {
                "body": {"type": "string", "maxLength": MAX_REMINDER_BODY_CHARS},
                "fire_at": {"type": ["string", "null"]},
                "cron": {"type": ["string", "null"]},
            },
        },
        "fact": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "value"],
            "properties": {
                "name": {"type": "string", "maxLength": MAX_FACT_NAME_CHARS},
                "value": {"type": "string", "maxLength": MAX_FACT_VALUE_CHARS},
            },
        },
        "root_event": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "tags",
                "event_date",
                "data",
                "children",
                "ongoing",
                "started_at",
                "continues_ongoing",
                "finish_label",
            ],
            "properties": {
                "tags": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_TAGS_PER_EVENT,
                    "items": {"type": "string", "maxLength": MAX_TAG_CHARS},
                },
                "event_date": {"type": ["string", "null"]},
                "data": {"type": "object"},
                "children": {
                    "type": "array",
                    "maxItems": MAX_CHILD_EVENTS,
                    "items": {"$ref": "#/$defs/child_event"},
                },
                "ongoing": {"type": "boolean"},
                "started_at": {"type": ["string", "null"]},
                "continues_ongoing": {"type": "boolean"},
                "finish_label": {"type": ["string", "null"], "maxLength": 64},
            },
        },
        "child_event": {
            "type": "object",
            "additionalProperties": False,
            "required": ["tags", "event_date", "data"],
            "properties": {
                "tags": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_TAGS_PER_EVENT,
                    "items": {"type": "string", "maxLength": MAX_TAG_CHARS},
                },
                "event_date": {"type": ["string", "null"]},
                "data": {"type": "object"},
            },
        },
    },
}


@dataclass(frozen=True, slots=True)
class ExtractionInput:
    """Everything the model is allowed to see for one extraction."""

    text: str
    reference_datetime: datetime
    timezone: str
    known_tags: list[str]
    locale: str
    memory: list[UserFact] = field(default_factory=list)
    ongoing: OngoingEvent | None = None


class ExtractionError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
