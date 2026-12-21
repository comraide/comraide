from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.staticfiles import StaticFiles

from comraide.admin import admins, auth, users
from comraide.admin.auth import LoginThrottle
from comraide.admin.config import AdminSettings, get_admin_settings
from comraide.admin.deps import WebState
from comraide.core.shared.security import generate_session_secret, make_session_serializer
from comraide.storage.database import (
    create_engine_for_url,
    create_session_factory,
)
from comraide.storage.repositories import uow_factory

DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    *,
    settings: AdminSettings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    session_secret: str | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    if settings is None:
        settings = get_admin_settings()
    if session_factory is None:
        engine = create_engine_for_url(settings.database_url)
        session_factory = create_session_factory(engine)
    secret = session_secret or settings.web_session_secret or generate_session_secret()

    application = FastAPI(
        title="comraide-admin",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.state.web = WebState(
        uow_factory=uow_factory(session_factory),
        serializer=make_session_serializer(secret),
        cookie_secure=settings.web_cookie_secure,
    )
    application.state.login_throttle = LoginThrottle()

    application.include_router(auth.router)
    application.include_router(admins.router)
    application.include_router(users.router)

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
