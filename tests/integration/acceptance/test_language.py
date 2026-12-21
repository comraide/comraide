"""Acceptance: language detection, preference fills and localized copy."""

from datetime import date, timedelta

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.core.domain.extraction import ExtractionError
from comraide.telegram.polling import dispatch_update
from tests.conftest import (
    fetch_events,
    fetch_users,
)
from tests.helpers import (
    event_result,
    make_callback_update,
    make_update,
    utc_datetime,
)


async def test_a14_automatic_language_sources_only_fill_an_empty_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            language_code="ru-RU",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"
    assert sender.sent_texts[-1].startswith("Saved:")

    # A NULL telegram value never erases a stored preference.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Ran 5 km",
            sent_at=at,
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"

    # A changed telegram value does not overwrite a non-empty preference either:
    # automatic sources only fill emptiness; manual choice happens through /language.
    await dispatch_update(
        application,
        make_update(
            update_id=3,
            message_id=3,
            text="Ran 5 km",
            sent_at=at,
            language_code="de",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru-RU"



async def test_detected_non_english_language_fills_an_empty_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Я пробежал 5 км",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    assert sender.sent_texts[-1].startswith("Сохранено:")



async def test_detected_english_never_fills_the_preference(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code is None



async def test_unsupported_detected_language_is_stored_raw_but_replies_fall_back(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Corri", event_result(["running"], {"distance_km": 5}, language="pt"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Corri 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "pt"
    # There is no Portuguese catalog: the reply falls back instead of crashing.
    assert sender.sent_texts[-1].startswith("Saved:")



async def test_detected_spanish_is_answered_in_spanish(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("corrí", event_result(["running"], {"distance_km": 5}, language="es"))
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ayer corrí 5 km",
            sent_at=utc_datetime(2026, 1, 1),
            language_code=None,
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "es"
    assert sender.sent_texts[-1].startswith("Guardado:")



async def test_reply_uses_detected_message_language_over_stored_locale(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Ran 5 km",
            sent_at=at,
            language_code="en",
        ),
    )
    assert sender.sent_texts[-1].startswith("Saved:")
    # The stored locale is English, but the message is Russian: the answer is Russian.
    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="Я пробежал 5 км",
            sent_at=at,
            language_code="en",
        ),
    )
    assert sender.sent_texts[-1].startswith("Сохранено:")
    # The detected language did not overwrite the filled English preference.
    users = await fetch_users(session_factory)
    assert users[0].language_code == "en"



async def test_language_command_keyboard_and_manual_choice_is_sticky(
    application, session_factory, extractor, sender
) -> None:
    extractor.when("Ran", event_result(["running"], {"distance_km": 5}, language="en"))
    at = utc_datetime(2026, 1, 1)
    await dispatch_update(
        application,
        make_update(update_id=1, message_id=1, text="Ran 5 km", sent_at=at, language_code="en"),
    )
    await dispatch_update(
        application,
        make_update(update_id=2, message_id=2, text="/language", sent_at=at, language_code="en"),
    )
    assert "Interface language" in sender.sent_texts[-1]
    keyboard = sender.sent_keyboards[-1]
    assert keyboard is not None
    labels = [label for row in keyboard for label, _ in row]
    datas = [data for row in keyboard for _, data in row]
    assert "English" in labels
    assert "Español" in labels
    assert "Русский" in labels
    assert "Automatic" in labels
    assert "lang:set:ru" in datas
    assert "lang:reset" in datas

    # The user taps Russian: the preference is written, toasted in Russian and the
    # keyboard message is refreshed.
    await dispatch_update(
        application, make_callback_update(update_id=3, data="lang:set:ru", language_code="en")
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    assert sender.callback_answers[-1] == "Язык изменён: Русский."
    assert sender.edits, "the keyboard message must be refreshed after selection"

    # Neither the telegram API value nor detected message language overwrite the manual choice.
    extractor.when(
        "пробежал",
        event_result(["running"], {"distance_km": 5}, language="ru"),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=4,
            message_id=4,
            text="Ran 5 km",
            sent_at=at,
            language_code="en",
        ),
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code == "ru"
    # An English message is still answered in English even though the locale is manual Russian.
    assert sender.sent_texts[-1].startswith("Saved:")

    # Resetting clears the preference so automatic sources can fill it again.
    await dispatch_update(
        application, make_callback_update(update_id=5, data="lang:reset", language_code="en")
    )
    users = await fetch_users(session_factory)
    assert users[0].language_code is None
    assert sender.callback_answers[-1].endswith("automatic detection is active.")



async def test_a15_russian_flow_uses_russian_prompt_and_copy(
    application, session_factory, extractor, sender
) -> None:
    extractor.when(
        "пробежал",
        event_result(
            ["running"], {"distance_km": 5, "duration_min": 27}, "2025-12-31", language="ru"
        ),
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Вчера я пробежал 5 км за 27 минут",
            sent_at=utc_datetime(2026, 1, 1),
            language_code="ru",
        ),
    )

    events = await fetch_events(session_factory)
    assert len(events) == 1
    assert events[0].event_date == date(2025, 12, 31)
    assert events[0].data["distance_km"] == 5
    assert extractor.calls[0].locale == "ru"
    assert sender.sent_texts[-1].startswith("Сохранено:")



async def test_russian_failure_and_retry_copy_is_localized(application, sender, extractor) -> None:
    sent_at = utc_datetime(2026, 1, 1)
    extractor.when(
        "Временная ошибка",
        [
            ExtractionError("model_api_error", retryable=False),
            event_result(["journal"], {}, language="ru"),
        ],
    )
    await dispatch_update(
        application,
        make_update(
            update_id=1,
            message_id=1,
            text="Временная ошибка",
            sent_at=sent_at,
            language_code="ru",
        ),
    )
    assert sender.sent_texts[-1] == (
        "Текст сохранён, но анализ не удался. Отредактируйте сообщение или повторите анализ"
    )

    await dispatch_update(
        application,
        make_update(
            update_id=2,
            message_id=2,
            text="/retry",
            sent_at=sent_at + timedelta(minutes=1),
            language_code="ru",
            reply_to_message_id=1,
        ),
    )
    assert "Повторяю анализ." in sender.sent_texts
    # Reprocessing edits the original failure answer in place instead of
    # appending a new confirmation to the chat.
    assert not any(text.startswith("Обновлено:") for text in sender.sent_texts)
    assert sender.edits[-1][1].startswith("Обновлено:")
