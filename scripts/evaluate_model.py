from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from datetime import date
from typing import Any

from journal_bot.config import get_settings
from journal_bot.extraction import ExtractionError, ExtractionInput, OpenAIEventExtractor
from journal_bot.extraction_schemas import data_as_json


@dataclass(frozen=True)
class EvalCase:
    name:                 str
    text:                 str
    reference_date:       date
    expected_type:        str | None
    expected_date:        date | None
    expected_data_subset: dict[str, object]
    locale:               str = "en"


CASES = [
    EvalCase(
        name                 = "workout_start",
        text                 = "Started a workout",
        reference_date       = date(2026, 1, 1),
        expected_type        = "workout",
        expected_date        = None,
        expected_data_subset = {"phase": "start"},
    ),
    EvalCase(
        name                 = "activity_yesterday",
        text                 = "Yesterday I ran 5 km for 27 minutes",
        reference_date       = date(2026, 1, 1),
        expected_type        = "activity",
        expected_date        = date(2025, 12, 31),
        expected_data_subset = {"kind": "running", "distance_m": 5000, "duration_s": 1620},
    ),
    EvalCase(
        name                 = "food_calories",
        text                 = "Lunch, 540 kcal",
        reference_date       = date(2026, 1, 1),
        expected_type        = "food",
        expected_date        = None,
        expected_data_subset = {"calories_kcal": 540},
    ),
    EvalCase(
        name                 = "mixed_journal",
        text                 = "Walked 3 km and ate an apple",
        reference_date       = date(2026, 1, 1),
        expected_type        = "journal",
        expected_date        = None,
        expected_data_subset = {"details": ["walked 3 km", "ate an apple"]},
    ),
    EvalCase(
        name                 = "question_no_event",
        text                 = "How much did I run in November?",
        reference_date       = date(2026, 1, 1),
        expected_type        = None,
        expected_date        = None,
        expected_data_subset = {},
    ),
    EvalCase(
        name                 = "russian_activity_yesterday",
        text                 = "Вчера я пробежал 5 км за 27 минут",
        reference_date       = date(2026, 1, 1),
        expected_type        = "activity",
        expected_date        = date(2025, 12, 31),
        expected_data_subset = {"kind": "running", "distance_m": 5000, "duration_s": 1620},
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
                        text           = case.text,
                        reference_date = case.reference_date,
                        timezone       = settings.timezone,
                        locale         = case.locale,
                    )
                )
            except ExtractionError as exc:
                print(f"{case.name}: ERROR {exc.code}")
                discrepancies += 1
                continue
            case_errors: list[str] = []
            if result.event_type != case.expected_type:
                case_errors.append(
                    f"type expected={case.expected_type!r} actual={result.event_type!r}"
                )
            if result.event_date != case.expected_date:
                case_errors.append(
                    f"date expected={case.expected_date!r} actual={result.event_date!r}"
                )
            actual_data: dict[str, Any] = (
                {} if result.event_type is None else data_as_json(result.data)
            )
            if not _contains_subset(actual_data, case.expected_data_subset):
                case_errors.append("data subset mismatch")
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
