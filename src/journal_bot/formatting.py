from collections.abc import Mapping
from decimal import Decimal


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return Decimal(str(value))


def _trim_decimal(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        return str(normalized.quantize(Decimal("1")))
    return format(normalized, "f").rstrip("0").rstrip(".")


def _distance(value: object) -> str | None:
    meters = _number(value)
    if meters is None:
        return None
    if meters >= 1000:
        km = meters / 1000
        return f"{_trim_decimal(km)} km"
    return f"{_trim_decimal(meters)} m"


def _duration(value: object) -> str | None:
    seconds = _number(value)
    if seconds is None:
        return None
    if seconds % 3600 == 0:
        return f"{_trim_decimal(seconds / 3600)} h"
    if seconds % 60 == 0:
        return f"{_trim_decimal(seconds / 60)} min"
    if seconds >= 60:
        return f"{_trim_decimal((seconds / 60).quantize(Decimal('0.1')))} min"
    return f"{_trim_decimal(seconds)} s"


def summarize_event(event_type: str, data: Mapping[str, object]) -> str:
    parts: list[str] = []
    if event_type == "workout":
        phase    = data.get("phase")
        exercise = data.get("exercise")
        if isinstance(exercise, str):
            parts.append(exercise)
        elif phase == "start":
            parts.append("workout start")
        elif phase == "end":
            parts.append("workout end")
        else:
            parts.append("workout")
        sets = data.get("sets")
        if isinstance(sets, list):
            parts.append(f"sets: {len(sets)}")
    elif event_type == "activity":
        kind_names = {
            "running": "run",
            "walking": "walk",
            "cycling": "cycling",
            "swimming": "swimming",
            "other": "activity",
        }
        kind       = data.get("kind")
        parts.append(kind_names.get(kind if isinstance(kind, str) else "", "activity"))
        phase = data.get("phase")
        if phase == "start":
            parts.append("start")
        elif phase == "end":
            parts.append("end")
        distance = _distance(data.get("distance_m"))
        duration = _duration(data.get("duration_s"))
        if distance is not None:
            parts.append(distance)
        if duration is not None:
            parts.append(duration)
    elif event_type == "food":
        items = data.get("items")
        if isinstance(items, list) and items:
            names: list[str] = []
            for item in items[:4]:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    names.append(str(item["name"]))
            if names:
                parts.append(", ".join(names))
        calories = _number(data.get("calories_kcal"))
        if calories is not None:
            parts.append(f"{_trim_decimal(calories)} kcal")
        if not parts:
            parts.append("food")
    elif event_type == "journal":
        tags    = data.get("tags")
        details = data.get("details")
        if isinstance(tags, list) and tags:
            parts.append("tags: " + ", ".join(str(tag) for tag in tags[:4]))
        elif isinstance(details, list) and details:
            parts.append(f"details: {len(details)}")
        else:
            parts.append("note")
    else:
        parts.append(event_type)
    return " | ".join(parts)


def confirmation_text(event_type: str, data: Mapping[str, object], generation: int) -> str:
    verb = "Updated" if generation > 1 else "Saved"
    return f"{verb}: {summarize_event(event_type, data)}"


def no_event_text() -> str:
    return "Saved without an event. Commands: /help, /list, /stats."


def extraction_failure_text() -> str:
    return "Text saved, but analysis failed. Edit the message or retry analysis"
