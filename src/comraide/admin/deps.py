"""FastAPI dependency wiring: session cookie authentication over the admin port."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from itsdangerous import URLSafeTimedSerializer

from comraide.core.domain.ports import UnitOfWork
from comraide.core.domain.reporting import AdminAccount
from comraide.core.shared.security import SESSION_COOKIE_NAME, load_session
from comraide.core.shared.web import authenticate_session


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
    async def fetch(admin_id: int) -> AdminAccount | None:
        async with state.uow_factory() as uow:
            return await uow.admins.get_admin(admin_id)

    return await authenticate_session(
        request,
        serializer=state.serializer,
        cookie_name=SESSION_COOKIE_NAME,
        load=load_session,
        fetch=fetch,
    )


AdminDep = Annotated[AdminAccount, Depends(require_admin)]
