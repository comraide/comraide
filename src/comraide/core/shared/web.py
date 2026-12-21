"""Web-shell plumbing shared by the admin and user interfaces.

Both shells serve a built single-page application and authenticate requests
through signed session cookies; serving and authentication live here exactly
once so security fixes never have to be duplicated across shells.
"""

from collections.abc import Callable, Coroutine
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse
from itsdangerous import URLSafeTimedSerializer
from starlette.staticfiles import StaticFiles


def mount_spa(application: FastAPI, static_root: Path) -> None:
    """Serve one built single-page application, falling back to its shell page.

    Exact static files are served when present; every other non-API path
    answers with index.html so client-side routing owns deep links. Does
    nothing when the root holds no build, keeping API-only test apps lean.
    """
    if not static_root.is_dir() or not (static_root / "index.html").is_file():
        return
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


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="authentication required",
    )


async def authenticate_session[T](
    request: Request,
    *,
    serializer: URLSafeTimedSerializer,
    cookie_name: str,
    load: Callable[[URLSafeTimedSerializer, str], int | None],
    fetch: Callable[[int], Coroutine[object, object, T | None]],
) -> T:
    """Resolve the authenticated session entity or reject with one uniform 401.

    The shape is deliberately identical for every failure — missing cookie,
    bad or expired signature, unknown subject — so responses never reveal
    which check failed. The fetch callable re-checks the subject's existence
    against current storage on every request: deleting the account kills its
    sessions immediately.
    """
    cookie = request.cookies.get(cookie_name)
    subject_id = load(serializer, cookie) if cookie is not None else None
    if subject_id is None:
        raise _unauthorized()
    entity = await fetch(subject_id)
    if entity is None:
        raise _unauthorized()
    return entity
