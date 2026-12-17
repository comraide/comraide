from collections.abc import Mapping
from decimal import Decimal

from journal_bot.i18n import catalog_plural, catalog_text
from journal_bot.number_format import decimal_text


def _number(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return Decimal(str(value))


def _measurement(value: Decimal, *, unit_key: str, locale: str) -> str:
    return f"{decimal_text(value, locale=locale)} {catalog_text(locale, unit_key)}"


def _distance(value: object, *, locale: str) -> str | None:
    meters = _number(value)
    if meters is None:
        return None
    if meters >= 1000:
        return _measurement(meters / 1000, unit_key="unit.kilometer", locale=locale)
    return _measurement(meters, unit_key="unit.meter", locale=locale)


def _duration(value: object, *, locale: str) -> str | None:
    seconds = _number(value)
    if seconds is None:
        return None
    if seconds % 3600 == 0:
        return _measurement(seconds / 3600, unit_key="unit.hour", locale=locale)
    if seconds % 60 == 0:
        return _measurement(seconds / 60, unit_key="unit.minute", locale=locale)
    if seconds >= 60:
        minutes = (seconds / 60).quantize(Decimal("0.1"))
        return _measurement(minutes, unit_key="unit.minute", locale=locale)
    return _measurement(seconds, unit_key="unit.second", locale=locale)


def summarize_event(event_type: str, data: Mapping[str, object], *, locale: str) -> str:
    parts: list[str] = []
    if event_type == "workout":
        phase    = data.get("phase")
        exercise = data.get("exercise")
        if isinstance(exercise, str):
            parts.append(exercise)
        elif phase == "start":
            parts.append(catalog_text(locale, "summary.workout.start"))
        elif phase == "end":
            parts.append(catalog_text(locale, "summary.workout.end"))
        else:
            parts.append(catalog_text(locale, "summary.workout.generic"))
        sets = data.get("sets")
        if isinstance(sets, list):
            parts.append(catalog_plural(locale, "summary.sets", "summary.sets_plural", len(sets)))
    elif event_type == "activity":
        kind_keys = {
            "running":  "summary.activity.running",
            "walking":  "summary.activity.walking",
            "cycling":  "summary.activity.cycling",
            "swimming": "summary.activity.swimming",
        }
        kind     = data.get("kind")
        kind_key = kind_keys.get(kind if isinstance(kind, str) else "", "summary.activity.generic")
        parts.append(catalog_text(locale, kind_key))
        phase = data.get("phase")
        if phase == "start":
            parts.append(catalog_text(locale, "summary.phase.start"))
        elif phase == "end":
            parts.append(catalog_text(locale, "summary.phase.end"))
        distance = _distance(data.get("distance_m"), locale=locale)
        duration = _duration(data.get("duration_s"), locale=locale)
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
            parts.append(_measurement(calories, unit_key="unit.kilocalorie", locale=locale))
        if not parts:
            parts.append(catalog_text(locale, "summary.food.generic"))
    elif event_type == "journal":
        tags    = data.get("tags")
        details = data.get("details")
        if isinstance(tags, list) and tags:
            rendered_tags = ", ".join(str(tag) for tag in tags[:4])
            parts.append(catalog_text(locale, "summary.tags", tags=rendered_tags))
        elif isinstance(details, list) and details:
            parts.append(
                catalog_plural(locale, "summary.details", "summary.details_plural", len(details))
            )
        else:
            parts.append(catalog_text(locale, "summary.journal.note"))
    else:
        parts.append(event_type)
    return catalog_text(locale, "format.summary_separator").join(parts)


def confirmation_text(
    event_type: str,
    data:       Mapping[str, object],
    generation: int,
    *,
    locale:     str,
) -> str:
    key     = "confirmation.updated" if generation > 1 else "confirmation.saved"
    summary = summarize_event(event_type, data, locale=locale)
    return catalog_text(locale, key, summary=summary)


def no_event_text(locale: str) -> str:
    return catalog_text(locale, "confirmation.no_event")


def extraction_failure_text(locale: str) -> str:
    return catalog_text(locale, "confirmation.extraction_failed")
