import gettext
import io
from functools import cache
from importlib.resources import files

from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po

DEFAULT_LOCALE     = "en"
CATALOG_DOMAIN     = "journal_bot"
CATALOGS_DIRECTORY = "locales"


@cache
def supported_locales() -> frozenset[str]:
    locales_root = files("journal_bot").joinpath(CATALOGS_DIRECTORY)
    return frozenset(
        child.name
        for child in locales_root.iterdir()
        if child.is_dir()
        and child.joinpath("LC_MESSAGES").joinpath(f"{CATALOG_DOMAIN}.po").is_file()
    )


def normalize_language_code(language_code: str | None) -> str:
    if language_code in supported_locales():
        return language_code
    return DEFAULT_LOCALE


@cache
def _compiled_translations(locale: str) -> gettext.GNUTranslations:
    resource = (
        files("journal_bot")
        .joinpath(CATALOGS_DIRECTORY)
        .joinpath(locale)
        .joinpath("LC_MESSAGES")
        .joinpath(f"{CATALOG_DOMAIN}.po")
    )
    with resource.open("rb") as source:
        catalog = read_po(source, locale=locale)
    compiled = io.BytesIO()
    write_mo(compiled, catalog)
    compiled.seek(0)
    return gettext.GNUTranslations(compiled)


def _message(locale: str, key: str, *, plural_key: str | None = None, count: int = 1) -> str:
    normalized = normalize_language_code(locale)
    if plural_key is None:
        rendered = _compiled_translations(normalized).gettext(key)
        missing  = rendered == key
    else:
        rendered = _compiled_translations(normalized).ngettext(key, plural_key, count)
        missing  = rendered in {key, plural_key}
    if missing and normalized != DEFAULT_LOCALE:
        if plural_key is None:
            rendered = _compiled_translations(DEFAULT_LOCALE).gettext(key)
        else:
            rendered = _compiled_translations(DEFAULT_LOCALE).ngettext(key, plural_key, count)
    return rendered


def catalog_text(locale: str, key: str, /, **placeholders: object) -> str:
    rendered = _message(locale, key)
    if not placeholders:
        return rendered
    return rendered % placeholders


def catalog_plural(
    locale:       str,
    singular_key: str,
    plural_key:   str,
    count:        int,
    /,
    **placeholders: object,
) -> str:
    rendered = _message(locale, singular_key, plural_key=plural_key, count=count)
    values   = {"count": count, **placeholders}
    return rendered % values
