from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.staticfiles import StaticFiles

from comraide.core.application.replies import ReplyService
from comraide.core.application.updates import JournalApplication
from comraide.core.shared.security import (
    generate_session_secret,
    make_oidc_flow_serializer,
    make_user_session_serializer,
)
from comraide.storage.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.storage.repositories import uow_factory
from comraide.storage.web_delivery import WebSender
from comraide.userweb import auth, i18n, messages
from comraide.userweb.config import UserwebSettings, get_userweb_settings
from comraide.userweb.deps import UserWebState
from comraide.userweb.oidc import LiveOidcClient, OidcClient, map_telegram_claims, telegram_provider

DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    *,
    settings: UserwebSettings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    session_secret: str | None = None,
    static_dir: Path | None = None,
    oidc_clients: dict[str, OidcClient] | None = None,
) -> FastAPI:
    if settings is None:
        settings = get_userweb_settings()
    if session_factory is None:
        engine = create_engine_for_url(settings.database_url)
        session_factory = create_session_factory(engine)
    secret = session_secret or settings.web_session_secret or generate_session_secret()
    if oidc_clients is None:
        provider = telegram_provider(
            bot_token=settings.telegram_bot_token,
            client_secret=settings.telegram_oidc_client_secret,
        )
        oidc_clients = {provider.key: LiveOidcClient(provider, map_telegram_claims)}

    application = FastAPI(
        title="comraide-userweb",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    make_uow = uow_factory(session_factory)
    # The web shell journals intake and answers commands but never extracts:
    # the bot process is the single consumer of the pending backlog, so this
    # composition carries no processor and never drains.
    journal = JournalApplication(
        uow_factory=make_uow,
        allowed_user_ids=settings.allowed_user_ids,
        timezone=settings.timezone,
        processor=None,
        replies=ReplyService(
            sender=WebSender(session_factory),
            uow_factory=make_uow,
            timezone=settings.timezone,
        ),
        max_reply_chars=settings.max_reply_chars,
    )
    application.state.userweb = UserWebState(
        uow_factory=make_uow,
        journal=journal,
        timezone=settings.timezone,
        serializer=make_user_session_serializer(secret),
        flow_serializer=make_oidc_flow_serializer(secret),
        cookie_secure=settings.web_cookie_secure,
        allowed_user_ids=settings.allowed_user_ids,
        oidc_clients=oidc_clients,
        public_origin=settings.web_public_origin,
    )

    application.include_router(auth.router)
    application.include_router(messages.router)
    application.include_router(i18n.router)

    static_root = static_dir
    if static_root is None and settings.web_static_dir:
        static_root = Path(settings.web_static_dir)
    if static_root is None:
        static_root = DEFAULT_STATIC_DIR
    if static_root.is_dir() and (static_root / "index.html").is_file():
        index_file = static_root / "index.html"
        assets_dir = static_root / "assets"
        if assets_dir.is_dir():
            application.mount(
                "/assets",
                StaticFiles(directory=assets_dir),
                name="static-assets",
            )

        resolved_root = static_root.resolve()

        @application.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="not found",
                )
            # resolve() collapses .. segments lexically before the containment
            # check: is_relative_to is purely textual, so an unresolved path
            # inside the prefix could still escape the root through ../..
            candidate = (resolved_root / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(resolved_root):
                return FileResponse(candidate)
            return FileResponse(index_file)

    return application
