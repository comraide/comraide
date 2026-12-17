from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from journal_bot.config import get_settings
from journal_bot.extraction import ExtractionError, ExtractionInput, OpenAIEventExtractor


@dataclass(frozen=True)
class EvalCase:
    name:                  str
    text:                  str
    reference_datetime:    datetime
    expected_root_count:   int
    expected_tags_subset:  tuple[str, ...]
    expected_date:         date | None
    expected_data_subset:  dict[str, object]
    expected_child_count:  int | None = None
    locale:                str        = "en"


def aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC)


CASES = [
    EvalCase(
        name                 = "workout_hierarchy",
        text                 = "I made a workout. Squats 4 sets 80kg x 8. Bench 4 sets 60kg x 8",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 1,
        expected_tags_subset = ("workout",),
        expected_date        = None,
        expected_data_subset = {},
        expected_child_count = 2,
    ),
    EvalCase(
        name                 = "activity_yesterday",
        text                 = "Yesterday I ran 5 km in 27 minutes",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 1,
        expected_tags_subset = (),
        expected_date        = date(2025, 12, 31),
        expected_data_subset = {"distance_km": 5, "duration_min": 27},
    ),
    EvalCase(
        name                 = "food_calories",
        text                 = "Lunch, 540 kcal",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 1,
        expected_tags_subset = (),
        expected_date        = None,
        expected_data_subset = {"calories_kcal": 540},
    ),
    EvalCase(
        name                 = "reading_new_domain",
        text                 = "Read 30 pages of Dune",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 1,
        expected_tags_subset = (),
        expected_date        = None,
        expected_data_subset = {"pages": 30},
    ),
    EvalCase(
        name                 = "question_no_event",
        text                 = "How much did I run in November?",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 0,
        expected_tags_subset = (),
        expected_date        = None,
        expected_data_subset = {},
    ),
    EvalCase(
        name                 = "russian_activity_yesterday",
        text                 = "Вчера я пробежал 5 км за 27 минут",
        reference_datetime   = aware(datetime(2026, 1, 1, 10, 0)),
        expected_root_count  = 1,
        expected_tags_subset = (),
        expected_date        = date(2025, 12, 31),
        expected_data_subset = {"distance_km": 5, "duration_min": 27},
        locale               = "ru",
    ),
]


def _contains_subset(actual: object, expected: object) -> bool:
    if isinstance(expected, dict) and isinstance(actual, dict):
        return all(
            key in actual and _contains_subset(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return all(
            _contains_subset(left, right) for left, right in zip(actual, expected, strict=True)
        )
    return actual == expected


async def run_evaluation() -> int:
    settings      = get_settings()
    extractor     = OpenAIEventExtractor(
        base_url          = settings.openai_base_url,
        api_key           = settings.openai_api_key,
        model             = settings.openai_model,
        timeout_seconds   = settings.openai_timeout_seconds,
        max_output_tokens = settings.openai_max_output_tokens,
        structured_output = settings.openai_structured_output,
    )
    discrepancies = 0
    try:
        for case in CASES:
            try:
                result = await extractor.extract(
                    ExtractionInput(
                        text               = case.text,
                        reference_datetime = case.reference_datetime,
                        timezone           = settings.timezone,
                        known_tags         = [],
                        locale             = case.locale,
                    )
                )
            except ExtractionError as exc:
                print(f"{case.name}: ERROR {exc.code}")
                discrepancies += 1
                continue
            case_errors: list[str] = []
            if len(result.events) != case.expected_root_count:
                case_errors.append(
                    f"root events expected={case.expected_root_count} actual={len(result.events)}"
                )
            if result.events:
                root = result.events[0]
                missing_tags = [tag for tag in case.expected_tags_subset if tag not in root.tags]
                if missing_tags:
                    case_errors.append(f"missing tags {missing_tags} actual={root.tags}")
                if case.expected_date is not None and root.event_date != case.expected_date:
                    case_errors.append(
                        f"date expected={case.expected_date!r} actual={root.event_date!r}"
                    )
                actual_data: dict[str, Any] = dict(root.data)
                if not _contains_subset(actual_data, case.expected_data_subset):
                    case_errors.append("data subset mismatch")
                if (
                    case.expected_child_count is not None
                    and len(root.children) != case.expected_child_count
                ):
                    count  = case.expected_child_count
                    actual = len(root.children)
                    case_errors.append(f"children expected={count} actual={actual}")
            if case_errors:
                discrepancies += 1
                print(f"{case.name}: MISMATCH {'; '.join(case_errors)}")
            else:
                print(f"{case.name}: OK")
    finally:
        await extractor.aclose()
    print(f"synthetic cases: {len(CASES)}, discrepancies: {discrepancies}")
    return 1 if discrepancies else 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run opt-in synthetic evaluation against the live configured model"
    )
    parser.add_argument("--live", action="store_true", help="confirm a live paid/provider call")
    args = parser.parse_args()
    if not args.live:
        print(
            "pass --live explicitly; synthetic evaluation may use a paid model endpoint",
            file=sys.stderr,
        )
        raise SystemExit(2)
    raise SystemExit(asyncio.run(run_evaluation()))


if __name__ == "__main__":
    main()
