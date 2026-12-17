import json
import logging
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from openai import APITimeoutError

from journal_bot.extraction import ExtractionError, ExtractionInput, OpenAIEventExtractor


def make_extractor(*, structured_output: bool = True) -> OpenAIEventExtractor:
    return OpenAIEventExtractor(
        base_url          = "http://model.invalid/v1",
        api_key           = "test-key",
        model             = "test-model",
        timeout_seconds   = 1,
        max_output_tokens = 500,
        structured_output = structured_output,
    )


def completion_with_content(content: str) -> object:
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def extraction_input(text: str = "text", *, locale: str = "en") -> ExtractionInput:
    return ExtractionInput(
        text           = text,
        reference_date = date(2026, 1, 1),
        timezone       = "UTC",
        locale         = locale,
    )


@pytest.mark.asyncio
async def test_mocked_valid_response_validates_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()
    payload   = {
        "event_type": "activity",
        "event_date": None,
        "data": {"kind": "running", "distance_m": 5000},
    }
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    result = await extractor.extract(extraction_input("Ran 5 km"))

    assert result.event_type == "activity"
    messages     = captured["messages"]
    user_payload = json.loads(messages[1]["content"])
    assert user_payload == {
        "text": "Ran 5 km",
        "reference_date": "2026-01-01",
        "timezone": "UTC",
    }
    assert str(messages[0]["content"]).startswith("You extract one personal journal event")
    assert captured["max_completion_tokens"] == 500
    await extractor.aclose()


@pytest.mark.asyncio
async def test_russian_locale_selects_russian_extraction_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()
    payload   = {"event_type": None, "event_date": None, "data": {}}
    captured: dict[str, object] = {}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    await extractor.extract(extraction_input("Вчера я пробежал 5 км", locale="ru"))

    messages = captured["messages"]
    assert str(messages[0]["content"]).startswith("Вы извлекаете одно событие личного дневника")
    assert json.loads(messages[1]["content"])["text"] == "Вчера я пробежал 5 км"
    await extractor.aclose()


@pytest.mark.asyncio
async def test_mocked_malformed_json_is_rejected_without_best_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content('Sure! {"event_type":"activity"')

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError, match="model_invalid_json"):
        await extractor.extract(extraction_input())
    await extractor.aclose()


@pytest.mark.asyncio
async def test_mocked_unknown_schema_keys_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()
    payload   = {"event_type": "food", "event_date": None, "data": {"calories_kcal": 1}, "extra": 1}

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError, match="model_invalid_schema"):
        await extractor.extract(extraction_input())
    await extractor.aclose()


@pytest.mark.asyncio
async def test_timeout_is_reported_as_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    extractor = make_extractor()
    request   = httpx.Request("POST", "http://model.invalid/v1/chat/completions")

    async def fake_create(**kwargs: object) -> object:
        raise APITimeoutError(request)

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError, match="model_transient_error") as error:
        await extractor.extract(extraction_input())
    assert error.value.retryable is True
    await extractor.aclose()


@pytest.mark.asyncio
async def test_excessively_nested_json_is_rejected_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor()
    nested    = "[" * 2000 + "0" + "]" * 2000

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(nested)

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError, match="model_invalid_schema"):
        await extractor.extract(extraction_input())
    await extractor.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "code"),
    [
        (None, "model_empty_response"),
        ("", "model_empty_response"),
        ("x" * 20001, "model_output_too_large"),
    ],
)
async def test_empty_and_oversized_outputs_are_rejected(
    monkeypatch: pytest.MonkeyPatch, content: str | None, code: str
) -> None:
    extractor = make_extractor()

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(content)

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    with pytest.raises(ExtractionError, match=code):
        await extractor.extract(extraction_input())
    await extractor.aclose()


@pytest.mark.asyncio
async def test_structured_output_can_be_disabled_for_local_compatible_endpoints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extractor = make_extractor(structured_output=False)
    captured: dict[str, object] = {}
    payload = {"event_type": None, "event_date": None, "data": {}}

    async def fake_create(**kwargs: object) -> object:
        captured.update(kwargs)
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    result = await extractor.extract(extraction_input())
    assert result.event_type is None
    assert captured["response_format"] == {"type": "json_object"}
    await extractor.aclose()


@pytest.mark.asyncio
async def test_llm_request_and_response_are_logged_at_debug(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    extractor = make_extractor()
    payload   = {
        "event_type": "activity",
        "event_date": "2026-01-01",
        "data": {"kind": "running"},
    }

    async def fake_create(**kwargs: object) -> object:
        return completion_with_content(json.dumps(payload))

    monkeypatch.setattr(extractor._client.chat.completions, "create", fake_create)
    long_text = "y" * 250
    with caplog.at_level(logging.DEBUG):
        await extractor.extract(extraction_input(long_text))

    messages = [r.getMessage() for r in caplog.records if r.name == "journal_bot.llm"]
    request  = [m for m in messages if m.startswith("llm request")]
    assert len(request) == 1
    assert "model=test-model" in request[0]
    assert "locale=en" in request[0]
    assert "y" * 100 + "..." in request[0]
    assert "y" * 101 not in request[0]
    response = [m for m in messages if m.startswith("llm response")]
    assert len(response) == 1
    assert "event_type=activity" in response[0]
    assert "event_date=2026-01-01" in response[0]
    await extractor.aclose()
