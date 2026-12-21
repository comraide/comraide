"""FastAPI dependency wiring for the user-facing journal interface."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from itsdangerous import URLSafeTimedSerializer

from comraide.core.application.updates import JournalApplication
from comraide.core.domain.ports import UnitOfWork
from comraide.core.shared.security import USER_SESSION_COOKIE_NAME, load_user_session
from comraide.core.shared.web import authenticate_session
from comraide.userweb.oidc import OidcClient


@dataclass(frozen=True, slots=True)
class UserWebState:
    uow_factory: Callable[[], UnitOfWork]
    journal: JournalApplication
    timezone: str
    serializer: URLSafeTimedSerializer
    flow_serializer: URLSafeTimedSerializer
    cookie_secure: bool
    allowed_user_ids: frozenset[int]
    oidc_clients: dict[str, OidcClient]
    public_origin: str | None


def get_state(request: Request) -> UserWebState:
    state = request.app.state.userweb
    if not isinstance(state, UserWebState):
        raise RuntimeError("user web state is not configured")
    return state


StateDep = Annotated[UserWebState, Depends(get_state)]


async def require_user(request: Request, state: StateDep) -> int:
    async def fetch(user_id: int) -> int | None:
        async with state.uow_factory() as uow:
            if await uow.reporting.user_exists(user_id=user_id):
                return user_id
            return None

    return await authenticate_session(
        request,
        serializer=state.serializer,
        cookie_name=USER_SESSION_COOKIE_NAME,
        load=load_user_session,
        fetch=fetch,
    )


UserDep = Annotated[int, Depends(require_user)]
