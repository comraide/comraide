import math
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

MAX_TEXT_ITEMS   = 20
MAX_STRING_CHARS = 200


def _finite_non_negative_number(value: object) -> object:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("expected a JSON number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("number must be finite")
    if value < 0:
        raise ValueError("number must be non-negative")
    return value


NonNegativeNumber = Annotated[int | float, BeforeValidator(_finite_non_negative_number)]
PositiveCount     = Annotated[StrictInt, Field(gt=0, le=10000)]
ShortText         = Annotated[str, Field(min_length=1, max_length=MAX_STRING_CHARS)]
WorkoutPhase      = Literal["start", "end"]


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkoutSet(StrictSchema):
    weight_kg: NonNegativeNumber | None = None
    reps:      PositiveCount

    @model_validator(mode="after")
    def validate_set(self) -> "WorkoutSet":
        if self.weight_kg is None and self.reps is None:
            raise ValueError("a set needs a measurement")
        return self


WorkoutSets = Annotated[list[WorkoutSet], Field(min_length=1, max_length=MAX_TEXT_ITEMS)]


class WorkoutData(StrictSchema):
    phase:    WorkoutPhase | None = None
    exercise: ShortText | None    = None
    sets:     WorkoutSets | None  = None

    @model_validator(mode="after")
    def validate_content(self) -> "WorkoutData":
        if self.phase is None and self.exercise is None and self.sets is None:
            raise ValueError("workout data must not be empty")
        return self


class ActivityData(StrictSchema):
    kind:       Literal["walking", "running", "cycling", "swimming", "other"] | None = None
    phase:      Literal["start", "end"] | None                                       = None
    distance_m: NonNegativeNumber | None                                             = None
    duration_s: NonNegativeNumber | None                                             = None

    @model_validator(mode="after")
    def validate_content(self) -> "ActivityData":
        if (
            self.kind is None
            and self.phase is None
            and self.distance_m is None
            and self.duration_s is None
        ):
            raise ValueError("activity data must not be empty")
        return self


class FoodItem(StrictSchema):
    name:     ShortText
    count:    PositiveCount | None     = None
    weight_g: NonNegativeNumber | None = None


FoodItems = Annotated[list[FoodItem], Field(min_length=1, max_length=MAX_TEXT_ITEMS)]


class FoodData(StrictSchema):
    items:         FoodItems | None         = None
    calories_kcal: NonNegativeNumber | None = None

    @model_validator(mode="after")
    def validate_content(self) -> "FoodData":
        if self.items is None and self.calories_kcal is None:
            raise ValueError("food data must not be empty")
        return self


class JournalData(StrictSchema):
    tags:    Annotated[list[ShortText], Field(max_length=10)] | None = None
    details: Annotated[list[ShortText], Field(max_length=10)] | None = None


class WorkoutEvent(StrictSchema):
    event_type: Literal["workout"]
    event_date: date | None
    data:       WorkoutData


class ActivityEvent(StrictSchema):
    event_type: Literal["activity"]
    event_date: date | None
    data:       ActivityData


class FoodEvent(StrictSchema):
    event_type: Literal["food"]
    event_date: date | None
    data:       FoodData


class JournalEvent(StrictSchema):
    event_type: Literal["journal"]
    event_date: date | None
    data:       JournalData


class NoEvent(StrictSchema):
    event_type: None
    event_date: None
    data:       dict[str, object]

    @field_validator("data")
    @classmethod
    def validate_empty_data(cls, value: dict[str, object]) -> dict[str, object]:
        if value:
            raise ValueError("no-event data must be empty")
        return value


type ExtractionResult = WorkoutEvent | ActivityEvent | FoodEvent | JournalEvent | NoEvent

_EVENT_MODELS: dict[object, type[WorkoutEvent | ActivityEvent | FoodEvent | JournalEvent]] = {
    "workout": WorkoutEvent,
    "activity": ActivityEvent,
    "food": FoodEvent,
    "journal": JournalEvent,
}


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


class ExtractionValidationError(ValueError):
    pass


def validate_extraction_payload(payload: object) -> ExtractionResult:
    """Validate the discriminated extraction result without best-effort cleanup."""
    if not isinstance(payload, dict):
        raise ExtractionValidationError("model output is not a JSON object")
    if _json_depth(payload) > 8:
        raise ExtractionValidationError("model output is nested too deeply")
    event_type = payload.get("event_type")
    try:
        if event_type is None:
            return NoEvent.model_validate(payload)
        model = _EVENT_MODELS[event_type]
    except KeyError as exc:
        raise ExtractionValidationError("unknown event_type") from exc
    except ValueError as exc:
        raise ExtractionValidationError("model output failed schema validation") from exc
    try:
        return model.model_validate(payload)
    except ValueError as exc:
        raise ExtractionValidationError("model output failed schema validation") from exc


def data_as_json(data: object) -> dict[str, object]:
    if isinstance(data, JournalData | WorkoutData | ActivityData | FoodData):
        return data.model_dump(mode="json", exclude_none=True)
    raise TypeError("unsupported extraction data")
