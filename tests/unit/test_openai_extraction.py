import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from openai import APITimeoutError

from comraide.core.domain.extraction import ExtractionError, ExtractionInput
from comraide.core.domain.memory import UserFact
from comraide.intelligence.llm import OpenAIEventExtractor


def make_extractor(*, structured_output: bool = True) -> OpenAIEventExtractor:
    return OpenAIEventExtractor(
        base_url="http://model.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=1,
        max_output_tokens=500,
        structured_output=structured_output,
    )


def completion_with_content(content: str) -> object:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def extraction_input(
    text: str = "text",
    *,
    locale: str = "en",
    memory: list[UserFact] | None = None,
) -> ExtractionInput:
    return ExtractionInput(
        text=text,
        reference_datetime=datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
        timezone="UTC",
        known_tags=["running", "food"],
        locale=locale,
        memory=memory or [],
    )


def valid_event_payload(**overrides: object) -> dict[str, object]:
    event: dict[str, object] = {
        "tags": ["running"],
        "event_date": None,
        "data": {"distance_km": 5},
        "children": [],
        "ongoing": False,
        "started_at": None,
        "continues_ongoing": False,
        "finish_label": None,
    }
    event.update(overrides)
    return event


@pytest.mark.asyncio
async def test_mocked_valid_response_validates_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()
    payload = {
        "language": "en",
        "events": [valid_event_payload()],
        "facts": [],
        "finish_ongoing_at": None,
        "reminders": [],
        "reminder_error": None,
    }
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    result = await extractor.extract(extraction_input("Ran 5 km"))

    assert len(result.events) == 1
    assert result.events[0].tags == ["running"]
    messages = captured["messages"]
    user_payload = json.loads(messages[1]["content"])
    assert user_payload == {
        "text": "Ran 5 km",
        "reference_datetime": "2026-01-01T10:00:00+00:00",
        "timezone": "UTC",
        "known_tags": ["running", "food"],
        "ongoing_event": None,
        "memory": [],
    }
    assert str(messages[0]["content"]).startswith("You extract personal journal events")
    assert captured["max_completion_tokens"] == 500
    await extractor.aclose()


@pytest.mark.asyncio
async def test_memory_facts_are_rendered_into_the_model_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()
    payload = {
        "language": "en",
        "events": [],
        "facts": [],
        "finish_ongoing_at": None,
        "reminders": [],
        "reminder_error": None,
    }
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    memory = [
        UserFact(
            name="location", value="Mexico", updated_at=datetime(2026, 1, 2, 8, 30, tzinfo=UTC)
        ),
        UserFact(name="age", value="35", updated_at=datetime(2025, 6, 15, 12, 0, tzinfo=UTC)),
    ]
    await extractor.extract(extraction_input("Ran 5 km", memory=memory))

    messages = captured["messages"]
    user_payload = json.loads(messages[1]["content"])
    assert user_payload["memory"] == [
        {"name": "location", "value": "Mexico", "updated_at": "2026-01-02"},
        {"name": "age", "value": "35", "updated_at": "2025-06-15"},
    ]
    await extractor.aclose()


@pytest.mark.asyncio
async def test_russian_locale_selects_russian_extraction_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()
    payload = {
        "language": "en",
        "events": [],
        "facts": [],
        "finish_ongoing_at": None,
        "reminders": [],
        "reminder_error": None,
    }
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    await extractor.extract(extraction_input("Вчера я пробежал 5 км", locale="ru"))

    messages = captured["messages"]
    assert str(messages[0]["content"]).startswith("Вы извлекаете события личного дневника")
    await extractor.aclose()


@pytest.mark.asyncio
async def test_invalid_model_output_is_rejected_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(
            json.dumps(
                {
                    "language": "en",
                    "events": [{"tags": ["BAD TAG"]}],
                    "facts": [],
                    "finish_ongoing_at": None,
                    "reminders": [],
                    "reminder_error": None,
                }
            )
        )

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError) as error:
        await extractor.extract(extraction_input())
    assert error.value.code == "model_invalid_schema"
    await extractor.aclose()


@pytest.mark.asyncio
async def test_malformed_json_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content("not json at all")

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError) as error:
        await extractor.extract(extraction_input())
    assert error.value.code == "model_invalid_json"
    await extractor.aclose()


@pytest.mark.asyncio
async def test_empty_response_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content("")

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError) as error:
        await extractor.extract(extraction_input())
    assert error.value.code == "model_empty_response"
    await extractor.aclose()


@pytest.mark.asyncio
async def test_oversized_output_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content("x" * 20001)

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError) as error:
        await extractor.extract(extraction_input())
    assert error.value.code == "model_output_too_large"
    await extractor.aclose()


@pytest.mark.asyncio
async def test_timeout_is_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        raise APITimeoutError(request=SimpleNamespace())

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError) as error:
        await extractor.extract(extraction_input())
    assert error.value.code == "model_transient_error"
    assert error.value.retryable is True
    await extractor.aclose()


@pytest.mark.asyncio
async def test_json_object_mode_when_structured_output_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor(structured_output=False)
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(
            json.dumps({
                "language": "en",
                "events": [],
                "facts": [],
                "finish_ongoing_at": None,
                "reminders": [],
                "reminder_error": None,
            })
        )

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    await extractor.extract(extraction_input())
    assert captured["response_format"] == {"type": "json_object"}
    await extractor.aclose()


@pytest.mark.asyncio
async def test_llm_request_and_response_are_logged_at_debug(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    extractor = make_extractor()
    payload = {
        "language": "en",
        "events": [valid_event_payload()],
        "facts": [],
        "finish_ongoing_at": None,
        "reminders": [],
        "reminder_error": None,
    }

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    long_text = "y" * 250
    with caplog.at_level(logging.DEBUG):
        await extractor.extract(extraction_input(long_text))

    messages = [r.getMessage() for r in caplog.records if r.name == "comraide.llm"]
    request = [m for m in messages if m.startswith("llm request")]
    assert len(request) == 1
    assert "model=test-model" in request[0]
    assert "locale=en" in request[0]
    assert "reference_datetime=2026-01-01T10:00:00+00:00" in request[0]
    assert "y" * 100 + "..." in request[0]
    assert "y" * 101 not in request[0]
    response = [m for m in messages if m.startswith("llm response")]
    assert len(response) == 1
    assert "events=1" in response[0]
    await extractor.aclose()
