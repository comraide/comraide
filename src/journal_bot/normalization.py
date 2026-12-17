import re
from decimal import Decimal, InvalidOperation

_DISTANCE_RE              = re.compile(
    r"""
    (?<!\d)(?P<value>\d+(?:[.,]\d+)?)\s*
    (?P<unit>kilometers?|kilometres?|km|meters?|metres?|m|километров|километра|километр|км|метров|метра|метр|м)(?!\w)
    """,
    re.IGNORECASE | re.VERBOSE,
)
_EN_COMPOSITE_DURATION_RE = re.compile(
    r"""
    (?<![A-Za-z])for\s+(?P<hours>\d+(?:[.,]\d+)?)\s*
    (?:hours?|hrs?|hr|h)\s+
    (?P<minutes>\d+(?:[.,]\d+)?)\s*(?:minutes?|mins?|min)(?![A-Za-z])
    """,
    re.IGNORECASE | re.VERBOSE,
)
_RU_COMPOSITE_DURATION_RE = re.compile(
    r"""
    (?<!\w)(?<!через\s)(?:за\s+)?(?P<hours>\d+(?:[.,]\d+)?)\s*
    (?:часов|часа|час|ч)\s+
    (?P<minutes>\d+(?:[.,]\d+)?)\s*(?:минуту|минуты|минут|минута|мин)(?!\w)
    """,
    re.IGNORECASE | re.VERBOSE,
)
_EN_DURATION_RE           = re.compile(
    r"""
    (?<![A-Za-z])for\s+(?P<value>\d+(?:[.,]\d+)?)\s*
    (?P<unit>hours?|hrs?|hr|h|minutes?|mins?|min)(?![A-Za-z])
    """,
    re.IGNORECASE | re.VERBOSE,
)
_RU_DURATION_RE           = re.compile(
    r"""
    (?<!\w)(?<!через\s)(?:за\s+)?(?P<value>\d+(?:[.,]\d+)?)\s*
    (?P<unit>часов|часа|час|ч|минуту|минуты|минут|минута|мин)(?!\w)
    """,
    re.IGNORECASE | re.VERBOSE,
)
_CALORIES_RE              = re.compile(
    r"""
    (?<!\d)(?P<value>\d+(?:[.,]\d+)?)\s*
    (?P<unit>kcal|килокалорий|килокалории|килокалория|ккал)(?!\w)
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value.replace(",", "."))
    except InvalidOperation:
        return None


def _number(value: Decimal) -> int | float:
    if value == value.to_integral():
        return int(value)
    return float(value)


def deterministic_distance_m(text: str) -> int | float | None:
    match = _DISTANCE_RE.search(text)
    if match is None:
        return None
    value = _decimal(match.group("value"))
    if value is None:
        return None
    unit   = match.group("unit").casefold()
    meters = (
        value * 1000
        if unit
        in {
            "kilometer",
            "kilometers",
            "kilometre",
            "kilometres",
            "km",
            "километров",
            "километра",
            "километр",
            "км",
        }
        else value
    )
    return _number(meters)


def _composite_duration_seconds(text: str) -> int | float | None:
    for pattern in (_EN_COMPOSITE_DURATION_RE, _RU_COMPOSITE_DURATION_RE):
        composite = pattern.search(text)
        if composite is None:
            continue
        hours   = _decimal(composite.group("hours"))
        minutes = _decimal(composite.group("minutes"))
        if hours is not None and minutes is not None:
            return _number(hours * 3600 + minutes * 60)
    return None


def deterministic_duration_s(text: str) -> int | float | None:
    composite_seconds = _composite_duration_seconds(text)
    if composite_seconds is not None:
        return composite_seconds
    match = _EN_DURATION_RE.search(text) or _RU_DURATION_RE.search(text)
    if match is None:
        return None
    value = _decimal(match.group("value"))
    if value is None:
        return None
    unit         = match.group("unit").casefold()
    hour_units   = {"hour", "hours", "hrs", "hr", "h", "часов", "часа", "час", "ч"}
    minute_units = {
        "minute",
        "minutes",
        "mins",
        "min",
        "минуту",
        "минуты",
        "минут",
        "минута",
        "мин",
    }
    if unit in hour_units:
        return _number(value * 3600)
    if unit in minute_units:
        return _number(value * 60)
    return None


def deterministic_calories_kcal(text: str) -> int | float | None:
    match = _CALORIES_RE.search(text)
    if match is None:
        return None
    value = _decimal(match.group("value"))
    if value is None:
        return None
    return _number(value)


def normalize_event_data(event_type: str, text: str, data: dict[str, object]) -> dict[str, object]:
    """Apply exact unit conversion for simple explicit metric forms."""
    normalized = dict(data)
    if event_type == "activity":
        distance = deterministic_distance_m(text)
        duration = deterministic_duration_s(text)
        if distance is not None:
            normalized["distance_m"] = distance
        if duration is not None:
            normalized["duration_s"] = duration
    elif event_type == "food":
        calories = deterministic_calories_kcal(text)
        if calories is not None:
            normalized["calories_kcal"] = calories
    return normalized
