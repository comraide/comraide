import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_ROOT_EVENTS = 5
MAX_CHILD_EVENTS = 20
MAX_TAGS_PER_EVENT = 5
MAX_TAG_CHARS = 32
MAX_DATA_KEYS = 20
MAX_DATA_DEPTH = 4
MAX_DATA_ITEMS = 60
MAX_DATA_STRING = 200

_TAG_RE = re.compile(r"^\w[\w-]*$", re.UNICODE)
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[a-z]{2,8})?$")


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


class ExtractedEvent(ExtractedChild):
    children: Annotated[list[ExtractedChild], Field(max_length=MAX_CHILD_EVENTS)] = []


class ExtractionResult(StrictSchema):
    """The model response: detected message language plus root events with one child level."""

    language: str
    events: Annotated[list[ExtractedEvent], Field(max_length=MAX_ROOT_EVENTS)]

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
    "required": ["language", "events"],
    "properties": {
        "language": {"type": "string", "maxLength": 12},
        "events": {
            "type": "array",
            "maxItems": MAX_ROOT_EVENTS,
            "items": {"$ref": "#/$defs/root_event"},
        },
    },
    "$defs": {
        "root_event": {
            "type": "object",
            "additionalProperties": False,
            "required": ["tags", "event_date", "data", "children"],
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


class ExtractionError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable
