"""Language preference rules of the journaling domain.

The stored preference is filled only while empty by automatic sources (the
Telegram API value and model-detected message language). A manual choice made
through /language writes unconditionally and is therefore sticky by
construction, because automatic sources never overwrite a non-empty value.
These are pure rules; catalog lookup lives in the shared kernel.
"""


def detected_fill_allowed(detected_language: str) -> bool:
    """Whether a detected message language may fill an empty stored preference.

    Detected English carries no information because English is the fallback
    anyway, so it never fills.
    """
    return detected_language.split("-", maxsplit=1)[0] != "en"


def reply_locale(detected_language: str, stored_locale: str, supported: frozenset[str]) -> str:
    """Pick the locale for an extraction-flow reply.

    The detected message language wins when a catalog exists for it, even if it
    differs from the stored locale. Otherwise the stored effective locale is used.
    """
    if detected_language in supported:
        return detected_language
    return stored_locale
