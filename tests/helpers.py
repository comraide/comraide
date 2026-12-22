import inspect
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

from aiogram.types import CallbackQuery, Chat, Message, Update, User

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.extraction import (
    ExtractionError,
    ExtractionInput,
    ExtractionResult,
)
from comraide.core.domain.ports import DeliveryError, SentMessageInfo
from comraide.intelligence.schemas import validate_extraction_payload
from comraide.storage.repositories import stats_events

USER_ID = 42
CHAT_ID = 42
TEST_TIMEZONE = "UTC"

type ExtractorAction = (
    ExtractionResult | ExtractionError | Callable[[ExtractionInput], Awaitable[ExtractionResult]]
)


def child_payload(
    tags: list[str],
    data: dict[str, object] | None = None,
    event_date: str | None = None,
) -> dict[str, object]:
    return {"tags": tags, "event_date": event_date, "data": data or {}}


def root_payload(
    tags: list[str],
    data: dict[str, object] | None = None,
    event_date: str | None = None,
    children: list[dict[str, object]] | None = None,
    ongoing: bool = False,
    started_at: str | None = None,
    continues_ongoing: bool = False,
    finish_label: str | None = None,
) -> dict[str, object]:
    return {
        "tags": tags,
        "event_date": event_date,
        "data": data or {},
        "children": children or [],
        "ongoing": ongoing,
        "started_at": started_at,
        "continues_ongoing": continues_ongoing,
        "finish_label": finish_label,
    }


def events_result(
    *roots: dict[str, object],
    language: str = "en",
    facts: list[dict[str, str]] | None = None,
    finish_ongoing_at: str | None = None,
    reminders: list[dict[str, object]] | None = None,
    reminder_error: str | None = None,
) -> ExtractionResult:
    return validate_extraction_payload(
        {
            "language": language,
            "events": list(roots),
            "facts": facts or [],
            "finish_ongoing_at": finish_ongoing_at,
            "reminders": reminders or [],
            "reminder_error": reminder_error,
        }
    )


def event_result(
    tags: list[str],
    data: dict[str, object] | None = None,
    event_date: str | None = None,
    children: list[dict[str, object]] | None = None,
    language: str = "en",
    facts: list[dict[str, str]] | None = None,
) -> ExtractionResult:
    return events_result(
        root_payload(tags, data, event_date, children), language=language, facts=facts
    )


def one_shot_reminder(body: str, fire_at: str) -> dict[str, object]:
    return {"body": body, "fire_at": fire_at, "cron": None}


def cron_reminder(body: str, cron: str) -> dict[str, object]:
    return {"body": body, "fire_at": None, "cron": cron}


def no_event_result(
    language: str = "en",
    facts: list[dict[str, str]] | None = None,
    finish_ongoing_at: str | None = None,
    reminders: list[dict[str, object]] | None = None,
    reminder_error: str | None = None,
) -> ExtractionResult:
    return validate_extraction_payload(
        {
            "language": language,
            "events": [],
            "facts": facts or [],
            "finish_ongoing_at": finish_ongoing_at,
            "reminders": reminders or [],
            "reminder_error": reminder_error,
        }
    )


class ScriptedExtractor:
    def __init__(self) -> None:
        self.calls: list[ExtractionInput] = []
        self._routes: list[tuple[str, list[ExtractorAction]]] = []

    def when(self, text_fragment: str, action: ExtractorAction | list[ExtractorAction]) -> None:
        actions = action if isinstance(action, list) else [action]
        self._routes = [route for route in self._routes if route[0] != text_fragment]
        self._routes.append((text_fragment, list(actions)))

    async def extract(self, extraction_input: ExtractionInput) -> ExtractionResult:
        self.calls.append(extraction_input)
        for fragment, actions in self._routes:
            if fragment not in extraction_input.text:
                continue
            action = actions[0]
            if len(actions) > 1:
                actions.pop(0)
            if isinstance(action, ExtractionError):
                raise action
            if callable(action):
                result_or_awaitable = action(extraction_input)
                if inspect.isawaitable(result_or_awaitable):
                    return await result_or_awaitable
                return result_or_awaitable
            return action
        return no_event_result()


class FakeSender:
    def __init__(self) -> None:
        self.sent_texts: list[str] = []
        self.sent_chat_ids: list[int] = []
        self.sent_keyboards: list[object] = []
        self.sent_rich: list[object] = []
        self.callback_answers: list[str] = []
        self.edits: list[tuple[int, str, object]] = []
        self.fail_next = False
        self.fail_edits = False
        self._next_id = 10000

    async def send_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: object = None,
        rich: object = None,
    ) -> SentMessageInfo:
        if self.fail_next:
            self.fail_next = False
            raise DeliveryError("injected send failure")
        self.sent_texts.append(text)
        self.sent_chat_ids.append(channel_external_id or 0)
        self.sent_keyboards.append(keyboard)
        self.sent_rich.append(rich)
        self._next_id += 1
        sent_at = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=self._next_id)
        return SentMessageInfo(
            message_external_id=self._next_id,
            sent_at=sent_at,
            body=text,
        )

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None:
        self.callback_answers.append(text)

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
        text: str,
        keyboard: object = None,
    ) -> None:
        if self.fail_edits:
            raise DeliveryError("injected edit failure")
        self.edits.append((message_external_id, text, keyboard))


def make_telegram_message(
    *,
    message_id: int,
    text: str,
    sent_at: datetime,
    user_id: int = USER_ID,
    chat_id: int = CHAT_ID,
    language_code: str | None = "en",
    chat_type: str = "private",
    edit_at: datetime | None = None,
    reply_to_message_id: int | None = None,
    username: str | None = None,
    first_name: str = "Test",
    last_name: str | None = None,
) -> Message:
    user = User(
        id=user_id,
        is_bot=False,
        first_name=first_name,
        last_name=last_name,
        username=username,
        language_code=language_code,
    )
    chat = Chat(id=chat_id, type=chat_type)
    reply_to = None
    if reply_to_message_id is not None:
        reply_to = Message(
            message_id=reply_to_message_id,
            date=sent_at - timedelta(minutes=1),
            chat=chat,
            from_user=user,
            text="target",
        )
    return Message(
        message_id=message_id,
        date=sent_at,
        chat=chat,
        from_user=user,
        text=text,
        edit_date=int(edit_at.timestamp()) if edit_at is not None else None,
        reply_to_message=reply_to,
    )


def make_update(
    *,
    update_id: int,
    message_id: int,
    text: str,
    sent_at: datetime,
    edited: bool = False,
    edit_at: datetime | None = None,
    user_id: int = USER_ID,
    chat_id: int = CHAT_ID,
    language_code: str | None = "en",
    chat_type: str = "private",
    reply_to_message_id: int | None = None,
    username: str | None = None,
    first_name: str = "Test",
    last_name: str | None = None,
) -> Update:
    message = make_telegram_message(
        message_id=message_id,
        text=text,
        sent_at=sent_at,
        user_id=user_id,
        chat_id=chat_id,
        chat_type=chat_type,
        language_code=language_code,
        edit_at=edit_at if edited else None,
        reply_to_message_id=reply_to_message_id,
        username=username,
        first_name=first_name,
        last_name=last_name,
    )
    if edited:
        return Update(update_id=update_id, edited_message=message)
    return Update(update_id=update_id, message=message)


def utc_datetime(year: int, month: int, day: int, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def make_callback_update(
    *,
    update_id: int,
    data: str,
    user_id: int = USER_ID,
    chat_id: int = CHAT_ID,
    message_id: int = 10001,
    language_code: str | None = "en",
    chat_type: str = "private",
) -> Update:
    user = User(id=user_id, is_bot=False, first_name="Test", language_code=language_code)
    chat = Chat(id=chat_id, type=chat_type)
    host = Message(
        message_id=message_id,
        date=datetime(2026, 1, 1, tzinfo=UTC),
        chat=chat,
        from_user=user,
        text="Interface language",
    )
    query = CallbackQuery(
        id=f"cb-{update_id}",
        from_user=user,
        chat_instance=str(chat_id),
        message=host,
        data=data,
    )
    return Update(update_id=update_id, callback_query=query)


async def tag_stats(session_factory, tag: str, day: date):
    async with session_factory() as session:
        return await stats_events(
            session,
            user_id=USER_ID,
            tag=tag,
            date_from=day,
            date_to=day,
        )


def ongoing_root(
    tags: list[str],
    started_at: str = "2026-01-01T10:00:00",
    finish_label: str = "Finish workout",
    data: dict[str, object] | None = None,
) -> dict[str, object]:
    return root_payload(
        tags,
        data or {},
        ongoing=True,
        started_at=started_at,
        finish_label=finish_label,
    )

