import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Protocol, cast

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    InternalServerError,
    RateLimitError,
)
from openai.types.chat.completion_create_params import ResponseFormat
from openai.types.shared_params.response_format_json_schema import ResponseFormatJSONSchema

from journal_bot.extraction_schemas import (
    ExtractionResult,
    ExtractionValidationError,
    validate_extraction_payload,
)
from journal_bot.i18n import catalog_text
from journal_bot.logformat import truncate_content

MAX_MODEL_OUTPUT_CHARS = 20000

llm_logger = logging.getLogger("journal_bot.llm")

EXTRACTION_JSON_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "event_type": {
            "anyOf": [
                {"type": "string", "enum": ["workout", "activity", "food", "journal"]},
                {"type": "null"},
            ]
        },
        "event_date": {
            "anyOf": [
                {"type": "string", "format": "date"},
                {"type": "null"},
            ]
        },
        "data": {"type": "object"},
    },
    "required": ["event_type", "event_date", "data"],
}


@dataclass(frozen=True, slots=True)
class ExtractionInput:
    text:           str
    reference_date: date
    timezone:       str
    locale:         str


class EventExtractor(Protocol):
    async def extract(self, extraction_input: ExtractionInput) -> ExtractionResult:
        pass


class ExtractionError(Exception):
    def __init__(self, code: str, *, retryable: bool) -> None:
        super().__init__(code)
        self.code      = code
        self.retryable = retryable


class OpenAIEventExtractor:
    def __init__(
        self,
        *,
        base_url:          str,
        api_key:           str,
        model:             str,
        timeout_seconds:   float,
        max_output_tokens: int,
        structured_output: bool,
    ) -> None:
        self._client            = AsyncOpenAI(
            base_url    = base_url,
            api_key     = api_key,
            timeout     = timeout_seconds,
            max_retries = 0,
        )
        self._model             = model
        self._max_output_tokens = max_output_tokens
        self._structured_output = structured_output

    async def aclose(self) -> None:
        await self._client.close()

    async def extract(self, extraction_input: ExtractionInput) -> ExtractionResult:
        user_payload = {
            "text": extraction_input.text,
            "reference_date": extraction_input.reference_date.isoformat(),
            "timezone": extraction_input.timezone,
        }
        if self._structured_output:
            json_schema: ResponseFormatJSONSchema = {
                "type": "json_schema",
                "json_schema": {
                    "name": "journal_extraction",
                    "schema": EXTRACTION_JSON_SCHEMA,
                    "strict": False,
                },
            }
            response_format = cast(ResponseFormat, json_schema)
        else:
            response_format = cast(ResponseFormat, {"type": "json_object"})
        system_prompt = catalog_text(extraction_input.locale, "llm.extraction.system")
        llm_logger.debug(
            "llm request model=%s locale=%s reference_date=%s text=\"%s\"",
            self._model,
            extraction_input.locale,
            extraction_input.reference_date.isoformat(),
            truncate_content(extraction_input.text),
        )
        try:
            completion = await self._client.chat.completions.create(
                model                 = self._model,
                messages              = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                ],
                response_format       = response_format,
                max_completion_tokens = self._max_output_tokens,
                temperature           = 0,
            )
        except (APITimeoutError, APIConnectionError, RateLimitError, InternalServerError) as exc:
            raise ExtractionError("model_transient_error", retryable=True) from exc
        except APIStatusError as exc:
            raise ExtractionError("model_api_error", retryable=False) from exc

        try:
            content = completion.choices[0].message.content
        except (IndexError, AttributeError) as exc:
            raise ExtractionError("model_empty_response", retryable=False) from exc
        if not content:
            raise ExtractionError("model_empty_response", retryable=False)
        if len(content) > MAX_MODEL_OUTPUT_CHARS:
            raise ExtractionError("model_output_too_large", retryable=False)
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ExtractionError("model_invalid_json", retryable=False) from exc
        except RecursionError as exc:
            raise ExtractionError("model_invalid_schema", retryable=False) from exc
        try:
            result = validate_extraction_payload(payload)
        except ExtractionValidationError as exc:
            raise ExtractionError("model_invalid_schema", retryable=False) from exc
        llm_logger.debug(
            "llm response event_type=%s event_date=%s",
            result.event_type,
            result.event_date,
        )
        return result
