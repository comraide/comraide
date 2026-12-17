"""FastAPI dependency wiring: session cookie authentication over the admin port."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from itsdangerous import URLSafeTimedSerializer

from journal_bot.domain.ports import UnitOfWork
from journal_bot.domain.reporting import AdminAccount
from journal_bot.infrastructure.security import SESSION_COOKIE_NAME, load_session


@dataclass(frozen=True, slots=True)
class WebState:
    uow_factory: Callable[[], UnitOfWork]
    serializer: URLSafeTimedSerializer
    cookie_secure: bool


def get_state(request: Request) -> WebState:
    state = request.app.state.web
    if not isinstance(state, WebState):
        raise RuntimeError("web state is not configured")
    return state


StateDep = Annotated[WebState, Depends(get_state)]


async def require_admin(
    request: Request,
    state: StateDep,
) -> AdminAccount:
    cookie = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    admin_id = load_session(state.serializer, cookie)
    if admin_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    async with state.uow_factory() as uow:
        admin = await uow.admins.get_admin(admin_id)
    if admin is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="authentication required",
        )
    return admin


AdminDep = Annotated[AdminAccount, Depends(require_admin)]
