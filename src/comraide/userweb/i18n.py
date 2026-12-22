"""Localized interface strings for the user web frontend.

The sign-in page is pre-authentication, so the locale comes from the browser
preferences; after sign-in the stored language preference wins. Both paths
normalize against the supported catalogs and fall back to English.
"""

from fastapi import APIRouter, Request

from comraide.core.shared.i18n import catalog_text, normalize_language_code, supported_locales
from comraide.core.shared.security import USER_SESSION_COOKIE_NAME, load_user_session
from comraide.userweb.deps import StateDep, UserWebState
from comraide.userweb.schemas import UiStringsOut

router = APIRouter(prefix="/api/i18n", tags=["user-i18n"])

UI_STRING_KEYS = (
    "webui.app_title",
    "webui.tagline",
    "webui.sign_in_with_telegram",
    "webui.sign_out",
    "webui.empty_transcript",
    "webui.load_more",
    "webui.jump_to_bottom",
    "webui.load_older",
    "webui.loading",
    "webui.sign_in_failed",
    "webui.access_denied",
    "webui.compose_placeholder",
    "webui.send",
    "webui.edit",
    "webui.delete",
    "webui.delete_title",
    "webui.delete_confirm",
    "webui.yes",
    "webui.cancel",
    "webui.save",
    "webui.today",
    "webui.empty_today",
)


def _accept_language_locale(header: str | None) -> str:
    if not header:
        return "en"
    candidates = []
    for part in header.split(","):
        piece = part.strip()
        if not piece:
            continue
        language, _, quality = piece.partition(";q=")
        try:
            weight = float(quality) if quality else 1.0
        except ValueError:
            weight = 0.0
        candidates.append((weight, language.strip().lower().split("-")[0]))
    for _weight, language in sorted(candidates, reverse=True):
        if language in supported_locales():
            return language
    return "en"


async def _session_locale(request: Request, state: UserWebState) -> str | None:
    cookie = request.cookies.get(USER_SESSION_COOKIE_NAME)
    if cookie is None:
        return None
    user_id = load_user_session(state.serializer, cookie)
    if user_id is None:
        return None
    async with state.uow_factory() as uow:
        stored = await uow.users.stored_language(user_id=user_id)
    if stored is None:
        return None
    return normalize_language_code(stored)


@router.get("")
async def ui_strings(request: Request, state: StateDep) -> UiStringsOut:
    locale = await _session_locale(request, state)
    if locale is None:
        locale = _accept_language_locale(request.headers.get("accept-language"))
    return UiStringsOut(
        locale=locale,
        strings={key: catalog_text(locale, key) for key in UI_STRING_KEYS},
    )
