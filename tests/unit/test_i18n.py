import gettext
import re
from importlib.resources import files

from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import read_po

import comraide.core.shared.i18n as i18n
from comraide.core.shared.i18n import (
    catalog_plural,
    catalog_text,
    normalize_language_code,
    supported_locales,
)


def _catalog(locale: str) -> Catalog:
    resource = (
        files("comraide.core.shared")
        .joinpath("locales")
        .joinpath(locale)
        .joinpath("LC_MESSAGES")
        .joinpath("comraide.po")
    )
    with resource.open("rb") as source:
        return read_po(source, locale=locale)


def _messages(catalog: Catalog) -> dict[object, Message]:
    return {message.id: message for message in catalog if message.id}


def _placeholders(value: object) -> set[str]:
    values = value if isinstance(value, tuple) else (value,)
    found: set[str] = set()
    for item in values:
        if isinstance(item, str):
            found.update(re.findall(r"%\(([^)]+)\)s", item))
    return found


def test_supported_locale_discovery_and_exact_normalization() -> None:
    assert supported_locales() == {"en", "es", "ru"}
    assert normalize_language_code("ru") == "ru"
    assert normalize_language_code("en") == "en"
    assert normalize_language_code("ru-RU") == "en"
    assert normalize_language_code("de") == "en"
    assert normalize_language_code(None) == "en"


def test_gettext_catalogs_have_matching_complete_messages() -> None:
    english_catalog = _catalog("en")
    english = _messages(english_catalog)
    assert len(english) > 20

    for locale in sorted(supported_locales()):
        localized_catalog = _catalog(locale)
        localized = _messages(localized_catalog)
        assert set(localized) == set(english)
        for key, english_message in english.items():
            localized_message = localized[key]
            assert english_message.string
            assert localized_message.string
            assert _placeholders(english_message.string) == _placeholders(localized_message.string)
            if isinstance(key, tuple):
                assert isinstance(english_message.string, tuple)
                assert isinstance(localized_message.string, tuple)
                assert len(localized_message.string) == localized_catalog.num_plurals
                assert all(english_message.string)
                assert all(localized_message.string)


def test_localized_simple_and_plural_messages() -> None:
    assert catalog_text("en", "bot.retrying") == "Retrying analysis."
    assert catalog_text("ru", "bot.retrying") == "Повторяю анализ."
    assert catalog_plural("en", "stats.records", "stats.records_plural", 1) == "Record: 1"
    assert catalog_plural("en", "stats.records", "stats.records_plural", 2) == "Records: 2"
    assert catalog_plural("ru", "stats.records", "stats.records_plural", 1) == "Запись: 1"
    assert catalog_plural("ru", "stats.records", "stats.records_plural", 2) == "Записи: 2"
    assert catalog_plural("ru", "stats.records", "stats.records_plural", 5) == "Записей: 5"
    assert catalog_text("es", "bot.retrying") == "Reintentando el análisis."
    assert catalog_plural("es", "stats.records", "stats.records_plural", 1) == "Registro: 1"
    assert catalog_plural("es", "stats.records", "stats.records_plural", 5) == "Registros: 5"


def test_extraction_prompts_are_externalized_per_locale() -> None:
    english_prompt = catalog_text("en", "llm.extraction.system")
    russian_prompt = catalog_text("ru", "llm.extraction.system")
    spanish_prompt = catalog_text("es", "llm.extraction.system")
    assert english_prompt.startswith("You extract personal journal events")
    assert russian_prompt.startswith("Вы извлекаете события личного дневника")
    assert spanish_prompt.startswith("Extraes eventos de un diario personal")
    assert "Input:" in english_prompt
    assert "Входной текст:" in russian_prompt
    assert "Entrada:" in spanish_prompt
    assert '"events"' in english_prompt
    assert '"events"' in russian_prompt
    assert '"events"' in spanish_prompt


def test_missing_russian_translation_falls_back_to_english(
    monkeypatch,
) -> None:
    real_translations = i18n._compiled_translations

    def fake_translations(locale: str) -> gettext.NullTranslations:
        if locale == "ru":
            return gettext.NullTranslations()
        return real_translations(locale)

    monkeypatch.setattr(i18n, "_compiled_translations", fake_translations)
    assert catalog_text("ru", "bot.retrying") == "Retrying analysis."
    assert catalog_plural("ru", "stats.records", "stats.records_plural", 2) == "Records: 2"
